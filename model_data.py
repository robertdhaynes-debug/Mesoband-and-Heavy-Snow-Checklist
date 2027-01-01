from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
from herbie import Herbie
from metpy.calc import dewpoint_from_relative_humidity
from metpy.units import units


MAX_PROFILE_HOURS = 48

MODEL_CONFIG: dict[str, dict[str, Any]] = {
    "GFS": {
        "herbie_model": "gfs",
        "cycles": [0, 6, 12, 18],
        "max_hour": MAX_PROFILE_HOURS,
        "pressure_product": "pgrb2.0p25",
    },
    "RAP": {
        "herbie_model": "rap",
        "cycles": [3, 9, 15, 21],
        "max_hour": MAX_PROFILE_HOURS,
        "pressure_product": "awp130pgrb",
    },
    "HRRR": {
        "herbie_model": "hrrr",
        "cycles": [0, 6, 12, 18],
        "max_hour": MAX_PROFILE_HOURS,
        "pressure_product": "prs",
    },
    "RRFS": {
        "herbie_model": "rrfs",
        "cycles": [0, 6, 12, 18],
        "max_hour": MAX_PROFILE_HOURS,
        "pressure_product": "prslev",
        "surface_product": "2dfld",
    },
}

STATIONS: dict[str, tuple[float, float]] = {
    "KBTV": (44.4719, -73.1533),
    "KMPV": (44.2035, -72.5623),
    "KMSS": (44.9358, -74.8456),
    "KPBG": (44.6509, -73.4681),
    "VSF": (43.3436, -72.5173),
    "KSLK": (44.3853, -74.2062),
    "RUT": (43.5294, -72.9496),
    "OGS": (44.6819, -75.4655),
    "JAYV": (44.9348, -72.5269),
    "KMVL": (44.5346, -72.6137),
    "EFK": (44.8888, -72.2292),
    "KLEB": (43.6261, -72.3042),
    "1V4": (44.4193, -72.0194),
}

_PROJECT_ROOT = Path(__file__).resolve().parent
_HERBIE_CACHE = _PROJECT_ROOT / ".cache" / "herbie"
_GRID_INDEX: dict[tuple[str, str], tuple[str, int, int]] = {}


@dataclass(frozen=True)
class ModelRun:
    model: str
    requested_cycle: int
    requested_init_time: datetime
    init_time: datetime
    max_hour: int

    @property
    def fell_back(self) -> bool:
        return self.init_time != self.requested_init_time


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _herbie(model: str, init_time: datetime, forecast_hour: int, product: str) -> Herbie:
    config = MODEL_CONFIG[model]
    return Herbie(
        _utc_naive(init_time),
        model=config["herbie_model"],
        fxx=forecast_hour,
        product=product,
        priority=["aws"],
        save_dir=_HERBIE_CACHE,
        verbose=False,
    )


def run_has_complete_hours(model: str, init_time: datetime) -> bool:
    config = MODEL_CONFIG[model]
    surface_product = config.get("surface_product")
    for forecast_hour in range(config["max_hour"] + 1):
        if not _herbie(
            model, init_time, forecast_hour, config["pressure_product"]
        ):
            return False
        if surface_product and not _herbie(
            model, init_time, forecast_hour, surface_product
        ):
            return False
    return True


def resolve_latest_run(
    model: str,
    requested_cycle: int,
    now: datetime | None = None,
    max_lookback_hours: int = 72,
) -> ModelRun:
    if model not in MODEL_CONFIG:
        raise ValueError(f"Unsupported model: {model}")
    config = MODEL_CONFIG[model]
    if requested_cycle not in config["cycles"]:
        raise ValueError(f"{requested_cycle:02d}Z is not an allowed {model} cycle.")

    now_utc = _utc_naive(now or datetime.now(timezone.utc))
    selected = now_utc.replace(
        hour=requested_cycle, minute=0, second=0, microsecond=0
    )
    if selected > now_utc:
        selected -= timedelta(days=1)

    for offset in range(0, max_lookback_hours + 1, 6):
        candidate_time = selected - timedelta(hours=offset)
        if run_has_complete_hours(model, candidate_time):
            return ModelRun(
                model=model,
                requested_cycle=requested_cycle,
                requested_init_time=selected,
                init_time=candidate_time,
                max_hour=config["max_hour"],
            )

    raise RuntimeError(
        f"No complete {model} run found for requested cycle {requested_cycle:02d}Z "
        f"within the previous {max_lookback_hours} hours."
    )


