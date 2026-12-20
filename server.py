from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from analysis import (
    CATEGORIES,
    CHECKLIST_QUESTIONS,
    analyze_hour,
    build_html_report,
    calculate_hourly_metrics,
)
from model_data import (
    MODEL_CONFIG,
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
_HTML_PATH = Path(__file__).resolve().with_name("index.html")
_ANSWER_OPTIONS = {"Yes", "No", "Not assessed"}


class AnalysisRequest(BaseModel):
    model: str
    cycle: int
    station: str
    answers: dict[str, dict[str, str]] = Field(default_factory=dict)


def _update_job(job_id: str, **updates: Any) -> None:
    with _jobs_lock:
        _jobs[job_id].update(updates)


def _aggregate_period_metrics(
    hourly_metrics: list[dict[str, float]],
) -> dict[str, float]:
    metrics: dict[str, float] = {}
    for key in hourly_metrics[0]:
        values = np.asarray([sample[key] for sample in hourly_metrics], dtype=float)
        finite = values[np.isfinite(values)]
        metrics[key] = float(np.mean(finite)) if finite.size else float("nan")

    for level in (850, 925):
        speed_key = f"{level}mb Wind Speed (kts)"
        direction_key = f"{level}mb Wind Direction (deg)"
        speeds = np.asarray([sample[speed_key] for sample in hourly_metrics], dtype=float)
        directions = np.asarray(
            [sample[direction_key] for sample in hourly_metrics], dtype=float
        )
        valid = np.isfinite(speeds) & np.isfinite(directions)
        if not np.any(valid):
            metrics[speed_key] = float("nan")
            metrics[direction_key] = float("nan")
            continue

        radians = np.deg2rad(directions[valid])
        mean_u = float(np.mean(-speeds[valid] * np.sin(radians)))
        mean_v = float(np.mean(-speeds[valid] * np.cos(radians)))
        metrics[speed_key] = float(np.hypot(mean_u, mean_v))
        metrics[direction_key] = float(
            (np.degrees(np.arctan2(-mean_u, -mean_v)) + 360) % 360
        )
    return metrics


def _run_analysis(
    job_id: str,
    model: str,
    station: str,
    run: Any,
    answers: dict[str, dict[str, str]],
) -> None:
    try:
        periods = build_synoptic_periods(run.init_time, run.max_hour)
        hourly_metrics: dict[int, dict[str, float]] = {}

        _update_job(
            job_id,
            status="running",
            progress=0,
            message=f"Fetching {model} forecast soundings.",
        )
        for forecast_hour in range(run.max_hour + 1):
            profile = fetch_sounding_profile(
                model, run.init_time, forecast_hour, station
            )
            hourly_metrics[forecast_hour] = calculate_hourly_metrics(
                profile, model, station, forecast_hour
            )
            progress = round((forecast_hour + 1) / (run.max_hour + 1) * 90)
            _update_job(
                job_id,
                progress=progress,
                message=(
                    f"Analyzed forecast hour {forecast_hour} "
                    f"of {run.max_hour}."
                ),
            )

        results = []
        for period in periods:
            forecast_hours = period["forecast_hours"]
            metrics = _aggregate_period_metrics(
                [hourly_metrics[hour] for hour in forecast_hours]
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
        )
        _update_job(
            job_id,
            status="complete",
            progress=100,
            message="Threat profile is ready.",
            results=results,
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
        "stations": sorted(STATIONS),
        "questions": list(CHECKLIST_QUESTIONS),
        "answer_options": ["Not assessed", "No", "Yes"],
        "categories": CATEGORIES,
    }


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
        invalid_answers = set(period_answers.values()).difference(_ANSWER_OPTIONS)
        if invalid_answers:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid checklist answer: {sorted(invalid_answers)[0]}",
            )

    try:
        run = resolve_latest_run(request.model, request.cycle)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    valid_period_keys = {
        period["key"] for period in build_synoptic_periods(run.init_time, run.max_hour)
    }
    unknown_periods = set(request.answers).difference(valid_period_keys)
    if unknown_periods:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown checklist period: {sorted(unknown_periods)[0]}",
        )
    job_id = uuid.uuid4().hex
    with _jobs_lock:
        _jobs[job_id] = {
            "status": "queued",
            "progress": 0,
            "message": "Waiting for analysis worker.",
            "model": request.model,
            "station": request.station,
            "init_time": run.init_time.isoformat(timespec="minutes") + "Z",
            "fell_back": run.fell_back,
        }
    _executor.submit(
        _run_analysis,
        job_id,
        request.model,
        request.station,
        run,
        request.answers,
    )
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
            if key not in {"report", "results"}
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
