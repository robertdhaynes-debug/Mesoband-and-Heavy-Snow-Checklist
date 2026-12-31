from __future__ import annotations

import base64
import csv
import html
import io
from datetime import datetime, timezone
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from metpy.calc import (
    bulk_shear,
    most_unstable_cape_cin,
    precipitable_water,
    wet_bulb_temperature,
    wind_direction,
    wind_speed,
)
from metpy.interpolate import log_interpolate_1d
from metpy.units import units


CATEGORIES = [
    "General Snow",
    "Mixed Precipitation",
    "Upslope Snow",
    "Heavy Snowfall",
    "Snow Squall",
    "Laterally Translating Band",
    "Laterally Quasi-Stationary Band",
    "Pivoting Band",
    "High Snow-to-Liquid Ratio",
    "Low Snow-to-Liquid Ratio",
    "Lake Effect Snow",
]

# Keep checklist coverage and category associations aligned with the Colab version.
CHECKLIST_QUESTIONS = {
    "Will the left exit region of an upper level jet influence the forecast area?": ["Heavy Snowfall", "Snow Squall", "General Snow"],
    "Will the right entrance region of an upper level jet influence the forecast area?": ["General Snow", "Mixed Precipitation"],
    "Will there be a coupled jet structure": ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Heavy Snowfall"],
    "Are there any warm layers above freezing aloft?": ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"],
    "Is RH > 80% in the mid-levels with limited dry air intrusion?": ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Is vertical motion highest in or just under the Dendritic Growth Layer?": ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow", "High Snow-to-Liquid Ratio"],
    "Will warmer theta-E temperatures around 700mb advect into the region?": ["Pivoting Band", "Low Snow-to-Liquid Ratio", "Mixed Precipitation", "General Snow"],
    "Does the REFS show 1 in/hr  > 50% or SPT page indicate region of higher QPF?": ["Heavy Snowfall", "Lake Effect Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall"],
    "Is forcing for ascent focused in a narrow area?": ["Heavy Snowfall", "Lake Effect Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Do EPV values fall < 0 in the region of maximum vertical motion?": ["Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Will frontogenesis/Deformation in the lower to mid-levels be present over the region?": ["Laterally Translating Band", "Lake Effect Snow", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall"],
    "Will frontogenesis slope upwards into with the Dendritic Growth Layer over the region?": ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Will frontogenesis slope upwards into with the Dendritic Growth Layer over the region?": ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Is FGEN maximized in a region of mid-level diffluence northeast of the surface low or east of a thickness ridge axis? (LT)": ["Laterally Translating Band"],
    "Is FGEN maximized south of the upper jet streak and at the entrance of a region of mid-level confluence? (QS)": ["Laterally Quasi-Stationary Band"],
    "Is FGEN maximized north of stacked low pressure and at the peak of a thickness ridge axis? (Pivot)": ["Pivoting Band"],
    "Will the surface cyclone be developing? (LT)": ["Laterally Translating Band"],
    "Will the surface cyclone be rapidly deepening? (LT/Pivot)": ["Laterally Translating Band", "Pivoting Band"],
    "Will the surface cyclone be weak or elongated? (QS)": ["Laterally Quasi-Stationary Band"],
    "Will the surface cyclone be matured? (Pivot)": ["Pivoting Band"],
    "Is there a zonal or WNW jet streak to the northeast of the surface low or a SW jet streak to the southwest of the surface low? (LT)": ["Laterally Translating Band"],
    "Is there a zonal jet streak to the northeast of the surface low and a meridional jet stream south of the surface low? (Pivot)": ["Pivoting Band"],
    "Is there a strong SW or SSW jet streak well north of the surface low (QS)": ["Laterally Quasi-Stationary Band"],
    "Is there a weak downstream ridge? (LT)": ["Laterally Translating Band"],
    "Is there an anomalously strong negative tilt ridge downstream? (Pivot)": ["Pivoting Band"],
    "Is there strong mid-level confluence over the region? (QS)": ["Laterally Quasi-Stationary Band"],
    "Is maximum cold air advection to the west of warm air advection? (QS)": ["Laterally Quasi-Stationary Band"],
    "Is maximum cold air advection to the southwest of warm air advection? (LT)": ["Laterally Translating Band"],
    "Is maximum cold air advection almost south of warm air advection (Pivot)": ["Pivoting Band"],
    "Are hodographs from the surface to tropopause extending radially outwards in a straight line? (QS)": ["Laterally Quasi-Stationary Band"],
    "Are hodographs from the surface to tropopause curved in the northern hemisphere only? (LT)": ["Laterally Translating Band"],
    "Are hodographs from the surface to tropopause curved from southwest to northeast? (Pivot)": ["Pivoting Band"],
}

METRIC_GROUPS = {
    "Surface Conditions": [
        "Surface Temperature (degF)",
        "Surface Dewpoint (degF)",
        "Surface Wet-Bulb (degF)",
        "Surface Wind Direction (deg)",
        "Surface Wind Speed (kts)",
        "Surface Temp Change (degF)",
        "Surface Pressure (mb)",
        "Surface Pressure Change (mb)",
    ],
    "Thermal Profile": [
        "0°C Isotherm Height (ft AGL)",
        "0°C Wet-Bulb Isotherm Height (ft AGL)",
        "-10°C Isotherm Height (ft AGL)",
        "-20°C Isotherm Height (ft AGL)",
        "Dendritic Growth Layer Depth (ft)",
        "850mb Temperature (degC)",
        "850-700mb Lapse Rate (C/km)",
        "700-500mb Lapse Rate (C/km)",
        "Sfc-3km Lapse Rate (C/km)",
    ],
    "Heights and Thickness": [
        "500mb Height (ft AGL)",
        "1000mb Height (ft AGL)",
        "700mb Height (ft AGL)",
        "850mb Height (ft AGL)",
        "925mb Height (ft AGL)",
        "700mb Height Change (ft)",
        "850mb Height Change (ft)",
        "925mb Height Change (ft)",
        "1000mb Height Change (ft)",
        "1000-500mb Thickness (dam)",
    ],
    "Moisture and Stability": [
        "MUCAPE (full profile) (J/kg)",
        "Precipitable Water (inches)",
        "Layer Sfc to 500mb Mean RH (%)",
        "DGZ Layer Mean RH (%)",
        "DGZ Layer PWAT (in)",
        "DGZ Omega",
        "DGZ OPRH (Index)",
        "850mb Dewpoint (degC)",
        "850mb Dewpoint Depression (degC)",
        "700mb Dewpoint (degC)",
        "700mb Dewpoint Depression (degC)",
        "500mb Dewpoint (degC)",
        "500mb Dewpoint Depression (degC)",
    ],
    "Winds and Shear": [
        "Mean Wind Speed (700-500mb) (kts)",
        "Mean Wind Direction (700-500mb) (deg)",
        "Mean Wind Speed (850-500mb) (kts)",
        "Mean Wind Direction (850-500mb) (deg)",
        "0-6km Bulk Shear (kts)",
        "0-4km Bulk Shear (kts)",
        "0-2km Bulk Shear (kts)",
        "850mb Wind Speed (kts)",
        "850mb Wind Direction (deg)",
        "700mb Wind Speed (kts)",
        "700mb Wind Direction (deg)",
        "500mb Wind Speed (kts)",
        "500mb Wind Direction (deg)",
        "925mb Wind Speed (kts)",
        "925mb Wind Direction (deg)",
        "Wind Direction Change (700-500mb) (deg)",
        "Wind Direction Change (850-500mb) (deg)",
    ],
    "Orographic and Lake Context": [
        "Froude Number (mean)",
        "Froude Number (maximum)",
        "Froude Number (minimum)",
        "Lake Champlain Temperature (degC)",
        "Lake Ontario Surface Temperature (degC)",
        "Lake-850mb Delta T (degC)",
    ],
}


def _magnitude(data: Any, unit: str | None = None) -> np.ndarray:
    quantity = data if unit is None else data.to(unit)
    return np.asarray(quantity.magnitude, dtype=float).reshape(-1)


def _scalar(data: Any) -> float:
    return float(np.asarray(data).squeeze())


def _finite_mean(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(np.mean(finite)) if finite.size else float("nan")


def _isotherm_height_ft(temperature: Any, height: Any, surface_height: Any, target_c: float) -> float:
    temp_c = _magnitude(temperature, "degC")
    height_m = _magnitude(height, "meter")
    crossings = []
    for index in range(len(temp_c) - 1):
        if temp_c[index] >= target_c and temp_c[index + 1] < target_c:
            crossing_m = np.interp(
                target_c,
                [temp_c[index + 1], temp_c[index]],
                [height_m[index + 1], height_m[index]],
            )
            crossings.append((crossing_m * units.meter - surface_height).to("feet").magnitude)
    return float(np.round(max(crossings))) if crossings else float("nan")


def calculate_hourly_metrics(
    profile: dict[str, Any],
    model: str,
    station: str,
    hour: int,
    previous_metrics: dict[str, float] | None = None,
) -> dict[str, float]:
    required = {"p", "z", "T", "Td", "u", "v"}
    missing = required.difference(profile)
    if missing:
        raise ValueError(f"{model} {station} forecast hour {hour}: missing sounding fields {', '.join(sorted(missing))}.")

    pressure = profile["p"].flatten()
    height = profile["z"].flatten()
    temperature = profile["T"].flatten()
    dewpoint = profile["Td"].flatten()
    u_wind = profile["u"].flatten()
    v_wind = profile["v"].flatten()

    pressure_hpa = _magnitude(pressure, "hPa")
    temperature_c = _magnitude(temperature, "degC")
    dewpoint_c = _magnitude(dewpoint, "degC")
    height_m = _magnitude(height, "meter")
    if len(pressure_hpa) < 2 or not all(
        len(values) == len(pressure_hpa)
        for values in (temperature_c, dewpoint_c, height_m)
    ):
        raise ValueError(f"{model} {station} forecast hour {hour}: sounding profile has inconsistent or insufficient levels.")
    if not np.all(np.isfinite(pressure_hpa)) or not np.all(np.isfinite(temperature_c)):
        raise ValueError(f"{model} {station} forecast hour {hour}: sounding contains invalid pressure or temperature data.")

    surface_index = int(np.nanargmax(pressure_hpa))
    surface_pressure = pressure[surface_index]
    surface_height = height[surface_index]
    surface_temperature = temperature[surface_index]
    surface_dewpoint = dewpoint[surface_index]
    wet_bulb = wet_bulb_temperature(surface_pressure, surface_temperature, surface_dewpoint)

    rh = np.minimum(
        100.0
        * (6.112 * np.exp((17.67 * dewpoint_c) / (dewpoint_c + 243.5)))
        / (6.112 * np.exp((17.67 * temperature_c) / (temperature_c + 243.5))),
        100.0,
    )
    dgz_mask = (temperature_c >= -18) & (temperature_c <= -12)
    dgz_top = _isotherm_height_ft(temperature, height, surface_height, -12)
    dgz_bottom = _isotherm_height_ft(temperature, height, surface_height, -18)
    dgz_depth = (
        abs(dgz_top - dgz_bottom)
        if np.isfinite(dgz_top) and np.isfinite(dgz_bottom)
        else float("nan")
    )
    omega_data = profile.get("omega")
    dgz_omega = float("nan")
    if omega_data is not None and np.size(omega_data) == len(temperature_c):
        dgz_omega = _finite_mean(_magnitude(omega_data)[dgz_mask])

    def at_pressure(target_hpa: float, data: Any, extrapolate_1000: bool = False) -> Any:
        if target_hpa > np.max(pressure_hpa) or target_hpa < np.min(pressure_hpa):
            if extrapolate_1000 and target_hpa == 1000 and target_hpa > np.max(pressure_hpa):
                pressure_values = _magnitude(pressure, "hPa")
                data_values = _magnitude(data)
                if len(pressure_values) < 2:
                    return units.Quantity(np.nan, data.units)
                pressure_values = pressure_values[:2]
                data_values = data_values[:2]
                fraction = (
                    np.log(target_hpa) - np.log(pressure_values[0])
                ) / (np.log(pressure_values[1]) - np.log(pressure_values[0]))
                return (data_values[0] + fraction * (data_values[1] - data_values[0])) * data.units
            return units.Quantity(np.nan, data.units)
        return log_interpolate_1d(target_hpa * units.hPa, pressure, data)

    heights = {
        level: at_pressure(level, height, extrapolate_1000=level == 1000)
        for level in (500, 1000, 700, 850, 925)
    }
    temperatures = {
        level: at_pressure(level, temperature) for level in (850, 700, 500)
    }
    dewpoints = {
        level: at_pressure(level, dewpoint) for level in (850, 700, 500)
    }
    winds = {
        level: (
            at_pressure(level, u_wind),
            at_pressure(level, v_wind),
        )
        for level in (925, 850, 700, 500)
    }

    def wind_values(u_component: Any, v_component: Any) -> tuple[float, float]:
        if not np.isfinite(_scalar(u_component.magnitude)) or not np.isfinite(
            _scalar(v_component.magnitude)
        ):
            return float("nan"), float("nan")
        return (
            _scalar(wind_speed(u_component, v_component).to("knot").magnitude),
            _scalar(wind_direction(u_component, v_component).to("degree").magnitude),
        )

    wind_metrics = {
        level: wind_values(*components) for level, components in winds.items()
    }
    cape, _ = most_unstable_cape_cin(pressure, temperature, dewpoint)
    pwat = _magnitude(precipitable_water(pressure, dewpoint), "inch")
    cape_values = _magnitude(cape, "J/kg")
    wet_bulb_profile = wet_bulb_temperature(pressure, temperature, dewpoint)
    pressure_mask_700_500 = (pressure_hpa <= 700) & (pressure_hpa >= 500)
    pressure_mask_850_500 = (pressure_hpa <= 850) & (pressure_hpa >= 500)
    temperature_values = {
        level: _scalar(value.to("degC").magnitude)
        for level, value in temperatures.items()
    }
    dewpoint_values = {
        level: _scalar(value.to("degC").magnitude)
        for level, value in dewpoints.items()
    }
    metric_values = {
        "Surface Temperature (degF)": _scalar(surface_temperature.to("degF").magnitude),
        "Surface Dewpoint (degF)": _scalar(surface_dewpoint.to("degF").magnitude),
        "Surface Wet-Bulb (degF)": _scalar(wet_bulb.to("degF").magnitude),
        "Surface Wind Direction (deg)": _scalar(
            wind_direction(u_wind[surface_index], v_wind[surface_index]).to("degree").magnitude
        ),
        "Surface Wind Speed (kts)": _scalar(
            wind_speed(u_wind[surface_index], v_wind[surface_index]).to("knot").magnitude
        ),
        "0°C Isotherm Height (ft AGL)": _isotherm_height_ft(
            temperature, height, surface_height, 0
        ),
        "0°C Wet-Bulb Isotherm Height (ft AGL)": _isotherm_height_ft(
            wet_bulb_profile, height, surface_height, 0
        ),
        "-10°C Isotherm Height (ft AGL)": _isotherm_height_ft(
            temperature, height, surface_height, -10
        ),
        "-20°C Isotherm Height (ft AGL)": _isotherm_height_ft(
            temperature, height, surface_height, -20
        ),
        "Dendritic Growth Layer Depth (ft)": float(dgz_depth),
        "500mb Height (ft AGL)": _scalar(
            (heights[500] - surface_height).to("feet").magnitude
        ),
        "1000mb Height (ft AGL)": _scalar(
            (heights[1000] - surface_height).to("feet").magnitude
        ),
        "1000-500mb Thickness (dam)": _scalar(
            (heights[500] - heights[1000]).to("decameter").magnitude
        ),
        "MUCAPE (full profile) (J/kg)": _scalar(cape_values[0]),
        "Precipitable Water (inches)": _scalar(pwat[0]),
        "Layer Sfc to 500mb Mean RH (%)": _finite_mean(rh[pressure_hpa >= 500]),
        "DGZ Layer Mean RH (%)": _finite_mean(rh[dgz_mask]),
        "DGZ Layer PWAT (in)": float("nan"),
        "DGZ Omega": dgz_omega,
        "DGZ OPRH (Index)": float("nan"),
        "850mb Dewpoint (degC)": dewpoint_values[850],
        "850mb Dewpoint Depression (degC)": temperature_values[850] - dewpoint_values[850],
        "700mb Dewpoint (degC)": dewpoint_values[700],
        "700mb Dewpoint Depression (degC)": temperature_values[700] - dewpoint_values[700],
        "500mb Dewpoint (degC)": dewpoint_values[500],
        "500mb Dewpoint Depression (degC)": temperature_values[500] - dewpoint_values[500],
        "850mb Temperature (degC)": temperature_values[850],
    }

    for level in (700, 850, 925):
        metric_values[f"{level}mb Height (ft AGL)"] = _scalar(
            (heights[level] - surface_height).to("feet").magnitude
        )
        metric_values[f"{level}mb Height Change (ft)"] = float("nan")
    metric_values["1000mb Height Change (ft)"] = float("nan")
    metric_values["Surface Temp Change (degF)"] = float("nan")
    metric_values["Surface Pressure (mb)"] = _scalar(surface_pressure.to("hPa").magnitude)
    metric_values["Surface Pressure Change (mb)"] = float("nan")

    for level, (speed, direction) in wind_metrics.items():
        metric_values[f"{level}mb Wind Speed (kts)"] = speed
        metric_values[f"{level}mb Wind Direction (deg)"] = direction

    for layer_name, mask in (
        ("700-500mb", pressure_mask_700_500),
        ("850-500mb", pressure_mask_850_500),
    ):
        if np.any(mask):
            mean_u = np.mean(_magnitude(u_wind[mask], "m/s"))
            mean_v = np.mean(_magnitude(v_wind[mask], "m/s"))
            speed, direction = wind_values(mean_u * units("m/s"), mean_v * units("m/s"))
        else:
            speed, direction = float("nan"), float("nan")
        metric_values[f"Mean Wind Speed ({layer_name}) (kts)"] = speed
        metric_values[f"Mean Wind Direction ({layer_name}) (deg)"] = direction

    for depth_km in (2, 4, 6):
        shear_key = f"0-{depth_km}km Bulk Shear (kts)"
        target_height = surface_height + depth_km * units.kilometer
        if np.nanmax(height_m) >= target_height.to("meter").magnitude:
            shear_u, shear_v = bulk_shear(
                pressure, u_wind, v_wind, height, depth=depth_km * units.kilometer
            )
            metric_values[shear_key] = _scalar(
                wind_speed(shear_u, shear_v).to("knot").magnitude
            )
        else:
            metric_values[shear_key] = float("nan")

    dgz_pressure = pressure[dgz_mask]
    dgz_dewpoint = dewpoint[dgz_mask]
    if np.size(dgz_pressure) > 1:
        metric_values["DGZ Layer PWAT (in)"] = _scalar(
            _magnitude(precipitable_water(dgz_pressure, dgz_dewpoint), "inch")[0]
        )
    if np.isfinite(metric_values["DGZ Omega"]) and np.isfinite(
        metric_values["DGZ Layer PWAT (in)"]
    ) and np.isfinite(metric_values["DGZ Layer Mean RH (%)"]):
        metric_values["DGZ OPRH (Index)"] = (
            metric_values["DGZ Omega"]
            * metric_values["DGZ Layer PWAT (in)"]
            * metric_values["DGZ Layer Mean RH (%)"]
            / 100
        )

    for lower, upper in ((850, 700), (700, 500)):
        temp_lower = temperatures[lower].to("degC")
        temp_upper = temperatures[upper].to("degC")
        height_lower = heights[lower].to("kilometer")
        height_upper = heights[upper].to("kilometer")
        layer_depth = _scalar((height_upper - height_lower).magnitude)
        lapse_key = f"{lower}-{upper}mb Lapse Rate (C/km)"
        metric_values[lapse_key] = (
            _scalar((temp_lower - temp_upper).to("delta_degC").magnitude) / layer_depth
            if np.isfinite(layer_depth) and layer_depth > 0
            else float("nan")
        )

    target_height_m = height_m[surface_index] + 3000
    if target_height_m <= np.nanmax(height_m):
        height_order = np.argsort(height_m)
        temp_at_3km = np.interp(
            target_height_m,
            height_m[height_order],
            temperature_c[height_order],
        )
        metric_values["Sfc-3km Lapse Rate (C/km)"] = (
            temperature_c[surface_index] - temp_at_3km
        ) / 3
    else:
        metric_values["Sfc-3km Lapse Rate (C/km)"] = float("nan")

    for lower, upper in ((700, 500), (850, 500)):
        lower_direction = metric_values[f"{lower}mb Wind Direction (deg)"]
        upper_direction = metric_values[f"{upper}mb Wind Direction (deg)"]
        direction_key = f"Wind Direction Change ({lower}-{upper}mb) (deg)"
        metric_values[direction_key] = (
            (upper_direction - lower_direction + 180) % 360 - 180
            if np.isfinite(lower_direction) and np.isfinite(upper_direction)
            else float("nan")
        )

    if previous_metrics is not None:
        for current_key, change_key in (
            ("Surface Temperature (degF)", "Surface Temp Change (degF)"),
            ("Surface Pressure (mb)", "Surface Pressure Change (mb)"),
            ("1000mb Height (ft AGL)", "1000mb Height Change (ft)"),
            ("700mb Height (ft AGL)", "700mb Height Change (ft)"),
            ("850mb Height (ft AGL)", "850mb Height Change (ft)"),
            ("925mb Height (ft AGL)", "925mb Height Change (ft)"),
        ):
            previous_value = previous_metrics.get(current_key, float("nan"))
            current_value = metric_values[current_key]
            if np.isfinite(previous_value) and np.isfinite(current_value):
                metric_values[change_key] = current_value - previous_value

    return metric_values


def _add_finding(
    findings: dict[str, dict[str, list[tuple[str, float]]]],
    categories: list[str],
    side: str,
    statement: str,
    weight: float = 1.0,
) -> None:
    for category in categories:
        findings[category][side].append((statement, weight))


def analyze_hour(
    metrics: dict[str, float],
    answers: dict[str, bool],
    environmental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    metrics = dict(metrics)
    environmental = environmental or {}
    froude = environmental.get("froude", {})
    champlain = environmental.get("lake_champlain", {})
    ontario = environmental.get("lake_ontario", {})
    metrics["Froude Number (mean)"] = float(
        froude.get("mean", metrics.get("Froude Number (mean)", float("nan")))
    )
    metrics["Froude Number (maximum)"] = float(
        froude.get("maximum", metrics.get("Froude Number (maximum)", float("nan")))
    )
    metrics["Froude Number (minimum)"] = float(
        froude.get("minimum", metrics.get("Froude Number (minimum)", float("nan")))
    )
    metrics["Lake Champlain Temperature (degC)"] = float(
        champlain.get(
            "temperature_c",
            metrics.get("Lake Champlain Temperature (degC)", float("nan")),
        )
    )
    metrics["Lake Ontario Surface Temperature (degC)"] = float(
        ontario.get(
            "temperature_c",
            metrics.get("Lake Ontario Surface Temperature (degC)", float("nan")),
        )
    )
    lake_delta = metrics["Lake Champlain Temperature (degC)"] - metrics.get(
        "850mb Temperature (degC)", float("nan")
    )
    metrics["Lake-850mb Delta T (degC)"] = lake_delta

    findings = {category: {"pros": [], "cons": []} for category in CATEGORIES}

    temp = metrics["Surface Temperature (degF)"]
    if temp < 32:
        _add_finding(findings, ["General Snow", "High Snow-to-Liquid Ratio", "Mixed Precipitation"], "pros", f"{temp:.1f}°F supports wintry precipitation", 0.5)
    elif temp < 36:
        _add_finding(findings, ["General Snow", "Low Snow-to-Liquid Ratio"], "pros", f"{temp:.1f}°F may favor wet snow", 0.5)
        _add_finding(findings, ["Snow Squall"], "pros", f"{temp:.1f}°F may favor flash-freeze concerns", 1)
        _add_finding(findings, ["Mixed Precipitation", "High Snow-to-Liquid Ratio", "Lake Effect Snow"], "cons", f"{temp:.1f}°F is marginal for these threats", 0.5)
    else:
        _add_finding(findings, CATEGORIES, "cons", f"Surface temperature of {temp:.1f}°F is unfavorable for snow", 1)

    wet_bulb = metrics["Surface Wet-Bulb (degF)"]
    if wet_bulb <= 32:
        _add_finding(findings, ["General Snow"], "pros", f"Surface wet-bulb temperature is {wet_bulb:.1f}°F", 1)
    elif wet_bulb < 35:
        _add_finding(findings, ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"], "pros", f"Surface wet-bulb temperature is {wet_bulb:.1f}°F", 1)
    else:
        _add_finding(findings, CATEGORIES, "cons", f"Warm surface wet-bulb temperature of {wet_bulb:.1f}°F", 1)

    dgz_rh = metrics["DGZ Layer Mean RH (%)"]
    if np.isfinite(dgz_rh):
        if dgz_rh > 90:
            _add_finding(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio", "Lake Effect Snow"], "pros", f"DGZ mean RH is {dgz_rh:.0f}%", 3)
        elif dgz_rh > 70:
            _add_finding(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow"], "pros", f"DGZ mean RH is {dgz_rh:.0f}%", 1)
        else:
            _add_finding(findings, ["General Snow", "Heavy Snowfall", "Upslope Snow", "Snow Squall"], "cons", f"DGZ mean RH is low at {dgz_rh:.0f}%", 1)

    omega = metrics["DGZ Omega"]
    if np.isfinite(omega):
        if omega <= -2:
            _add_finding(findings, ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow", "High Snow-to-Liquid Ratio"], "pros", f"Strong ascent in the DGZ (omega {omega:.1f} Pa/s)", 3)
            _add_finding(findings, ["General Snow", "Upslope Snow"], "pros", f"Ascent in the DGZ (omega {omega:.1f} Pa/s)", 1)
        elif omega < 0.1:
            _add_finding(findings, ["General Snow", "Upslope Snow"], "pros", f"Modest ascent in the DGZ (omega {omega:.1f} Pa/s)", 2)
        else:
            _add_finding(findings, ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"], "cons", f"Downward motion in the DGZ (omega {omega:.1f} Pa/s)", 3)

    dgz_depth = metrics["Dendritic Growth Layer Depth (ft)"]
    if np.isfinite(dgz_depth):
        if dgz_depth > 2500:
            _add_finding(findings, ["Heavy Snowfall", "High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow"], "pros", f"DGZ is deep ({dgz_depth:.0f} ft)", 2)
        elif 0 < dgz_depth <= 800:
            _add_finding(findings, ["Heavy Snowfall", "High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", f"DGZ is shallow ({dgz_depth:.0f} ft)", 1)

    thickness = metrics["1000-500mb Thickness (dam)"]
    if thickness <= 539:
        _add_finding(findings, ["General Snow", "High Snow-to-Liquid Ratio", "Upslope Snow"], "pros", f"1000-500 mb thickness is {thickness:.1f} dam", 1)
    elif thickness <= 545:
        _add_finding(findings, ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"], "pros", f"1000-500 mb thickness is {thickness:.1f} dam", 1)
        _add_finding(findings, ["General Snow", "High Snow-to-Liquid Ratio"], "cons", f"1000-500 mb thickness is {thickness:.1f} dam", 1)
    else:
        _add_finding(findings, CATEGORIES, "cons", f"1000-500 mb thickness is {thickness:.1f} dam", 2)

    for level in (850, 925):
        speed = metrics[f"{level}mb Wind Speed (kts)"]
        direction = metrics[f"{level}mb Wind Direction (deg)"]
        if 280 <= direction <= 360 or 0 <= direction <= 50:
            if speed >= (15 if level == 850 else 10):
                _add_finding(findings, ["Upslope Snow"], "pros", f"{level} mb wind is {direction:.0f}° at {speed:.0f} kt", 1)
            else:
                _add_finding(findings, ["Upslope Snow"], "cons", f"{level} mb upslope wind is weak ({speed:.0f} kt)", 1)
        elif 240 <= direction < 280:
            side = "pros" if speed > 20 else "cons"
            _add_finding(findings, ["Snow Squall", "Lake Effect Snow"], side, f"{level} mb wind is {direction:.0f}° at {speed:.0f} kt", 1)

    cape = metrics["MUCAPE (full profile) (J/kg)"]
    if cape > 100:
        _add_finding(findings, ["Snow Squall"], "pros", f"MUCAPE is {cape:.0f} J/kg", 3)
        _add_finding(findings, ["Heavy Snowfall"], "pros", f"MUCAPE is {cape:.0f} J/kg", 1)
        _add_finding(findings, ["Lake Effect Snow"], "pros", f"MUCAPE is {cape:.0f} J/kg", 2)
    elif np.isfinite(cape) and cape < 10:
        _add_finding(findings, ["Snow Squall"], "cons", f"MUCAPE is low at {cape:.0f} J/kg", 2)

    dewpoint = metrics.get("Surface Dewpoint (degF)", float("nan"))
    if np.isfinite(dewpoint):
        if dewpoint > 35:
            _add_finding(findings, CATEGORIES, "cons", f"Very warm surface dewpoint of {dewpoint:.1f}°F", 1)
        elif dewpoint > 32:
            _add_finding(
                findings,
                ["General Snow", "Mixed Precipitation", "High Snow-to-Liquid Ratio", "Lake Effect Snow"],
                "cons",
                f"Warm surface dewpoint of {dewpoint:.1f}°F",
                0.5,
            )
        elif dewpoint < 32:
            _add_finding(
                findings,
                ["General Snow", "Mixed Precipitation"],
                "cons",
                f"Cool surface dewpoint of {dewpoint:.1f}°F",
                0.5,
            )
            if temp >= 34:
                _add_finding(
                    findings,
                    ["Snow Squall", "Low Snow-to-Liquid Ratio"],
                    "pros",
                    f"Surface temperature/dewpoint are {temp:.1f}/{dewpoint:.1f}°F",
                    0.5,
                )

    surface_temp_change = metrics.get("Surface Temp Change (degF)", float("nan"))
    if np.isfinite(surface_temp_change):
        if temp >= 34 and surface_temp_change < -10:
            _add_finding(
                findings,
                ["Snow Squall", "Lake Effect Snow"],
                "pros",
                f"Rapid surface cooling of {surface_temp_change:.1f}°F",
                2,
            )
        elif temp >= 32 and surface_temp_change < -5:
            _add_finding(
                findings,
                ["Snow Squall", "Mixed Precipitation"],
                "pros",
                f"Surface temperature change is {surface_temp_change:.1f}°F",
            )
        elif temp >= 29 and surface_temp_change > 3:
            _add_finding(
                findings,
                ["Mixed Precipitation", "Lake Effect Snow"],
                "pros",
                f"Surface warming of {surface_temp_change:.1f}°F may change precipitation type",
            )

    surface_pressure_change = metrics.get("Surface Pressure Change (mb)", float("nan"))
    surface_lapse = metrics.get("Sfc-3km Lapse Rate (C/km)", float("nan"))
    if np.isfinite(surface_pressure_change) and np.isfinite(surface_lapse):
        if surface_pressure_change <= -3 and temp >= 32 and surface_lapse >= 7:
            _add_finding(
                findings,
                ["Snow Squall"],
                "pros",
                "Falling pressure, above-freezing temperatures, and steep low-level lapse rates",
                2,
            )
        elif surface_pressure_change >= 5 and np.isfinite(surface_temp_change) and surface_temp_change < -5:
            _add_finding(
                findings,
                ["Snow Squall"],
                "pros",
                "Rising pressure and rapid cooling may indicate a squall passage",
            )
        elif surface_pressure_change <= -3 and temp < 32 and surface_lapse >= 7:
            _add_finding(
                findings,
                ["Snow Squall"],
                "pros",
                "Steep low-level lapse rates and falling pressure support squall potential",
            )

    wet_bulb_zero = metrics.get("0°C Wet-Bulb Isotherm Height (ft AGL)", float("nan"))
    if np.isfinite(wet_bulb_zero):
        if wet_bulb_zero < 100:
            _add_finding(findings, ["General Snow"], "pros", f"0°C wet-bulb level is {wet_bulb_zero:.0f} ft AGL")
        elif wet_bulb_zero <= 800:
            _add_finding(findings, ["General Snow", "Low Snow-to-Liquid Ratio"], "pros", f"Marginal 0°C wet-bulb level at {wet_bulb_zero:.0f} ft AGL")
            _add_finding(findings, ["High Snow-to-Liquid Ratio", "Lake Effect Snow"], "cons", f"Marginal 0°C wet-bulb level at {wet_bulb_zero:.0f} ft AGL", 0.5)
        else:
            _add_finding(findings, CATEGORIES, "cons", f"Elevated 0°C wet-bulb level at {wet_bulb_zero:.0f} ft AGL")

    midlevel_wind = metrics.get("Mean Wind Speed (700-500mb) (kts)", float("nan"))
    if np.isfinite(midlevel_wind):
        if midlevel_wind < 20:
            _add_finding(
                findings,
                ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"],
                "pros",
                f"700–500-mb mean wind speed is {midlevel_wind:.0f} kt",
            )
            _add_finding(findings, ["Snow Squall"], "cons", "Weak 700–500-mb flow may limit squall support")
        elif midlevel_wind > 40:
            _add_finding(findings, ["High Snow-to-Liquid Ratio"], "cons", f"Strong 700–500-mb flow ({midlevel_wind:.0f} kt) may limit dendrite growth")
            _add_finding(findings, ["Low Snow-to-Liquid Ratio"], "pros", f"Strong 700–500-mb flow ({midlevel_wind:.0f} kt)")

    lapse_850_700 = metrics.get("850-700mb Lapse Rate (C/km)", float("nan"))
    if np.isfinite(lapse_850_700):
        if lapse_850_700 >= 7:
            _add_finding(
                findings,
                ["Upslope Snow", "Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
                "pros",
                f"850–700-mb lapse rate is {lapse_850_700:.1f}°C/km",
            )
            _add_finding(findings, ["Snow Squall", "Lake Effect Snow"], "pros", f"850–700-mb lapse rate is {lapse_850_700:.1f}°C/km", 2)
        elif lapse_850_700 < 3:
            _add_finding(findings, ["Upslope Snow"], "cons", f"850–700-mb lapse rate is {lapse_850_700:.1f}°C/km", 2)
            _add_finding(
                findings,
                ["Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall", "Lake Effect Snow"],
                "cons",
                f"850–700-mb lapse rate is {lapse_850_700:.1f}°C/km",
            )

    lapse_700_500 = metrics.get("700-500mb Lapse Rate (C/km)", float("nan"))
    if np.isfinite(lapse_700_500):
        if lapse_700_500 >= 7:
            _add_finding(findings, ["Heavy Snowfall", "General Snow"], "pros", f"700–500-mb lapse rate is {lapse_700_500:.1f}°C/km")
            _add_finding(findings, ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", f"700–500-mb lapse rate is {lapse_700_500:.1f}°C/km", 2)
        elif lapse_700_500 < 4:
            _add_finding(findings, ["Heavy Snowfall"], "cons", f"700–500-mb lapse rate is {lapse_700_500:.1f}°C/km")

    if np.isfinite(surface_lapse):
        if surface_lapse >= 7.5:
            _add_finding(findings, ["Snow Squall", "Upslope Snow", "Heavy Snowfall", "Lake Effect Snow"], "pros", f"Surface–3-km lapse rate is {surface_lapse:.1f}°C/km", 3)
        elif surface_lapse < 6:
            _add_finding(findings, ["Snow Squall", "Lake Effect Snow"], "cons", f"Surface–3-km lapse rate is {surface_lapse:.1f}°C/km", 3)
            _add_finding(findings, ["Upslope Snow"], "cons", f"Surface–3-km lapse rate is {surface_lapse:.1f}°C/km")

    oprh = metrics.get("DGZ OPRH (Index)", float("nan"))
    if np.isfinite(oprh):
        if oprh <= -0.5:
            _add_finding(findings, ["Heavy Snowfall"], "pros", f"DGZ OPRH index is {oprh:.2f}", 3)
            _add_finding(findings, ["Lake Effect Snow", "General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", f"DGZ OPRH index is {oprh:.2f}")
        elif oprh <= 0:
            _add_finding(findings, ["General Snow"], "pros", f"DGZ OPRH index is {oprh:.2f}")
        elif oprh > 0.1:
            _add_finding(findings, ["Heavy Snowfall"], "cons", f"DGZ OPRH index is {oprh:.2f}", 2)
            _add_finding(findings, ["Lake Effect Snow", "General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"], "cons", f"DGZ OPRH index is {oprh:.2f}")

    pwat = metrics.get("Precipitable Water (inches)", float("nan"))
    if np.isfinite(pwat):
        if 0.33 < pwat < 0.75:
            _add_finding(findings, ["Heavy Snowfall", "General Snow", "Low Snow-to-Liquid Ratio"], "pros", f"Precipitable water is {pwat:.2f} in")
            _add_finding(findings, ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", f"Precipitable water is {pwat:.2f} in")
        elif 0.1 <= pwat <= 0.33:
            _add_finding(findings, ["High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow"], "pros", f"Precipitable water is {pwat:.2f} in")
        elif pwat < 0.1:
            _add_finding(findings, ["General Snow", "Snow Squall"], "cons", f"Precipitable water is low at {pwat:.2f} in")
            _add_finding(findings, ["Heavy Snowfall", "Mixed Precipitation", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", f"Precipitable water is low at {pwat:.2f} in", 2)
        elif pwat >= 0.75:
            _add_finding(findings, ["General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", f"High precipitable water ({pwat:.2f} in) may indicate a warmer profile")
            _add_finding(findings, ["High Snow-to-Liquid Ratio"], "cons", f"High precipitable water ({pwat:.2f} in)", 2)
            _add_finding(findings, ["Mixed Precipitation"], "pros", f"High precipitable water ({pwat:.2f} in)", 2)

    for level, dry_threshold, moderate_threshold, moist_threshold in (
        (850, 20, 5, 3),
        (700, 25, 10, 5),
        (500, 30, 10, 5),
    ):
        depression = metrics.get(f"{level}mb Dewpoint Depression (degC)", float("nan"))
        if not np.isfinite(depression):
            continue
        if depression > dry_threshold:
            _add_finding(findings, CATEGORIES, "cons", f"{level}-mb dewpoint depression of {depression:.0f}°C indicates dry air", 2)
        elif depression > moderate_threshold:
            _add_finding(findings, ["General Snow"], "pros", f"{level}-mb dewpoint depression of {depression:.0f}°C may be sufficient with strong forcing")
            if level == 850:
                _add_finding(findings, ["Upslope Snow"], "cons", f"850-mb air is relatively dry ({depression:.0f}°C dewpoint depression)")
        elif depression < moist_threshold:
            favorable_categories = ["General Snow", "Heavy Snowfall"]
            if level == 850:
                favorable_categories.append("Upslope Snow")
            else:
                favorable_categories.extend(["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"])
            _add_finding(findings, favorable_categories, "pros", f"Moist {level}-mb layer (dewpoint depression {depression:.0f}°C)", 2 if level == 850 else 1)

    for level in (850, 700):
        dewpoint_level = metrics.get(f"{level}mb Dewpoint (degC)", float("nan"))
        if not np.isfinite(dewpoint_level):
            continue
        if dewpoint_level <= -8:
            _add_finding(findings, ["Upslope Snow", "General Snow", "High Snow-to-Liquid Ratio"], "pros", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
            _add_finding(findings, ["Mixed Precipitation"], "cons", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
        elif dewpoint_level < 0:
            _add_finding(findings, ["General Snow"], "pros", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
        elif dewpoint_level < 0.5:
            _add_finding(findings, ["General Snow", "Upslope Snow"], "cons", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
            _add_finding(findings, ["Low Snow-to-Liquid Ratio", "Mixed Precipitation"], "pros", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
        else:
            _add_finding(findings, ["Mixed Precipitation"], "pros", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")
            _add_finding(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", f"{level}-mb dewpoint is {dewpoint_level:.1f}°C")

    turning = metrics.get("Wind Direction Change (850-500mb) (deg)", float("nan"))
    shear = metrics.get("0-4km Bulk Shear (kts)", float("nan"))
    wind_925_direction = metrics.get("925mb Wind Direction (deg)", float("nan"))
    if np.isfinite(turning) and np.isfinite(shear):
        if abs(turning) < 15 and shear > 30 and np.isfinite(wind_925_direction) and 190 <= wind_925_direction < 250:
            _add_finding(findings, ["Lake Effect Snow"], "pros", "Unidirectional deep-layer shear and southwest low-level flow support lake effect", 2)
        elif abs(turning) > 15:
            _add_finding(findings, ["Lake Effect Snow"], "cons", "Directional shear may limit sustained lake-effect bands", 2)

    froude_mean = metrics["Froude Number (mean)"]
    if np.isfinite(froude_mean):
        if 0.5 <= froude_mean <= 1.5:
            _add_finding(findings, ["Upslope Snow"], "pros", f"Froude number {froude_mean:.2f} favors upslope precipitation")
        elif froude_mean > 1.5:
            _add_finding(findings, ["Upslope Snow"], "cons", f"Froude number {froude_mean:.2f} may favor spillover or lee shadowing", 0.5)
        else:
            _add_finding(findings, ["Upslope Snow"], "cons", f"Froude number {froude_mean:.2f} indicates blocked flow")

    if np.isfinite(lake_delta):
        if lake_delta >= 17:
            _add_finding(findings, ["Lake Effect Snow"], "pros", f"Lake-to-850-mb temperature difference is {lake_delta:.1f}°C", 3)
            _add_finding(findings, ["Snow Squall"], "pros", f"Lake-to-850-mb temperature difference is {lake_delta:.1f}°C", 2)
        elif lake_delta >= 13:
            _add_finding(findings, ["Lake Effect Snow"], "pros", f"Lake-to-850-mb temperature difference is {lake_delta:.1f}°C", 2)
            _add_finding(findings, ["Snow Squall"], "pros", f"Lake-to-850-mb temperature difference is {lake_delta:.1f}°C")
        elif lake_delta >= 10:
            _add_finding(findings, ["Lake Effect Snow"], "pros", f"Marginal lake-to-850-mb temperature difference of {lake_delta:.1f}°C", 0.5)
        else:
            _add_finding(findings, ["Lake Effect Snow"], "cons", f"Lake-to-850-mb temperature difference is only {lake_delta:.1f}°C", 2)

    unknown_questions = set(answers).difference(CHECKLIST_QUESTIONS)
    if unknown_questions:
        raise ValueError(f"Unknown checklist question: {sorted(unknown_questions)[0]}")

    for question, categories in CHECKLIST_QUESTIONS.items():
        answer = answers.get(question, False)
        side = "pros" if answer else "cons"
        answer_text = "true" if answer else "false"
        _add_finding(
            findings,
            categories,
            side,
            f"Checklist: {question} — {answer_text}",
        )

    scores = {}
    for category, sides in findings.items():
        pro_weight = sum(weight for _, weight in sides["pros"])
        con_weight = sum(weight for _, weight in sides["cons"])
        total = pro_weight + con_weight
        scores[category] = (pro_weight - con_weight) / total if total else 0.0
    return {"metrics": metrics, "findings": findings, "scores": scores}


def _threat_label(score: float) -> str:
    if score > 0.6:
        return "High potential"
    if score > 0.2:
        return "Potential"
    if score >= -0.2:
        return "Neutral / uncertain"
    if score >= -0.6:
        return "Unlikely"
    return "Very unlikely"


def _chart_svg(results: list[dict[str, Any]], category: str) -> str:
    labels = [result["label"] for result in results]
    values = [result["analysis"]["scores"][category] for result in results]
    fig, axis = plt.subplots(figsize=(8, 3.4))
    axis.plot(labels, values, marker="o", color="#176b87", linewidth=2)
    axis.axhline(0.6, color="#3a8b61", linestyle="--", linewidth=0.8)
    axis.axhline(0.2, color="#8bbd81", linestyle="--", linewidth=0.8)
    axis.axhline(-0.2, color="#aaa", linestyle="--", linewidth=0.8)
    axis.axhline(-0.6, color="#d58c75", linestyle="--", linewidth=0.8)
    axis.set_ylim(-1.05, 1.05)
    axis.set_ylabel("Normalized threat score")
    axis.set_title(category)
    axis.grid(axis="y", alpha=0.25)
    axis.tick_params(axis="x", rotation=25)
    fig.tight_layout()
    output = io.StringIO()
    fig.savefig(output, format="svg")
    plt.close(fig)
    return output.getvalue()


def build_html_report(
    results: list[dict[str, Any]],
    model: str,
    station: str,
    start_hour: int,
    end_hour: int,
    init_time: datetime,
    environmental: dict[str, Any] | None = None,
) -> str:
    environmental = environmental or {}
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    charts = "".join(
        f'<section class="chart"><h3>{html.escape(category)}</h3>{_chart_svg(results, category)}</section>'
        for category in CATEGORIES
    )
    threat_periods = []
    metric_periods = []
    csv_output = io.StringIO()
    csv_writer = csv.writer(csv_output)
    csv_writer.writerow(
        ["record_type", "utc_period", "forecast_hour", "metric", "value"]
    )

    for result in results:
        rows = "".join(
            "<tr>"
            f"<td>{html.escape(category)}</td>"
            f"<td>{_threat_label(result['analysis']['scores'][category])}</td>"
            f"<td>{result['analysis']['scores'][category]:.2f}</td>"
            "</tr>"
            for category in sorted(CATEGORIES, key=lambda item: result["analysis"]["scores"][item], reverse=True)
        )
        details = "".join(
            f"<li><strong>{html.escape(category)}</strong>: {html.escape(statement)}</li>"
            for category, sides in result["analysis"]["findings"].items()
            for side in ("pros", "cons")
            for statement, _ in sides[side]
        )
        threat_periods.append(
            f'<section class="period"><h2>{html.escape(result["label"])}</h2>'
            f'<p class="meta">Valid {html.escape(result["valid_start"])} through '
            f'{html.escape(result["valid_end"])} · '
            f'{len(result["forecast_hours"])} hourly samples</p>'
            f'<table><thead><tr><th>Threat</th><th>Assessment</th><th>Score</th></tr></thead><tbody>{rows}</tbody></table>'
            f'<details><summary>Supporting and opposing signals</summary><ul>{details or "<li>No checklist or sounding signals available.</li>"}</ul></details>'
            "</section>"
        )
        metric_values = result["analysis"]["metrics"]
        metric_rows = []
        hourly = {
            entry["forecast_hour"]: entry["metrics"]
            for entry in result["hourly_metrics"]
        }
        hour_headers = "".join(
            f"<th>FH{hour:02d}</th>" for hour in result["forecast_hours"]
        )
        for group, metric_names in METRIC_GROUPS.items():
            metric_rows.append(
                f'<tr class="group"><th colspan="{len(result["forecast_hours"]) + 2}">'
                f"{html.escape(group)}</th></tr>"
            )
            for metric_name in metric_names:
                average = metric_values.get(metric_name, float("nan"))
                values_by_hour = [
                    hourly[hour].get(metric_name, float("nan"))
                    for hour in result["forecast_hours"]
                ]
                display_values = "".join(
                    f"<td>{value:.2f}</td>" if np.isfinite(value) else "<td>—</td>"
                    for value in values_by_hour
                )
                average_text = f"{average:.2f}" if np.isfinite(average) else "—"
                metric_rows.append(
                    f"<tr><td>{html.escape(metric_name)}</td><td>{average_text}</td>"
                    f"{display_values}</tr>"
                )
                csv_writer.writerow(
                    ["period_mean", result["label"], "", metric_name, average_text]
                )
                for hour, value in zip(result["forecast_hours"], values_by_hour):
                    csv_writer.writerow(
                        [
                            "hourly",
                            result["label"],
                            hour,
                            metric_name,
                            f"{value:.4f}" if np.isfinite(value) else "",
                        ]
                    )

        metric_periods.append(
            f'<section class="period"><h3>{html.escape(result["label"])}</h3>'
            f'<div class="table-wrap"><table><thead><tr><th>Variable</th>'
            f"<th>Period mean</th>{hour_headers}</tr></thead>"
            f"<tbody>{''.join(metric_rows)}</tbody></table></div></section>"
        )

    froude = environmental.get("froude", {})
    if froude.get("available"):
        froude_rows = "".join(
            "<tr>"
            f"<td>{html.escape(record['valid_time'])}</td>"
            f"<td>{record['froude']:.2f}</td>"
            f"<td>{html.escape(record['wind_ddff'])}</td>"
            f"<td>{record['rh_925_850_pct']}%</td>"
            f"<td>{record['rh_700_pct']}%</td>"
            f"<td>{record['temperature_850_c']:.1f}°C</td>"
            f"<td>{record['qpf_inches']:.2f} in</td>"
            "</tr>"
            for record in froude.get("records", [])
        )
        froude_header = (
            f"<p>Source run: {html.escape(froude['model_run'])} at "
            f"{html.escape(froude['run_time'])} · Sector: "
            f"{html.escape(froude['sector'])}</p>"
        )
    else:
        froude_rows = ""
        froude_header = (
            "<p class='notice'>Froude data is unavailable: "
            f"{html.escape(froude.get('error', 'No source data returned.'))}</p>"
        )

    lake_rows = []
    for lake in environmental.get("lakes", []):
        if lake.get("available"):
            lake_rows.append(
                "<tr>"
                f"<td>{html.escape(lake['name'])}</td>"
                f"<td>{lake['temperature_c']:.1f}°C</td>"
                f"<td>{lake['temperature_f']:.1f}°F</td>"
                f"<td>{html.escape(lake.get('valid_time', ''))}</td>"
                f"<td>{html.escape(lake.get('note', ''))}</td>"
                f"<td><a href='{html.escape(lake['source'], quote=True)}'>Source</a></td>"
                "</tr>"
            )
        else:
            lake_rows.append(
                "<tr>"
                f"<td>{html.escape(lake['name'])}</td>"
                f"<td colspan='4'>Unavailable: "
                f"{html.escape(lake.get('error', 'No source data returned.'))}</td>"
                f"<td><a href='{html.escape(lake['source'], quote=True)}'>Source</a></td>"
                "</tr>"
            )
    lake_table = (
        "<table><thead><tr><th>Water body</th><th>Temperature (°C)</th>"
        "<th>Temperature (°F)</th><th>Observation time</th><th>Notes</th>"
        f"<th>Source</th></tr></thead><tbody>{''.join(lake_rows)}</tbody></table>"
        if lake_rows
        else "<p>No lake-temperature data was returned.</p>"
    )
    csv_data = base64.b64encode(csv_output.getvalue().encode("utf-8")).decode("ascii")
    metadata = (
        f"Model: {html.escape(model)} · Station: {html.escape(station)} · "
        f"Initialization: {init_time:%Y-%m-%d %HZ} · "
        f"Forecast hours: {start_hour}–{end_hour} · Generated: {generated}"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Mesoband Snowfall Threat Profile</title><style>
body{{font:16px/1.5 system-ui,sans-serif;color:#1c2b36;background:#f4f7f9;margin:0}}
main{{max-width:1200px;margin:auto;padding:2rem}}header,.period,.chart{{background:white;border:1px solid #dce5eb;border-radius:10px;padding:1.2rem;margin:1rem 0}}
h1,h2,h3{{color:#16465a}}.meta{{color:#506675}}table{{border-collapse:collapse;width:100%;margin:.8rem 0}}
th,td{{padding:.5rem;text-align:left;border-bottom:1px solid #e4eaee}}th{{background:#edf4f7}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:1rem}}.chart svg{{width:100%;height:auto}}
.notice{{background:#fff7e6;border-left:4px solid #d99a25;padding:1rem}}
.report-tabs{{display:flex;flex-wrap:wrap;gap:.5rem;margin:1rem 0}}.report-tabs button,.download{{border:0;border-radius:5px;padding:.7rem 1rem;background:#176b87;color:white;font:inherit;cursor:pointer;text-decoration:none}}
.report-tabs button[aria-selected="true"]{{background:#16465a}}.report-panel[hidden]{{display:none}}.table-wrap{{overflow-x:auto}}.group th{{text-align:left;background:#dcebf1}}
@media print{{.report-tabs,.download{{display:none}}.report-panel[hidden]{{display:block}}}}
@media print{{body{{background:white}}main{{max-width:none;padding:.5rem}}.period,.chart{{break-inside:avoid}}}}
</style></head><body><main>
<header><h1>Mesoband Snowfall Threat Profile</h1><p class="meta">{metadata}</p>
<p class="notice">Decision-support guidance only. Review the underlying forecast, observations, and checklist evidence before operational use. External observations may not align with the selected model run.</p>
<a class="download" download="snowfall-profile-metrics.csv" href="data:text/csv;base64,{csv_data}">Download all hourly and period metrics (CSV)</a></header>
<nav class="report-tabs" role="tablist" aria-label="Profile sections">
<button type="button" role="tab" aria-selected="true" data-panel="threats">Threat summary</button>
<button type="button" role="tab" aria-selected="false" data-panel="sounding">Atmospheric variables</button>
<button type="button" role="tab" aria-selected="false" data-panel="environment">Froude &amp; lake temperatures</button>
</nav>
<section id="threats" class="report-panel">
{''.join(threat_periods)}<h2>Threat score charts</h2><div class="charts">{charts}</div>
</section>
<section id="sounding" class="report-panel" hidden>
<h2>Hourly and period atmospheric variables</h2>
<p>Period mean is calculated from available hourly samples. Every hourly sounding variable and its period value is included below and in the CSV download.</p>
{''.join(metric_periods)}
</section>
<section id="environment" class="report-panel" hidden>
<h2>Froude and lake temperatures</h2>{froude_header}
<p>Froude data are from the external Combined Greens RRFS source and are matched to forecast periods by UTC valid time. They may refer to a different initialization or model than this profile.</p>
<div class="table-wrap"><table><thead><tr><th>Valid time</th><th>Froude</th><th>Wind DDFF</th><th>925–850 RH</th><th>700-mb RH</th><th>850-mb T</th><th>QPF</th></tr></thead><tbody>{froude_rows or "<tr><td colspan='7'>No hourly Froude values are currently available.</td></tr>"}</tbody></table></div>
<h3>Lake observations</h3>{lake_table}
<p>Lake Champlain temperature is used for the lake-to-850-mb temperature-difference indicator. Lake Ontario temperature is shown as regional GLSEA context.</p>
<p><a href="{html.escape(froude.get('source', ''), quote=True)}">Froude source</a> · <a href="{html.escape('https://waterdata.usgs.gov/', quote=True)}">USGS source information</a> · <a href="{html.escape('https://apps.glerl.noaa.gov/erddap/griddap/GLSEA_ACSPO_GCS.html', quote=True)}">GLSEA ERDDAP dataset</a></p>
</section>
</main><script>
document.querySelectorAll('.report-tabs [role="tab"]').forEach((tab) => {{
  tab.addEventListener('click', () => {{
    document.querySelectorAll('.report-tabs [role="tab"]').forEach((item) => {{
      const selected = item === tab;
      item.setAttribute('aria-selected', String(selected));
      document.getElementById(item.dataset.panel).hidden = !selected;
    }});
  }});
}});
</script></body></html>"""
