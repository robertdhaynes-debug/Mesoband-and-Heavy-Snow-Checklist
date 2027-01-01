from __future__ import annotations

import json
import logging
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis import CATEGORIES, CHECKLIST_QUESTIONS, METRIC_GROUPS
from bufkit_data import BUFKIT_MODELS, BUFKIT_STATIONS, fetch_bufkit_profile
from environmental_data import fetch_environmental_data


DATA_DIR = ROOT / "data" / "bufkit"
MANIFEST_PATH = DATA_DIR / "manifest.json"
logger = logging.getLogger("bufkit_cache")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(_json_safe(payload), allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _previous_profiles() -> dict[tuple[str, str], dict[str, Any]]:
    if not MANIFEST_PATH.exists():
        return {}
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {
        (entry["model"], entry["station"]): entry
        for entry in manifest.get("profiles", [])
    }


def refresh_profiles() -> dict[str, Any]:
    previous = _previous_profiles()
    profiles = []
    errors = []
    refreshed_count = 0

    for model in BUFKIT_MODELS:
        for station in BUFKIT_STATIONS:
            relative_path = Path("profiles") / model.lower() / f"{station.lower()}.json"
            profile_path = DATA_DIR / relative_path
            try:
                profile = fetch_bufkit_profile(model, station)
            except (requests.RequestException, ValueError) as exc:
                message = f"{model} {station}: {exc}"
                errors.append(message)
                logger.warning("Unable to refresh %s", message)
                cached = previous.get((model, station))
                if cached and profile_path.is_file():
                    profiles.append(
                        {
                            **cached,
                            "stale": True,
                            "refresh_error": str(exc),
                        }
                    )
                continue

            _write_json(profile_path, profile)
            refreshed_count += 1
            profiles.append(
                {
                    "model": model,
                    "station": station,
                    "init_time": profile["init_time"],
                    "forecast_hours": len(profile["forecast_hours"]),
                    "profile_url": relative_path.as_posix(),
                    "updated_at": _utc_now(),
                    "stale": False,
                }
            )
            logger.info(
                "Cached %s %s run %s (%d forecast hours)",
                model,
                station,
                profile["init_time"],
                len(profile["forecast_hours"]),
            )

    if not refreshed_count:
        raise RuntimeError("No BUFKIT profiles were refreshed; cache was not published.")

    manifest = {
        "generated_at": _utc_now(),
        "models": list(BUFKIT_MODELS),
        "stations": list(BUFKIT_STATIONS),
        "questions": CHECKLIST_QUESTIONS,
        "categories": CATEGORIES,
        "metric_groups": METRIC_GROUPS,
        "environmental": fetch_environmental_data(),
        "profiles": profiles,
        "refresh_errors": errors,
    }
    _write_json(MANIFEST_PATH, manifest)
    logger.info(
        "Published %d fresh and %d cached profiles; %d feeds unavailable.",
        refreshed_count,
        len(profiles) - refreshed_count,
        len(errors),
    )
    return manifest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    refresh_profiles()
