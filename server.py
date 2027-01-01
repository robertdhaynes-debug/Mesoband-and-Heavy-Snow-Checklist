from __future__ import annotations

import logging
import math
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from analysis import (
    CATEGORIES,
    CHECKLIST_QUESTIONS,
    METRIC_GROUPS,
    analyze_hour,
    build_html_report,
    calculate_hourly_metrics,
)
from bufkit_data import BUFKIT_MODELS, BUFKIT_STATIONS, fetch_bufkit_profile
from environmental_data import fetch_environmental_data, summarize_froude_by_period
from model_data import (
    MODEL_CONFIG,
    MAX_PROFILE_HOURS,
    ModelRun,
    STATIONS,
    build_synoptic_periods,
    fetch_sounding_profile,
    resolve_latest_run,
)


logger = logging.getLogger(__name__)
app = FastAPI(title="Mesoband Snowfall Checklist")
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snowfall-profile")
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_MAX_RETAINED_JOBS = 10
_JOB_RETENTION_SECONDS = 3600
_HTML_PATH = Path(__file__).resolve().with_name("index.html")
_STATIC_ASSETS = {
    name: Path(__file__).resolve().with_name(name)
    for name in (
        "static_app.js",
        "static_analysis.js",
        "static_calculations.js",
    )
}


class AnalysisRequest(BaseModel):
    model: str
    cycle: int
    station: str
    answers: dict[str, dict[str, StrictBool]] = Field(default_factory=dict)


def _update_job(job_id: str, **updates: Any) -> None:
    with _jobs_lock:
        _jobs[job_id].update(updates)


def _discard_job(job_id: str) -> None:
    with _jobs_lock:
        _jobs.pop(job_id, None)


def _prune_jobs(now: float) -> None:
    expired = [
        job_id
        for job_id, job in _jobs.items()
        if job["status"] in {"complete", "failed"}
        and now - job["_created_at"] > _JOB_RETENTION_SECONDS
    ]
    for job_id in expired:
        _jobs.pop(job_id, None)

    completed = sorted(
        (
            (job["_created_at"], job_id)
            for job_id, job in _jobs.items()
            if job["status"] in {"complete", "failed"}
        )
    )
    while len(_jobs) >= _MAX_RETAINED_JOBS and completed:
        _, job_id = completed.pop(0)
        _jobs.pop(job_id, None)


def _aggregate_period_metrics(
    hourly_metrics: list[dict[str, float]],
) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for key in hourly_metrics[0]:
        values = np.asarray([sample[key] for sample in hourly_metrics], dtype=float)
        finite = values[np.isfinite(values)]
        if (
            ("Height (ft AGL)" in key and "Change" not in key)
            or "Isotherm Height (ft AGL)" in key
            or "Depth (ft)" in key
            or "Bulk Shear (kts)" in key
            or ("Wind Speed" in key and key.endswith("(kts)"))
            or "Precipitable Water" in key
            or "Layer PWAT" in key
            or "MUCAPE" in key
            or "Thickness" in key
            or "Dewpoint Depression" in key
        ):
            finite = finite[finite >= 0]
        if "RH (%)" in key:
            finite = finite[(finite >= 0) & (finite <= 100)]
        metrics[key] = float(np.mean(finite)) if finite.size else float("nan")

    wind_pairs = [
        ("Surface Wind Speed (kts)", "Surface Wind Direction (deg)"),
        *[
            (f"{level}mb Wind Speed (kts)", f"{level}mb Wind Direction (deg)")
            for level in (925, 850, 700, 500)
        ],
        (
            "Mean Wind Speed (700-500mb) (kts)",
            "Mean Wind Direction (700-500mb) (deg)",
        ),
        (
            "Mean Wind Speed (850-500mb) (kts)",
            "Mean Wind Direction (850-500mb) (deg)",
        ),
    ]
    for speed_key, direction_key in wind_pairs:
        if speed_key not in hourly_metrics[0] or direction_key not in hourly_metrics[0]:
            continue
        speeds = np.asarray([sample[speed_key] for sample in hourly_metrics], dtype=float)
        directions = np.asarray(
            [sample[direction_key] for sample in hourly_metrics], dtype=float
        )
        valid_speed = np.isfinite(speeds) & (speeds >= 0)
        valid = valid_speed & (np.isfinite(directions) | (speeds == 0))
        if not np.any(valid):
            metrics[speed_key] = float("nan")
            metrics[direction_key] = float("nan")
            continue

        valid_directions = np.where(
            speeds[valid] == 0, 0.0, directions[valid]
        )
        radians = np.deg2rad(valid_directions)
        mean_u = float(np.mean(-speeds[valid] * np.sin(radians)))
        mean_v = float(np.mean(-speeds[valid] * np.cos(radians)))
        metrics[speed_key] = float(np.hypot(mean_u, mean_v))
        metrics[direction_key] = (
            float((np.degrees(np.arctan2(-mean_u, -mean_v)) + 360) % 360)
            if metrics[speed_key] > 1e-10
            else float("nan")
        )
    return metrics


