# Mesoband-and-Heavy-Snow-Checklist

A browser-based checklist and sounding tool for assessing potential heavy snow and mesoscale snow bands. The checklist statements are embedded in the HTML so they display without a network request; `checklist.json` holds their category mappings for Python scoring. The page requests model/location options and the selected BUFKIT profile from the Python service; the profile is parsed only after the user clicks **Load profile and calculate**. Sounding parameters and threat scores are calculated in the browser.

## Run locally

Use Python 3.10 or newer:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn server:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The true/false checklist is available even if the backend options request fails, grouped into six-hour forecast ranges matching `Winter Checklist.csv`. Answers start false and are kept separately for each range. Select one of the supported BUFKIT models (RAP, HRRR, or RRFS) and a listed location; the app fetches the latest profile from the Iowa Environmental Mesonet only when requested. The results tab shows threat assessments and atmospheric variables, and can download a CSV.

The available model/location list is intentionally limited to the entries configured by the service. BUFKIT feed availability and initialization time are determined by the upstream feed; this interface does not select historical cycles.

## Share the website

The HTML page and its data API are served by the Python backend. The GitHub Pages frontend sends API requests to the Render service; the backend allows requests from this site's GitHub Pages origin. This repository includes a Render Blueprint in `render.yaml`:

1. In Render, create a new Blueprint and connect this repository.
2. Deploy the `mesoband-snowfall-checklist` web service described by `render.yaml`.
3. The service name in `render.yaml` gives it the `mesoband-snowfall-checklist.onrender.com` URL used by the GitHub Pages frontend. If Render assigns a different URL, update `API_ORIGIN` in `static_app.js` to match.
4. Share either the service's `onrender.com` URL or the GitHub Pages site. The backend must be deployed for either frontend to load options or profiles.

The Blueprint configures deployment but does not deploy automatically. Render's free web-service plan may spin down when idle, so the first request after inactivity can take longer. No BUFKIT profiles or user answers are persisted by the app. For frequent use, configure request-rate limits. The service has no user accounts; anyone with its URL can use it.

## Analysis and data limitations

The selected BUFKIT feed provides the sounding profiles. Environmental observations include the external Combined Greens Froude forecast, Lake Champlain water temperature, and a Lake Ontario GLSEA regional grid mean. Environmental observations can have different valid times and sources. MUCAPE and wet-bulb calculations use browser-side approximations, and the scoring is decision support rather than a verbatim reproduction of every legacy Colab/workbook rule. HREF/SPT integrations are not included. Review the source data and operational guidance; this is not an operational forecast or warning.

The original `mesobandsoundingcheck_test.py` notebook export is retained for reference and still contains its Google Colab/Drive workflows. The browser app does not use Google Drive or Sheets.
