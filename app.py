from __future__ import annotations

import html
import io
from datetime import datetime, timezone
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import streamlit as st
import streamlit.components.v1 as components
import sounderpy as spy
from metpy.calc import most_unstable_cape_cin, precipitable_water, wet_bulb_temperature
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
    "Will there be a coupled jet structure?": ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Heavy Snowfall"],
    "Are there any warm layers above freezing aloft?": ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"],
    "Is RH > 80% in the mid-levels with limited dry air intrusion?": ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Is vertical motion highest in or just under the Dendritic Growth Layer?": ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow", "High Snow-to-Liquid Ratio"],
    "Will warmer theta-E temperatures around 700mb advect into the region?": ["Pivoting Band", "Low Snow-to-Liquid Ratio", "Mixed Precipitation", "General Snow"],
    "Does the HREF show 1 in/hr  > 50% or SPT page indicate region of higher QPF?": ["Heavy Snowfall", "Lake Effect Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall"],
    "Is forcing for ascent focused in a narrow area?": ["Heavy Snowfall", "Lake Effect Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Do EPV values fall < 0 in the region of maximum vertical motion?": ["Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Will Frontogenesis/Deformation in the lower to mid-levels be present over the region?": ["Laterally Translating Band", "Lake Effect Snow", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall"],
    "Will frontogenesis slope upwards into with the Dendritic Growth Layer over the region?": ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"],
    "Is FGEN maximized in a region of mid-level diffluence northeast of the surface low or east of a thickness ridge axis?": ["Laterally Translating Band"],
    "Is FGEN maximized south of the upper jet streak and at the entrance of a region of mid-level confluence?": ["Laterally Quasi-Stationary Band"],
    "Is FGEN maximized north of stacked low pressure and at the peak of a thickness ridge axis?": ["Pivoting Band"],
    "Will the surface cyclone be developing?": ["Laterally Translating Band"],
    "Will the surface cyclone be rapidly deepening?": ["Pivoting Band"],
    "Will the surface cyclone be weak or elongated?": ["Laterally Quasi-Stationary Band"],
    "Will the surface cyclone be matured?": ["Pivoting Band"],
    "Is there a zonal or WNW jet streak to the northeast of the surface low or a SW jet streak to the southwest of the surface low?": ["Laterally Translating Band"],
    "Is there a zonal jet streak to the northeast of the surface low and a meridional jet stream south of the surface low?": ["Pivoting Band"],
    "Is there a strong SW or SSW jet streak well north of the surface low": ["Laterally Quasi-Stationary Band"],
    "Is there a weak downstream ridge?": ["Laterally Translating Band"],
    "Is there an anomalously strong negative tilt ridge downstream?": ["Pivoting Band"],
    "Is there strong mid-level confluence over the region?": ["Laterally Quasi-Stationary Band"],
    "Is maximum cold air advection to the west of warm air advection?": ["Laterally Quasi-Stationary Band"],
    "Is maximum cold air advection to the southwest of warm air advection?": ["Laterally Translating Band"],
    "Is maximum cold air advection almost south of warm air advection?": ["Pivoting Band"],
    "Are hodographs from the surface to tropopause extending radially outwards in a straight line?": ["Laterally Quasi-Stationary Band"],
    "Are hodographs from the surface to tropopause curved in the northern hemisphere only?": ["Laterally Translating Band"],
    "Are hodographs from the surface to tropopause curved from southwest to northeast?": ["Pivoting Band"],
}


def _magnitude(data: Any, unit: str | None = None) -> np.ndarray:
    quantity = data if unit is None else data.to(unit)
    return np.asarray(quantity.magnitude, dtype=float).reshape(-1)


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


def calculate_hourly_metrics(model: str, station: str, hour: int) -> dict[str, float]:
    profile = spy.get_bufkit_data(model, station, hour)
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
    dgz_depth = abs(
        _isotherm_height_ft(temperature, height, surface_height, -12)
        - _isotherm_height_ft(temperature, height, surface_height, -18)
    )
    omega_data = profile.get("omega")
    dgz_omega = float("nan")
    if omega_data is not None and np.size(omega_data) == len(temperature_c):
        dgz_omega = _finite_mean(_magnitude(omega_data)[dgz_mask])

    def at_pressure(target_hpa: float, data: Any) -> Any:
        return log_interpolate_1d(target_hpa * units.hPa, pressure, data)

    height_500 = at_pressure(500, height)
    height_1000 = at_pressure(1000, height)
    wind_850_u = at_pressure(850, u_wind)
    wind_850_v = at_pressure(850, v_wind)
    wind_925_u = at_pressure(925, u_wind)
    wind_925_v = at_pressure(925, v_wind)

    wind_850_speed = np.sqrt(wind_850_u**2 + wind_850_v**2).to("knot").magnitude
    wind_850_direction = (np.degrees(np.arctan2(-wind_850_u.magnitude, -wind_850_v.magnitude)) + 360) % 360
    wind_925_speed = np.sqrt(wind_925_u**2 + wind_925_v**2).to("knot").magnitude
    wind_925_direction = (np.degrees(np.arctan2(-wind_925_u.magnitude, -wind_925_v.magnitude)) + 360) % 360

    cape, _ = most_unstable_cape_cin(pressure, temperature, dewpoint)
    pwat = _magnitude(precipitable_water(pressure, dewpoint), "inch")
    cape_values = _magnitude(cape, "J/kg")
    return {
        "Surface Temperature (degF)": float(surface_temperature.to("degF").magnitude),
        "Surface Dewpoint (degF)": float(surface_dewpoint.to("degF").magnitude),
        "Surface Wet-Bulb (degF)": float(wet_bulb.to("degF").magnitude),
        "0°C Isotherm Height (ft AGL)": _isotherm_height_ft(temperature, height, surface_height, 0),
        "Dendritic Growth Layer Depth (ft)": float(dgz_depth),
        "DGZ Layer Mean RH (%)": _finite_mean(rh[dgz_mask]),
        "DGZ Omega": dgz_omega,
        "1000-500mb Thickness (dam)": float((height_500 - height_1000).to("decameter").magnitude),
        "Layer Sfc to 500mb Mean RH (%)": _finite_mean(rh[pressure_hpa >= 500]),
        "850mb Wind Speed (kts)": float(wind_850_speed),
        "850mb Wind Direction (deg)": float(wind_850_direction),
        "925mb Wind Speed (kts)": float(wind_925_speed),
        "925mb Wind Direction (deg)": float(wind_925_direction),
        "MUCAPE (full profile) (J/kg)": float(cape_values[0]),
        "Precipitable Water (inches)": float(pwat[0]),
    }


def _add_finding(
    findings: dict[str, dict[str, list[tuple[str, float]]]],
    categories: list[str],
    side: str,
    statement: str,
    weight: float = 1.0,
) -> None:
    for category in categories:
        findings[category][side].append((statement, weight))


def analyze_hour(metrics: dict[str, float], answers: dict[str, str]) -> dict[str, Any]:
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

    for question, answer in answers.items():
        if answer == "Not assessed":
            continue
        side = "pros" if answer == "Yes" else "cons"
        _add_finding(
            findings,
            CHECKLIST_QUESTIONS[question],
            side,
            f"Checklist: {question} — {answer.lower()}",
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
) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    charts = "".join(
        f'<section class="chart"><h3>{html.escape(category)}</h3>{_chart_svg(results, category)}</section>'
        for category in CATEGORIES
    )
    periods = []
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
        periods.append(
            f'<section class="period"><h2>Forecast hour {result["hour"]}</h2>'
            f'<table><thead><tr><th>Threat</th><th>Assessment</th><th>Score</th></tr></thead><tbody>{rows}</tbody></table>'
            f'<details><summary>Supporting and opposing signals</summary><ul>{details or "<li>No checklist or sounding signals available.</li>"}</ul></details>'
            "</section>"
        )
    metadata = (
        f"Model: {html.escape(model)} · Station: {html.escape(station)} · "
        f"Forecast hours: {start_hour}–{end_hour} · Generated: {generated}"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Mesoband Snowfall Threat Profile</title><style>
body{{font:16px/1.5 system-ui,sans-serif;color:#1c2b36;background:#f4f7f9;margin:0}}
main{{max-width:1100px;margin:auto;padding:2rem}}header,.period,.chart{{background:white;border:1px solid #dce5eb;border-radius:10px;padding:1.2rem;margin:1rem 0}}
h1,h2,h3{{color:#16465a}}.meta{{color:#506675}}table{{border-collapse:collapse;width:100%;margin:.8rem 0}}
th,td{{padding:.5rem;text-align:left;border-bottom:1px solid #e4eaee}}th{{background:#edf4f7}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:1rem}}.chart svg{{width:100%;height:auto}}
.notice{{background:#fff7e6;border-left:4px solid #d99a25;padding:1rem}}
@media print{{body{{background:white}}main{{max-width:none;padding:.5rem}}.period,.chart{{break-inside:avoid}}}}
</style></head><body><main>
<header><h1>Mesoband Snowfall Threat Profile</h1><p class="meta">{metadata}</p>
<p class="notice">Decision-support guidance only. Review the underlying forecast, observations, and checklist evidence before operational use.</p></header>
{''.join(periods)}<h2>Threat score charts</h2><div class="charts">{charts}</div>
</main></body></html>"""


st.set_page_config(page_title="Mesoband Snowfall Checklist", layout="wide")
st.title("Mesoband Snowfall Checklist")
st.caption("Complete the checklist, retrieve BUFKIT soundings, then review and download a standalone HTML threat profile.")

checklist_tab, sounding_tab, outcome_tab = st.tabs(
    ["1 · Checklist", "2 · Model & sounding", "3 · Threat profile"]
)

with checklist_tab:
    st.subheader("Forecaster checklist")
    st.write("Choose Yes, No, or Not assessed. Checklist answers apply across the selected forecast-hour range.")
    answer_values = {}
    for index, question in enumerate(CHECKLIST_QUESTIONS):
        answer_values[question] = st.radio(
            question,
            ["Not assessed", "Yes", "No"],
            horizontal=True,
            key=f"checklist_{index}",
        )
    st.session_state["checklist_answers"] = answer_values

with sounding_tab:
    st.subheader("Model and sounding selection")
    with st.form("sounding_form"):
        model = st.selectbox("Model", ["GFS", "RAP", "HRRR", "RRFS"])
        station = st.text_input("BUFKIT station ID", value="KBTV").strip().upper()
        start_hour, end_hour = st.columns(2)
        start = start_hour.number_input("First forecast hour", min_value=0, max_value=120, value=0, step=1)
        end = end_hour.number_input("Last forecast hour", min_value=0, max_value=120, value=18, step=1)
        run_analysis = st.form_submit_button("Retrieve soundings and build profile", type="primary")

    if run_analysis:
        if not station:
            st.error("Enter a BUFKIT station ID.")
        elif end < start:
            st.error("The last forecast hour must be greater than or equal to the first.")
        elif end - start > 48:
            st.error("Select a forecast window of 49 hours or fewer to limit retrieval time.")
        else:
            progress = st.progress(0, text="Retrieving BUFKIT soundings…")
            results = []
            try:
                total = int(end - start + 1)
                for index, hour in enumerate(range(int(start), int(end) + 1), start=1):
                    metrics = calculate_hourly_metrics(model, station, hour)
                    analysis = analyze_hour(metrics, st.session_state.get("checklist_answers", {}))
                    results.append({"hour": hour, "label": f"FH{hour:03d}", "analysis": analysis})
                    progress.progress(index / total, text=f"Processed forecast hour {hour} of {int(end)}")
                report_html = build_html_report(results, model, station, int(start), int(end))
                st.session_state["profile_results"] = results
                st.session_state["profile_html"] = report_html
                st.session_state["profile_metadata"] = {
                    "model": model,
                    "station": station,
                    "start": int(start),
                    "end": int(end),
                }
                st.success("Profile generated. Open the Threat profile tab to review and download it.")
            except Exception as error:
                st.error(f"Could not generate the profile: {error}")
                st.exception(error)
            finally:
                progress.empty()

with outcome_tab:
    st.subheader("Potential snowfall threats")
    report_html = st.session_state.get("profile_html")
    if report_html:
        metadata = st.session_state["profile_metadata"]
        st.download_button(
            "Download standalone HTML profile",
            data=report_html,
            file_name=f"Mesoband_Analysis_{metadata['model']}_{metadata['station']}_{metadata['start']}-{metadata['end']}.html",
            mime="text/html",
        )
        components.html(report_html, height=1000, scrolling=True)
    else:
        st.info("Complete the checklist, select a model/station, and generate a profile to see the outcome here.")
