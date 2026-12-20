# Mesoband-and-Heavy-Snow-Checklist

Employ sounding information and a forecaster checklist to assess potential heavy snow and mesoscale snow bands.

## Local browser app

The Streamlit app replaces the Colab widget workflow with three tabs:

1. **Checklist** — enter forecaster answers, with an explicit “Not assessed” option.
2. **Model & sounding** — select a BUFKIT model, station, and inclusive forecast-hour range.
3. **Threat profile** — review category scores and charts, then download a standalone HTML profile with embedded charts.

Run locally with Python 3.10 or newer:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
streamlit run app.py
```

The app retrieves BUFKIT data from SounderPy, so the machine running Streamlit needs network access. The generated profile is an advisory aid and does not replace forecaster review.

## Migration note

`mesobandsoundingcheck_test.py` is the original Colab export and still contains notebook magics, Google Colab authentication, and Google Sheets/Drive output. Use `app.py` for the local browser workflow; the original file is retained as a reference during migration.

The local app currently ports the checklist category associations and a focused subset of sounding thresholds. It does not yet reproduce every legacy metric, heuristic, external Froude/lake-data lookup, or the original 6-hour maximum/average aggregation. Treat its scores as an initial profile, not as numerically equivalent to the Colab workbook.
