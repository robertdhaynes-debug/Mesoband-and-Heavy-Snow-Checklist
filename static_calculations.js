const FEET_PER_METER = 3.280839895;
const KNOTS_PER_MPS = 1.943844492;
const G = 9.80665;
const RD = 287.05;
const CP = 1004;
const EPSILON = 0.622;
const LATENT_HEAT = 2.5e6;

export const MAX_PROFILE_HOURS = 48;

const number = (value) => (
  typeof value === "number" && Number.isFinite(value) ? value : Number.NaN
);
const mean = (values) => {
  const valid = values.filter(Number.isFinite);
  return valid.length ? valid.reduce((sum, value) => sum + value, 0) / valid.length : Number.NaN;
};
const cToF = (value) => value * 9 / 5 + 32;
const saturationVaporPressure = (temperatureC) => {
  if (!Number.isFinite(temperatureC) || temperatureC <= -243.5) return Number.NaN;
  return 6.112 * Math.exp(17.67 * temperatureC / (temperatureC + 243.5));
};
const mixingRatio = (pressureHpa, dewpointC) => {
  if (!Number.isFinite(pressureHpa) || pressureHpa <= 0) return Number.NaN;
  const vaporPressure = saturationVaporPressure(dewpointC);
  if (!Number.isFinite(vaporPressure) || vaporPressure < 0 || vaporPressure >= pressureHpa) {
    return Number.NaN;
  }
  return EPSILON * vaporPressure / (pressureHpa - vaporPressure);
};
const virtualTemperature = (temperatureK, mixingRatioKgKg) => (
  temperatureK * (1 + mixingRatioKgKg / EPSILON) / (1 + mixingRatioKgKg)
);

function interpolateLogPressure(target, pressure, values, extrapolate1000 = false) {
  if (!Number.isFinite(target)) return Number.NaN;
  for (let index = 0; index < pressure.length - 1; index += 1) {
    const first = pressure[index];
    const second = pressure[index + 1];
    if ((first >= target && target >= second) || (second >= target && target >= first)) {
      const fraction = (Math.log(target) - Math.log(first)) / (Math.log(second) - Math.log(first));
      return values[index] + fraction * (values[index + 1] - values[index]);
    }
  }
  if (extrapolate1000 && target === 1000 && target > Math.max(...pressure)) {
    const fraction = (Math.log(target) - Math.log(pressure[0]))
      / (Math.log(pressure[1]) - Math.log(pressure[0]));
    return values[0] + fraction * (values[1] - values[0]);
  }
  return Number.NaN;
}

function interpolateHeight(target, heights, values) {
  if (target < heights[0] || target > heights.at(-1)) return Number.NaN;
  for (let index = 0; index < heights.length - 1; index += 1) {
    if (heights[index] <= target && target <= heights[index + 1]) {
      const fraction = (target - heights[index]) / (heights[index + 1] - heights[index]);
      return values[index] + fraction * (values[index + 1] - values[index]);
    }
  }
  return Number.NaN;
}

function isothermHeightFt(temperatures, heights, surfaceHeight, targetC) {
  const crossings = [];
  for (let index = 0; index < temperatures.length - 1; index += 1) {
    if (temperatures[index] >= targetC && temperatures[index + 1] < targetC) {
      const fraction = (targetC - temperatures[index]) / (temperatures[index + 1] - temperatures[index]);
      crossings.push((heights[index] + fraction * (heights[index + 1] - heights[index]) - surfaceHeight) * FEET_PER_METER);
    }
  }
  return crossings.length ? Math.round(Math.max(...crossings)) : Number.NaN;
}

function freezingLevelHeightFt(temperatures, heights, surfaceHeight) {
  const height = isothermHeightFt(temperatures, heights, surfaceHeight, 0);
  return Number.isFinite(height) && height >= 0 ? height : 0;
}

function wetBulbC(temperatureC, dewpointC, pressureHpa, suppliedWetbulbC) {
  if (Number.isFinite(suppliedWetbulbC)) return suppliedWetbulbC;
  if (![temperatureC, dewpointC, pressureHpa].every(Number.isFinite)) return Number.NaN;
  const actualVaporPressure = saturationVaporPressure(dewpointC);
  let low = Math.min(dewpointC, temperatureC) - 5;
  let high = temperatureC;
  for (let iteration = 0; iteration < 40; iteration += 1) {
    const candidate = (low + high) / 2;
    const gamma = 0.00066 * (1 + 0.00115 * candidate) * pressureHpa;
    const residual = saturationVaporPressure(candidate) - gamma * (temperatureC - candidate) - actualVaporPressure;
    if (residual > 0) high = candidate;
    else low = candidate;
  }
  return (low + high) / 2;
}