def _json_number(value: Any) -> float | None:
    number = float(value)
    return number if math.isfinite(number) else None


def _browser_profile(model: str, station: str, run: ModelRun) -> dict[str, Any]:
    forecasts = []
    last_profile_hour = min(run.max_hour, MAX_PROFILE_HOURS - 1)
    for forecast_hour in range(last_profile_hour + 1):
        profile = fetch_sounding_profile(
            model, run.init_time, forecast_hour, station
        )
        pressure = profile["p"].to("hPa").magnitude
        height = profile["z"].to("meter").magnitude
        temperature = profile["T"].to("degC").magnitude
        dewpoint = profile["Td"].to("degC").magnitude
        u_wind = profile["u"].to("m/s").magnitude
        v_wind = profile["v"].to("m/s").magnitude
        omega = profile["omega"].to("Pa/s").magnitude
        levels = []
        for index in range(len(pressure)):
            speed = (
                math.hypot(float(u_wind[index]), float(v_wind[index]))
                * 1.943844492
            )
            direction = (
                math.degrees(
                    math.atan2(-float(u_wind[index]), -float(v_wind[index]))
                )
                + 360
            ) % 360
            levels.append(
                {
                    "pressure_hpa": _json_number(pressure[index]),
                    "height_m": _json_number(height[index]),
                    "temperature_c": _json_number(temperature[index]),
                    "dewpoint_c": _json_number(dewpoint[index]),
                    "wind_speed_kt": _json_number(speed),
                    "wind_direction_deg": _json_number(direction),
                    "omega_pa_s": _json_number(omega[index]),
                }
            )
        valid_time = run.init_time + timedelta(hours=forecast_hour)
        forecasts.append(
            {
                "forecast_hour": forecast_hour,
                "valid_time": valid_time.replace(tzinfo=timezone.utc)
                .isoformat(timespec="minutes")
                .replace("+00:00", "Z"),
                "levels": levels,
            }
        )

    return {
        "model": model,
        "station": station,
        "init_time": run.init_time.replace(tzinfo=timezone.utc)
        .isoformat(timespec="minutes")
        .replace("+00:00", "Z"),
        "requested_cycle": run.requested_cycle,
        "fell_back": run.fell_back,
        "source": "Herbie (AWS GRIB)",
        "forecast_hours": forecasts,
    }


