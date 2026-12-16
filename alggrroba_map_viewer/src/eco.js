import specifications from "./calculated-layer-specs.json" with { type: "json" };
export const defaults = specifications["eco-score"].defaults;
export const monthlyId = "ndvi-monthly-fused";
export const pilots = ["terque-2019-07-13", "alhama-2014-03-25"];
export const details = ["ndvi-3day-hls", "ndvi", "eco-rain-daily"];
export const taskNames = { explore: "Explore", trees: "Vegetation", fires: "Fire recovery" };
export const tasks = {
  explore: [
    ["Landscape", [monthlyId]],
    ["Vegetation dynamics", ["eco-annual", "eco-amplitude", "eco-summer", "eco-trend", "eco-median", "eco-sensitivity"]],
    ["Rainfall", ["eco-rain", "eco-rain-annual", "eco-rain-trend", "eco-rain-relative", "eco-rain-difference", "eco-rain-share"]],
  ],
  trees: [
    ["Tree assessment · 10 m", ["eco-score", "eco-support"]],
    ["Historical assessment · 30 m", ["eco-history-score", "eco-history-support"]],
    ["Indicators", ["eco-canopy", "eco-height", "eco-summer", "eco-amplitude", "eco-stability"]],
    ["Context", ["eco-orchards", "land-cover", "al20-pnoa-current", monthlyId]],
  ],
  fires: [
    ["Recovery", [monthlyId, "eco-recovery", "eco-discrepancy", "eco-canopy", "eco-height"]],
    ["Reference", ["eco-controls", "eco-rain", "eco-rain-anomaly"]],
  ],
};
// Store only the user's choices. Newly prepared layers still inherit the usual
// task defaults, and temporarily unavailable layers keep their preferences.
export function taskLayers(task, items, eventId, choices = {}) {
  const rows = tasks[task].map(([group, ids]) => [group, ids.map(id => items.get(id))
    .filter(item => item?.frames?.length || item?.dynamicsScope || item?.id === "eco-history-score")]);
  if (task !== "explore") rows.unshift(["Regional vegetation", [...items.values()].filter(item =>
    item.product === "structure" && item.regional && (task !== "fires" || !item.fire || item.fire === eventId))]);
  const observed = task === "explore" ? details.map(id => items.get(id)).filter(Boolean) : [];
  const defaults = new Set([...rows.flatMap(([, layers]) => layers), ...observed].map(item => item.id));
  const added = [...items.values()].filter(item => item.group !== "Reference maps" &&
    choices[item.id] === true && !defaults.has(item.id));
  const keep = item => choices[item.id] !== false;
  const groups = rows.map(([name, layers]) => [name, layers.filter(keep)]).filter(([, layers]) => layers.length);
  if (added.length) groups.unshift(["My layers", added]);
  const observations = observed.filter(keep);
  const included = new Set([...groups.flatMap(([, layers]) => layers), ...observations].map(item => item.id));
  return { groups, observations, included, defaults };
}

export const jobs = {
  dynamics: "Vegetation & fire histories",
  structure: "Canopy & height surveys",
  rain: "Rainfall totals, trends & comparisons",
  trees: "Tree evidence · 10 m",
};
export function jobForLayer(id) {
  if (["eco-history-score", "eco-history-support"].includes(id)) return "history";
  if (["eco-score", "eco-discrepancy", "eco-support"].includes(id)) return "trees";
  if (["eco-height", "eco-orchards", "eco-canopy"].includes(id)) return "structure";
  return id.startsWith("eco-rain") ? "rain" : "dynamics";
}
export const workspaceKey = "algarroba.workspace.v1";

export function readPreferences(key = workspaceKey) {
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (saved && typeof saved === "object" && !Array.isArray(saved)) return saved;
  } catch { /* A missing or unreadable local preference leaves the default workspace intact. */ }
  return {};
}
export function storePreferences(value, key = workspaceKey) {
  try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; }
}

