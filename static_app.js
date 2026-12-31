import {
  aggregatePeriodMetrics,
  buildPeriods,
  calculateHourlyMetrics,
} from "./static_calculations.js";
import {scorePeriod, threatLabel} from "./static_analysis.js";

const DATA_ROOT = new URL("data/", document.baseURI);
const MANIFEST_URL = new URL("bufkit/manifest.json", DATA_ROOT);
const CONFIG_URL = new URL("app-config.json", DATA_ROOT);
const modelSelect = document.querySelector("#model");
const stationSelect = document.querySelector("#station");
const loadButton = document.querySelector("#load-button");
const profileStatus = document.querySelector("#profile-status");
const runSummary = document.querySelector("#run-summary");
const checklistContent = document.querySelector("#checklist-content");
const resultStatus = document.querySelector("#result-status");
const resultsContent = document.querySelector("#results-content");
const downloadButton = document.querySelector("#download-button");

let manifest;
let config;
let loadedProfile;
let periods = [];
let currentResults = [];
let environmental;
let answers = {};

document.querySelectorAll('[role="tab"]').forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll('[role="tab"]').forEach((item) => {
      const selected = item === tab;
      item.setAttribute("aria-selected", String(selected));
      document.getElementById(item.getAttribute("aria-controls")).hidden = !selected;
    });
  });
});

async function fetchJson(url) {
  const response = await fetch(url, {cache: "no-cache"});
  if (!response.ok) throw new Error(`Request failed (${response.status}): ${url}`);
  return response.json();
}

function fillSelect(select, values) {
  select.replaceChildren();
  for (const value of values) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    select.append(option);
  }
}

function entriesForModel(model) {
  return manifest.profiles.filter((entry) => entry.model === model);
}

function selectedEntry() {
  return entriesForModel(modelSelect.value)
    .find((entry) => entry.station === stationSelect.value);
}

function updateStations() {
  const stations = entriesForModel(modelSelect.value)
    .map((entry) => entry.station)
    .sort();
  fillSelect(stationSelect, stations);
  loadButton.disabled = stations.length === 0;
  runSummary.hidden = true;
  clearLoadedResults();
}

function clearLoadedResults() {
  if (!loadedProfile) return;
  loadedProfile = undefined;
  periods = [];
  currentResults = [];
  environmental = undefined;
  answers = {};
  checklistContent.textContent = "Load a BUFKIT profile to show its UTC periods and checklist questions.";
  resultsContent.replaceChildren();
  resultStatus.textContent = "Load a selected profile to calculate its results.";
  downloadButton.hidden = true;
}

function formatNumber(value, digits = 2) {
  return Number.isFinite(value) ? value.toFixed(digits) : "—";
}

function makeElement(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function renderChecklist() {
  checklistContent.replaceChildren();
  for (const period of periods) {
    const section = makeElement("section", undefined, "period");
    section.append(makeElement("h3", period.label));
    for (const question of Object.keys(config.questions)) {
      const row = makeElement("div", undefined, "question");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.id = `answer-${period.key}-${Object.keys(config.questions).indexOf(question)}`;
      checkbox.checked = Boolean(answers[period.key]?.[question]);
      checkbox.addEventListener("change", () => {
        answers[period.key][question] = checkbox.checked;
        renderResults();
      });
      const label = makeElement("label", question);
      label.htmlFor = checkbox.id;
      row.append(checkbox, label);
      section.append(row);
    }
    checklistContent.append(section);
  }
}

function appendThreatSummary(parent, result) {
  const scores = Object.entries(result.analysis.scores)
    .sort((left, right) => right[1] - left[1]);
  const tableWrap = makeElement("div", undefined, "table-wrap");
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const label of ["Threat", "Assessment", "Score"]) {
    headerRow.append(makeElement("th", label));
  }
  head.append(headerRow);
  table.append(head);
  const body = document.createElement("tbody");
  for (const [category, score] of scores) {
    const row = document.createElement("tr");
    row.append(makeElement("td", category));
    row.append(makeElement("td", threatLabel(score)));
    row.append(makeElement("td", score.toFixed(2), "score"));
    body.append(row);
  }
  table.append(body);
  tableWrap.append(table);
  parent.append(tableWrap);

  const details = document.createElement("details");
  details.append(makeElement("summary", "Supporting and opposing signals"));
  const list = document.createElement("ul");
  for (const [category, sides] of Object.entries(result.analysis.findings)) {
    for (const side of ["pros", "cons"]) {
      for (const item of sides[side]) {
        list.append(makeElement(
          "li",
          `${category} (${side === "pros" ? "supporting" : "opposing"}): ${item.statement}`,
        ));
      }
    }
  }
  if (!list.childElementCount) list.append(makeElement("li", "No checklist or sounding signals available."));
  details.append(list);
  parent.append(details);
}