function precipitableWaterInches(pressure, dewpoint, mask = () => true) {
  const samples = pressure
    .map((value, index) => ({
      pressure: value,
      dewpoint: dewpoint[index],
      index,
    }))
    .filter((sample) => mask(sample.pressure, sample.index)
      && Number.isFinite(sample.pressure)
      && Number.isFinite(mixingRatio(sample.pressure, sample.dewpoint)))
    .sort((a, b) => b.pressure - a.pressure);
  if (samples.length < 2) return Number.NaN;
  let waterKgM2 = 0;
  for (let index = 0; index < samples.length - 1; index += 1) {
    const lower = samples[index];
    const upper = samples[index + 1];
    const lowerRatio = mixingRatio(lower.pressure, lower.dewpoint);
    const upperRatio = mixingRatio(upper.pressure, upper.dewpoint);
    const pressureDepth = lower.pressure - upper.pressure;
    if (pressureDepth < 0) continue;
    waterKgM2 += (lowerRatio + upperRatio) / 2 * pressureDepth * 100 / G;
  }
  const precipitableWater = waterKgM2 / 25.4;
  return Number.isFinite(precipitableWater) && precipitableWater >= 0
    ? precipitableWater : Number.NaN;
}

function equivalentPotentialTemperatureK(pressureHpa, temperatureC, dewpointC) {
  if (
    !Number.isFinite(pressureHpa)
    || !Number.isFinite(temperatureC)
    || !Number.isFinite(dewpointC)
    || temperatureC <= -273.15
    || dewpointC > temperatureC
  ) return Number.NaN;
  const temperatureK = temperatureC + 273.15;
  const dewpointK = dewpointC + 273.15;
  const vaporPressure = saturationVaporPressure(dewpointC);
  const mixing = mixingRatio(pressureHpa, dewpointC);
  if (!Number.isFinite(mixing) || dewpointK <= 0) return Number.NaN;
  const lclDenominator = 1 / (dewpointK - 56)
    + Math.log(temperatureK / dewpointK) / 800;
  if (!Number.isFinite(lclDenominator) || lclDenominator === 0) return Number.NaN;
  const lclK = 1 / lclDenominator + 56;
  const thetaL = temperatureK
    * (1000 / (pressureHpa - vaporPressure)) ** (0.2854 * (1 - 0.28 * mixing));
  const thetaE = thetaL
    * Math.exp((3376 / lclK - 2.54) * mixing * (1 + 0.81 * mixing));
  return Number.isFinite(thetaE) && thetaE > 0 ? thetaE : Number.NaN;
}