def _run_analysis(
    job_id: str,
    model: str,
    station: str,
    run: Any,
    answers: dict[str, dict[str, bool]],
) -> None:
    try:
        periods = build_synoptic_periods(run.init_time, run.max_hour)
        hourly_metrics: dict[int, dict[str, float]] = {}

        _update_job(
            job_id,
            status="running",
            progress=0,
            message="Fetching Froude and lake-temperature observations.",
        )
        environmental = fetch_environmental_data()
        froude_records = environmental["froude"].get("records", [])
        froude_by_time = {
            record["valid_time"]: record["froude"] for record in froude_records
        }
        lakes = {
            "champlain": next(
                (
                    lake
                    for lake in environmental["lakes"]
                    if "Champlain" in lake["name"] and lake.get("available")
                ),
                {},
            ),
            "ontario": next(
                (
                    lake
                    for lake in environmental["lakes"]
                    if "Ontario" in lake["name"] and lake.get("available")
                ),
                {},
            ),
        }
        froude_periods = summarize_froude_by_period(periods, environmental["froude"])
        _update_job(
            job_id,
            message=f"Fetching {model} forecast soundings.",
            environmental=environmental,
        )
        forecast_hours_to_process = range(
            min(run.max_hour + 1, MAX_PROFILE_HOURS)
        )
        for forecast_hour in forecast_hours_to_process:
            previous_metrics = hourly_metrics.get(forecast_hour - 1)
            profile = fetch_sounding_profile(
                model, run.init_time, forecast_hour, station
            )
            hourly_metrics[forecast_hour] = calculate_hourly_metrics(
                profile,
                model,
                station,
                forecast_hour,
                previous_metrics=previous_metrics,
            )
            valid_time = (
                run.init_time + timedelta(hours=forecast_hour)
            ).replace(tzinfo=timezone.utc)
            timestamp = valid_time.isoformat(timespec="minutes")
            lake_temperature = lakes["champlain"].get(
                "temperature_c", float("nan")
            )
            hourly_metrics[forecast_hour].update(
                {
                    "Froude Number (mean)": froude_by_time.get(
                        timestamp, float("nan")
                    ),
                    "Froude Number (maximum)": froude_by_time.get(
                        timestamp, float("nan")
                    ),
                    "Froude Number (minimum)": froude_by_time.get(
                        timestamp, float("nan")
                    ),
                    "Lake Champlain Temperature (degC)": lake_temperature,
                    "Lake Ontario Surface Temperature (degC)": lakes[
                        "ontario"
                    ].get("temperature_c", float("nan")),
                    "Lake-850mb Delta T (degC)": lake_temperature
                    - hourly_metrics[forecast_hour].get(
                        "850mb Temperature (degC)", float("nan")
                    ),
                }
            )
            progress = round(
                (forecast_hour + 1) / len(forecast_hours_to_process) * 90
            )
            _update_job(
                job_id,
                progress=progress,
                message=(
                    f"Analyzed forecast hour {forecast_hour} "
                    f"of {len(forecast_hours_to_process) - 1}."
                ),
            )

        results = []
        for period in periods:
            forecast_hours = period["forecast_hours"]
            metrics = _aggregate_period_metrics(
                [hourly_metrics[hour] for hour in forecast_hours]
            )
            froude_summary = froude_periods[period["key"]]
            metrics.update(
                {
                    "Froude Number (mean)": froude_summary["mean"],
                    "Froude Number (maximum)": froude_summary["maximum"],
                    "Froude Number (minimum)": froude_summary["minimum"],
                }
            )

            results.append(
                {
                    "label": period["label"],
                    "valid_start": period["valid_start"],
                    "valid_end": period["valid_end"],
                    "forecast_hours": forecast_hours,
                    "hourly_metrics": [
                        {"forecast_hour": hour, "metrics": hourly_metrics[hour]}
                        for hour in forecast_hours
                    ],
                    "froude": froude_summary,
                    "analysis": analyze_hour(
                        metrics, answers.get(period["key"], {})
                    ),
                }
            )

        report = build_html_report(
            results,
            model,
            station,
            0,
            run.max_hour,
            run.init_time,
            environmental,
        )
        _update_job(
            job_id,
            status="complete",
            progress=100,
            message="Threat profile is ready.",
            results=results,
            environmental=environmental,
            report=report,
        )
    except Exception as exc:
        logger.exception("Snowfall analysis job %s failed", job_id)
        _update_job(
            job_id,
            status="failed",
            progress=0,
            message="Analysis failed.",
            error=str(exc),
        )


@app.get("/", response_class=FileResponse)
def home() -> FileResponse:
    return FileResponse(_HTML_PATH)


@app.get("/{asset_name}", response_class=FileResponse, include_in_schema=False)
def frontend_asset(asset_name: str) -> FileResponse:
    asset_path = _STATIC_ASSETS.get(asset_name)
    if asset_path is None:
        raise HTTPException(status_code=404, detail="Asset not found.")
    return FileResponse(asset_path)


