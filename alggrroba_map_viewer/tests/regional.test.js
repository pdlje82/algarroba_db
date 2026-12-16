import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest, rainfallLayers, selectedNotes } from "../src/regional.js";
import { frameDescription, timeline } from "../src/timeline.js";
import { ndviBadge, ndviScope } from "../src/regional-ndvi.js";
import { mainlandGeometry } from "../src/mainland.js";

const rect = (x,y) => [[[x,y],[x+1,y],[x+1,y+.5],[x,y+.5],[x,y]]];
const town = (x, ...other) => ({ id: String(x), geometry: { type: "MultiPolygon",
  coordinates: [rect(x,37), ...other] }, area: 10, overlap: 1 });
const spec = (first, count) => ({first, count, palette: [[1, "#123456"]]});

const monthly = (day, coverage) => ({captured:day, regionalTile:day,
  regionalCoverage:{total:1, checked:1, withData:1, provisional:0, retained:0, ...coverage}});

test("regional checks exclude the original footprint and distinguish blank months from provisional data", () => {
  const municipalities = [town(-3), {...town(-2), overlap:10}];
  const layer = {id:"ndvi-monthly-fused", kind:"satellite", frames:[
    monthly("2010-01-16", {withData:0}), monthly("2010-02-15", {provisional:1}),
  ]};
  const manifest = regionalManifest({layers:[layer], regional:{municipalities, ndviMonths:2}});
  const display = manifest.layers[0];
  assert.equal(display.partialArea, true);
  assert.equal(ndviBadge(display.regionalNdvi).label, "Provisional");
  assert.equal(display.regionalNdvi.checked, 2);
  assert.match(manifest.subtitle, /1 date with data/);
  assert.match(frameDescription({frame:display.frames[0]}, display), /1\/1 area checked · 0 with data/);
  assert.match(frameDescription({frame:display.frames[1]}, display), /1 provisional/);
  layer.frames[1].regionalCoverage.provisional = 0;
  const updated = regionalManifest({layers:[layer], regional:{municipalities}}).layers[0];
  assert.equal(updated.partialArea, false);
  assert.equal(ndviBadge(updated.regionalNdvi).label, "All dates checked");
  assert.equal(updated.regionalNdvi.available, 1);
});

test("detailed coverage counts the original timeline before disjoint dates are filtered", () => {
  const municipalities = [{...town(-3), overlap:0}];
  const detail = {id:"ndvi", kind:"satellite", frames:[
    monthly("2020-03-01", {}), {captured:"2020-04-02", regionalCoverage:{total:1, checked:0, withData:0}},
  ]};
  const display = regionalManifest({layers:[detail], regional:{municipalities}}).layers[0];
  assert.equal(display.frames.length, 1);
  assert.equal(display.regionalNdvi.dates, 2);
  assert.equal(display.regionalNdvi.job, "sentinel-2");
  assert.equal(ndviBadge(display.regionalNdvi).label, "Partial area");
  const hls = {id:"ndvi-3day-hls", frames:[monthly("2020-03-02", {retained:1})]};
  assert.equal(ndviBadge(ndviScope(hls, municipalities)).label, "Previous maps kept");
  assert.equal(ndviScope(detail, [...municipalities, {...town(-4), proposed:false}]).complete, false);
  assert.equal(ndviScope({...detail, frames:[{regionalTile:"legacy"}]}, municipalities), null);
});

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

test("Alborán is absent from both map outlines and Places without changing the saved selection", () => {
  const manifest = { layers: [], bookmarks: [{label:"Terque"}],
    regional: { municipalities: [town(-3,rect(-2,35),rect(-3,35.5)), town(-2)] } };
  const display = regionalManifest(manifest);
  assert.deepEqual(display.bounds, [-3,37,-1,37.5]);
  assert.equal(display.boundary.coordinates.length, 1);
  assert.deepEqual(display.regional.municipalities, [town(-3), town(-2)]);
  assert.deepEqual(display.bookmarks, [{label:"Terque"}]);
  assert.equal(manifest.regional.municipalities[0].geometry.coordinates.length, 3);
  assert.equal(manifest.bounds, undefined);
});

test("remove the whole detached sea margin while retaining other coasts, islets and holes", () => {
  const land = [...rect(-3,36.5), ...rect(-2.8,36.6)];
  const nearCoast = rect(-1.9,36.6);
  const margin = [[[-3.04,36.12],[-3.24,35.93],[-3.04,35.76],[-2.81,35.93],[-3.04,36.12]]];
  const archive = { type: "MultiPolygon", coordinates: [margin, land, nearCoast] };
  assert.deepEqual(mainlandGeometry(archive).coordinates, [land, nearCoast]);
  assert.equal(archive.coordinates.length, 3);
  const legacy = { type:"Polygon", coordinates:land };
  assert.equal(mainlandGeometry(legacy), legacy);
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
