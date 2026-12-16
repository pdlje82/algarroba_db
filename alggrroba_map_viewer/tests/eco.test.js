import test from "node:test";
import assert from "node:assert/strict";
import { closestDate, defaults, historyCsv, jobForLayer, modelWeights, scopedLayer } from "../src/eco.js";
import { fieldCatalogue, matchesLayer, migrateLibrary } from "../src/field-library.js";

test("migrated shortcuts keep future layers, overlays and exclusions", () => {
  const items = ["ndvi", "ndvi-3day-hls", "eco-summer", "ndmi", "future", "osm"].map(id => ({id}));
  const choices = { ndvi: false, "eco-summer": false, ndmi: true, future: true, osm: true, absent: true };
  const list = migrateLibrary({explore: choices}, items);
  assert.deepEqual(list.included, new Set(["ndvi-3day-hls", "ndmi", "future", "osm", "absent"]));
  assert.ok(list.defaults.has("eco-summer"));
  items.push({ id: "eco-annual", frames: [{}] });
  assert.ok(migrateLibrary({explore: choices}, items).included.has("eco-annual"));
});

test("fire study puts the selected survey first without hiding other municipalities", () => {
  const items = ["a", "b"].map(id => ({ id, product: "structure", regional: true, fire: id }));
  const surveys = fire => fieldCatalogue(items, fire).find(f => f.id === "veg").groups[0].items;
  assert.deepEqual(surveys("a"), items);
  assert.deepEqual(surveys("b"), [items[1], items[0]]);
});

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

test("search includes the field, group and source of a layer", () => {
  const match = query => matchesLayer({ id: "summer", source: "NASA HLS" }, query, "Vegetation", "Dynamics");
  assert.ok(match("  nasa "));
  assert.ok(match("vegetation dynamics"));
  assert.equal(match("Rain"), false);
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
