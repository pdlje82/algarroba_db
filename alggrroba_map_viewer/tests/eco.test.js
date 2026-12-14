import test from "node:test";
import assert from "node:assert/strict";
import { closestDate, defaults, filterCatalogue, historyCsv, jobForLayer, modelWeights, scopedLayer } from "../src/eco.js";

test("history export distinguishes zero, missing data and structural observation periods", () => {
  const csv = historyCsv([{date: "2014-12", height: 2.5, rain: 0}, {date: "2019-07", ndvi: null, canopy: 0}]);
  const [header, first, second] = csv.trimEnd().split("\r\n").map(row => row.split(","));
  assert.equal(first.length, header.length);
  assert.equal(first[header.indexOf("height_period")], "2014-12/2015-01");
  assert.equal(first[header.indexOf("rain_mm")], "0");
  assert.equal(second[header.indexOf("observed_ndvi")], "");
  assert.equal(second[header.indexOf("canopy_year")], "2019");
  assert.equal(second[header.indexOf("annual_canopy_pct")], "0");
});

test("linked dates use a containing interval before considering nearest acquisitions", () => {
  const frames = [
    { captured: "2020-07-26" },
    { captured: "2020-08-01", periodStart: "2020-08-01", periodEnd: "2020-08-31" },
    { captured: "2020-09-01" }
  ];
  assert.equal(closestDate(frames, "2020-08-30"), 1);
  assert.equal(closestDate(frames, "2020-09-17"), 2);
  assert.equal(closestDate([{frame: null}, ...frames.map(frame => ({frame}))], "2020-07-01"), 1);
  assert.equal(closestDate([{ frame: null }], "2020-07-01"), -1);
  assert.equal(closestDate(frames, null), -1);
});

test("recovery and control maps keep only the current fire without touching the archive", () => {
  const layer = { frames: [{ fireId: "a" }, { fireId: "b" }] };
  const shared = { frames: [{ captured: "2020-10-01" }] };
  assert.deepEqual(scopedLayer(layer, "a").frames, [{ fireId: "a" }]);
  assert.deepEqual(scopedLayer(layer, "x").frames, []);
  assert.equal(layer.frames.length, 2);
  assert.equal(scopedLayer(shared, "a"), shared);
});

test("catalogue filters combine topic, availability and a case-insensitive source query", () => {
  const ready = { id: "summer", source: "NASA HLS", frames: [{}] };
  const absent = { id: "winter", title: "Winter dynamics" };
  const groups = [["Reference maps", [ready]], ["Plants", [ready, absent]], ["Rain", [absent]]];
  assert.deepEqual(filterCatalogue(groups, "  nasa ", "", "ready"), [["Plants", [ready]]]);
  assert.deepEqual(filterCatalogue(groups, "dynamics", "Plants", "missing"), [["Plants", [absent]]]);
  assert.deepEqual(filterCatalogue(groups, "NASA", "Rain", ""), []);
});

test("experiments normalize active contributions and select the appropriate job", () => {
  assert.deepEqual(modelWeights(defaults), defaults);
  const none = Object.fromEntries(Object.keys(defaults).map(key => [key, 0]));
  assert.deepEqual(modelWeights(none), none);
  assert.deepEqual(modelWeights({...none, height: 5, canopy: 15}), {...none, height: 25, canopy: 75});
  assert.equal(jobForLayer("eco-sensitivity"), "dynamics");
  assert.equal(jobForLayer("eco-rain-anomaly"), "rain");
  assert.equal(jobForLayer("eco-height"), "structure");
  assert.equal(jobForLayer("eco-score"), "trees");
});