export function closestDate(entries, date) {
  if (!date) return -1;
  const target = Date.parse(date);
  let nearest = -1;
  let gap = Infinity;
  for (const [index, item] of entries.entries()) {
    const frame = Object.hasOwn(item, "frame") ? item.frame : item;
    if (!frame) continue;
    if (frame.periodStart && frame.periodStart <= date && frame.periodEnd >= date) return index;
    const distance = Math.abs(Date.parse(frame.captured) - target);
    if (gap > distance) { nearest = index; gap = distance; }
  }
  return nearest;
}

export function scopedLayer(layer, eventId) {
  if (!layer?.frames?.some(frame => frame.fireId)) return layer;
  return { ...layer, frames: layer.frames.filter(frame => frame.fireId === eventId) };
}

export function filterCatalogue(groups, query, topic, state) {
  const match = query.trim().toLocaleLowerCase();
  return groups
    .filter(([name]) => name !== "Reference maps" && (!topic || topic === name))
    .map(([name, layers]) => [name, layers.filter(layer =>
      (!state || (state === "ready") === !!layer.frames?.length) &&
      [name, layer.id, layer.title, layer.source, layer.note, layer.resolution].join(" ").toLocaleLowerCase().includes(match)
    )]).filter(([, layers]) => layers.length);
}

// Monthly rows retain blanks. Annual models and flight windows have their own date fields.
export function historyCsv(rows) {
  const fields = ["ndvi", "includingEstimates", "coverage", "matchedNDVI", "control", "expected",
    "recovery", "pairedCoverage", "rain"];
  const heading = "month,observed_ndvi,ndvi_including_estimates,observed_pct,analysis_area_ndvi,control_ndvi," +
    "expected_ndvi,greenness_recovery_pct,paired_pct,rain_mm,canopy_year,annual_canopy_pct,height_period,height_m";
  const values = rows.map(row => {
    const month = row.date.slice(0, 7);
    const year = month.slice(0, 4);
    const flight = year === "2014" ? "2014-12/2015-01" : year === "2020" ? "2020-07/2020-10" : month;
    const value = k => Number.isFinite(row[k]) ? row[k] : "";
    return [month, ...fields.map(value), value("canopy") === "" ? "" : year, value("canopy"),
      value("height") === "" ? "" : flight, value("height")].join(",");
  });
  return [heading, ...values, ""].join("\r\n");
}

export function modelWeights(draft) {
  const total = Object.values(draft).reduce((a, b) => a + b, 0);
  return Object.fromEntries(Object.keys(draft).map(key => [key, total ? 100 * draft[key] / total : 0]));
}

export function number(value, digits = 2) {
  return Number.isFinite(value) ? value.toLocaleString("en-GB", { maximumFractionDigits: digits }) : "—";
}
export function size(bytes) {
  if (!Number.isFinite(bytes)) return "Unknown";
  return bytes >= 1e9 ? number(bytes / 1e9) + " GB" : bytes >= 1e6 ? number(bytes / 1e6) + " MB" : number(bytes / 1e3) + " kB";
}
export const api = async (path, body, token, signal) => {
  const options = body ? {
    method: "POST", headers: { "Content-Type": "application/json", "X-Map-Import-Token": token }, body: JSON.stringify(body),
  } : {};
  const response = await fetch("/api/eco/" + path, { ...options, signal });
  const result = await response.json().catch(() => null);
  // Older viewers read original moisture by asset and layer only. Never retry
  // a regional request against the original archive or another product.
  if (!response.ok && path === "pixels" && body?.layer === "ndmi" && body.mode === "ndmi" &&
      body.asset?.startsWith("ndmi-") && result?.error === "Unknown observation view.") {
    return api(path, { ...body, mode: undefined }, token, signal);
  }
  if (!response.ok || !result) throw new Error(result?.error || "Could not load analysis data. Check the viewer connection and retry.");
  return result;
};
