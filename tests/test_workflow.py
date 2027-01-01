import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest
import requests
from fastapi import HTTPException
from pydantic import ValidationError

from bufkit_data import parse_bufkit

from environmental_data import _fetch_lake_ontario
from analysis import (
    CATEGORIES,
    CHECKLIST_QUESTIONS,
    METRIC_GROUPS,
    analyze_hour,
    build_html_report,
    calculate_hourly_metrics,
)
from metpy.units import units
from model_data import (
    MAX_PROFILE_HOURS,
    MODEL_CONFIG,
    ModelRun,
    build_synoptic_periods,
    resolve_latest_complete_run,
    resolve_latest_run,
    run_has_complete_hours,
)
from scripts import update_bufkit_cache
from server import (
    _aggregate_period_metrics,
    _browser_profile,
    _jobs,
    _jobs_lock,
    _run_analysis,
    AnalysisRequest,
    bufkit_options,
    bufkit_profile,
    job_status,
    model_options,
    model_profile,
    options,
    submit_job,
)


def test_embedded_checklist_questions_match_scoring_data() -> None:
    page = Path(__file__).resolve().parents[1] / "index.html"
    html = page.read_text(encoding="utf-8")
    match = re.search(
        r'<script id="checklist-questions" type="application/json">\s*(.*?)\s*</script>',
        html,
        re.DOTALL,
    )

    assert match is not None
    assert json.loads(match.group(1)) == list(CHECKLIST_QUESTIONS)


