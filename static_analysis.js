const finite = Number.isFinite;

function add(findings, categories, side, statement, weight = 1) {
  for (const category of categories) {
    findings[category][side].push({statement, weight});
  }
}

function fmt(value, digits = 1) {
  return finite(value) ? value.toFixed(digits) : "unavailable";
}

export function scorePeriod(metrics, answers, period, environmental, config) {
  const scoredMetrics = {...metrics};
  const froudeRecords = environmental?.froude?.records || [];
  const start = Date.parse(period.valid_start);
  const end = Date.parse(period.period_end);
  const matchedFroude = froudeRecords.filter((record) => {
    const time = Date.parse(record.valid_time);
    return finite(record.froude) && time >= start && time < end;
  }).map((record) => record.froude);
  const lakes = environmental?.lakes || [];
  const champlain = lakes.find((lake) => lake.available && lake.name.includes("Champlain"));
  const ontario = lakes.find((lake) => lake.available && lake.name.includes("Ontario"));
  const froudeMean = matchedFroude.length
    ? matchedFroude.reduce((sum, value) => sum + value, 0) / matchedFroude.length
    : Number.NaN;
  scoredMetrics["Froude Number (mean)"] = froudeMean;
  scoredMetrics["Froude Number (maximum)"] = matchedFroude.length ? Math.max(...matchedFroude) : Number.NaN;
  scoredMetrics["Froude Number (minimum)"] = matchedFroude.length ? Math.min(...matchedFroude) : Number.NaN;
  scoredMetrics["Lake Champlain Temperature (degC)"] = finite(champlain?.temperature_c)
    ? champlain.temperature_c : Number.NaN;
  scoredMetrics["Lake Ontario Surface Temperature (degC)"] = finite(ontario?.temperature_c)
    ? ontario.temperature_c : Number.NaN;
  const lakeDelta = scoredMetrics["Lake Champlain Temperature (degC)"]
    - scoredMetrics["850mb Temperature (degC)"];
  scoredMetrics["Lake-850mb Delta T (degC)"] = lakeDelta;

  const findings = Object.fromEntries(config.categories.map((category) => [
    category, {pros: [], cons: []},
  ]));
  const all = config.categories;
  const temp = scoredMetrics["Surface Temperature (degF)"];
  if (temp < 32) {
    add(findings, ["General Snow", "High Snow-to-Liquid Ratio", "Mixed Precipitation"], "pros", `${fmt(temp)}°F supports wintry precipitation`, 0.5);
  } else if (temp < 36) {
    add(findings, ["General Snow", "Low Snow-to-Liquid Ratio"], "pros", `${fmt(temp)}°F may favor wet snow`, 0.5);
    add(findings, ["Snow Squall"], "pros", `${fmt(temp)}°F may favor flash-freeze concerns`);
    add(findings, ["Mixed Precipitation", "High Snow-to-Liquid Ratio", "Lake Effect Snow"], "cons", `${fmt(temp)}°F is marginal for these threats`, 0.5);
  } else {
    add(findings, all, "cons", `Surface temperature of ${fmt(temp)}°F is unfavorable for snow`);
  }

  const wetBulb = scoredMetrics["Surface Wet-Bulb (degF)"];
  if (wetBulb <= 32) {
    add(findings, ["General Snow"], "pros", `Surface wet-bulb temperature is ${fmt(wetBulb)}°F`);
  } else if (wetBulb < 35) {
    add(findings, ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"], "pros", `Surface wet-bulb temperature is ${fmt(wetBulb)}°F`);
  } else {
    add(findings, all, "cons", `Warm surface wet-bulb temperature of ${fmt(wetBulb)}°F`);
  }

  const dgzRh = scoredMetrics["DGZ Layer Mean RH (%)"];
  if (finite(dgzRh)) {
    if (dgzRh > 90) {
      add(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio", "Lake Effect Snow"], "pros", `DGZ mean RH is ${fmt(dgzRh, 0)}%`, 3);
    } else if (dgzRh > 70) {
      add(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow"], "pros", `DGZ mean RH is ${fmt(dgzRh, 0)}%`);
    } else {
      add(findings, ["General Snow", "Heavy Snowfall", "Upslope Snow", "Snow Squall"], "cons", `DGZ mean RH is low at ${fmt(dgzRh, 0)}%`);
    }
  }

  const omega = scoredMetrics["DGZ Omega"];
  if (finite(omega)) {
    if (omega <= -2) {
      add(findings, ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow", "High Snow-to-Liquid Ratio"], "pros", `Strong ascent in the DGZ (omega ${fmt(omega)} Pa/s)`, 3);
      add(findings, ["General Snow", "Upslope Snow"], "pros", `Ascent in the DGZ (omega ${fmt(omega)} Pa/s)`);
    } else if (omega < 0.1) {
      add(findings, ["General Snow", "Upslope Snow"], "pros", `Modest ascent in the DGZ (omega ${fmt(omega)} Pa/s)`, 2);
    } else {
      add(findings, ["Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"], "cons", `Downward motion in the DGZ (omega ${fmt(omega)} Pa/s)`, 3);
    }
  }

  const dgzDepth = scoredMetrics["Dendritic Growth Layer Depth (ft)"];
  if (finite(dgzDepth)) {
    if (dgzDepth > 2500) {
      add(findings, ["Heavy Snowfall", "High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Lake Effect Snow"], "pros", `DGZ is deep (${fmt(dgzDepth, 0)} ft)`, 2);
    } else if (dgzDepth > 0 && dgzDepth <= 800) {
      add(findings, ["Heavy Snowfall", "High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", `DGZ is shallow (${fmt(dgzDepth, 0)} ft)`);
    }
  }

  const thickness = scoredMetrics["1000-500mb Thickness (dam)"];
  if (thickness <= 539) {
    add(findings, ["General Snow", "High Snow-to-Liquid Ratio", "Upslope Snow"], "pros", `1000-500 mb thickness is ${fmt(thickness)} dam`);
  } else if (thickness <= 545) {
    add(findings, ["Mixed Precipitation", "Low Snow-to-Liquid Ratio"], "pros", `1000-500 mb thickness is ${fmt(thickness)} dam`);
    add(findings, ["General Snow", "High Snow-to-Liquid Ratio"], "cons", `1000-500 mb thickness is ${fmt(thickness)} dam`);
  } else if (finite(thickness)) {
    add(findings, all, "cons", `1000-500 mb thickness is ${fmt(thickness)} dam`, 2);
  }

  for (const level of [850, 925]) {
    const speed = scoredMetrics[`${level}mb Wind Speed (kts)`];
    const direction = scoredMetrics[`${level}mb Wind Direction (deg)`];
    if (direction >= 280 || direction <= 50) {
      if (speed >= (level === 850 ? 15 : 10)) {
        add(findings, ["Upslope Snow"], "pros", `${level} mb wind is ${fmt(direction, 0)}° at ${fmt(speed, 0)} kt`);
      } else if (finite(speed)) {
        add(findings, ["Upslope Snow"], "cons", `${level} mb upslope wind is weak (${fmt(speed, 0)} kt)`);
      }
    } else if (direction >= 240 && direction < 280 && finite(speed)) {
      add(findings, ["Snow Squall", "Lake Effect Snow"], speed > 20 ? "pros" : "cons", `${level} mb wind is ${fmt(direction, 0)}° at ${fmt(speed, 0)} kt`);
    }
  }

  const cape = scoredMetrics["MUCAPE (full profile) (J/kg)"];
  if (cape > 100) {
    add(findings, ["Snow Squall"], "pros", `MUCAPE is ${fmt(cape, 0)} J/kg`, 3);
    add(findings, ["Heavy Snowfall"], "pros", `MUCAPE is ${fmt(cape, 0)} J/kg`);
    add(findings, ["Lake Effect Snow"], "pros", `MUCAPE is ${fmt(cape, 0)} J/kg`, 2);
  } else if (finite(cape) && cape < 10) {
    add(findings, ["Snow Squall"], "cons", `MUCAPE is low at ${fmt(cape, 0)} J/kg`, 2);
  }

  const dewpoint = scoredMetrics["Surface Dewpoint (degF)"];
  if (finite(dewpoint)) {
    if (dewpoint > 35) {
      add(findings, all, "cons", `Very warm surface dewpoint of ${fmt(dewpoint)}°F`);
    } else if (dewpoint > 32) {
      add(findings, ["General Snow", "Mixed Precipitation", "High Snow-to-Liquid Ratio", "Lake Effect Snow"], "cons", `Warm surface dewpoint of ${fmt(dewpoint)}°F`, 0.5);
    } else if (dewpoint < 32) {
      add(findings, ["General Snow", "Mixed Precipitation"], "cons", `Cool surface dewpoint of ${fmt(dewpoint)}°F`, 0.5);
      if (temp >= 34) add(findings, ["Snow Squall", "Low Snow-to-Liquid Ratio"], "pros", `Surface temperature/dewpoint are ${fmt(temp)}/${fmt(dewpoint)}°F`, 0.5);
    }
  }

  const surfaceTempChange = scoredMetrics["Surface Temp Change (degF)"];
  if (finite(surfaceTempChange)) {
    if (temp >= 34 && surfaceTempChange < -10) {
      add(findings, ["Snow Squall", "Lake Effect Snow"], "pros", `Rapid surface cooling of ${fmt(surfaceTempChange)}°F`, 2);
    } else if (temp >= 32 && surfaceTempChange < -5) {
      add(findings, ["Snow Squall", "Mixed Precipitation"], "pros", `Surface temperature change is ${fmt(surfaceTempChange)}°F`);
    } else if (temp >= 29 && surfaceTempChange > 3) {
      add(findings, ["Mixed Precipitation", "Lake Effect Snow"], "pros", `Surface warming of ${fmt(surfaceTempChange)}°F may change precipitation type`);
    }
  }

  const surfacePressureChange = scoredMetrics["Surface Pressure Change (mb)"];
  const surfaceLapse = scoredMetrics["Sfc-3km Lapse Rate (C/km)"];
  if (finite(surfacePressureChange) && finite(surfaceLapse)) {
    if (surfacePressureChange <= -3 && temp >= 32 && surfaceLapse >= 7) {
      add(findings, ["Snow Squall"], "pros", "Falling pressure, above-freezing temperatures, and steep low-level lapse rates", 2);
    } else if (surfacePressureChange >= 5 && finite(surfaceTempChange) && surfaceTempChange < -5) {
      add(findings, ["Snow Squall"], "pros", "Rising pressure and rapid cooling may indicate a squall passage");
    } else if (surfacePressureChange <= -3 && temp < 32 && surfaceLapse >= 7) {
      add(findings, ["Snow Squall"], "pros", "Steep low-level lapse rates and falling pressure support squall potential");
    }
  }

  const wetBulbZero = scoredMetrics["0°C Wet-Bulb Isotherm Height (ft AGL)"];
  if (finite(wetBulbZero)) {
    if (wetBulbZero < 100) {
      add(findings, ["General Snow"], "pros", `0°C wet-bulb level is ${fmt(wetBulbZero, 0)} ft AGL`);
    } else if (wetBulbZero <= 800) {
      add(findings, ["General Snow", "Low Snow-to-Liquid Ratio"], "pros", `Marginal 0°C wet-bulb level at ${fmt(wetBulbZero, 0)} ft AGL`);
      add(findings, ["High Snow-to-Liquid Ratio", "Lake Effect Snow"], "cons", `Marginal 0°C wet-bulb level at ${fmt(wetBulbZero, 0)} ft AGL`, 0.5);
    } else {
      add(findings, all, "cons", `Elevated 0°C wet-bulb level at ${fmt(wetBulbZero, 0)} ft AGL`);
    }
  }

  const midlevelWind = scoredMetrics["Mean Wind Speed (700-500mb) (kts)"];
  if (finite(midlevelWind)) {
    if (midlevelWind < 20) {
      add(findings, ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"], "pros", `700–500-mb mean wind speed is ${fmt(midlevelWind, 0)} kt`);
      add(findings, ["Snow Squall"], "cons", "Weak 700–500-mb flow may limit squall support");
    } else if (midlevelWind > 40) {
      add(findings, ["High Snow-to-Liquid Ratio"], "cons", `Strong 700–500-mb flow (${fmt(midlevelWind, 0)} kt) may limit dendrite growth`);
      add(findings, ["Low Snow-to-Liquid Ratio"], "pros", `Strong 700–500-mb flow (${fmt(midlevelWind, 0)} kt)`);
    }
  }

  const lapse850700 = scoredMetrics["850-700mb Lapse Rate (C/km)"];
  if (finite(lapse850700)) {
    if (lapse850700 >= 7) {
      add(findings, ["Upslope Snow", "Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", `850–700-mb lapse rate is ${fmt(lapse850700)}°C/km`);
      add(findings, ["Snow Squall", "Lake Effect Snow"], "pros", `850–700-mb lapse rate is ${fmt(lapse850700)}°C/km`, 2);
    } else if (lapse850700 < 3) {
      add(findings, ["Upslope Snow"], "cons", `850–700-mb lapse rate is ${fmt(lapse850700)}°C/km`, 2);
      add(findings, ["Heavy Snowfall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "Snow Squall", "Lake Effect Snow"], "cons", `850–700-mb lapse rate is ${fmt(lapse850700)}°C/km`);
    }
  }

  const lapse700500 = scoredMetrics["700-500mb Lapse Rate (C/km)"];
  if (finite(lapse700500)) {
    if (lapse700500 >= 7) {
      add(findings, ["Heavy Snowfall", "General Snow"], "pros", `700–500-mb lapse rate is ${fmt(lapse700500)}°C/km`);
      add(findings, ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", `700–500-mb lapse rate is ${fmt(lapse700500)}°C/km`, 2);
    } else if (lapse700500 < 4) {
      add(findings, ["Heavy Snowfall"], "cons", `700–500-mb lapse rate is ${fmt(lapse700500)}°C/km`);
    }
  }

  if (finite(surfaceLapse)) {
    if (surfaceLapse >= 7.5) {
      add(findings, ["Snow Squall", "Upslope Snow", "Heavy Snowfall", "Lake Effect Snow"], "pros", `Surface–3-km lapse rate is ${fmt(surfaceLapse)}°C/km`, 3);
    } else if (surfaceLapse < 6) {
      add(findings, ["Snow Squall", "Lake Effect Snow"], "cons", `Surface–3-km lapse rate is ${fmt(surfaceLapse)}°C/km`, 3);
      add(findings, ["Upslope Snow"], "cons", `Surface–3-km lapse rate is ${fmt(surfaceLapse)}°C/km`);
    }
  }

  const oprh = scoredMetrics["DGZ OPRH (Index)"];
  if (finite(oprh)) {
    if (oprh <= -0.5) {
      add(findings, ["Heavy Snowfall"], "pros", `DGZ OPRH index is ${fmt(oprh, 2)}`, 3);
      add(findings, ["Lake Effect Snow", "General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", `DGZ OPRH index is ${fmt(oprh, 2)}`);
    } else if (oprh <= 0) {
      add(findings, ["General Snow"], "pros", `DGZ OPRH index is ${fmt(oprh, 2)}`);
    } else if (oprh > 0.1) {
      add(findings, ["Heavy Snowfall"], "cons", `DGZ OPRH index is ${fmt(oprh, 2)}`, 2);
      add(findings, ["Lake Effect Snow", "General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band", "High Snow-to-Liquid Ratio"], "cons", `DGZ OPRH index is ${fmt(oprh, 2)}`);
    }
  }

  const pwat = scoredMetrics["Precipitable Water (inches)"];
  if (finite(pwat)) {
    if (pwat > 0.33 && pwat < 0.75) {
      add(findings, ["Heavy Snowfall", "General Snow", "Low Snow-to-Liquid Ratio"], "pros", `Precipitable water is ${fmt(pwat, 2)} in`);
      add(findings, ["Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "pros", `Precipitable water is ${fmt(pwat, 2)} in`);
    } else if (pwat >= 0.1 && pwat <= 0.33) {
      add(findings, ["High Snow-to-Liquid Ratio", "Upslope Snow", "General Snow"], "pros", `Precipitable water is ${fmt(pwat, 2)} in`);
    } else if (pwat < 0.1) {
      add(findings, ["General Snow", "Snow Squall"], "cons", `Precipitable water is low at ${fmt(pwat, 2)} in`);
      add(findings, ["Heavy Snowfall", "Mixed Precipitation", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", `Precipitable water is low at ${fmt(pwat, 2)} in`, 2);
    } else {
      add(findings, ["General Snow", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", `High precipitable water (${fmt(pwat, 2)} in) may indicate a warmer profile`);
      add(findings, ["High Snow-to-Liquid Ratio"], "cons", `High precipitable water (${fmt(pwat, 2)} in)`, 2);
      add(findings, ["Mixed Precipitation"], "pros", `High precipitable water (${fmt(pwat, 2)} in)`, 2);
    }
  }

  for (const [level, dryThreshold, moderateThreshold, moistThreshold] of [
    [850, 20, 5, 3], [700, 25, 10, 5], [500, 30, 10, 5],
  ]) {
    const depression = scoredMetrics[`${level}mb Dewpoint Depression (degC)`];
    if (!finite(depression)) continue;
    if (depression > dryThreshold) {
      add(findings, all, "cons", `${level}-mb dewpoint depression of ${fmt(depression, 0)}°C indicates dry air`, 2);
    } else if (depression > moderateThreshold) {
      add(findings, ["General Snow"], "pros", `${level}-mb dewpoint depression of ${fmt(depression, 0)}°C may be sufficient with strong forcing`);
      if (level === 850) add(findings, ["Upslope Snow"], "cons", `850-mb air is relatively dry (${fmt(depression, 0)}°C dewpoint depression)`);
    } else if (depression < moistThreshold) {
      const categories = ["General Snow", "Heavy Snowfall"];
      if (level === 850) categories.push("Upslope Snow");
      else categories.push("Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band");
      add(findings, categories, "pros", `Moist ${level}-mb layer (dewpoint depression ${fmt(depression, 0)}°C)`, level === 850 ? 2 : 1);
    }
  }

  for (const level of [850, 700]) {
    const dewpointAtLevel = scoredMetrics[`${level}mb Dewpoint (degC)`];
    if (!finite(dewpointAtLevel)) continue;
    if (dewpointAtLevel <= -8) {
      add(findings, ["Upslope Snow", "General Snow", "High Snow-to-Liquid Ratio"], "pros", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
      add(findings, ["Mixed Precipitation"], "cons", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
    } else if (dewpointAtLevel < 0) {
      add(findings, ["General Snow"], "pros", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
    } else if (dewpointAtLevel < 0.5) {
      add(findings, ["General Snow", "Upslope Snow"], "cons", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
      add(findings, ["Low Snow-to-Liquid Ratio", "Mixed Precipitation"], "pros", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
    } else {
      add(findings, ["Mixed Precipitation"], "pros", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
      add(findings, ["General Snow", "Upslope Snow", "Heavy Snowfall", "Snow Squall", "Laterally Translating Band", "Laterally Quasi-Stationary Band", "Pivoting Band"], "cons", `${level}-mb dewpoint is ${fmt(dewpointAtLevel)}°C`);
    }
  }

  const turning = scoredMetrics["Wind Direction Change (850-500mb) (deg)"];
  const shear = scoredMetrics["0-4km Bulk Shear (kts)"];
  const wind925 = scoredMetrics["925mb Wind Direction (deg)"];
  if (finite(turning) && finite(shear)) {
    if (Math.abs(turning) < 15 && shear > 30 && finite(wind925) && wind925 >= 190 && wind925 < 250) {
      add(findings, ["Lake Effect Snow"], "pros", "Unidirectional deep-layer shear and southwest low-level flow support lake effect", 2);
    } else if (Math.abs(turning) > 15) {
      add(findings, ["Lake Effect Snow"], "cons", "Directional shear may limit sustained lake-effect bands", 2);
    }
  }

  if (finite(froudeMean)) {
    if (froudeMean >= 0.5 && froudeMean <= 1.5) {
      add(findings, ["Upslope Snow"], "pros", `Froude number ${fmt(froudeMean, 2)} favors upslope precipitation`);
    } else if (froudeMean > 1.5) {
      add(findings, ["Upslope Snow"], "cons", `Froude number ${fmt(froudeMean, 2)} may favor spillover or lee shadowing`, 0.5);
    } else {
      add(findings, ["Upslope Snow"], "cons", `Froude number ${fmt(froudeMean, 2)} indicates blocked flow`);
    }
  }

  if (finite(lakeDelta)) {
    if (lakeDelta >= 17) {
      add(findings, ["Lake Effect Snow"], "pros", `Lake-to-850-mb temperature difference is ${fmt(lakeDelta)}°C`, 3);
      add(findings, ["Snow Squall"], "pros", `Lake-to-850-mb temperature difference is ${fmt(lakeDelta)}°C`, 2);
    } else if (lakeDelta >= 13) {
      add(findings, ["Lake Effect Snow"], "pros", `Lake-to-850-mb temperature difference is ${fmt(lakeDelta)}°C`, 2);
      add(findings, ["Snow Squall"], "pros", `Lake-to-850-mb temperature difference is ${fmt(lakeDelta)}°C`);
    } else if (lakeDelta >= 10) {
      add(findings, ["Lake Effect Snow"], "pros", `Marginal lake-to-850-mb temperature difference of ${fmt(lakeDelta)}°C`, 0.5);
    } else {
      add(findings, ["Lake Effect Snow"], "cons", `Lake-to-850-mb temperature difference is only ${fmt(lakeDelta)}°C`, 2);
    }
  }

  for (const question of Object.keys(answers)) {
    if (!Object.prototype.hasOwnProperty.call(config.questions, question)) {
      throw new Error(`Unknown checklist question: ${question}`);
    }
  }
  for (const [question, categories] of Object.entries(config.questions)) {
    const answer = answers[question] ?? false;
    add(findings, categories, answer ? "pros" : "cons", `Checklist: ${question} — ${answer ? "true" : "false"}`);
  }

  const scores = {};
  for (const [category, sides] of Object.entries(findings)) {
    const proWeight = sides.pros.reduce((sum, finding) => sum + finding.weight, 0);
    const conWeight = sides.cons.reduce((sum, finding) => sum + finding.weight, 0);
    const total = proWeight + conWeight;
    scores[category] = total ? (proWeight - conWeight) / total : 0;
  }
  return {metrics: scoredMetrics, findings, scores};
}

export function threatLabel(score) {
  if (score > 0.6) return "High potential";
  if (score > 0.2) return "Potential";
  if (score >= -0.2) return "Neutral / uncertain";
  if (score >= -0.6) return "Unlikely";
  return "Very unlikely";
}
