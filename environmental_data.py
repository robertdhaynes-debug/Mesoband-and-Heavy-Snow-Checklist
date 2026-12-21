from __future__ import annotations

import csv
import io
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import quote

import requests


FROUDE_URL = (
    "https://robertdhaynes-debug.github.io/"
    "NWS-BTV-Froude-Calculations/rrfs_hourly_combined_greens.html"
)
USGS_URL = (
    "https://waterservices.usgs.gov/nwis/iv/"
    "?format=json&sites=04294500&parameterCd=00010&siteStatus=all"
)
GLSEA_URL = "https://apps.glerl.noaa.gov/erddap/griddap/GLSEA_ACSPO_GCS.csv"
GLSEA_QUERY = (
    "sst[(last)][(43.2):(44.4)][(-79.9):(-76.2)]"
)
GLSEA_SOURCE_URL = (
    "https://coastwatch.glerl.noaa.gov/satellite-data-products/"
    "great-lakes-surface-environmental-analysis-glsea/"
)
_CACHE_TTL_SECONDS = 900
_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}


class _PageTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "p", "tr"}:
            self.parts.append("\n")


def _cached(key: str, loader: Callable[[], Any]) -> Any:
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL_SECONDS:
            return cached[1]
    value = loader()
    with _cache_lock:
        _cache[key] = (time.monotonic(), value)
    return value


def fetch_froude_data() -> dict[str, Any]:
    def load() -> dict[str, Any]:
        response = requests.get(FROUDE_URL, timeout=(5, 15))
        response.raise_for_status()
        parser = _PageTextParser()
        parser.feed(response.text)
        lines = [line.strip() for line in "".join(parser.parts).splitlines() if line.strip()]
        heading = next(
            (line for line in lines if line.lower().startswith("model run:")),
            "",
        )
        heading_match = re.search(
            r"Model Run:\s*(.*?)\s*\((\d{4}-\d{2}-\d{2})\s+"
            r"(\d{2}):(\d{2})Z\)\s*-\s*Sector:\s*(.+)",
            heading,
        )
        if not heading_match:
            raise ValueError("Froude page is missing its model-run metadata.")
        source_model, date_text, hour_text, minute_text, sector = heading_match.groups()
        run_time = datetime.strptime(
            f"{date_text} {hour_text}:{minute_text}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=timezone.utc)

        records = []
        for line in lines:
            match = re.match(
                r"^[A-Za-z]{3}\s+(\d{1,2})/(\d{1,2})\s+(\d{2})Z\s+"
                r"([-+]?\d+(?:\.\d+)?)\s+(\d+)\s+(\d+)\s+(\d+)\s+"
                r"([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\s*$",
                line,
            )
            if not match:
                continue
            month, day, hour, froude, wind, rh, rh700, temp850, qpf = match.groups()
            candidate = datetime(
                run_time.year,
                int(month),
                int(day),
                int(hour),
                tzinfo=timezone.utc,
            )
            if candidate < run_time - timedelta(days=180):
                candidate = candidate.replace(year=candidate.year + 1)
            elif candidate > run_time + timedelta(days=180):
                candidate = candidate.replace(year=candidate.year - 1)
            records.append(
                {
                    "valid_time": candidate.isoformat(timespec="minutes"),
                    "froude": float(froude),
                    "wind_ddff": wind,
                    "rh_925_850_pct": int(rh),
                    "rh_700_pct": int(rh700),
                    "temperature_850_c": float(temp850),
                    "qpf_inches": float(qpf),
                }
            )
        if not records:
            raise ValueError("Froude page contained no hourly forecast records.")
        return {
            "available": True,
            "source": FROUDE_URL,
            "model_run": source_model,
            "run_time": run_time.isoformat(timespec="minutes"),
            "sector": sector,
            "records": records,
        }

    try:
        return _cached("froude", load)
    except (requests.RequestException, ValueError, TypeError) as exc:
        return {
            "available": False,
            "source": FROUDE_URL,
            "error": str(exc),
            "records": [],
        }


def _fetch_lake_champlain() -> dict[str, Any]:
    response = requests.get(USGS_URL, timeout=(8, 20))
    response.raise_for_status()
    payload = response.json()
    series = payload["value"]["timeSeries"][0]
    observations = series["values"][0]["value"]
    valid = [
        item
        for item in observations
        if item.get("value") not in {"", "-999999", "-999999.0"}
    ]
    if not valid:
        raise ValueError("USGS returned no valid Lake Champlain temperature.")
    latest = max(valid, key=lambda item: item["dateTime"])
    temperature_c = float(latest["value"])
    return {
        "available": True,
        "name": "Lake Champlain at Burlington",
        "temperature_c": temperature_c,
        "temperature_f": temperature_c * 9 / 5 + 32,
        "valid_time": latest["dateTime"],
        "source": USGS_URL,
        "quality": latest.get("qualifiers", []),
    }


def _fetch_lake_ontario() -> dict[str, Any]:
    encoded_query = quote(GLSEA_QUERY, safe="()[]:.-")
    response = requests.get(f"{GLSEA_URL}?{encoded_query}", timeout=(5, 30))
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.text))
    temperatures = []
    for row in reader:
        try:
            temperature = float(row["sst"])
        except (ValueError, KeyError, TypeError):
            continue
        if math.isfinite(temperature):
            temperatures.append(temperature)
    if not temperatures:
        raise ValueError("GLSEA returned no valid Lake Ontario grid temperatures.")
    temperature_c = sum(temperatures) / len(temperatures)
    return {
        "available": True,
        "name": "Lake Ontario (GLSEA lake-region grid mean)",
        "temperature_c": temperature_c,
        "temperature_f": temperature_c * 9 / 5 + 32,
        "valid_time": response.text.splitlines()[2].split(",")[0],
        "valid_grid_cells": len(temperatures),
        "source": GLSEA_SOURCE_URL,
        "note": (
            "Mean of valid GLSEA water-grid cells in the Lake Ontario bounding "
            "region; not a point observation."
        ),
    }


def fetch_lake_temperatures() -> list[dict[str, Any]]:
    lakes = []
    for name, loader in (
        ("champlain", _fetch_lake_champlain),
        ("ontario", _fetch_lake_ontario),
    ):
        try:
            lakes.append(_cached(f"lake-{name}", loader))
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ) as exc:
            lakes.append(
                {
                    "name": (
                        "Lake Champlain at Burlington"
                        if name == "champlain"
                        else "Lake Ontario (GLSEA)"
                    ),
                    "available": False,
                    "source": USGS_URL if name == "champlain" else GLSEA_SOURCE_URL,
                    "error": str(exc),
                }
            )
    return lakes


def fetch_environmental_data() -> dict[str, Any]:
    return {
        "froude": fetch_froude_data(),
        "lakes": fetch_lake_temperatures(),
    }


def summarize_froude_by_period(
    periods: list[dict[str, Any]], froude: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    summaries = {}
    records = froude.get("records", [])
    for period in periods:
        start = datetime.fromisoformat(period["valid_start"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(period["period_end"].replace("Z", "+00:00"))
        matching = [
            record
            for record in records
            if start
            <= datetime.fromisoformat(record["valid_time"])
            < end
        ]
        values = [record["froude"] for record in matching]
        summaries[period["key"]] = {
            "mean": sum(values) / len(values) if values else float("nan"),
            "maximum": max(values) if values else float("nan"),
            "minimum": min(values) if values else float("nan"),
            "records": matching,
        }
    return summaries
