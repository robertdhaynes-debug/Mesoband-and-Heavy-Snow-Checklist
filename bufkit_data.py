from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from model_data import MAX_PROFILE_HOURS, STATIONS


BUFKIT_MODELS = ("GFS", "RAP", "HRRR", "RRFS")
BUFKIT_STATIONS = (
    "KBTV",
    *(station for station in sorted(STATIONS) if station != "KBTV"),
)
_TIME_PATTERN = re.compile(r"\b(\d{6}/\d{4})\b")
_MISSING = -9000
_SOURCE_URL = "https://metfs1.agron.iastate.edu/data/bufkit"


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
        raise ValueError(f"{model} {station} BUFKIT file has no valid TIME.")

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
        if (
            forecast_hour < 0
            or forecast_hour >= MAX_PROFILE_HOURS
            or forecast_hour in seen_hours
        ):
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
        raise ValueError(f"{model} {station} BUFKIT file has no usable profiles.")
    return {
        "model": model,
        "station": station,
        "init_time": init_time.isoformat(timespec="minutes").replace("+00:00", "Z"),
        "source": "Iowa Environmental Mesonet BUFKIT",
        "forecast_hours": forecasts,
    }


def fetch_bufkit_profile(model: str, station: str) -> dict[str, Any]:
    model = model.upper()
    station = station.upper()
    if model not in BUFKIT_MODELS:
        raise ValueError(f"Unsupported BUFKIT model: {model}")
    if station not in STATIONS:
        raise ValueError(f"Unknown BUFKIT station: {station}")

    url = f"{_SOURCE_URL}/{model.lower()}/{model.lower()}_{station.lower()}.buf"
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return parse_bufkit(response.text, model, station)