@app.get("/api/options")
def options() -> dict[str, Any]:
    return {
        "models": {
            model: {
                "cycles": config["cycles"],
                "max_hour": config["max_hour"],
            }
            for model, config in MODEL_CONFIG.items()
        },
        "stations": list(STATIONS),
        "questions": list(CHECKLIST_QUESTIONS),
        "categories": CATEGORIES,
    }


@app.get("/api/bufkit/options")
def bufkit_options() -> dict[str, Any]:
    return {
        "models": list(BUFKIT_MODELS),
        "stations": list(BUFKIT_STATIONS),
        "questions": CHECKLIST_QUESTIONS,
        "categories": CATEGORIES,
        "metric_groups": METRIC_GROUPS,
    }


@app.get("/api/model/options")
def model_options() -> dict[str, Any]:
    return {
        "models": {
            model: {
                "cycles": config["cycles"],
                "max_hour": config["max_hour"],
            }
            for model, config in MODEL_CONFIG.items()
        },
        "stations": list(BUFKIT_STATIONS),
        "questions": CHECKLIST_QUESTIONS,
        "categories": CATEGORIES,
        "metric_groups": METRIC_GROUPS,
    }


@app.get("/api/model/profile")
def model_profile(model: str, cycle: int, station: str) -> dict[str, Any]:
    normalized_model = model.upper()
    normalized_station = station.upper()
    if normalized_model not in MODEL_CONFIG:
        raise HTTPException(
            status_code=422, detail=f"Unsupported model: {normalized_model}"
        )
    if normalized_station not in STATIONS:
        raise HTTPException(
            status_code=422, detail=f"Unknown station: {normalized_station}"
        )
    try:
        run = resolve_latest_run(normalized_model, cycle)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        profile = _browser_profile(normalized_model, normalized_station, run)
    except (FileNotFoundError, ValueError, requests.RequestException) as exc:
        logger.exception(
            "Unable to fetch GRIB profile %s %s %02dZ",
            normalized_model,
            normalized_station,
            cycle,
        )
        raise HTTPException(
            status_code=502,
            detail=f"Unable to retrieve the selected GRIB sounding: {exc}",
        ) from exc
    return {"profile": profile, "environmental": fetch_environmental_data()}


@app.get("/api/bufkit/profile")
def bufkit_profile(model: str, station: str) -> dict[str, Any]:
    normalized_model = model.upper()
    normalized_station = station.upper()
    if normalized_model not in BUFKIT_MODELS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported BUFKIT model: {normalized_model}",
        )
    if normalized_station not in BUFKIT_STATIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown BUFKIT station: {normalized_station}",
        )
    try:
        profile = fetch_bufkit_profile(normalized_model, normalized_station)
        environmental = fetch_environmental_data()
    except requests.RequestException as exc:
        logger.exception("Unable to fetch BUFKIT profile %s %s", model, station)
        raise HTTPException(
            status_code=502,
            detail=f"Unable to retrieve the selected BUFKIT profile: {exc}",
        ) from exc
    except ValueError as exc:
        logger.exception("Unable to parse BUFKIT profile %s %s", model, station)
        raise HTTPException(
            status_code=502,
            detail=f"The selected BUFKIT profile could not be parsed: {exc}",
        ) from exc

    return {"profile": profile, "environmental": environmental}


@app.get("/api/preview")
async def preview(model: str, cycle: int) -> dict[str, Any]:
    if model not in MODEL_CONFIG:
        raise HTTPException(status_code=422, detail=f"Unsupported model: {model}")
    if cycle not in MODEL_CONFIG[model]["cycles"]:
        raise HTTPException(
            status_code=422,
            detail=f"{cycle:02d}Z is not an allowed {model} cycle.",
        )
    try:
        run = await run_in_threadpool(resolve_latest_run, model, cycle)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "model": model,
        "requested_cycle": cycle,
        "init_time": run.init_time.isoformat(timespec="minutes") + "Z",
        "requested_init_time": (
            run.requested_init_time.isoformat(timespec="minutes") + "Z"
        ),
        "fell_back": run.fell_back,
        "max_hour": run.max_hour,
        "periods": build_synoptic_periods(run.init_time, run.max_hour),
    }