def resolve_latest_complete_run(
    model: str,
    now: datetime | None = None,
    max_lookback_hours: int = 72,
) -> ModelRun:
    if model not in MODEL_CONFIG:
        raise ValueError(f"Unsupported model: {model}")
    config = MODEL_CONFIG[model]
    now_utc = _utc_naive(now or datetime.now(timezone.utc))
    latest_cycle = max(
        (
            now_utc.replace(hour=cycle, minute=0, second=0, microsecond=0)
            for cycle in config["cycles"]
            if cycle <= now_utc.hour
        ),
        default=None,
    )
    if latest_cycle is None:
        latest_cycle = now_utc.replace(
            hour=max(config["cycles"]), minute=0, second=0, microsecond=0
        ) - timedelta(days=1)

    for offset in range(0, max_lookback_hours + 1, 6):
        candidate_time = latest_cycle - timedelta(hours=offset)
        if run_has_complete_hours(model, candidate_time):
            return ModelRun(
                model=model,
                requested_cycle=latest_cycle.hour,
                requested_init_time=latest_cycle,
                init_time=candidate_time,
                max_hour=config["max_hour"],
            )

    raise RuntimeError(
        f"No complete {model} run found in an allowed cycle within the previous "
        f"{max_lookback_hours} hours."
    )


