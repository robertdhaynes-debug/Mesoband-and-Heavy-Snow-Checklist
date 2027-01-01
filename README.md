# Mesoband-and-Heavy-Snow-Checklist

A browser-based checklist and sounding tool for assessing potential heavy snow and mesoscale snow bands. The checklist statements are embedded in the HTML; `checklist.json` holds their category mappings for scoring. On GitHub Pages, model/location options and BUFKIT profiles are loaded from a static cache refreshed manually with GitHub Actions. When run locally, the Python service fetches the selected profile on demand. Sounding parameters and threat scores are calculated in the browser.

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

The GitHub Pages site loads cached BUFKIT profiles from static JSON files in `data/bufkit`; it does not require a hosted API service or a Render account. To refresh the cache, open this repository's **Actions** tab, select **Refresh BUFKIT profile cache**, and choose **Run workflow**. The manual workflow fetches all supported model/location pairs, keeps prior cached profiles when an upstream feed is temporarily unavailable, and publishes successful updates through GitHub Pages. No scheduled runs are configured, so the cache changes only when you run this workflow.

The local Python app continues to fetch profiles on demand. No BUFKIT profiles or user answers are persisted by that local service.

## Analysis and data limitations

The selected BUFKIT feed provides the sounding profiles. Environmental observations include the external Combined Greens Froude forecast, Lake Champlain water temperature, and a Lake Ontario GLSEA regional grid mean. Environmental observations can have different valid times and sources. MUCAPE and wet-bulb calculations use browser-side approximations, and the scoring is decision support rather than a verbatim reproduction of every legacy Colab/workbook rule. HREF/SPT integrations are not included. Review the source data and operational guidance; this is not an operational forecast or warning.

The original `mesobandsoundingcheck_test.py` notebook export is retained for reference and still contains its Google Colab/Drive workflows. The browser app does not use Google Drive or Sheets.
