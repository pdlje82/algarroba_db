import { completeYears, cycles, monthLabel, orderedMonths, splitYears, totalLayer, validateYears } from "./rain-choices.js";
import { periodRows, rainfallFit } from "./history-statistics.js";

export const seasons = { winter: [1, 2, 12], spring: [3, 4, 5], summer: [6, 7, 8], autumn: [9, 10, 11] };
export const comparisons = [
  { title: "Climate normals", periodA: [1961, 1990], periodB: [1991, 2020] },
  { title: "Recent years", periodA: [2008, 2016], periodB: [2017, 2025] },
];
export const rainSetting = "algarroba.rain.v1";
const annual = cycles.annual[1];

export function initialClimate(manifest, saved = {}) {
  const region = manifest.regional;
  if (!region?.liveRain || !region.rainfall?.ready) return null;
  const source = manifest.layers.find(l => l.id === "eco-rain")?.frames || [];
  const years = completeYears(source, annual);
  if (years.length < 10 || !["trend","confidence","annual"].every(key => region.rainfall.periods?.[key])) return null;
  if (saved.revision === region.rainfall.revision && Array.isArray(saved.months)
    && saved.months.length && saved.months.every(m => annual.includes(m))
    && orderedMonths([...new Set(saved.months)], saved.months[0]).join() === saved.months.join()
    && Object.hasOwn(seasons, saved.season) && [saved.trend, saved.periodA, saved.periodB].every(pair =>
      Array.isArray(pair) && pair.length === 2 && pair.every(Number.isInteger))
    && !validateYears(completeYears(source, saved.months), saved)) return saved;
  const defaults = splitYears(years);
  const preset = comparisons.find(c => !validateYears(years, { ...defaults, ...c }));
  return { ...defaults, periodA: preset?.periodA || defaults.periodA, periodB: preset?.periodB || defaults.periodB,
    months: annual, season: "winter", dim: false, revision: region.rainfall.revision };
}

// Keep the chosen years where possible. A winter ending in 1961 would need December 1960.
export function changeMonths(source, climate, months) {
  const years = completeYears(source, months);
  const previous = completeYears(source, climate.months);
  const clamp = n => Math.min(years.at(-1), Math.max(years[0], n));
  const result = { ...climate, months, periodA: climate.periodA.map(clamp), periodB: climate.periodB.map(clamp),
    trend: [climate.trend[0] === previous[0] ? years[0] : clamp(climate.trend[0]),
      climate.trend[1] === previous.at(-1) ? years.at(-1) : clamp(climate.trend[1])] };
  if (result.trend[1] - result.trend[0] < 9) result.trend = [years[0], years.at(-1)];
  if (result.periodA[1] >= result.periodB[0]) Object.assign(result, splitYears(years));
  return result;
}

const iso = (year, month, day) => new Date(Date.UTC(year, month, day)).toISOString().slice(0, 10);
export function liveRainLayers(manifest, settings) {
  if (!settings) return manifest.layers;
  const { key } = manifest.regional;
  const layers = new Map(manifest.layers.map(item => [item.id, item]));
  const base = layers.get("eco-rain-trend");
  const { trend, season, dim } = settings;
  // A spring may already be available while its calendar year is still incomplete.
  // Clip share comparisons even when they are shown as the secondary map.
  const calendar = changeMonths(layers.get("eco-rain").frames, settings, annual);
  const frame = (mode, months, year) => {
    const { periodA, periodB } = mode === "share" ? calendar : settings;
    const windows = [...periodA, ...periodB].join("");
    const compare = mode === "difference" || mode === "share";
    const span = year ? [year, year] : trend;
    const start = compare ? periodA[0] : span[0];
    const end = compare ? periodB[1] : span[1];
    const periodStart = iso(start - Number(months[0] > months.at(-1)), months[0] - 1, 1);
    const periodEnd = iso(end, months.at(-1), 0);
    const digits = months.map(m => m.toString(16)).join("");
    const asset = ["rg", key, "rainlive", mode, digits, span.join(""), windows].join("-");
    const label = compare ? periodB.join("–") + " − " + periodA.join("–")
      : year ? monthLabel(months) + " · " + end : trend.join("–");
    return { asset, months, year: end, captured: periodEnd, periodStart, periodEnd, interval: "year",
      label, minZoom: 5, maxZoom: 10, ...(compare ? { periodA, periodB } : year ? {} : { trendYears: trend }) };
  };
  const last = Number(base.legend.at(-1).text);
  const factor = Math.max(6, settings.months.length) / 12;
  const limits = { trend: 100 * factor, relative: 20, share: 10, difference: 200 * factor };
  for (const [mode, title, note] of [
    ["trend", "Rainfall trend", "Theil–Sen slope in mm per decade."],
    ["relative", "Relative rainfall trend", "Theil–Sen slope as a percentage of the selected period mean per decade."],
    ["confidence", "Trend confidence", "Direction of the pointwise 95% trend interval."],
    ["difference", "Rainfall change", "Later mean minus earlier mean in mm."],
    ["share", "Seasonal redistribution", "Change in the season’s share of annual rainfall in percentage points."],
  ]) {
    const id = "eco-rain-" + mode;
    const months = mode === "share" ? seasons[season] : settings.months;
    const muted = dim && ["relative", "trend"].includes(mode);
    const legend = mode === "confidence" ? layers.get(id).legend : base.legend.map(({text, color}) =>
      ({text: String(+((Number(text) / last) * limits[mode]).toFixed(3)), color}));
    layers.set(id, { ...base, id, title, note, legend, frames: [frame(mode + (muted ? "dim" : ""), months)] });
  }
  if (totalLayer(settings.months) === "eco-rain-custom") {
    const years = completeYears(layers.get("eco-rain").frames, settings.months);
    layers.set("eco-rain-custom", { ...layers.get("eco-rain-annual"), id: "eco-rain-custom",
      title: "Custom rainfall total", frames: years.map(year => frame("total", settings.months, year)) });
  }
  return [...layers.values()];
}

export function areaComparison(rows, months, { periodA, periodB }) {
  const totals = periodRows(rows, ["rain"], months, "sum");
  return [periodA, periodB].map(([from, to]) => {
    const block = totals.filter(row => row.year >= from && row.year <= to);
    return block.length === to - from + 1 && block.every(row => Number.isFinite(row.rain))
      ? block.reduce((sum, row) => sum + row.rain, 0) / block.length : null;
  });
}

export function seasonalShares(rows, climate) {
  const annualMeans = areaComparison(rows, annual, climate);
  return Object.entries(seasons).map(([key, months]) => {
    const amounts = areaComparison(rows, months, climate);
    const shares = amounts.map((mm, i) => annualMeans[i] > 0 && mm != null ? 100 * mm / annualMeans[i] : null);
    return { key, amounts, shares, delta: shares.includes(null) ? null : shares[1] - shares[0] };
  });
}

export function areaTrend(rows, { months, trend }) {
  return rainfallFit(periodRows(rows, ["rain"], months, "sum"), "rain", ...trend);
}