def build_synoptic_periods(
    init_time: datetime, max_hour: int
) -> list[dict[str, Any]]:
    init_utc = _utc_naive(init_time)
    forecast_end = init_utc + timedelta(hours=max_hour)
    grouped: dict[datetime, list[int]] = {}
    last_profile_hour = min(max_hour, MAX_PROFILE_HOURS - 1)
    for forecast_hour in range(last_profile_hour + 1):
        period_start = init_utc + timedelta(
            hours=(forecast_hour // 6) * 6
        )
        grouped.setdefault(period_start, []).append(forecast_hour)

    periods = []
    for period_start, forecast_hours in sorted(grouped.items()):
        period_end = period_start + timedelta(hours=6)
        first_valid = init_utc + timedelta(hours=forecast_hours[0])
        last_valid = init_utc + timedelta(hours=forecast_hours[-1])
        periods.append(
            {
                "key": f"FH{forecast_hours[0]:02d}",
                "label": (
                    f"{period_start:%Y-%m-%d %HZ}–{period_end:%H}Z"
                    f" ({len(forecast_hours)}/6 hourly samples)"
                ),
                "partial": len(forecast_hours) < 6,
                "forecast_hours": forecast_hours,
                "valid_start": first_valid.isoformat(timespec="minutes") + "Z",
                "valid_end": last_valid.isoformat(timespec="minutes") + "Z",
                "period_end": period_end.isoformat(timespec="minutes") + "Z",
                "run_end": forecast_end.isoformat(timespec="minutes") + "Z",
            }
        )
    return periods


def _extract_point(
    dataset: Any, model: str, station: str, latitude: float, longitude: float
) -> Any:
    if "latitude" not in dataset or "longitude" not in dataset:
        raise ValueError(f"{model} grid data is missing latitude/longitude coordinates.")
    grid_type = dataset.attrs.get("GRIB_gridType", "")
    cached = _GRID_INDEX.get((model, station))
    if cached and cached[0] == grid_type:
        dims = tuple(dataset["latitude"].dims)
        if len(dims) == 1 and len(dataset["longitude"].dims) == 1:
            dims = (dims[0], dataset["longitude"].dims[0])
        return dataset.isel({dims[0]: cached[1], dims[1]: cached[2]}).load()

    lat = dataset["latitude"]
    lon = dataset["longitude"]
    if lat.ndim == 1 and lon.ndim == 1:
        lat_values, lon_values = np.meshgrid(lat.values, lon.values, indexing="ij")
        dims = (lat.dims[0], lon.dims[0])
    else:
        lat_values, lon_values = np.broadcast_arrays(lat.values, lon.values)
        dims = lat.dims

    lat_radians = np.deg2rad(lat_values)
    delta_lat = lat_radians - np.deg2rad(latitude)
    delta_lon = (
        np.deg2rad(lon_values - longitude) + np.pi
    ) % (2 * np.pi) - np.pi
    distance = (
        np.sin(delta_lat / 2) ** 2
        + np.cos(lat_radians)
        * np.cos(np.deg2rad(latitude))
        * np.sin(delta_lon / 2) ** 2
    )
    grid_y, grid_x = np.unravel_index(np.nanargmin(distance), distance.shape)
    _GRID_INDEX[(model, station)] = (grid_type, int(grid_y), int(grid_x))

    point = dataset.isel({dims[0]: int(grid_y), dims[1]: int(grid_x)}).load()
    return point


def _as_single_dataset(dataset_or_groups: Any) -> Any:
    if isinstance(dataset_or_groups, list):
        if len(dataset_or_groups) != 1:
            raise ValueError(
                f"Expected one pressure-level group, received {len(dataset_or_groups)}."
            )
        return dataset_or_groups[0]
    return dataset_or_groups


def _collect_surface_values(groups: Any, model: str, station: str, coords: tuple[float, float]) -> dict[str, float]:
    datasets = groups if isinstance(groups, list) else [groups]
    values: dict[str, float] = {}
    for dataset in datasets:
        point = _extract_point(dataset, model, station, *coords)
        for name in point.data_vars:
            if name in {"t2m", "d2m", "sp", "orog", "u10", "v10"}:
                values[name] = float(np.asarray(point[name].values).squeeze())
    return values


def fetch_sounding_profile(
    model: str, init_time: datetime, forecast_hour: int, station: str
) -> dict[str, Any]:
    if model not in MODEL_CONFIG:
        raise ValueError(f"Unsupported model: {model}")
    if station not in STATIONS:
        raise ValueError(f"Unknown station: {station}")
    config = MODEL_CONFIG[model]
    coords = STATIONS[station]
    pressure_file = _herbie(
        model, init_time, forecast_hour, config["pressure_product"]
    )
    if not pressure_file:
        raise FileNotFoundError(
            f"{model} {init_time:%Y-%m-%d %HZ} forecast hour {forecast_hour} "
            "is unavailable from AWS."
        )

    pressure_pattern = (
        r":(?:HGT|TMP|RH|VVEL|UGRD|VGRD):[0-9]+ mb:"
    )
    pressure_ds = _as_single_dataset(pressure_file.xarray(search=pressure_pattern))
    pressure_point = _extract_point(pressure_ds, model, station, *coords)
    surface_pattern = (
        r":(?:TMP|DPT|RH|PRES|HGT|UGRD|VGRD):"
        r"(?:surface|2 m above ground|10 m above ground):"
    )
    if config.get("surface_product"):
        surface_file = _herbie(
            model, init_time, forecast_hour, config["surface_product"]
        )
        if not surface_file:
            raise FileNotFoundError(
                f"{model} surface fields are missing for forecast hour {forecast_hour}."
            )
    else:
        surface_file = pressure_file
    surface_groups = surface_file.xarray(search=surface_pattern)
    surface = _collect_surface_values(surface_groups, model, station, coords)

    required_surface = {"t2m", "d2m", "sp", "orog", "u10", "v10"}
    missing_surface = required_surface.difference(surface)
    if missing_surface:
        raise ValueError(
            f"{model} forecast hour {forecast_hour} is missing surface fields: "
            f"{', '.join(sorted(missing_surface))}."
        )

    if "isobaricInhPa" not in pressure_point.coords:
        raise ValueError(f"{model} pressure-level data has no isobaricInhPa coordinate.")
    pressure_hpa = np.asarray(pressure_point["isobaricInhPa"].values, dtype=float)
    temperature_k = np.asarray(pressure_point["t"].values, dtype=float)
    relative_humidity = np.asarray(pressure_point["r"].values, dtype=float)
    geopotential_height = np.asarray(pressure_point["gh"].values, dtype=float)
    u_wind = np.asarray(pressure_point["u"].values, dtype=float)
    v_wind = np.asarray(pressure_point["v"].values, dtype=float)
    omega = (
        np.asarray(pressure_point["w"].values, dtype=float)
        if "w" in pressure_point
        else np.full_like(pressure_hpa, np.nan)
    )

    # Model RH can be 0%; MetPy requires positive RH to produce finite dewpoints.
    relative_humidity = np.clip(relative_humidity, 0.1, 100.0)
    dewpoint_k = dewpoint_from_relative_humidity(
        temperature_k * units.kelvin,
        (relative_humidity / 100) * units.dimensionless,
    ).to("kelvin").magnitude
    surface_pressure_hpa = surface["sp"] / 100
    above_ground = pressure_hpa < surface_pressure_hpa
    if np.count_nonzero(above_ground) < 2:
        raise ValueError(
            f"{model} {station} forecast hour {forecast_hour} has fewer than two "
            "pressure levels above the surface."
        )

    pressure_hpa = np.concatenate(([surface_pressure_hpa], pressure_hpa[above_ground]))
    temperature_k = np.concatenate(([surface["t2m"]], temperature_k[above_ground]))
    dewpoint_k = np.concatenate(([surface["d2m"]], dewpoint_k[above_ground]))
    geopotential_height = np.concatenate(([surface["orog"] + 2], geopotential_height[above_ground]))
    u_wind = np.concatenate(([surface["u10"]], u_wind[above_ground]))
    v_wind = np.concatenate(([surface["v10"]], v_wind[above_ground]))
    omega = np.concatenate(([np.nan], omega[above_ground]))

    order = np.argsort(pressure_hpa)[::-1]
    return {
        "p": pressure_hpa[order] * units.hPa,
        "z": geopotential_height[order] * units.meter,
        "T": temperature_k[order] * units.kelvin,
        "Td": dewpoint_k[order] * units.kelvin,
        "u": u_wind[order] * units("m/s"),
        "v": v_wind[order] * units("m/s"),
        "omega": omega[order] * units("Pa/s"),
    }


def browser_profile(model: str, station: str, run: ModelRun) -> dict[str, Any]:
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
            speed = math.hypot(float(u_wind[index]), float(v_wind[index])) * 1.943844492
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


def _json_number(value: Any) -> float | None:
    number = float(value)
    return number if math.isfinite(number) else None