def test_refresh_profile_cache_keeps_previous_complete_cycle_when_refresh_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_path = tmp_path / "manifest.json"
    profile_path = tmp_path / "profiles" / "hrrr" / "kpbg.json"
    profile_path.parent.mkdir(parents=True)
    previous_profile = {
        "model": "HRRR",
        "station": "KPBG",
        "init_time": "2026-12-31T12:00Z",
        "forecast_hours": [
            {"forecast_hour": hour} for hour in range(MAX_PROFILE_HOURS)
        ],
    }
    profile_path.write_text(json.dumps(previous_profile), encoding="utf-8")
    manifest_path.write_text(
        json.dumps(
            {
                "profiles": [
                    {
                        "model": "HRRR",
                        "station": "KPBG",
                        "init_time": "2026-12-31T12:00Z",
                        "forecast_hours": 48,
                        "profile_url": "profiles/hrrr/kpbg.json",
                        "updated_at": "2026-12-31T12:00:00Z",
                        "stale": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    fresh_profile = {
        "model": "HRRR",
        "station": "KBTV",
        "init_time": "2027-01-01T00:00Z",
        "forecast_hours": [
            {"forecast_hour": hour} for hour in range(MAX_PROFILE_HOURS)
        ],
    }

    def fetch_profile(_model: str, station: str, _run: ModelRun) -> dict:
        if station == "KBTV":
            return fresh_profile
        raise FileNotFoundError("forecast data unavailable")

    monkeypatch.setattr(update_bufkit_cache, "DATA_DIR", tmp_path)
    monkeypatch.setattr(update_bufkit_cache, "MANIFEST_PATH", manifest_path)
    monkeypatch.setattr(
        update_bufkit_cache, "MODEL_CONFIG", {"HRRR": MODEL_CONFIG["HRRR"]}
    )
    monkeypatch.setattr(
        update_bufkit_cache, "BUFKIT_STATIONS", ("KBTV", "KPBG")
    )
    monkeypatch.setattr(
        update_bufkit_cache,
        "resolve_latest_complete_run",
        lambda _model: ModelRun(
            "HRRR",
            0,
            datetime(2027, 1, 1),
            datetime(2027, 1, 1),
            MAX_PROFILE_HOURS,
        ),
    )
    monkeypatch.setattr(update_bufkit_cache, "browser_profile", fetch_profile)
    monkeypatch.setattr(
        update_bufkit_cache,
        "fetch_environmental_data",
        lambda: {"froude": {"records": []}, "lakes": []},
    )

    manifest = update_bufkit_cache.refresh_profiles()

    cached_entry = next(
        profile for profile in manifest["profiles"] if profile["station"] == "KPBG"
    )
    assert cached_entry["stale"] is True
    assert cached_entry["refresh_error"] == "forecast data unavailable"
    assert (tmp_path / "profiles" / "hrrr" / "kbtv.json").is_file()
    assert manifest["models"] == ["HRRR"]
    assert manifest["refresh_errors"] == [
        "HRRR KPBG: forecast data unavailable"
    ]


def test_profiles_are_grouped_into_eight_six_hour_forecast_periods() -> None:
    periods = build_synoptic_periods(datetime(2026, 12, 19, 3), 51)

    assert len(periods) == 8
    assert periods[0]["key"] == "FH00"
    assert periods[0]["forecast_hours"] == list(range(6))
    assert periods[-1]["key"] == "FH42"
    assert periods[-1]["forecast_hours"] == list(range(42, 48))
    assert all(not period["partial"] for period in periods)


def test_run_fallback_detects_previous_eligible_cycle() -> None:
    requested = datetime(2026, 12, 19, 3)
    previous = datetime(2026, 12, 18, 21)

    def available(_model: str, candidate: datetime) -> bool:
        return candidate == previous

    with patch("model_data.run_has_complete_hours", side_effect=available):
        run = resolve_latest_run(
            "RAP",
            3,
            now=datetime(2026, 12, 19, 4),
            max_lookback_hours=12,
        )

    assert run.init_time == previous
    assert run.requested_init_time == requested
    assert run.fell_back is True


def test_latest_complete_run_only_checks_allowed_cycles() -> None:
    requested = datetime(2027, 1, 1, 0)
    previous = requested - timedelta(hours=6)

    def available(_model: str, candidate: datetime) -> bool:
        return candidate == previous

    with patch("model_data.run_has_complete_hours", side_effect=available) as check:
        run = resolve_latest_complete_run(
            "HRRR", now=datetime(2027, 1, 1, 5)
        )

    attempted_runs = [call.args[1] for call in check.call_args_list]
    assert attempted_runs == [requested, previous]
    assert all(candidate.hour in MODEL_CONFIG["HRRR"]["cycles"] for candidate in attempted_runs)
    assert run.init_time == previous
    assert run.requested_cycle == requested.hour
    assert run.fell_back is True


def test_run_completeness_checks_every_hour_through_fh48() -> None:
    with patch("model_data._herbie", return_value=Mock()) as herbie:
        assert run_has_complete_hours("HRRR", datetime(2027, 1, 1))

    assert [call.args[2] for call in herbie.call_args_list] == list(range(49))

    def missing_intermediate_hour(
        _model: str, _init: datetime, hour: int, _product: str
    ) -> Mock | None:
        return Mock() if hour != 17 else None

    with patch("model_data._herbie", side_effect=missing_intermediate_hour) as herbie:
        assert not run_has_complete_hours("HRRR", datetime(2027, 1, 1))

    assert [call.args[2] for call in herbie.call_args_list] == list(range(18))


def test_grib_models_require_complete_model_cycles() -> None:
    assert MODEL_CONFIG["RAP"]["cycles"] == [3, 9, 15, 21]
    assert MODEL_CONFIG["HRRR"]["cycles"] == [0, 6, 12, 18]
    assert MAX_PROFILE_HOURS == 48
    assert {config["max_hour"] for config in MODEL_CONFIG.values()} == {48}
    assert "GFS" in MODEL_CONFIG

    with patch("model_data.run_has_complete_hours", return_value=False):
        with pytest.raises(RuntimeError, match="No complete RAP run"):
            resolve_latest_run("RAP", 9, now=datetime(2026, 12, 19, 10))


def test_model_options_put_kbtv_first_and_expose_gfs_cycles() -> None:
    options = model_options()

    assert options["stations"][0] == "KBTV"
    assert options["models"]["GFS"]["cycles"] == [0, 6, 12, 18]
    assert options["models"]["RAP"]["cycles"] == [3, 9, 15, 21]
    assert options["models"]["HRRR"]["cycles"] == [0, 6, 12, 18]


def test_legacy_options_also_put_kbtv_first() -> None:
    assert options()["stations"][0] == "KBTV"


def test_grib_profile_endpoint_fetches_only_complete_selected_run() -> None:
    init_time = datetime(2026, 12, 31, 15)
    run = ModelRun("RAP", 15, init_time, init_time, 48)
    profile = {
        "model": "RAP",
        "station": "KBTV",
        "init_time": "2026-12-31T15:00Z",
        "forecast_hours": [],
    }

    with (
        patch("server.resolve_latest_run", return_value=run) as resolve,
        patch("server._browser_profile", return_value=profile) as fetch,
        patch(
            "server.fetch_environmental_data",
            return_value={"froude": {"records": []}, "lakes": []},
        ),
    ):
        response = model_profile("rap", 15, "kbtv")

    assert response["profile"] == profile
    resolve.assert_called_once_with("RAP", 15)
    fetch.assert_called_once_with("RAP", "KBTV", run)


def test_grib_profile_endpoint_rejects_disallowed_cycle() -> None:
    with pytest.raises(HTTPException) as error:
        model_profile("RAP", 0, "KBTV")

    assert error.value.status_code == 422


def test_browser_profile_converts_grib_levels_to_frontend_schema() -> None:
    init_time = datetime(2026, 12, 31, 15)
    run = ModelRun("RAP", 15, init_time, init_time, 48)
    sounding = {
        "p": np.array([1000, 900, 800]) * units.hPa,
        "z": np.array([100, 1000, 2000]) * units.meter,
        "T": np.array([273.15, 268.15, 263.15]) * units.kelvin,
        "Td": np.array([271.15, 266.15, 261.15]) * units.kelvin,
        "u": np.array([0, 10, 0]) * units("m/s"),
        "v": np.array([-10, 0, 10]) * units("m/s"),
        "omega": np.array([-0.1, 0, 0.1]) * units("Pa/s"),
    }

    with patch("model_data.fetch_sounding_profile", return_value=sounding):
        profile = _browser_profile("RAP", "KBTV", run)

    assert profile["source"] == "Herbie (AWS GRIB)"
    assert len(profile["forecast_hours"]) == 48
    assert profile["forecast_hours"][-1]["forecast_hour"] == 47
    assert profile["forecast_hours"][0]["valid_time"] == "2026-12-31T15:00Z"
    first_level = profile["forecast_hours"][0]["levels"][0]
    assert first_level["pressure_hpa"] == 1000
    assert first_level["temperature_c"] == pytest.approx(0)
    assert first_level["wind_speed_kt"] == pytest.approx(19.43844492)
    assert first_level["wind_direction_deg"] == pytest.approx(0)


def test_metric_interpolation_handles_surface_pressure_below_1000_hpa() -> None:
    profile = {
        "p": np.array([990, 925, 850, 700, 500, 300, 200]) * units.hPa,
        "z": np.array([100, 800, 1500, 3000, 5500, 9000, 12000]) * units.meter,
        "T": np.array([274, 270, 265, 255, 240, 225, 215]) * units.kelvin,
        "Td": np.array([272, 268, 263, 253, 238, 223, 213]) * units.kelvin,
        "u": np.full(7, 10) * units("m/s"),
        "v": np.full(7, 5) * units("m/s"),
        "omega": np.full(7, -0.5) * units("Pa/s"),
    }

    metrics = calculate_hourly_metrics(profile, "RAP", "KBTV", 0)

    assert np.isfinite(metrics["1000-500mb Thickness (dam)"])
    assert np.isfinite(metrics["850mb Wind Speed (kts)"])
    atmospheric_metrics = {
        metric
        for group, names in METRIC_GROUPS.items()
        if group != "Orographic and Lake Context"
        for metric in names
    }
    assert atmospheric_metrics.issubset(metrics)


def test_surface_and_height_change_metrics_use_previous_forecast_hour() -> None:
    profile = {
        "p": np.array([990, 925, 850, 700, 500, 300, 200]) * units.hPa,
        "z": np.array([100, 800, 1500, 3000, 5500, 9000, 12000]) * units.meter,
        "T": np.array([274, 270, 265, 255, 240, 225, 215]) * units.kelvin,
        "Td": np.array([272, 268, 263, 253, 238, 223, 213]) * units.kelvin,
        "u": np.full(7, 10) * units("m/s"),
        "v": np.full(7, 5) * units("m/s"),
        "omega": np.full(7, -0.5) * units("Pa/s"),
    }
    previous = calculate_hourly_metrics(profile, "RAP", "KBTV", 0)

    current = calculate_hourly_metrics(
        profile, "RAP", "KBTV", 1, previous_metrics=previous
    )

    assert current["Surface Temp Change (degF)"] == 0
    assert current["Surface Pressure Change (mb)"] == 0
    assert current["700mb Height Change (ft)"] == 0


def test_checklist_booleans_are_scored_as_true_and_false() -> None:
    profile = {
        "p": np.array([990, 925, 850, 700, 500, 300, 200]) * units.hPa,
        "z": np.array([100, 800, 1500, 3000, 5500, 9000, 12000]) * units.meter,
        "T": np.array([274, 270, 265, 255, 240, 225, 215]) * units.kelvin,
        "Td": np.array([272, 268, 263, 253, 238, 223, 213]) * units.kelvin,
        "u": np.full(7, 10) * units("m/s"),
        "v": np.full(7, 5) * units("m/s"),
        "omega": np.full(7, -0.5) * units("Pa/s"),
    }
    metrics = calculate_hourly_metrics(profile, "RAP", "KBTV", 0)
    positive_question, negative_question = list(CHECKLIST_QUESTIONS)[:2]

    analysis = analyze_hour(
        metrics,
        {positive_question: True, negative_question: False},
    )

    positive_findings = [
        statement
        for category in CHECKLIST_QUESTIONS[positive_question]
        for statement, _ in analysis["findings"][category]["pros"]
    ]
    negative_findings = [
        statement
        for category in CHECKLIST_QUESTIONS[negative_question]
        for statement, _ in analysis["findings"][category]["cons"]
    ]
    assert f"Checklist: {positive_question} — true" in positive_findings
    assert f"Checklist: {negative_question} — false" in negative_findings

    default_analysis = analyze_hour(metrics.copy(), {})
    for question, categories in CHECKLIST_QUESTIONS.items():
        false_statement = f"Checklist: {question} — false"
        assert any(
            statement == false_statement
            for category in categories
            for statement, _ in default_analysis["findings"][category]["cons"]
        )


def test_analysis_request_requires_boolean_checklist_values() -> None:
    request = AnalysisRequest(
        model="HRRR",
        cycle=0,
        station="KBTV",
        answers={"period": {"question": True}},
    )

    assert request.answers["period"]["question"] is True
    with pytest.raises(ValidationError):
        AnalysisRequest(
            model="HRRR",
            cycle=0,
            station="KBTV",
            answers={"period": {"question": "Yes"}},
        )


def test_period_wind_direction_uses_vector_average() -> None:
    metrics = _aggregate_period_metrics(
        [
            {
                "850mb Wind Speed (kts)": 20,
                "850mb Wind Direction (deg)": 350,
                "925mb Wind Speed (kts)": 15,
                "925mb Wind Direction (deg)": 350,
                "Wind Direction Change (700-500mb) (deg)": -20,
                "MUCAPE (full profile) (J/kg)": -5,
                "Dendritic Growth Layer Depth (ft)": -10,
            },
            {
                "850mb Wind Speed (kts)": 20,
                "850mb Wind Direction (deg)": 10,
                "925mb Wind Speed (kts)": 15,
                "925mb Wind Direction (deg)": 10,
                "Wind Direction Change (700-500mb) (deg)": 20,
                "MUCAPE (full profile) (J/kg)": 25,
                "Dendritic Growth Layer Depth (ft)": 3000,
            },
        ]
    )

    direction = metrics["850mb Wind Direction (deg)"]
    assert min(direction, 360 - direction) < 1e-8
    assert metrics["850mb Wind Speed (kts)"] > 19
    assert metrics["Wind Direction Change (700-500mb) (deg)"] == 0
    assert metrics["MUCAPE (full profile) (J/kg)"] == 25
    assert metrics["Dendritic Growth Layer Depth (ft)"] == 3000


def test_job_submission_is_rejected_while_analysis_is_active() -> None:
    job_id = "workflow-active-test"
    with _jobs_lock:
        _jobs[job_id] = {"status": "running"}

    try:
        with pytest.raises(HTTPException) as error:
            submit_job(AnalysisRequest(model="HRRR", cycle=0, station="KBTV"))
    finally:
        with _jobs_lock:
            _jobs.pop(job_id, None)

    assert error.value.status_code == 429


def test_lake_ontario_grid_mean_ignores_non_finite_cells() -> None:
    response = Mock()
    response.text = (
        "time,latitude,longitude,sst\n"
        "UTC,degrees_north,degrees_east,degree_C\n"
        "2026-12-19T12:00:00Z,43.5,-77.0,5.0\n"
        "2026-12-19T12:00:00Z,43.6,-77.1,NaN\n"
        "2026-12-19T12:00:00Z,43.7,-77.2,7.0\n"
    )
    with patch("environmental_data.requests.get", return_value=response):
        lake = _fetch_lake_ontario()

    assert lake["available"] is True
    assert lake["temperature_c"] == 6.0
    assert lake["valid_grid_cells"] == 2


def test_html_report_contains_periods_and_embedded_charts() -> None:
    analysis = {
        "scores": {category: 0.25 for category in CATEGORIES},
        "findings": {category: {"pros": [], "cons": []} for category in CATEGORIES},
        "metrics": {"Surface Temperature (degF)": 31},
    }
    results = [
        {
            "label": "2026-12-19 03Z–06Z (3/6 hourly samples)",
            "valid_start": "2026-12-19T03:00Z",
            "valid_end": "2026-12-19T05:00Z",
            "forecast_hours": [0, 1, 2],
            "hourly_metrics": [
                {
                    "forecast_hour": hour,
                    "metrics": {"Surface Temperature (degF)": 30 + hour},
                }
                for hour in (0, 1, 2)
            ],
            "analysis": analysis,
        }
    ]

    report = build_html_report(
        results, "RAP", "KBTV", 0, 51, datetime(2026, 12, 19, 3)
    )

    assert "2026-12-19 03Z" in report
    assert "<svg" in report
    assert "Initialization: 2026-12-19 03Z" in report
    assert "Atmospheric variables" in report
    assert "Download all hourly and period metrics" in report
    assert "31.00" in report
    assert "Surface Temperature (degF)" in report


def test_background_job_completes_and_exposes_report() -> None:
    job_id = "workflow-test"
    init_time = datetime(2026, 12, 19, 0)
    run = ModelRun("HRRR", 0, init_time, init_time, 0)
    metrics = {
        "Surface Temperature (degF)": 30,
        "Surface Wet-Bulb (degF)": 29,
        "DGZ Layer Mean RH (%)": 95,
        "DGZ Omega": -3,
        "Dendritic Growth Layer Depth (ft)": 3000,
        "1000-500mb Thickness (dam)": 530,
        "850mb Wind Speed (kts)": 20,
        "850mb Wind Direction (deg)": 300,
        "925mb Wind Speed (kts)": 15,
        "925mb Wind Direction (deg)": 300,
        "MUCAPE (full profile) (J/kg)": 0,
    }

    with _jobs_lock:
        _jobs[job_id] = {"status": "queued"}
    with (
        patch("server.fetch_sounding_profile", return_value={}),
        patch("server.calculate_hourly_metrics", return_value=metrics),
        patch(
            "server.fetch_environmental_data",
            return_value={
                "froude": {"available": False, "records": [], "error": "unavailable"},
                "lakes": [],
            },
        ),
    ):
        _run_analysis(job_id, "HRRR", "KBTV", run, {})

    status = job_status(job_id)
    assert status["status"] == "complete"
    assert status["report_url"] == f"/api/jobs/{job_id}/report"
    assert status["period_summaries"][0]["top_threats"]
    with _jobs_lock:
        del _jobs[job_id]


def test_bufkit_options_do_not_fetch_profile_data() -> None:
    with patch("server.fetch_bufkit_profile") as fetch:
        options = bufkit_options()

    assert options["models"] == ["GFS", "RAP", "HRRR", "RRFS"]
    assert options["stations"][0] == "KBTV"
    assert options["questions"] == CHECKLIST_QUESTIONS
    assert len(options["questions"]) == 31
    assert "Does the REFS show 1 in/hr  > 50% or SPT page indicate region of higher QPF?" in options["questions"]
    fetch.assert_not_called()


def test_bufkit_profile_endpoint_fetches_only_the_requested_selection() -> None:
    profile = {
        "model": "HRRR",
        "station": "KBTV",
        "init_time": "2026-12-31T00:00Z",
        "source": "Iowa Environmental Mesonet BUFKIT",
        "forecast_hours": [],
    }
    environmental = {"froude": {"records": []}, "lakes": []}

    with (
        patch("server.fetch_bufkit_profile", return_value=profile) as fetch_profile,
        patch("server.fetch_environmental_data", return_value=environmental),
    ):
        response = bufkit_profile("hrrr", "kbtv")

    assert response == {"profile": profile, "environmental": environmental}
    fetch_profile.assert_called_once_with("HRRR", "KBTV")


def test_bufkit_profile_endpoint_rejects_unlisted_models() -> None:
    with patch("server.fetch_bufkit_profile") as fetch_profile:
        with pytest.raises(HTTPException) as error:
            bufkit_profile("UNLISTED", "KBTV")

    assert error.value.status_code == 422
    fetch_profile.assert_not_called()


def test_parse_bufkit_builds_forecast_hours_from_feed() -> None:
    levels = "\n".join(
        (
            "1000 0 -1 -2 280 180 10 -0.1 0 100",
            "900 -5 -6 -7 290 190 15 -0.2 0 1000",
            "800 -10 -11 -12 300 200 20 -0.3 0 2000",
        )
    )
    text = f"""TIME = 261231/0000
STIM = 0.0
TIME = 261231/0000
PRES TMPC TMWC DWPC THTE DRCT SKNT OMEG CLOD HGHT
{levels}
STIM = 1.0
TIME = 261231/0100
PRES TMPC TMWC DWPC THTE DRCT SKNT OMEG CLOD HGHT
{levels}
"""

    profile = parse_bufkit(text, "HRRR", "KBTV")

    assert profile["init_time"] == "2026-12-31T00:00Z"
    assert [item["forecast_hour"] for item in profile["forecast_hours"]] == [0, 1]
    assert len(profile["forecast_hours"][1]["levels"]) == 3


def test_parse_bufkit_caps_profiles_at_48_sounding_hours() -> None:
    init_time = datetime(2026, 12, 31)
    levels = "\n".join(
        (
            "1000 0 -1 -2 280 180 10 -0.1 0 100",
            "900 -5 -6 -7 290 190 15 -0.2 0 1000",
            "800 -10 -11 -12 300 200 20 -0.3 0 2000",
        )
    )
    blocks = []
    for hour in range(MAX_PROFILE_HOURS + 1):
        valid_time = (init_time + timedelta(hours=hour)).strftime("%y%m%d/%H%M")
        blocks.append(
            f"STIM = {hour}.0\n"
            f"TIME = {valid_time}\n"
            "PRES TMPC TMWC DWPC THTE DRCT SKNT OMEG CLOD HGHT\n"
            f"{levels}\n"
        )
    profile = parse_bufkit(
        f"TIME = {init_time.strftime('%y%m%d/%H%M')}\n" + "".join(blocks),
        "RAP",
        "KBTV",
    )

    assert len(profile["forecast_hours"]) == MAX_PROFILE_HOURS
    assert profile["forecast_hours"][-1]["forecast_hour"] == MAX_PROFILE_HOURS - 1