function appendMetricTable(parent, result) {
  const details = document.createElement("details");
  details.open = false;
  details.append(makeElement("summary", "Hourly and period atmospheric variables"));
  const wrap = makeElement("div", undefined, "table-wrap");
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const header = document.createElement("tr");
  header.append(makeElement("th", "Variable"), makeElement("th", "Period mean"));
  for (const hour of result.forecast_hours) header.append(makeElement("th", `FH${String(hour).padStart(2, "0")}`));
  head.append(header);
  table.append(head);
  const body = document.createElement("tbody");
  for (const [group, metricNames] of Object.entries(config.metric_groups)) {
    const groupRow = document.createElement("tr");
    groupRow.className = "group";
    const groupHead = makeElement("th", group);
    groupHead.colSpan = result.forecast_hours.length + 2;
    groupRow.append(groupHead);
    body.append(groupRow);
    for (const name of metricNames) {
      const row = document.createElement("tr");
      row.append(makeElement("td", name));
      row.append(makeElement("td", formatNumber(result.analysis.metrics[name])));
      for (const hour of result.forecast_hours) {
        row.append(makeElement("td", formatNumber(result.hourly_metrics[hour][name])));
      }
      body.append(row);
    }
  }
  table.append(body);
  wrap.append(table);
  details.append(wrap);
  parent.append(details);
}

function renderResults() {
  resultsContent.replaceChildren();
  if (!currentResults.length) return;
  for (const result of currentResults) {
    result.analysis = scorePeriod(
      result.analysis.metrics,
      answers[result.key] || {},
      result.period,
      environmental,
      config,
    );
    const section = makeElement("section", undefined, "period");
    section.append(makeElement("h3", result.label));
    section.append(makeElement(
      "p",
      `Valid ${result.valid_start} through ${result.valid_end} · ${result.forecast_hours.length} hourly samples`,
    ));
    appendThreatSummary(section, result);
    appendMetricTable(section, result);
    resultsContent.append(section);
  }
}

function csvCell(value) {
  const text = value == null ? "" : String(value);
  return `"${text.replaceAll('"', '""')}"`;
}

