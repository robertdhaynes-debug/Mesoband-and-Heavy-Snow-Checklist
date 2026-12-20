# Mesoband-and-Heavy-Snow-Checklist

Browser-based checklist and sounding workflow for assessing potential heavy snow and mesoscale snow bands. The Python service retrieves forecast data from the NOAA AWS open-data feeds and produces a standalone HTML threat profile with embedded charts.

## Run locally

Use Python 3.10 or newer:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn server:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The browser interface lets you:

1. Select a model, an allowed initialization cycle, and a forecast location.
2. Resolve the latest run with a complete final forecast hour. If the selected cycle is unavailable, the preceding eligible cycle is used and identified.
3. Answer the checklist separately for each UTC period.
4. Start the sounding analysis in a background worker, review the results and charts, and download a standalone HTML profile.

Available cycles and horizons:

| Model | Allowed initialization cycles (UTC) | Forecast horizon |
| --- | --- | --- |
| HRRR | 00Z, 06Z, 12Z, 18Z | FH48 |
| RAP extended | 03Z, 09Z, 15Z, 21Z | FH51 |
| RRFS | 00Z, 06Z, 12Z, 18Z | FH48 |

The RAP extended cycle starts with a partial UTC period (for example 03–06Z), followed by clock-aligned six-hour periods. HRRR and RRFS start on six-hour boundaries. Scalar period metrics are averaged from available hourly sounding samples; wind speed and direction are aggregated as wind vectors.

## Share with coworkers

The HTML frontend is served by the Python backend; a static HTML file alone cannot retrieve AWS model data or run the analysis. To make the live app available to coworkers on the same trusted network, run:

```sh
uvicorn server:app --host 0.0.0.0 --port 8000
```

Share the host machine's reachable address at port `8000`. The host needs outbound internet access for model data, and coworkers need network access to the host. Keep this service on a trusted internal network: the current app has no user authentication, and job status/report data are held in memory and disappear when the service restarts. The downloaded standalone HTML profile can be shared separately and does not need the backend to view.

## Analysis limitations

The app currently uses the ported checklist associations and a focused subset of sounding thresholds from the original Colab workflow. Hourly sounding metrics are averaged within each UTC period before scoring; this is not yet numerically equivalent to all legacy six-hour maximum/average calculations. External HREF/SPT, Froude-number, lake-data, and other original workbook lookups are not included. Treat the results as decision support for forecaster review, not as an operational forecast.

`mesobandsoundingcheck_test.py` is retained as the original Colab export and reference. It still includes notebook-specific code and Google Colab/Drive workflows; the browser app uses `analysis.py`, `model_data.py`, and `server.py`.