function parcelCAPE(pressure, temperatureC, dewpointC, heightM) {
  const surfacePressure = Math.max(...pressure);
  const candidateIndices = pressure
    .map((value, index) => ({value, index}))
    .filter((sample) => sample.value >= surfacePressure - 300
      && Number.isFinite(temperatureC[sample.index])
      && Number.isFinite(dewpointC[sample.index]));
  const candidates = candidateIndices.map((sample) => ({
    ...sample,
    thetaE: equivalentPotentialTemperatureK(
      pressure[sample.index], temperatureC[sample.index], dewpointC[sample.index],
    ),
  })).filter((sample) => Number.isFinite(sample.thetaE));
  if (!candidates.length) return Number.NaN;
  const source = candidates.reduce(
    (best, sample) => sample.thetaE > best.thetaE ? sample : best,
  );
  const sourceIndex = source.index;
  const sourcePressure = pressure[sourceIndex];
  const sourceTemperatureK = temperatureC[sourceIndex] + 273.15;
  const sourceDewpointK = dewpointC[sourceIndex] + 273.15;
  const lclK = 1 / (1 / (sourceDewpointK - 56)
    + Math.log(sourceTemperatureK / sourceDewpointK) / 800) + 56;
  const lclPressure = sourcePressure * (lclK / sourceTemperatureK) ** (CP / RD);
  let parcelTemperatureK = sourceTemperatureK;
  let previousPressure = sourcePressure;
  let previousHeight = heightM[sourceIndex];
  let cape = 0;
  let previousBuoyancy = Number.NaN;
  let previousParcelMix = mixingRatio(sourcePressure, dewpointC[sourceIndex]);

  for (let index = sourceIndex + 1; index < pressure.length; index += 1) {
    const targetPressure = pressure[index];
    if (!(targetPressure < previousPressure) || !Number.isFinite(temperatureC[index])) continue;
    if (targetPressure >= lclPressure) {
      parcelTemperatureK = sourceTemperatureK * (targetPressure / sourcePressure) ** (RD / CP);
      previousParcelMix = mixingRatio(targetPressure, dewpointC[sourceIndex]);
    } else {
      const startPressure = Math.max(previousPressure, lclPressure);
      const steps = 12;
      const logStart = Math.log(startPressure);
      const logEnd = Math.log(targetPressure);
      let stepTemperatureK = previousPressure >= lclPressure
        ? sourceTemperatureK * (lclPressure / sourcePressure) ** (RD / CP)
        : parcelTemperatureK;
      let stepPressure = startPressure;
      for (let step = 1; step <= steps; step += 1) {
        const nextPressure = Math.exp(logStart + (logEnd - logStart) * step / steps);
        const stepMix = mixingRatio(stepPressure, stepTemperatureK - 273.15);
        const saturation = mixingRatio(nextPressure, stepTemperatureK - 273.15);
        const virtualK = stepTemperatureK * (1 + stepMix / EPSILON) / (1 + stepMix);
        const dz = -RD * virtualK / G * Math.log(nextPressure / stepPressure);
        const latentTerm = LATENT_HEAT * saturation / (RD * stepTemperatureK);
        const numerator = G * (1 + latentTerm);
        const denominator = CP + LATENT_HEAT * latentTerm * EPSILON / stepTemperatureK;
        const moistLapse = numerator / denominator;
        stepTemperatureK -= moistLapse * dz;
        stepPressure = nextPressure;
        previousParcelMix = saturation;
      }
      parcelTemperatureK = stepTemperatureK;
    }

    const envMix = mixingRatio(targetPressure, dewpointC[index]);
    const parcelMix = targetPressure >= lclPressure
      ? previousParcelMix
      : mixingRatio(targetPressure, parcelTemperatureK - 273.15);
    const parcelVirtual = virtualTemperature(parcelTemperatureK, parcelMix);
    const envVirtual = virtualTemperature(temperatureC[index] + 273.15, envMix);
    const buoyancy = G * (parcelVirtual - envVirtual) / envVirtual;
    const layerDepth = heightM[index] - previousHeight;
    if (Number.isFinite(previousBuoyancy) && layerDepth > 0) {
      const positiveMean = Math.max(0, (previousBuoyancy + buoyancy) / 2);
      cape += positiveMean * layerDepth;
    }
    previousBuoyancy = buoyancy;
    previousHeight = heightM[index];
    previousPressure = targetPressure;
  }
  return Math.max(0, cape);
}

