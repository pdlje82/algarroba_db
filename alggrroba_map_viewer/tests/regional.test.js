import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest, rainfallLayers, selectedNotes } from "../src/regional.js";
import { timeline } from "../src/timeline.js";

const rect = (x,y) => [[[x,y],[x+1,y],[x+1,y+.5],[x,y+.5],[x,y]]];
const town = (x, ...other) => ({ id: String(x), geometry: { type: "MultiPolygon",
  coordinates: [rect(x,37), ...other] }, area: 10, overlap: 1 });
const spec = (first, count) => ({first, count, palette: [[1, "#123456"]]});

test("a disjoint area shows only its prepared dates and masks saved notes without changing them", () => {
  const municipality = {...town(-3), overlap:0};
  const mixed = {id:"ndvi-monthly-fused", frames:[{captured:"2008-01-01",regionalTile:"pilot"}, {captured:"2008-02-01"}]};
  const manifest = regionalManifest({layers:[mixed], regional:{municipalities:[municipality]}});
  assert.equal(manifest.layers[0].frames.length,1);
  assert.equal(mixed.frames.length,2);
  const notes = {features:[-2.8,-1.7].map(x => ({ properties:{}, geometry:{type:"Point",coordinates:[x,37.25]} }))};
  assert.equal(selectedNotes(notes, manifest.boundary).features.length,1);
  assert.equal(notes.features.length,2);
});

test("Fit area excludes offshore polygons while map selection retains islands and removes internal seams", () => {
  const manifest = { layers: [], regional: { municipalities: [town(-3,rect(-2,35)), town(-2)] } };
  const display = regionalManifest(manifest);
  assert.deepEqual(display.bounds, [-3,37,-1,37.5]);
  assert.equal(display.boundary.coordinates.length, 2);
  assert.equal(display.bookmarks.at(-1).label, "Isla de Alborán");
  assert.equal(manifest.bounds, undefined);
});

test("daily, monthly, seasonal and static maps share the correct native rainfall date keys", () => {
  const region = {key: "ad", rainfall: { ready: true, periods: {
    daily: spec("2020-02-28", 3), monthly: spec("2019-12-01", 3), winter: spec("2020-01-01", 1),
    anomaly: spec("2020-02-01", 2), trend: spec("2021-01-01",1), confidence: spec("2021-01-01",1),
    custom: spec("2020-01-01",1),
  }, difference: { months: [11,12,1], trendYears: [2008,2021] } }};
  const layers = rainfallLayers(region, [{id:"eco-rain", frames:[{values:"original"}]}]);
  const get = id => layers.find(l => l.id === "eco-rain"+id);
  assert.equal(get("-daily").frames[1].asset, "rg-ad-raindaily-2020-02-29");
  assert.equal(get("").frames.at(-1).periodEnd, "2020-02-29");
  assert.equal(get("").frames[0].values, undefined);
  assert.equal(get("-winter").frames[0].periodStart,"2019-12-01");
  assert.equal(get("-winter").frames[0].captured,"2020-02-29");
  assert.equal(get("-custom").frames[0].periodStart,"2019-11-01");
  assert.equal(get("-anomaly").frames[1].captured,"2020-03-01");
  assert.equal(get("-confidence").kind, "static");
  assert.equal(get("-trend").frames.length, 1);
  assert.equal(timeline(get(""), {}, {years:["2020"]}).length,2);
});
