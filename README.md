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

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The true/false checklist is available even if the backend options request fails, grouped into six-hour forecast ranges matching `Winter Checklist.csv`. Answers start false and are kept separately for each range. Use **Save checklist & continue to sounding** before choosing a profile; the saved answers are held for that run in the current page session and are not persisted after leaving the page or selecting a different loaded run. The local app fetches the selected complete GRIB run through Herbie only when requested. RAP cycles are 03Z, 09Z, 15Z, and 21Z; HRRR cycles are 00Z, 06Z, 12Z, and 18Z. A run is offered only when its final forecast hour (at least FH48) is available. GFS and RRFS are also available with their configured cycles. The Model Sounding tab shows period highlights and all hourly atmospheric calculations; the Threat Profile tab shows threat assessments. Results can be downloaded as CSV.

The available live model/location list is intentionally limited to entries configured by the service. RAP and HRRR selections are restricted to their listed cycles and fall back to the latest complete run for that cycle when the newest one is incomplete.

## Share the website

The GitHub Pages site loads cached BUFKIT profiles from static JSON files in `data/bufkit`; it does not require a hosted API service or a Render account. Static Pages cannot query Herbie/GRIB or enforce initialization-cycle completeness, so it continues to use the latest BUFKIT feed run. To refresh that cache, open this repository's **Actions** tab, select **Refresh BUFKIT profile cache**, and choose **Run workflow**. The manual workflow fetches all supported model/location pairs, keeps prior cached profiles when an upstream feed is temporarily unavailable, and publishes successful updates through GitHub Pages. No scheduled runs are configured, so the cache changes only when you run this workflow.

The local Python app continues to fetch profiles on demand. No BUFKIT profiles or user answers are persisted by that local service.

## Analysis and data limitations

The local app uses Herbie/AWS GRIB soundings; GitHub Pages uses the BUFKIT feed cache. Environmental observations include the external Combined Greens Froude forecast, Lake Champlain water temperature, and a Lake Ontario GLSEA regional grid mean. Environmental observations can have different valid times and sources. MUCAPE and wet-bulb calculations use browser-side approximations, and the scoring is decision support rather than a verbatim reproduction of every legacy Colab/workbook rule. HREF/SPT integrations are not included. Review the source data and operational guidance; this is not an operational forecast or warning.

The original `mesobandsoundingcheck_test.py` notebook export is retained for reference and still contains its Google Colab/Drive workflows. The browser app does not use Google Drive or Sheets.