export function calculateHourlyMetrics(profile, model = "BUFKIT", station = "unknown", hour = 0, previous = null) {
  const levels = profile.levels;
  if (!Array.isArray(levels) || levels.length < 3) {
    throw new Error(`${model} ${station} FH${hour}: profile contains fewer than three levels.`);
  }
  const usable = levels
    .map((level) => ({
      pressure: number(level.pressure_hpa),
      height: number(level.height_m),
      temperature: number(level.temperature_c),
      dewpoint: number(level.dewpoint_c),
      wetbulb: number(level.wetbulb_c),
      windDirection: number(level.wind_direction_deg),
      windSpeed: number(level.wind_speed_kt),
      omega: number(level.omega_pa_s),
    }))
    .filter((level) => Number.isFinite(level.pressure)
      && Number.isFinite(level.height)
      && Number.isFinite(level.temperature)
      && Number.isFinite(level.dewpoint))
    .sort((a, b) => a.height - b.height);
  if (usable.length < 3) {
    throw new Error(`${model} ${station} FH${hour}: fewer than three valid sounding levels.`);
  }
  const pressure = usable.map((level) => level.pressure);
  const height = usable.map((level) => level.height);
  const temperature = usable.map((level) => level.temperature);
  const dewpoint = usable.map((level) => level.dewpoint);
  const wetbulb = usable.map((level) => wetBulbC(
    level.temperature, level.dewpoint, level.pressure, level.wetbulb,
  ));
  const u = usable.map((level) => -level.windSpeed * Math.sin(level.windDirection * Math.PI / 180) / KNOTS_PER_MPS);
  const v = usable.map((level) => -level.windSpeed * Math.cos(level.windDirection * Math.PI / 180) / KNOTS_PER_MPS);
  const surfaceIndex = pressure.indexOf(Math.max(...pressure));
  const surfacePressure = pressure[surfaceIndex];
  const surfaceHeight = height[surfaceIndex];
  const rh = temperature.map((value, index) => Math.max(0, Math.min(
    100,
    100 * saturationVaporPressure(dewpoint[index]) / saturationVaporPressure(value),
  )));
  const dgzMask = temperature.map((value) => value >= -18 && value <= -12);
  const dgzTop = isothermHeightFt(temperature, height, surfaceHeight, -12);
  const dgzBottom = isothermHeightFt(temperature, height, surfaceHeight, -18);
  const dgzDepth = Number.isFinite(dgzTop) && Number.isFinite(dgzBottom)
    ? Math.abs(dgzTop - dgzBottom) : Number.NaN;
  const dgzOmega = mean(usable.filter((_, index) => dgzMask[index]).map((level) => level.omega));
  const atPressure = (target, values, extrapolate = false) => (
    interpolateLogPressure(target, pressure, values, extrapolate)
  );
  const heights = Object.fromEntries([500, 1000, 700, 850, 925].map((level) => [
    level, atPressure(level, height, level === 1000),
  ]));
  const temps = Object.fromEntries([850, 700, 500].map((level) => [level, atPressure(level, temperature)]));
  const dewpoints = Object.fromEntries([850, 700, 500].map((level) => [level, atPressure(level, dewpoint)]));
  const winds = Object.fromEntries([925, 850, 700, 500].map((level) => {
    const uLevel = atPressure(level, u);
    const vLevel = atPressure(level, v);
    const speed = Number.isFinite(uLevel) && Number.isFinite(vLevel)
      ? Math.hypot(uLevel, vLevel) * KNOTS_PER_MPS : Number.NaN;
    const direction = speed > 0
      ? (Math.atan2(-uLevel, -vLevel) * 180 / Math.PI + 360) % 360 : Number.NaN;
    return [level, {speed, direction}];
  }));
  const metric = {
    "Surface Temperature (degF)": cToF(temperature[surfaceIndex]),
    "Surface Dewpoint (degF)": cToF(dewpoint[surfaceIndex]),
    "Surface Wet-Bulb (degF)": cToF(wetbulb[surfaceIndex]),
    "Surface Wind Direction (deg)": Number.isFinite(u[surfaceIndex]) && Number.isFinite(v[surfaceIndex])
      ? (Math.atan2(-u[surfaceIndex], -v[surfaceIndex]) * 180 / Math.PI + 360) % 360
      : Number.NaN,
    "Surface Wind Speed (kts)": Number.isFinite(u[surfaceIndex]) && Number.isFinite(v[surfaceIndex])
      ? Math.hypot(u[surfaceIndex], v[surfaceIndex]) * KNOTS_PER_MPS : Number.NaN,
    "0°C Isotherm Height (ft AGL)": freezingLevelHeightFt(temperature, height, surfaceHeight),
    "0°C Wet-Bulb Isotherm Height (ft AGL)": freezingLevelHeightFt(wetbulb, height, surfaceHeight),
    "-10°C Isotherm Height (ft AGL)": isothermHeightFt(temperature, height, surfaceHeight, -10),
    "-20°C Isotherm Height (ft AGL)": isothermHeightFt(temperature, height, surfaceHeight, -20),
    "Dendritic Growth Layer Depth (ft)": dgzDepth,
    "500mb Height (ft AGL)": (heights[500] - surfaceHeight) * FEET_PER_METER,
    "1000mb Height (ft AGL)": (heights[1000] - surfaceHeight) * FEET_PER_METER,
    "1000-500mb Thickness (dam)": (heights[500] - heights[1000]) / 10,
    "MUCAPE (full profile) (J/kg)": parcelCAPE(pressure, temperature, dewpoint, height),
    "Precipitable Water (inches)": precipitableWaterInches(pressure, dewpoint, (value) => value >= 300),
    "Layer Sfc to 500mb Mean RH (%)": mean(rh.filter((_, index) => pressure[index] >= 500)),
    "DGZ Layer Mean RH (%)": mean(rh.filter((_, index) => dgzMask[index])),
    "DGZ Layer PWAT (in)": precipitableWaterInches(
      pressure, dewpoint, (value, index) => dgzMask[index],
    ),
    "DGZ Omega": dgzOmega,
    "850mb Dewpoint (degC)": dewpoints[850],
    "850mb Dewpoint Depression (degC)": temps[850] - dewpoints[850],
    "700mb Dewpoint (degC)": dewpoints[700],
    "700mb Dewpoint Depression (degC)": temps[700] - dewpoints[700],
    "500mb Dewpoint (degC)": dewpoints[500],
    "500mb Dewpoint Depression (degC)": temps[500] - dewpoints[500],
    "850mb Temperature (degC)": temps[850],
    "Surface Pressure (mb)": surfacePressure,
  };
  metric["DGZ OPRH (Index)"] = metric["DGZ Omega"]
    * metric["DGZ Layer PWAT (in)"] * metric["DGZ Layer Mean RH (%)"] / 100;
  for (const level of [700, 850, 925]) {
    metric[`${level}mb Height (ft AGL)`] = (heights[level] - surfaceHeight) * FEET_PER_METER;
    metric[`${level}mb Height Change (ft)`] = Number.NaN;
  }
  metric["1000mb Height Change (ft)"] = Number.NaN;
  metric["Surface Temp Change (degF)"] = Number.NaN;
  metric["Surface Pressure Change (mb)"] = Number.NaN;
  for (const level of [925, 850, 700, 500]) {
    metric[`${level}mb Wind Speed (kts)`] = winds[level].speed;
    metric[`${level}mb Wind Direction (deg)`] = winds[level].direction;
  }
  for (const [layer, bottom] of [["700-500mb", 700], ["850-500mb", 850]]) {
    const selected = pressure
      .map((value, index) => ({value, index}))
      .filter(({value}) => value <= bottom && value >= 500);
    const averageU = mean(selected.map(({index}) => u[index]));
    const averageV = mean(selected.map(({index}) => v[index]));
    metric[`Mean Wind Speed (${layer}) (kts)`] = Math.hypot(averageU, averageV) * KNOTS_PER_MPS;
    metric[`Mean Wind Direction (${layer}) (deg)`] = (
      Math.atan2(-averageU, -averageV) * 180 / Math.PI + 360
    ) % 360;
  }
  for (const depthKm of [2, 4, 6]) {
    const targetHeight = surfaceHeight + depthKm * 1000;
    const topU = interpolateHeight(targetHeight, height, u);
    const topV = interpolateHeight(targetHeight, height, v);
    metric[`0-${depthKm}km Bulk Shear (kts)`] = Number.isFinite(topU) && Number.isFinite(topV)
      ? Math.hypot(topU - u[surfaceIndex], topV - v[surfaceIndex]) * KNOTS_PER_MPS
      : Number.NaN;
  }
  for (const [lower, upper] of [[850, 700], [700, 500]]) {
    const layerDepthKm = (heights[upper] - heights[lower]) / 1000;
    metric[`${lower}-${upper}mb Lapse Rate (C/km)`] = layerDepthKm > 0
      ? (temps[lower] - temps[upper]) / layerDepthKm : Number.NaN;
  }
  const temperatureAt3km = interpolateHeight(surfaceHeight + 3000, height, temperature);
  metric["Sfc-3km Lapse Rate (C/km)"] = Number.isFinite(temperatureAt3km)
    ? (temperature[surfaceIndex] - temperatureAt3km) / 3 : Number.NaN;
  for (const [lower, upper] of [[700, 500], [850, 500]]) {
    const lowerDirection = metric[`${lower}mb Wind Direction (deg)`];
    const upperDirection = metric[`${upper}mb Wind Direction (deg)`];
    metric[`Wind Direction Change (${lower}-${upper}mb) (deg)`] = (
      (upperDirection - lowerDirection + 180) % 360 - 180
    );
  }
  if (previous) {
    for (const [currentKey, changeKey] of [
      ["Surface Temperature (degF)", "Surface Temp Change (degF)"],
      ["Surface Pressure (mb)", "Surface Pressure Change (mb)"],
      ["1000mb Height (ft AGL)", "1000mb Height Change (ft)"],
      ["700mb Height (ft AGL)", "700mb Height Change (ft)"],
      ["850mb Height (ft AGL)", "850mb Height Change (ft)"],
      ["925mb Height (ft AGL)", "925mb Height Change (ft)"],
    ]) {
      if (Number.isFinite(previous[currentKey]) && Number.isFinite(metric[currentKey])) {
        metric[changeKey] = metric[currentKey] - previous[currentKey];
      }
    }
  }
  return metric;
}

