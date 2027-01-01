import {
  MAX_PROFILE_HOURS,
  aggregatePeriodMetrics,
  buildPeriods,
  calculateHourlyMetrics,
} from "./static_calculations.js";
import {scorePeriod, threatLabel} from "./static_analysis.js";

const USE_STATIC_PROFILE_CACHE = window.location.hostname === "robertdhaynes-debug.github.io";
const STATIC_MODEL_CYCLES = {
  GFS: [0, 6, 12, 18],
  RAP: [3, 9, 15, 21],
  HRRR: [0, 6, 12, 18],
  RRFS: [0, 6, 12, 18],
};
const apiUrl = (path) => new URL(path, window.location.origin);
const cacheUrl = (path) => new URL(`./data/bufkit/${path}`, import.meta.url);
const checklistQuestions = JSON.parse(
  document.querySelector("#checklist-questions").textContent,
);
const modelSelect = document.querySelector("#model");
const cycleSelect = document.querySelector("#cycle");
const cycleField = document.querySelector("#cycle-field");
const profileSourceNotice = document.querySelector("#profile-source-notice");
const stationSelect = document.querySelector("#station");
const loadButton = document.querySelector("#load-button");
const saveChecklistButton = document.querySelector("#save-checklist-button");
const checklistSaveStatus = document.querySelector("#checklist-save-status");
const profileStatus = document.querySelector("#profile-status");
const runSummary = document.querySelector("#run-summary");
const soundingReport = document.querySelector("#sounding-report");
const soundingContent = document.querySelector("#sounding-content");
const checklistContent = document.querySelector("#checklist-content");
const resultStatus = document.querySelector("#result-status");
const resultsContent = document.querySelector("#results-content");
const downloadButton = document.querySelector("#download-button");

let config;
let loadedProfile;
let periods = [];
let currentResults = [];
let environmental;
let answers = {};
let savedChecklistAnswers;
let profileLoading = false;

document.querySelectorAll('[role="tab"]').forEach((tab) => {
  tab.addEventListener("click", () => activateTab(tab));
});

function activateTab(tab) {
  document.querySelectorAll('[role="tab"]').forEach((item) => {
    const selected = item === tab;
    item.setAttribute("aria-selected", String(selected));
    document.getElementById(item.getAttribute("aria-controls")).hidden = !selected;
  });
}

function updateLoadButtonState() {
  loadButton.disabled = profileLoading
    || !modelSelect.value
    || !stationSelect.value
    || !savedChecklistAnswers;
}

async function fetchJson(url) {
  const response = await fetch(url, {cache: "no-store"});
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new Error(payload?.detail || `Request failed (${response.status}): ${url}`);
  }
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

function emptyChecklistPeriods() {
  return Array.from({length: 10}, (_, index) => {
    const startHour = index * 6;
    return {
      key: `FH${String(startHour).padStart(2, "0")}`,
      label: `Hr ${startHour}-${startHour + 6}`,
      forecast_hours: [],
    };
  });
}

function updateStations() {
  const availableStations = config?.profiles
    ? new Set(config.profiles
      .filter((profile) => profile.model === modelSelect.value)
      .map((profile) => profile.station))
    : null;
  const configuredStations = config?.stations || [];
  const stations = configuredStations.includes("KBTV")
    ? ["KBTV", ...configuredStations.filter((station) => station !== "KBTV")]
    : configuredStations;
  fillSelect(
    stationSelect,
    availableStations ? stations.filter((station) => availableStations.has(station)) : stations,
  );
  updateLoadButtonState();
  if (!USE_STATIC_PROFILE_CACHE) updateCycles();
  runSummary.hidden = true;
  clearLoadedResults();
}

function updateCycles() {
  const cycles = config?.models?.[modelSelect.value]?.cycles || [];
  fillSelect(cycleSelect, cycles.map((cycle) => `${String(cycle).padStart(2, "0")}Z`));
  cycleSelect.disabled = cycles.length === 0;
}

