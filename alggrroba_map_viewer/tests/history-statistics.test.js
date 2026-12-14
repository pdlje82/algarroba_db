import test from "node:test";
import assert from "node:assert/strict";
import { cycles } from "../src/rain-choices.js";
import { historyDomain, periodRows, rainfallFit, rollingMean, senTrend, trendRange } from "../src/history-statistics.js";

const history = length => Array.from({ length }, (_, i) => ({
  date: new Date(Date.UTC(2008, i, 1)).toISOString().slice(0, 7),
  rain: i, north: 0.25, south: 0.5,
}));

test("long rainfall records leave the greenness axis tied to the satellite dates", () => {
  const rows = Array.from({length: 65 * 12 + 11}, (_, i) => {
    const date = new Date(Date.UTC(1961, i, 1)).toISOString().slice(0, 10);
    return {date, ...(date < "2026-09" && {rain: i}), ...(date >= "2008" && {ndvi: i, coverage: 50})};
  });
  rows[47 * 12].ndvi = null;
  delete rows[12].rain;
  const rain = historyDomain(rows, ["rain"]);
  assert.equal(rain.length, 788);
  assert.equal(rain.at(-1).date, "2026-08-01");
  const totals = periodRows(rain, ["rain"], cycles.annual[1], "sum");
  assert.equal(totals[0].year, 1961);
  assert.equal(totals[1].rain, null);
  assert.equal(totals.at(-1).year, 2025);
  assert.equal(historyDomain(rows, ["ndvi"])[0].date, "2008-01-01");
  assert.equal(historyDomain(rows, ["coverage"]).length, 227);
  assert.deepEqual(historyDomain(rows, ["height"]), []);
});

test("chart windows, relative trends and their means use exactly the same complete years", () => {
  const rows = Array.from({length:66}, (_, i) => ({year:1961+i, rain:100+i, partial:i === 65}));
  const {years, from, to} = trendRange(rows);
  assert.equal(years.length, 65);
  assert.equal(from, 1961);
  assert.equal(to, 2025);
  assert.equal(trendRange(rows, [1991, 2020]).from, 1991);
  const early = rainfallFit(rows, "rain", 1961, 1990);
  assert.equal(early.mean, 114.5);
  assert.equal(early.percent, 1000 / 114.5);
  rows[30].rain = null;
  const late = rainfallFit(rows, "rain", 1991, 2020);
  assert.equal(late.count, 29);
  assert.equal(late.fit.first, 1992);
  assert.equal(late.percent, 1000 / 145);
  assert.equal(rainfallFit(rows, "rain", 2017, 2026).fit, null);
  const dry = rainfallFit(rows.map(row => ({...row, rain:0})), "rain", from, to);
  assert.equal(dry.fit.slope, 0);
  assert.equal(dry.percent, null);
});

test("the moving average needs 12 consecutive finite months including the current one", () => {
  const rows = history(38);
  rows[12].rain = null;
  rows.splice(25, 1);
  const means = rollingMean(rows, "rain");
  assert.equal(means.length, rows.length);
  assert.deepEqual(means.slice(0, 11), Array(11).fill(null));
  assert.equal(means[11], 5.5);
  assert.deepEqual(means.slice(12, 24), Array(12).fill(null));
  assert.equal(means[24], 18.5);
  assert.deepEqual(means.slice(25, 36), Array(11).fill(null));
  assert.equal(means[36], 31.5);
  assert.deepEqual(rollingMean(history(14), "rain").slice(-3), [5.5, 6.5, 7.5]);
});

test("period boundaries match the rainfall maps, including incomplete years and winter", () => {
  const rows = history(224); // January 2008 to August 2026.
  const totals = months => periodRows(rows, ["rain"], months, "sum");
  assert.deepEqual(totals(cycles.annual[1])[0], { year: 2008, date: "2008-12", rain: 66 });
  assert.equal(totals(cycles.annual[1]).at(-1).year, 2025);
  assert.equal(totals(cycles.summer[1]).at(-1).year, 2026);
  assert.equal(totals(cycles.hydro[1]).length, 17);
  assert.deepEqual(totals(cycles.winter[1])[0], { year: 2009, date: "2009-02", rain: 36 });
  assert.equal(totals([10, 12, 1, 3])[0].rain, 46);
  assert.equal(totals([1])[0].rain, 0);
  assert.deepEqual(totals([]), []);
  assert.deepEqual(periodRows(history(11), ["rain"], cycles.annual[1], "sum"), []);
});

test("missing periods preserve time spacing while invalid observations affect only their own slope", () => {
  const rows = history(48);
  rows[2].north = NaN;
  rows[3].north = null;
  rows.splice(24, 12);
  rows.splice(16, 1);
  assert.deepEqual(periodRows(rows, ["north", "south"], cycles.annual[1], "mean"), [
    { year: 2008, date: "2008-12", north: null, south: 0.5 },
    { year: 2009, date: "2009-12", north: null, south: null },
    { year: 2010, date: "2010-12", north: null, south: null },
    { year: 2011, date: "2011-12", north: 0.25, south: 0.5 },
  ]);
});

const yearly = values => values.map((value, i) => ({ year: 2008 + i, value }));

test("the trend requires at least ten unique, supported years", () => {
  assert.equal(senTrend(yearly([null, 1, 2, 3, 4, NaN, 5, 6, 7, 8, 9]), "value"), null);
  const rows = yearly(Array(10).fill(0));
  assert.deepEqual(senTrend(rows, "value"),
    { slope: 0, intercept: 0, lower: 0, upper: 0, first: 2008, last: 2017, count: 10 });
  assert.equal(senTrend([...rows, rows[0]], "value"), null);
});

// References from scipy.stats.theilslopes(y, year - first, alpha=.95).
test("Sen interval matches SciPy for tied observations and both trend directions", () => {
  assert.deepEqual(senTrend(yearly([15, 15, 15, 15, 15, 18, 18, 18, 18, 21, 24, 24]), "value"),
    { slope: 0.75, intercept: 13.875, lower: 3 / 7, upper: 1.125, first: 2008, last: 2019, count: 12 });
  assert.deepEqual(senTrend(yearly([19, 12, 10, 11, 5, 6, 9, 10, 4, 0]), "value"),
    { slope: -10 / 7, intercept: 15.928571428571429, lower: -2.5, upper: -1 / 3, first: 2008, last: 2017, count: 10 });
});

test("Sen interval uses actual years across gaps and skips unsupported values", () => {
  const rows = yearly([20, 12, null, 8, 2, 6, 40, null, 9, 10, 14, null, 9, null, null, 2, null, 30]);
  assert.deepEqual(senTrend(rows.reverse(), "value"),
    { slope: 0, intercept: 9.5, lower: -1.2, upper: 1.6, first: 2008, last: 2025, count: 12 });
});
