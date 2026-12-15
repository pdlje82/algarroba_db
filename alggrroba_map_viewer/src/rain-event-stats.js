import { senTrend } from "./history-statistics.js";
import { comparisons } from "./rain-live.js";
import { splitYears } from "./rain-choices.js";

export const EVENTS = "Rainfall events";
export const defaultRules = { months: [6, 7, 8], wet: 1, minimum: 1, separation: 1, heavy: 20 };
export const measures = {
  frequency: ["Wet spells", "spells", 2],
  depth: ["Rain per spell", "mm", 2],
  wetDays: ["Wet days", "days", 1],
  gapDays: ["Time between spells", "days", 1],
  longestDry: ["Longest dry run", "days", 1],
  heavyShare: ["Heavy rain share", "%", 1],
  dryArea: ["No qualifying spell", "%", 1],
  total: ["All rainfall", "mm", 1],
};
export const defaultPair = ["frequency", "depth"];

// Pool event depths, intervals and shares across all qualifying events. A dry
// year contributes a zero count, never an invented zero-depth observation.
export function pool(rows, key) {
  if (!rows.length || rows.some(r => r.partial)) return null;
  const sum = name => rows.reduce((a, r) => a + r[name], 0);
  const ratio = (a, b) => sum(b) > 0 ? sum(a) / sum(b) : null;
  if (key === "depth") return ratio("wetTotal", "frequency");
  if (key === "gapDays") return ratio("gapTotal", "gapCount");
  if (key === "heavyShare") return sum("total") > 0 ? 100 * ratio("heavyTotal", "total") : null;
  return rows.every(r => Number.isFinite(r[key])) ? sum(key) / rows.length : null;
}

export function track(rows, key, windowYears, trend) {
  const [label, unit, digits] = measures[key];
  const mean = !windowYears ? null : rows.map((r, i) => {
    const start = i + 1 - windowYears;
    if (start < 0 || r.year - rows[start].year !== windowYears - 1) return null;
    return pool(rows.slice(start, i + 1), key);
  });
  const fit = trend && senTrend(rows.filter(r => !r.partial && r.year >= trend[0] && r.year <= trend[1]), key);
  const fitted = fit && rows.map(r => r.year < fit.first || r.year > fit.last
    ? null : fit.intercept + fit.slope * (r.year - fit.first));
  return { key, label, unit, digits, mean, fit, fitted };
}

export function eventPresets(years) {
  if (years.length < 2) return [];
  const last = years.at(-1);
  const { periodA, periodB } = splitYears(years);
  return [comparisons[0], { title: "Latest 30", periodA: [1961, 1990], periodB: [last - 29, last] },
    comparisons[1], { title: "Halves", periodA, periodB }].filter(p =>
      p.periodA[1] < p.periodB[0] && [...p.periodA, ...p.periodB].every(y => years.includes(y)));
}

export function compareEvents(rows, {periodA, periodB}) {
  const slice = ([a, b]) => rows.filter(r => !r.partial && r.year >= a && r.year <= b);
  const a = slice(periodA), b = slice(periodB);
  if (periodA[1] >= periodB[0]) return {error: "Choose two periods without overlap."};
  if (periodA[0] > periodA[1] || periodB[0] > periodB[1]) return {error: "Choose the earlier year first."};
  if (a.length !== periodA[1]-periodA[0]+1 || b.length !== periodB[1]-periodB[0]+1)
    return {error: "A selected period has missing days. Choose complete years."};
  const items = Object.keys(measures).map(key => {
    const earlier = pool(a, key), later = pool(b, key);
    const delta = earlier === null || later === null ? null : later - earlier;
    return { key, earlier, later, delta };
  });
  const wettest = b.reduce((best,row) => row.total > best.total ? row : best);
  const without = b.length > 1 ? pool(b.filter(row => row !== wettest), "depth") : null;
  return {items, wettest, without};
}

export function eventCsv(data, rules) {
  const bins = ["under5", "5to10", "10to20", "20to50", "50to100", "100plus"];
  const header = ["group","year","through","complete","months","wet_mm_day","minimum_mm_spell","dry_days_apart",
    "heavy_mm","supported_cells","coverage_pct","spells","mm_per_spell","wet_days","between_days",
    "longest_dry_days","heavy_pct","no_spell_pct","total_mm","qualifying_mm","heavy_mm_total","intervals",
    "interval_days_total", ...bins.map(bin => "spells_"+bin), ...bins.map(bin => "mm_"+bin)];
  const lines = [header];
  for (const [group, area] of Object.entries(data.series)) {
    for (const row of area.rows) {
      lines.push([group, row.year, row.date, !row.partial, rules.months.join("|"), rules.wet, rules.minimum,
        rules.separation, rules.heavy, area.cells, area.coverage, ...Object.keys(measures).map(key => row[key]),
        row.wetTotal, row.heavyTotal, row.gapCount, row.gapTotal,
        ...bins.map((_,i) => row.binCount?.[i]), ...bins.map((_,i) => row.binDepth?.[i])]);
    }
  }
  return lines.map(line => line.join(",")).join("\r\n") + "\r\n";
}
