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
3. Check each true statement in the first tab; unchecked statements are scored as false, separately for each UTC period.
4. Start the sounding analysis in a background worker, review the results and charts, and download a standalone HTML profile.

Available cycles and horizons:

| Model | Allowed initialization cycles (UTC) | Forecast horizon |
| --- | --- | --- |
| HRRR | 00Z, 06Z, 12Z, 18Z | FH48 |
| RAP extended | 03Z, 09Z, 15Z, 21Z | FH51 |
| RRFS | 00Z, 06Z, 12Z, 18Z | FH48 |

The RAP extended cycle starts with a partial UTC period (for example 03–06Z), followed by clock-aligned six-hour periods. HRRR and RRFS start on six-hour boundaries. Scalar period metrics are averaged from available hourly sounding samples; wind speed and direction are aggregated as wind vectors.

## Share the website

The HTML frontend must be served by the Python backend; a static GitHub Pages copy cannot retrieve model data or run the analysis. This repository includes a Render Blueprint in `render.yaml`:

1. In Render, create a new Blueprint and connect this repository.
2. Deploy the `mesoband-snowfall-checklist` web service described by `render.yaml`.
3. Open the service's `onrender.com` URL. Use that URL for the app instead of the GitHub Pages URL.

The Blueprint uses Render's free web-service plan, which may spin down when idle; the first request after inactivity can take longer. The app allows one forecast analysis at a time and retains at most ten completed reports for up to one hour in process memory; reports and jobs are lost on restart. It has no user accounts or persistent storage. For frequent use, configure request-rate limits and a persistent volume mounted at `/app/.cache/herbie` to preserve downloaded model files. The generated standalone HTML report embeds its charts and a CSV of hourly and period metrics, and can be shared or opened without the website.

The Render Blueprint configures deployment but does not deploy the service automatically; you must create it in your Render account. The GitHub Pages site remains static and cannot proxy requests to the backend.

## Analysis and data limitations

The generated report includes the atmospheric sounding variables, the external Combined Greens Froude forecast, Lake Champlain water temperature, and a Lake Ontario GLSEA regional grid mean. The environmental observations may come from different valid times and model runs; their source and timestamps are displayed. Checklist associations and a focused set of sounding thresholds contribute to the threat scores, but scoring and six-hour aggregation are not a verbatim numerical reproduction of every legacy Colab/workbook rule. HREF/SPT integrations are not included. Treat results as decision support for forecaster review, not as an operational forecast.

The original `mesobandsoundingcheck_test.py` notebook export is retained for reference and still contains its Google Colab/Drive workflows. The browser app does not use Google Drive or Sheets.