@app.post("/api/jobs", status_code=202)
def submit_job(request: AnalysisRequest) -> dict[str, str]:
    if request.model not in MODEL_CONFIG:
        raise HTTPException(status_code=422, detail=f"Unsupported model: {request.model}")
    if request.cycle not in MODEL_CONFIG[request.model]["cycles"]:
        raise HTTPException(
            status_code=422,
            detail=f"{request.cycle:02d}Z is not an allowed {request.model} cycle.",
        )
    if request.station not in STATIONS:
        raise HTTPException(status_code=422, detail=f"Unknown station: {request.station}")
    for period_key, period_answers in request.answers.items():
        if not isinstance(period_key, str):
            raise HTTPException(status_code=422, detail="Invalid checklist period key.")
        unknown_questions = set(period_answers).difference(CHECKLIST_QUESTIONS)
        if unknown_questions:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown checklist question: {sorted(unknown_questions)[0]}",
            )
    job_id = uuid.uuid4().hex
    with _jobs_lock:
        if any(
            job["status"] in {"resolving", "queued", "running"}
            for job in _jobs.values()
        ):
            raise HTTPException(
                status_code=429,
                detail="An analysis is already running. Please try again later.",
            )
        _prune_jobs(time.time())
        _jobs[job_id] = {
            "status": "resolving",
            "progress": 0,
            "message": "Finding a complete forecast run.",
            "model": request.model,
            "station": request.station,
            "_created_at": time.time(),
        }
    try:
        run = resolve_latest_run(request.model, request.cycle)
        valid_period_keys = {
            period["key"]
            for period in build_synoptic_periods(run.init_time, run.max_hour)
        }
        unknown_periods = set(request.answers).difference(valid_period_keys)
        if unknown_periods:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown checklist period: {sorted(unknown_periods)[0]}",
            )
        _update_job(
            job_id,
            status="queued",
            message="Waiting for analysis worker.",
            init_time=run.init_time.isoformat(timespec="minutes") + "Z",
            fell_back=run.fell_back,
        )
        _executor.submit(
            _run_analysis,
            job_id,
            request.model,
            request.station,
            run,
            request.answers,
        )
    except RuntimeError as exc:
        _discard_job(job_id)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception:
        _discard_job(job_id)
        raise
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict[str, Any]:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Analysis job not found.")
        response = {
            key: value
            for key, value in job.items()
            if key not in {"report", "results", "_created_at"}
        }
        response["period_summaries"] = [
            {
                "label": result["label"],
                "top_threats": [
                    {
                        "category": category,
                        "score": score,
                    }
                    for category, score in sorted(
                        result["analysis"]["scores"].items(),
                        key=lambda item: item[1],
                        reverse=True,
                    )[:3]
                ],
            }
            for result in job.get("results", [])
        ]
        return response | {
            "report_url": f"/api/jobs/{job_id}/report"
            if job["status"] == "complete"
            else None,
            "download_url": f"/api/jobs/{job_id}/download"
            if job["status"] == "complete"
            else None,
        }


@app.get("/api/jobs/{job_id}/report", response_class=HTMLResponse)
def job_report(job_id: str) -> HTMLResponse:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Analysis job not found.")
        if job["status"] != "complete":
            raise HTTPException(status_code=409, detail="Analysis report is not ready.")
        report = job["report"]
    return HTMLResponse(content=report)


@app.get("/api/jobs/{job_id}/download", response_class=HTMLResponse)
def download_job_report(job_id: str) -> HTMLResponse:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Analysis job not found.")
        if job["status"] != "complete":
            raise HTTPException(status_code=409, detail="Analysis report is not ready.")
        report = job["report"]
        filename = f"snowfall-profile-{job['model'].lower()}-{job_id[:8]}.html"
    return HTMLResponse(
        content=report,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
