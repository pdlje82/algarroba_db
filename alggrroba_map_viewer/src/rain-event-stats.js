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

export function measureHints({wet, minimum, separation, heavy}) {
  const split = separation === 1 ? "One dry day separates spells." : `It takes ${separation} consecutive dry days to separate spells.`;
  const minimumRule = minimum > wet ? ` Only spells totalling at least ${minimum} mm count.` : "";
  const heavyLimit = Math.max(heavy, minimum, wet);
  return {
    frequency: `How many wet spells occurred in the selected months? A spell groups days with at least ${wet} mm of rain each. ${split}${minimumRule} Counts are averaged across the area, so they can be fractional.`,
    depth: `The average amount of rain per qualifying wet spell. Add the rain on wet days (at least ${wet} mm each) in those spells and divide by the number of spells.${minimumRule} A dash means no spell qualified or data are missing.`,
    wetDays: `How many days received at least ${wet} mm of rain? Three consecutive wet days count as three days, even if they form a single spell. Changing the minimum spell total or the dry break leaves this count unchanged.`,
    gapDays: `The average number of full days between the end of one wet spell and the start of the next at the same location. ${split}${minimumRule} Smaller showers can fall in the gap. A dash means no pair was available within a continuous period.`,
    longestDry: `The longest stretch of consecutive days with less than ${wet} mm per day. A day with at least ${wet} mm ends the run. Runs can start or end at the edge of the selected months. For an area, the viewer averages the longest run at each location.`,
    heavyShare: `The percentage of all rain supplied by wet spells totalling at least ${heavyLimit} mm each. A spell can reach that total over several wet days. If heavy spells supplied ${heavyLimit} mm out of ${heavyLimit * 2} mm overall, the share is 50%. All rain includes light showers.`,
    dryArea: `The percentage of land where ${minimum > wet ? "no wet spell reached " + minimum + " mm in total" : "no day received at least " + wet + " mm"} during the selected months. Light rain can still fall. At a single point, the value is 100% if no spell qualified and 0% otherwise. Comparisons average these percentages across years.`,
    total: "All rain during the selected months, including light showers and spells excluded by your rules. For an area, this is the average depth in millimetres. Period comparisons show the average total per year.",
  };
}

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

// A selection can lack an entire exposure or individual years. Keep the time
// axis aligned and leave a gap rather than pairing one year with another.
export function alignEventGroups(a, b) {
  const first = new Map(a.map(r => [r.year, r]));
  const second = new Map(b.map(r => [r.year, r]));
  const years = [...new Set([...first.keys(), ...second.keys()])].sort((x,y) => x-y);
  const left = [], right = [], common = [];
  for (const year of years) {
    const gap = {year, date:(first.get(year) ?? second.get(year)).date, partial:true};
    const ra = first.get(year) ?? gap, rb = second.get(year) ?? gap;
    left.push(ra);
    right.push(rb);
    if (!ra.partial && !rb.partial) common.push(year);
  }
  return {left, right, common};
}

export function eventDifference(a, b) {
  return Number.isFinite(a) && Number.isFinite(b) ? b - a : null;
}

export function groupSummary({left, right, common}, [from, to]) {
  const years = new Set(common.filter(year => year >= from && year <= to));
  const [a, b] = [left, right].map(rows => rows.filter(r => years.has(r.year)));
  const items = Object.keys(measures).map(key => {
    const first = pool(a,key), second = pool(b,key);
    return {key, first, second, difference:eventDifference(first,second)};
  });
  return {items, count:years.size};
}

export function eventCsv(data, rules, groupLabels, groupDescriptions, matchElevation = false) {
  const bins = ["under5", "5to10", "10to20", "20to50", "50to100", "100plus"];
  const header = ["group","year","through","complete","months","wet_mm_day","minimum_mm_spell","dry_days_apart",
    "heavy_mm","supported_cells","coverage_pct","spells","mm_per_spell","wet_days","between_days",
    "longest_dry_days","heavy_pct","no_spell_pct","total_mm","qualifying_mm","heavy_mm_total","intervals",
    "interval_days_total", ...bins.map(bin => "spells_"+bin), ...bins.map(bin => "mm_"+bin)];
  if (groupDescriptions) header.push("selection","matched_band_m","rain_weight_overlap_pct");
  const lines = [header];
  for (const [group, area] of Object.entries(data.series)) {
    const selection = groupDescriptions ? [
      (group==="north" ? "A · " : "B · ")+groupDescriptions[group], matchElevation ? 100 : "", data.overlap,
    ] : [];
    for (const row of area.rows) {
      lines.push([groupLabels?.[group] ?? group, row.year, row.date, !row.partial, rules.months.join("|"), rules.wet, rules.minimum,
        rules.separation, rules.heavy, area.cells, area.coverage, ...Object.keys(measures).map(key => row[key]),
        row.wetTotal, row.heavyTotal, row.gapCount, row.gapTotal,
        ...bins.map((_,i) => row.binCount?.[i]), ...bins.map((_,i) => row.binDepth?.[i]), ...selection]);
    }
  }
  const field = v => typeof v === "string" && /[,"\r\n]/.test(v) ? '"'+v.replaceAll('"','""')+'"' : v;
  return lines.map(line => line.map(field).join(",")).join("\r\n") + "\r\n";
}
