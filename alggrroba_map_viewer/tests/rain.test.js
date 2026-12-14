import test from "node:test";
import assert from "node:assert/strict";
import { jobForLayer } from "../src/eco.js";
import { completeYears, cycles, monthLabel, orderedMonths, splitYears, totalLayer, validateYears } from "../src/rain-choices.js";

const records = Array.from({length: 224}, (_, i) =>
  ({captured: new Date(Date.UTC(2008, i, 1)).toISOString().slice(0, 10)}));

test("rainfall years use the end of the last included month and skip unfinished totals", () => {
  const annual = completeYears(records, cycles.annual[1]);
  assert.equal(annual.length, 18);
  assert.equal(annual.at(-1), 2025);
  assert.equal(completeYears(records, cycles.hydro[1]).length, 17);
  assert.equal(completeYears(records, cycles.winter[1])[0], 2009);
  assert.equal(completeYears(records, cycles.summer[1]).at(-1), 2026);
  assert.equal(completeYears(records.filter(r => r.captured !== "2020-07-01"), cycles.summer[1]).includes(2020), false);
});

test("non-adjacent months can cross a year boundary without counting that year twice", () => {
  const custom = orderedMonths([1, 3, 10, 12], 10);
  assert.deepEqual(custom, [10, 12, 1, 3]);
  assert.equal(monthLabel(custom), "Oct, Dec, Jan, Mar");
  assert.equal(monthLabel(cycles.winter[1]), "Dec–Feb");
  assert.equal(totalLayer(custom), "eco-rain-custom");
  assert.equal(totalLayer([12, 1, 2]), "eco-rain-winter");
  assert.equal(jobForLayer(totalLayer(custom)), "rain");
  assert.equal(jobForLayer("eco-rain-confidence"), "rain");
});

test("comparison periods are distinct and trends have ten complete years", () => {
  const years = completeYears(records, cycles.annual[1]);
  const intervals = splitYears(years);
  assert.deepEqual(intervals, {periodA: [2008, 2016], periodB: [2017, 2025], trend: [2008, 2025]});
  assert.equal(validateYears(years, intervals), "");
  assert.match(validateYears(years, {...intervals, periodB: [2016, 2025]}), /earlier/);
  assert.match(validateYears(years, {...intervals, trend: [2018, 2025]}), /ten/);
  assert.match(validateYears(years.filter(y => y !== 2011), intervals), /2011/);
});