function clearLoadedResults() {
  if (!loadedProfile) return;
  loadedProfile = undefined;
  periods = emptyChecklistPeriods();
  currentResults = [];
  environmental = undefined;
  checklistSaveStatus.textContent = savedChecklistAnswers
    ? "Checklist answers are preserved for this page session and will be applied to the next profile."
    : "Checklist answers are preserved. Save them to apply them to the next profile.";
  updateLoadButtonState();
  renderChecklist();
  soundingContent.replaceChildren();
  soundingReport.hidden = true;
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
  const wrap = makeElement("div", undefined, "checklist-wrap");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Checklist questions by forecast period");
  wrap.tabIndex = 0;
  const table = makeElement("table", undefined, "checklist-table");
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  const questionHeader = makeElement("th", "Checklist statement");
  questionHeader.scope = "col";
  headerRow.append(questionHeader);
  for (const period of periods) {
    const header = makeElement("th", period.label.split(" (")[0]);
    header.scope = "col";
    header.title = period.label;
    headerRow.append(header);
  }
  head.append(headerRow);
  table.append(head);
  const body = document.createElement("tbody");
  for (const [index, question] of Object.keys(config.questions).entries()) {
    const row = document.createElement("tr");
    const label = makeElement("th", question);
    label.scope = "row";
    row.append(label);
    for (const period of periods) {
      const cell = document.createElement("td");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.id = `answer-${period.key}-${index}`;
      checkbox.checked = Boolean(answers[period.key]?.[question]);
      checkbox.setAttribute("aria-label", `${question}: ${period.label}`);
      checkbox.addEventListener("change", () => {
        answers[period.key][question] = checkbox.checked;
        if (savedChecklistAnswers) {
          savedChecklistAnswers = undefined;
          checklistSaveStatus.textContent = "Checklist edited. Save it again before loading the profile.";
          updateLoadButtonState();
        }
        renderResults();
      });
      cell.append(checkbox);
      row.append(cell);
    }
    body.append(row);
  }
  table.append(body);
  wrap.append(table);
  checklistContent.append(wrap);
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

function appendMetricTable(parent, results) {
  const wrap = makeElement("div", undefined, "table-wrap");
  const table = makeElement("table", undefined, "sounding-table");
  const head = document.createElement("thead");
  const header = document.createElement("tr");
  header.append(makeElement("th", "Sounding parameter"));
  for (const result of results) {
    const periodHeader = makeElement("th", result.label.split(" (")[0]);
    periodHeader.title = `Valid ${result.valid_start} through ${result.valid_end}`;
    header.append(periodHeader);
  }
  head.append(header);
  table.append(head);
  const body = document.createElement("tbody");
  for (const [group, metricNames] of Object.entries(config.metric_groups)) {
    if (group === "Orographic and Lake Context") continue;
    const groupRow = document.createElement("tr");
    groupRow.className = "group";
    const groupHead = makeElement("th", group);
    groupHead.colSpan = results.length + 1;
    groupRow.append(groupHead);
    body.append(groupRow);
    for (const name of metricNames) {
      const row = document.createElement("tr");
      row.append(makeElement("td", name));
      for (const result of results) {
        row.append(makeElement("td", formatNumber(result.analysis.metrics[name])));
      }
      body.append(row);
    }
  }
  table.append(body);
  wrap.append(table);
  parent.append(wrap);
}

function renderSoundingReport() {
  soundingContent.replaceChildren();
  if (!currentResults.length) {
    soundingReport.hidden = true;
    return;
  }
  appendMetricTable(soundingContent, currentResults);
  soundingReport.hidden = false;
}

function renderResults() {
  resultsContent.replaceChildren();
  if (!currentResults.length) return;
  for (const result of currentResults) {
    result.analysis = scorePeriod(
      result.analysis.metrics,
      answers[result.key] || {},
      result,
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
  if (!savedChecklistAnswers) {
    profileStatus.textContent = "Save the checklist before loading a sounding profile.";
    activateTab(document.querySelector("#checklist-tab"));
    return;
  }
  profileLoading = true;
  updateLoadButtonState();
  profileStatus.textContent = "Finding a complete run and fetching its hourly soundings…";
  checklistContent.textContent = "Calculations are running for the selected profile.";
  resultsContent.replaceChildren();
  soundingContent.replaceChildren();
  soundingReport.hidden = true;
  downloadButton.hidden = true;
  try {
    let cacheEntry;
    let response;
    if (USE_STATIC_PROFILE_CACHE) {
      cacheEntry = config.profiles.find(
        (profile) => profile.model === modelSelect.value
          && profile.station === stationSelect.value,
      );
      if (!cacheEntry) {
        throw new Error(`No cached profile is available for ${modelSelect.value} ${stationSelect.value}.`);
      }
      response = {
        profile: await fetchJson(cacheUrl(cacheEntry.profile_url)),
        environmental: config.environmental,
      };
    } else {
      const profileUrl = apiUrl("/api/model/profile");
      profileUrl.searchParams.set("model", modelSelect.value);
      profileUrl.searchParams.set("cycle", cycleSelect.value.slice(0, 2));
      profileUrl.searchParams.set("station", stationSelect.value);
      response = await fetchJson(profileUrl);
    }
    const profile = response.profile;
    if (!Array.isArray(profile.forecast_hours) || profile.forecast_hours.length === 0) {
      throw new Error("The selected profile contains no forecast soundings.");
    }
    profile.forecast_hours = profile.forecast_hours.flatMap((forecast) => {
      const forecastHour = Number(forecast.forecast_hour);
      if (
        !Number.isInteger(forecastHour)
        || forecastHour < 0
        || forecastHour >= MAX_PROFILE_HOURS
        || Number.isNaN(new Date(forecast.valid_time).getTime())
      ) return [];
      return [{...forecast, forecast_hour: forecastHour}];
    });
    const availableHours = new Set(
      profile.forecast_hours.map((forecast) => Number(forecast.forecast_hour)),
    );
    const missingHours = Array.from(
      {length: MAX_PROFILE_HOURS},
      (_, hour) => hour,
    ).filter((hour) => !availableHours.has(hour));
    if (
      profile.forecast_hours.length !== MAX_PROFILE_HOURS
      || missingHours.length
    ) {
      throw new Error(
        `The selected run must contain exactly one valid sounding for each forecast hour FH00–FH47. Missing hours: ${missingHours.join(", ") || "none"}.`,
      );
    }
    const previousAnswers = savedChecklistAnswers;
    periods = buildPeriods(profile);
    if (
      periods.length !== MAX_PROFILE_HOURS / 6
      || periods.some((period) => period.forecast_hours.length !== 6)
    ) {
      throw new Error("The selected run could not be grouped into eight complete six-hour periods.");
    }
    loadedProfile = profile;
    environmental = response.environmental;
    answers = Object.fromEntries(periods.map((period) => [
      period.key, previousAnswers[period.key] || {},
    ]));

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
    renderSoundingReport();
    if (USE_STATIC_PROFILE_CACHE) {
      const refreshedAt = new Date(cacheEntry.updated_at).toLocaleString();
      const staleNotice = cacheEntry.stale
        ? " The latest refresh failed, so this is an older cached profile."
        : "";
      profileStatus.textContent = `Loaded cached ${profile.model} ${profile.station}, initialized ${profile.init_time}; cache refreshed ${refreshedAt}.${staleNotice}`;
    } else {
      const runNote = profile.fell_back
        ? ` The requested ${String(profile.requested_cycle).padStart(2, "0")}Z run was unavailable; using the latest complete run.`
        : "";
      profileStatus.textContent = `Loaded ${profile.model} ${profile.station}, initialized ${profile.init_time}; 48 forecast-hour soundings through FH47 calculated in eight six-hour periods.${runNote}`;
    }
    runSummary.textContent = `${profile.model} · ${profile.station} · initialized ${profile.init_time} · source: ${profile.source}`;
    runSummary.hidden = false;
    resultStatus.textContent = `${currentResults.length} forecast-hour periods calculated from the selected profile.`;
    downloadButton.hidden = false;
    document.querySelector("#model-tab").click();
    soundingReport.scrollIntoView({behavior: "smooth", block: "start"});
  } catch (error) {
    loadedProfile = undefined;
    periods = emptyChecklistPeriods();
    currentResults = [];
    environmental = undefined;
    soundingContent.replaceChildren();
    soundingReport.hidden = true;
    answers = Object.fromEntries(periods.map((period) => [
      period.key, answers[period.key] || {},
    ]));
    renderChecklist();
    profileStatus.textContent = `Unable to load or calculate the selected profile: ${error.message}`;
    resultStatus.textContent = "No results were produced.";
    resultsContent.replaceChildren();
    runSummary.hidden = true;
    document.querySelector("#model-tab").click();
  } finally {
    profileLoading = false;
    updateLoadButtonState();
  }
}

modelSelect.addEventListener("change", updateStations);
cycleSelect.addEventListener("change", () => {
  runSummary.hidden = true;
  clearLoadedResults();
});
stationSelect.addEventListener("change", () => {
  runSummary.hidden = true;
  clearLoadedResults();
});
saveChecklistButton.addEventListener("click", saveChecklistAndContinue);
document.querySelectorAll(".save-checklist-button").forEach((button) => {
  button.addEventListener("click", saveChecklistAndContinue);
});
loadButton.addEventListener("click", loadSelectedProfile);
downloadButton.addEventListener("click", downloadCsv);

function saveChecklistAndContinue() {
  savedChecklistAnswers = Object.fromEntries(Object.entries(answers).map(
    ([periodKey, periodAnswers]) => [periodKey, {...periodAnswers}],
  ));
  checklistSaveStatus.textContent = "Checklist saved for this run in the current page session. Choose a model sounding to continue.";
  updateLoadButtonState();
  activateTab(document.querySelector("#model-tab"));
  if (!modelSelect.disabled) modelSelect.focus();
}

async function initialize() {
  config = {
    categories: [],
    questions: Object.fromEntries(checklistQuestions.map((question) => [question, []])),
  };
  periods = emptyChecklistPeriods();
  answers = Object.fromEntries(periods.map((period) => [period.key, {}]));
  renderChecklist();
  cycleField.hidden = USE_STATIC_PROFILE_CACHE;
  profileSourceNotice.textContent = USE_STATIC_PROFILE_CACHE
    ? "GitHub Pages loads the latest cached complete run from an allowed model cycle. Profile data is cached; results are decision support, not a forecast or warning."
    : "Choose a model, initialization cycle, and location. Only complete runs with at least 48 forecast hours are available; results are decision support, not a forecast or warning.";

  try {
    const options = await fetchJson(
      USE_STATIC_PROFILE_CACHE
        ? cacheUrl("manifest.json")
        : apiUrl("/api/model/options"),
    );
    const availableModels = USE_STATIC_PROFILE_CACHE
      ? options.models || []
      : Object.keys(options.models || {});
    if (!availableModels.length || !options.stations?.length) {
      throw new Error("No model or station options are available.");
    }
    const eligibleProfiles = USE_STATIC_PROFILE_CACHE
      ? (options.profiles || []).filter((profile) => {
        const initTime = new Date(profile.init_time);
        const allowedCycles = options.model_cycles?.[profile.model]
          || STATIC_MODEL_CYCLES[profile.model]
          || [];
        return Number(profile.forecast_hours) >= MAX_PROFILE_HOURS
          && !Number.isNaN(initTime.getTime())
          && allowedCycles.includes(initTime.getUTCHours());
      })
      : options.profiles;
    const eligibleModels = new Set(eligibleProfiles?.map((profile) => profile.model) || []);
    const cachedModels = USE_STATIC_PROFILE_CACHE
      ? availableModels.filter((model) => eligibleModels.has(model))
      : availableModels;
    if (!cachedModels.length) {
      throw new Error("No complete profile cache is available for an allowed model cycle. Run the Refresh model-profile cache workflow in GitHub Actions.");
    }
    config = {...config, ...options, profiles: eligibleProfiles};
    fillSelect(modelSelect, cachedModels);
    modelSelect.disabled = false;
    stationSelect.disabled = false;
    updateStations();
    if (USE_STATIC_PROFILE_CACHE) {
      const refreshedAt = new Date(options.generated_at).toLocaleString();
      const staleCount = eligibleProfiles.filter((profile) => profile.stale).length;
      const staleNotice = staleCount
        ? ` ${staleCount} profile(s) could not be refreshed and may be stale.`
        : "";
      profileStatus.textContent = `Cached model profiles refreshed ${refreshedAt}. Select a model/location and click “Load profile and calculate.”${staleNotice}`;
    } else {
      profileStatus.textContent = "Options ready. Save the checklist, select a model, cycle, and location, then load the profile to display its sounding parameters.";
    }
  } catch (error) {
    profileStatus.textContent = `Unable to load model options: ${error.message}`;
  }
}

initialize();