export function buildPeriods(profile) {
  const init = new Date(profile.init_time);
  if (Number.isNaN(init.getTime())) throw new Error("BUFKIT profile has an invalid initialization time.");
  const groups = new Map();
  for (const forecast of profile.forecast_hours) {
    const forecastHour = Number(forecast.forecast_hour);
    if (
      !Number.isInteger(forecastHour)
      || forecastHour < 0
      || forecastHour >= MAX_PROFILE_HOURS
    ) continue;
    if (Number.isNaN(new Date(forecast.valid_time).getTime())) continue;
    const startHour = Math.floor(forecastHour / 6) * 6;
    if (!groups.has(startHour)) groups.set(startHour, []);
    groups.get(startHour).push(forecast);
  }
  return [...groups.entries()].sort(([left], [right]) => left - right).map(
    ([startHour, forecasts]) => {
      forecasts.sort((left, right) => left.forecast_hour - right.forecast_hour);
      const first = forecasts[0];
      const last = forecasts.at(-1);
      const endHour = startHour + 6;
      const label = `Hr ${startHour}-${endHour} (${forecasts.length}/6 hourly samples)`;
      const periodEnd = new Date(init.getTime() + endHour * 3600000);
      const key = `FH${String(startHour).padStart(2, "0")}`;
      return {
        key,
        label,
        valid_start: first.valid_time,
        valid_end: last.valid_time,
        period_end: periodEnd.toISOString(),
        forecast_hours: forecasts.map((item) => item.forecast_hour),
        forecasts,
      };
    },
  );
}