function downloadCsv() {
  const rows = [["record_type", "utc_period", "forecast_hour", "metric", "value"]];
  for (const result of currentResults) {
    for (const [group, metrics] of Object.entries(config.metric_groups)) {
      void group;
      for (const metric of metrics) {
        const average = result.analysis.metrics[metric];
        rows.push(["period_mean", result.label, "", metric, Number.isFinite(average) ? average : ""]);
        for (const hour of result.forecast_hours) {
          const value = result.hourly_metrics[hour][metric];
          rows.push(["hourly", result.label, hour, metric, Number.isFinite(value) ? value : ""]);
        }
      }
    }
    for (const [category, score] of Object.entries(result.analysis.scores)) {
      rows.push(["threat_score", result.label, "", category, score]);
    }
  }
  const csv = rows.map((row) => row.map(csvCell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = `snowfall-profile-${loadedProfile.model.toLowerCase()}-${loadedProfile.station.toLowerCase()}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

async function loadSelectedProfile() {
  const entry = selectedEntry();
  if (!entry) {
    profileStatus.textContent = "There is no cached profile for this selection.";
    return;
  }
  loadButton.disabled = true;
  profileStatus.textContent = "Loading the selected cached profile and calculating its parameters…";
  checklistContent.textContent = "Calculations are running for the selected profile.";
  resultsContent.replaceChildren();
  downloadButton.hidden = true;
  try {
    const profileUrl = new URL(entry.profile_url, MANIFEST_URL);
    const environmentUrl = new URL("environment.json", MANIFEST_URL);
    const [profile, cachedEnvironment] = await Promise.all([
      fetchJson(profileUrl),
      fetchJson(environmentUrl),
    ]);
    if (!Array.isArray(profile.forecast_hours) || profile.forecast_hours.length === 0) {
      throw new Error("The selected cache entry contains no forecast soundings.");
    }
    periods = buildPeriods(profile);
    if (!periods.length) throw new Error("No valid UTC forecast periods were found.");
    loadedProfile = profile;
    environmental = cachedEnvironment;
    answers = Object.fromEntries(periods.map((period) => [period.key, {}]));

    const calculated = new Map();
    let previousMetrics = null;
    for (const forecast of profile.forecast_hours) {
      const hourly = calculateHourlyMetrics(
        forecast, profile.model, profile.station, forecast.forecast_hour, previousMetrics,
      );
      calculated.set(forecast.forecast_hour, hourly);
      previousMetrics = hourly;
    }
    currentResults = periods.map((period) => {
      const hourlyMetrics = Object.fromEntries(period.forecast_hours.map((hour) => [
        hour, calculated.get(hour),
      ]));
      const values = period.forecast_hours.map((hour) => hourlyMetrics[hour]);
      const periodMetrics = aggregatePeriodMetrics(values);
      const preliminary = {
        ...period,
        key: period.key,
        label: period.label,
        forecast_hours: period.forecast_hours,
        hourly_metrics: hourlyMetrics,
        analysis: {metrics: periodMetrics, findings: {}, scores: {}},
      };
      preliminary.analysis = scorePeriod(
        periodMetrics, {}, period, environmental, config,
      );
      return preliminary;
    });

    renderChecklist();
    renderResults();
    const fallbacks = manifest.refresh_errors?.length
      ? ` ${manifest.refresh_errors.length} station/model feeds were unavailable during the last refresh.`
      : "";
    profileStatus.textContent = `Loaded ${profile.model} ${profile.station}, initialized ${profile.init_time}; ${profile.forecast_hours.length} forecast soundings calculated in this browser. Cache refreshed ${manifest.updated_at}.${fallbacks}`;
    runSummary.textContent = `${profile.model} · ${profile.station} · initialized ${profile.init_time} · source: ${profile.source}`;
    runSummary.hidden = false;
    resultStatus.textContent = `${currentResults.length} UTC periods calculated from the selected cached BUFKIT profile.`;
    downloadButton.hidden = false;
    document.querySelector("#checklist-tab").click();
  } catch (error) {
    loadedProfile = undefined;
    periods = [];
    currentResults = [];
    environmental = undefined;
    profileStatus.textContent = `Unable to load or calculate the selected profile: ${error.message}`;
    checklistContent.textContent = "No checklist is available until a valid profile is loaded.";
    resultStatus.textContent = "No results were produced.";
    resultsContent.replaceChildren();
  } finally {
    loadButton.disabled = false;
  }
}

modelSelect.addEventListener("change", updateStations);
stationSelect.addEventListener("change", () => {
  runSummary.hidden = true;
  clearLoadedResults();
});
loadButton.addEventListener("click", loadSelectedProfile);
downloadButton.addEventListener("click", downloadCsv);

async function initialize() {
  try {
    [manifest, config] = await Promise.all([
      fetchJson(MANIFEST_URL),
      fetchJson(CONFIG_URL),
    ]);
    if (!manifest.profiles?.length) throw new Error("The scheduled BUFKIT cache has no available profiles.");
    fillSelect(modelSelect, [...new Set(manifest.profiles.map((entry) => entry.model))].sort());
    modelSelect.disabled = false;
    stationSelect.disabled = false;
    updateStations();
    profileStatus.textContent = `Profile index ready. Cache refreshed ${manifest.updated_at}. Sounding data loads only after you select a model/location and click “Load profile and calculate.”`;
  } catch (error) {
    profileStatus.textContent = `Unable to load the static profile index or app configuration: ${error.message}. Wait for the scheduled BUFKIT refresh workflow to publish its first cache.`;
    checklistContent.textContent = "Checklist questions will appear after a cached profile has been loaded.";
  }
}

initialize();
