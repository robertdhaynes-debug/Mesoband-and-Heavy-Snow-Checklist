#!/usr/bin/env python3
"""Refresh the static browser app's latest BUFKIT profile cache."""

from __future__ import annotations

import json
import logging
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis import CATEGORIES, CHECKLIST_QUESTIONS, METRIC_GROUPS
from environmental_data import fetch_environmental_data


DATA_DIR = ROOT / "data" / "bufkit"
MANIFEST_PATH = DATA_DIR / "manifest.json"
APP_CONFIG_PATH = ROOT / "data" / "app-config.json"
ENVIRONMENT_PATH = DATA_DIR / "environment.json"
MODELS = ("rap", "hrrr", "rrfs")
STATIONS = (
    "KBTV",
    "KMPV",
    "KMSS",
    "KPBG",
    "VSF",
    "KSLK",
    "RUT",
    "OGS",
    "JAYV",
    "KMVL",
    "EFK",
    "KLEB",
    "1V4",
)
_TIME_PATTERN = re.compile(r"\b(\d{6}/\d{4})\b")
_MISSING = -9000
logger = logging.getLogger("bufkit_cache")


def _parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%y%m%d/%H%M").replace(tzinfo=timezone.utc)


def _time_from_text(text: str) -> datetime | None:
    match = _TIME_PATTERN.search(text)
    return _parse_time(match.group(1)) if match else None


def _json_number(value: float) -> float | None:
    if not math.isfinite(value) or value <= _MISSING:
        return None
    return value


def _parse_levels(lines: list[str]) -> list[dict[str, float | None]]:
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if line.strip().startswith("PRES TMPC")
        ),
        None,
    )
    if header_index is None:
        return []

    values: list[float] = []
    started = False
    for line in lines[header_index + 1 :]:
        fields = line.split()
        if not fields:
            if started:
                continue
            continue
        try:
            row = [float(field) for field in fields]
        except ValueError:
            if started:
                break
            continue
        values.extend(row)
        started = True

    levels: list[dict[str, float | None]] = []
    for offset in range(0, len(values) - 9, 10):
        row = values[offset : offset + 10]
        level = dict(
            zip(
                (
                    "pressure_hpa",
                    "temperature_c",
                    "wetbulb_c",
                    "dewpoint_c",
                    "theta_e_k",
                    "wind_direction_deg",
                    "wind_speed_kt",
                    "omega_pa_s",
                    "cloud_fraction_pct",
                    "height_m",
                ),
                (_json_number(value) for value in row),
                strict=True,
            )
        )
        pressure = level["pressure_hpa"]
        temperature = level["temperature_c"]
        dewpoint = level["dewpoint_c"]
        height = level["height_m"]
        if (
            pressure is None
            or temperature is None
            or dewpoint is None
            or height is None
            or not 100 <= pressure <= 1100
            or not -110 <= temperature <= 65
            or not -120 <= dewpoint <= 60
            or not -500 <= height <= 30000
        ):
            continue
        levels.append(level)
    levels.sort(key=lambda level: level["height_m"] or 0)
    return levels


def parse_bufkit(text: str, model: str, station: str) -> dict[str, Any]:
    lines = text.splitlines()
    init_time = _time_from_text(text)
    if init_time is None:
        raise ValueError(f"{model.upper()} {station} BUFKIT file has no valid TIME.")

    start_indices = [
        index
        for index, line in enumerate(lines)
        if line.strip().startswith("STIM =")
    ]
    forecasts = []
    seen_hours: set[int] = set()
    for block_number, start in enumerate(start_indices):
        end = (
            start_indices[block_number + 1]
            if block_number + 1 < len(start_indices)
            else len(lines)
        )
        block = lines[start:end]
        valid_time = next(
            (parsed for line in block if (parsed := _time_from_text(line)) is not None),
            None,
        )
        if valid_time is None:
            try:
                stim_hour = float(block[0].split("=", 1)[1])
            except (IndexError, ValueError):
                continue
            valid_time = init_time + timedelta(hours=stim_hour)

        forecast_hour = round((valid_time - init_time).total_seconds() / 3600)
        if forecast_hour < 0 or forecast_hour in seen_hours:
            continue
        levels = _parse_levels(block)
        if len(levels) < 3:
            continue
        seen_hours.add(forecast_hour)
        forecasts.append(
            {
                "forecast_hour": forecast_hour,
                "valid_time": valid_time.isoformat(timespec="minutes").replace(
                    "+00:00", "Z"
                ),
                "levels": levels,
            }
        )

    forecasts.sort(key=lambda profile: profile["forecast_hour"])
    if not forecasts:
        raise ValueError(f"{model.upper()} {station} BUFKIT file has no usable profiles.")
    return {
        "model": model.upper(),
        "station": station.upper(),
        "init_time": init_time.isoformat(timespec="minutes").replace("+00:00", "Z"),
        "source": "Iowa Environmental Mesonet BUFKIT",
        "forecast_hours": forecasts,
    }


def _feed_url(model: str, station: str) -> str:
    return (
        "https://metfs1.agron.iastate.edu/data/bufkit/"
        f"{model}/{model}_{station.lower()}.buf"
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(_json_safe(payload), allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def update_profiles() -> dict[str, Any]:
    session = requests.Session()
    profiles = []
    errors = []
    for model in MODELS:
        for station in STATIONS:
            url = _feed_url(model, station)
            try:
                response = session.get(url, timeout=30)
                response.raise_for_status()
                profile = parse_bufkit(response.text, model, station)
                relative_path = Path("profiles") / model / f"{station.lower()}.json"
                _write_json(DATA_DIR / relative_path, profile)
                profiles.append(
                    {
                        "model": model.upper(),
                        "station": station,
                        "init_time": profile["init_time"],
                        "forecast_hours": len(profile["forecast_hours"]),
                        "profile_url": relative_path.as_posix(),
                    }
                )
                logger.info(
                    "Cached %s %s run %s (%d forecast hours)",
                    model.upper(),
                    station,
                    profile["init_time"],
                    len(profile["forecast_hours"]),
                )
            except (requests.RequestException, ValueError, OSError) as exc:
                message = f"{model.upper()} {station}: {exc}"
                errors.append(message)
                logger.warning("Skipping unavailable profile: %s", message)

    if not profiles:
        raise RuntimeError("No BUFKIT profiles were refreshed; keeping the previous manifest.")

    manifest = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "Iowa Environmental Mesonet BUFKIT",
        "environment_url": "environment.json",
        "profiles": profiles,
        "refresh_errors": errors,
    }
    _write_json(MANIFEST_PATH, manifest)
    _write_json(
        APP_CONFIG_PATH,
        {
            "categories": CATEGORIES,
            "questions": CHECKLIST_QUESTIONS,
            "metric_groups": METRIC_GROUPS,
        },
    )
    _write_json(ENVIRONMENT_PATH, fetch_environmental_data())
    logger.info(
        "Published %d profiles; %d feeds unavailable.",
        len(profiles),
        len(errors),
    )
    return manifest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    update_profiles()
