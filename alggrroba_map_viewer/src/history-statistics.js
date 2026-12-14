import { completeYears } from "./rain-choices.js";

const ascending = (a, b) => a - b;
const monthDate = (year, month) => year + "-" + String(month).padStart(2, "0");

// Regional series are the union of rainfall and satellite months. A null is
// a missing measurement within a record, while an absent field is outside it.
export function historyDomain(rows, keys) {
  const belongs = row => keys.some(key => key in row);
  const first = rows.findIndex(belongs);
  if (first < 0) return [];
  const last = rows.findLastIndex(belongs);
  return first === 0 && last === rows.length - 1 ? rows : rows.slice(first, last + 1);
}

// Chart years refer to complete reporting periods, e.g. winter 1962 starts
// in December 1961. Default endpoints follow the locally available history.
export function trendRange(totals, [start, end] = []) {
  const years = totals.filter(row => !row.partial).map(row => row.year);
  const from = years.includes(start) ? start : years[0];
  const to = years.includes(end) ? end : years.at(-1);
  if (to - from < 9) return { years, from: years[0], to: years.at(-1) };
  return { years, from, to };
}

export function rainfallFit(rows, key, from, to) {
  const periods = rows.filter(row => row.year >= from && row.year <= to &&
    !row.partial && Number.isFinite(row[key]));
  const fit = senTrend(periods, key);
  const mean = periods.length ? periods.reduce((sum, row) => sum + row[key], 0) / periods.length : null;
  return { fit, count: periods.length, mean,
    percent: fit && mean > 0 ? 1000 * fit.slope / mean : null };
}

// Keep the trailing window aligned with the plotted records. A missing month
// or a missing measurement restarts the window, even in a sparse history.
export function rollingMean(rows, key) {
  let previous, run = 0, sum = 0;
  return rows.map(({ date, [key]: value }, i) => {
    const current = Number(date.slice(0, 4)) * 12 + Number(date.slice(5, 7));
    if (current !== previous + 1 || !Number.isFinite(value)) {
      run = 0;
      sum = 0;
    }
    previous = current;
    if (!Number.isFinite(value)) return null;
    sum += value;
    if (++run > 12) sum -= rows[i - 12][key];
    return run >= 12 ? sum / 12 : null;
  });
}

// The ending month names the period, including for winter and water years.
// Leave holes in the middle so the time axis never compresses missing years.
export function periodRows(rows, keys, months, aggregation) {
  const byMonth = new Map(rows.map(row => [row.date.slice(0, 7), row]));
  const years = completeYears(rows.map(row => ({ captured: row.date })), months);
  const end = months.at(-1);
  const result = [];
  if (!years.length) return result;
  for (let year = years[0]; year <= years.at(-1); year++) {
    const entries = months.map(m => byMonth.get(monthDate(m > end ? year - 1 : year, m)));
    const period = { year, date: monthDate(year, end) };
    for (const key of keys) {
      period[key] = entries.every(row => Number.isFinite(row?.[key]))
        ? entries.reduce((sum, row) => sum + row[key], 0) / (aggregation === "mean" ? entries.length : 1)
        : null;
    }
    result.push(period);
  }
  return result;
}

function median(sorted) {
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

// Same estimator, separate-median intercept and 95% Sen slope interval as
// scipy.stats.theilslopes in rain_maps.py. The slope is per calendar year,
// and x = 0 at the first included year. Each year contributes at most once.
export function senTrend(rows, key) {
  const points = rows.filter(row => Number.isInteger(row.year) && Number.isFinite(row[key]))
    .sort((a, b) => a.year - b.year);
  const count = points.length;
  if (count < 10 || new Set(points.map(row => row.year)).size !== count) return null;
  const first = points[0].year, last = points.at(-1).year;
  const values = points.map(row => row[key]);
  const slopes = [];
  const ties = new Map();
  for (let i = 0; i < count; i++) {
    ties.set(values[i], (ties.get(values[i]) || 0) + 1);
    for (let j = 0; j < i; j++) {
      slopes.push((values[i] - values[j]) / (points[i].year - points[j].year));
    }
  }
  const slope = median(slopes.sort(ascending));
  const intercept = median(values.sort(ascending)) - slope * median(points.map(row => row.year - first));

  // Sen (1968), eq. 2.6. Tied measurements reduce the rank variance.
  const term = n => n * (n - 1) * (2 * n + 5);
  const variance = (term(count) - [...ties.values()].reduce((sum, n) => sum + term(n), 0)) / 18;
  const width = 1.959963984540054 * Math.sqrt(variance);
  const lower = slopes[Math.max(0, Math.round((slopes.length - width) / 2) - 1)];
  const upper = slopes[Math.min(slopes.length - 1, Math.round((slopes.length + width) / 2))];
  return { slope, lower, upper, intercept, first, last, count };
}