function normalizeDegrees(degrees) {
  const normalized = (degrees + 360) % 360;
  return normalized > 360 - 1e-10 ? 0 : normalized;
}

function aggregateWindPair(hourlyMetrics, speedKey, directionKey) {
  let east = 0;
  let north = 0;
  let count = 0;
  for (const metrics of hourlyMetrics) {
    const speed = metrics[speedKey];
    const direction = metrics[directionKey];
    if (!Number.isFinite(speed) || speed < 0) continue;
    if (speed === 0) {
      count += 1;
      continue;
    }
    if (!Number.isFinite(direction)) continue;
    east += -speed * Math.sin(direction * Math.PI / 180);
    north += -speed * Math.cos(direction * Math.PI / 180);
    count += 1;
  }
  if (!count) return {speed: Number.NaN, direction: Number.NaN};
  const meanEast = east / count;
  const meanNorth = north / count;
  const speed = Math.hypot(meanEast, meanNorth);
  const direction = speed > 1e-10
    ? normalizeDegrees(Math.atan2(-meanEast, -meanNorth) * 180 / Math.PI)
    : Number.NaN;
  return {speed, direction};
}

function averageMetricValues(key, values) {
  let validValues = values;
  if (
    key.includes("Height (ft AGL)")
    || key.includes("Isotherm Height (ft AGL)")
    || key.includes("Depth (ft)")
    || key.includes("Bulk Shear (kts)")
    || key.includes("Wind Speed") && key.endsWith("(kts)")
    || key.includes("Precipitable Water")
    || key.includes("Layer PWAT")
    || key.includes("MUCAPE")
    || key.includes("Thickness")
    || key.includes("Dewpoint Depression")
  ) {
    validValues = validValues.filter((value) => value >= 0);
  }
  if (key.includes("RH (%)")) {
    validValues = validValues.filter((value) => value >= 0 && value <= 100);
  }
  return mean(validValues);
}

export function aggregatePeriodMetrics(hourlyMetrics) {
  const keys = new Set(hourlyMetrics.flatMap((metrics) => Object.keys(metrics)));
  const output = {};
  for (const directionKey of keys) {
    if (
      !directionKey.includes("Wind Direction")
      || directionKey.includes("Change")
      || !directionKey.endsWith("(deg)")
    ) continue;
    const speedKey = directionKey
      .replace("Wind Direction", "Wind Speed")
      .replace("(deg)", "(kts)");
    if (!keys.has(speedKey)) continue;
    const wind = aggregateWindPair(hourlyMetrics, speedKey, directionKey);
    output[speedKey] = wind.speed;
    output[directionKey] = wind.direction;
  }
  for (const key of keys) {
    if (Object.hasOwn(output, key)) continue;
    const values = hourlyMetrics
      .map((metrics) => metrics[key])
      .filter(Number.isFinite);
    output[key] = averageMetricValues(key, values);
  }
  return output;
}
