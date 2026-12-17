import test from "node:test";
import assert from "node:assert/strict";
import { guideFor, weatherCoverage } from "../src/layer-descriptions.js";
import { layerStatus, wildfireSources } from "../src/layer-status.js";
import { rainfallLayers } from "../src/regional.js";
import { fields } from "../src/field-library.js";

test("mainland weather uses its real date range and separates absent dates from partial cells", () => {
  const days = { first:"1990-01-01",last:"1990-01-03",days:2,missing:["1990-01-02"],
    municipalities:{a:{days:2,completeDays:1},b:{days:2,completeDays:2}} };
  const layer = {id:"era5-land-tmin",sourceUrl:"https://eodc.eu/product/",weatherDays:days,
    values:{dayDefinition:"Final through 1990-01-02. Later days are preliminary."}};
  assert.match(guideFor(layer).processing,/1990-01-01 to 1990-01-03.*hourly/);
  assert.doesNotMatch(guideFor(layer).processing,/2017/);
  assert.match(guideFor(layer).preprocessing,/preliminary/);
  const text = weatherCoverage(days,[{id:"a"},{id:"b"}]);
  assert.match(text,/2 of 2.*every mapped day/);
  assert.match(text,/blank.*1 municipality\./);
  assert.match(text,/entire mainland · 1/);
  assert.doesNotMatch(weatherCoverage(days,[{id:"b"}]),/blank/);
});

test("ERA5-Land layers identify the actual archive and explain the final and provisional periods", () => {
  for (const id of ["era5-land-rain", "era5-land-tmin", "era5-land-tmax"]) {
    const item = { id, kind: "weather", sourceUrl: "https://eodc.eu/product/", values: {
      sourceRelease: "Copernicus ERA5-Land · EODC Orbit hourly data from 2017 through 2026-12-11",
      dayDefinition: "Final through 2026-09-30. Later days are preliminary.",
    } };
    const guide = guideFor(item);
    assert.equal(guide.source, item.values.sourceRelease);
    assert.match(guide.preprocessing, /2026-09-30.*preliminary/);
    assert.match(guide.processing, /hourly data.*2017.*CSIC.*cross-checks/);
    assert.doesNotMatch(guide.source, /CSIC|2022/);
    const input = layerStatus(item, { layers: [item] }, {}).inputs[0];
    assert.equal(input.provider, "EODC Orbit");
    assert.equal(input.access.label, "Public catalogue");
    for (const [sourceUrl, provider] of [["https://cds.climate.copernicus.eu/", "Copernicus Climate Data Store"],
      ["https://thredds.climate.ifca.es/catalog/", "CSIC PTI-Clima public catalogue"]]) {
      const old = { id, sourceUrl };
      assert.equal(layerStatus(old, { layers: [old] }, {}).inputs[0].provider, provider);
      assert.doesNotMatch(guideFor(old).source, /EODC/);
      if (provider.startsWith("CSIC")) assert.match(guideFor(old).preprocessing, /CSIC.*2021/);
    }
  }
});

test("MTN25 explains the offline overlay without pointing to the retired Andarax map", () => {
  const guide = guideFor({ id: "mtn25", regionalReference: true }, {}, "andarax");
  assert.match(guide.source, /IGN.*CNIG.*1:25,000.*MTN25/);
  assert.match(guide.processing, /4 m.*offline.*opacity/);
  assert.match(guide.compare, /OpenStreetMap/);
  assert.doesNotMatch(guide.compare, /standard topographic/i);
});

test("the field library, fire overlay and regional studies have specific guides", () => {
  const ids = new Set([
    ...fields.flatMap(([, , , groups]) => groups.flatMap(([, , items]) => items))
      .filter(id => !id.startsWith("gador-") && id !== "wildfire-ndvi"),
    "wildfires", "topography", "topography-wide", "mtn25", "osm", "rgb", "ndmi", "aerial", "al20-ams-series-b",
    "elevation", "relief", "hillshade", "slope", "aspect", "runoff", "soils", "watercourses", "ragol",
    "eco-winter", "eco-contrast", "eco-quality", "eco-hatch",
    ...["pti", "era5-land"].flatMap(id => ["rain", "tmin", "tmax"].map(key => id + "-" + key)),
    ...["hydro", "winter", "spring", "summer", "autumn", "custom", "confidence"].map(key => "eco-rain-" + key),
    ...["canopy", "height", "score", "support"].map(key => "regional-tree-1234567890abcdef-" + key),
  ]);
  for (const id of ids) {
    const guide = guideFor({ id });
    for (const field of ["source", "preprocessing", "processing", "use", "compare"]) {
      assert.ok(guide[field]?.trim(), id + " needs " + field);
      assert.doesNotMatch(guide[field], /undefined|NaN|no description|alongside its legend/);
    }
  }
  assert.match(guideFor({ id: "ndvi" }, {}, "alhama").processing, /repeated time slot/);
  assert.match(guideFor({ id: "eco-canopy", source: "Copernicus Tree Cover Density" }).source, /Copernicus/);
  assert.match(guideFor({ id: "eco-canopy", source: "Su et al." }).source, /Su et al/);
  const mixed = guideFor({ id: "eco-canopy", source: "Su et al. · GEDI and Sentinel + Copernicus Tree Cover Density" });
  assert.match(mixed.source, /Su et al.*Copernicus/);
  assert.match(mixed.processing, /2017–2021.*Copernicus/);
  assert.match(mixed.use, /switch between sources/);
  assert.match(guideFor({ id: "regional-tree-1234567890abcdef-score" }).processing, /45.*30/);
  assert.equal(guideFor({ id: "new-layer", note: "Archive notes" }).use, "Archive notes");
});

test("rainfall guides use the saved analysis periods, independent of the displayed date", () => {
  const manifest = { eco: { rain: {
    months: [1,2,3,4,5,6,7,8,9,10,11,12], periodA: [2008,2016], periodB: [2017,2025], trendYears: [2008,2025],
  } } };
  const guide = id => guideFor({ id: "eco-rain-" + id }, manifest);
  assert.match(guide("difference").use, /Jan–Dec.*2017–2025.*minus.*2008–2016/);
  assert.match(guide("trend").use, /2008–2025.*mm per decade/);
  assert.match(guide("confidence").processing, /95%/);
  assert.match(guide("anomaly").processing, /2008–2025/);
  const spec = { first: "2025-01-01", count: 1, palette: [[-50, "#82401c"], [50, "#184280"]] };
  const region = { key: "area", rainfall: { ready: true, periods: { trend: spec, difference: spec, confidence: spec },
    difference: { months: [12,1,2], periodA: [2010,2013], periodB: [2022,2025], trendYears: [2011,2025] } } };
  const [trend, change, confidence] = rainfallLayers(region, []);
  assert.equal(trend.title, "Rainfall trend");
  assert.equal(change.frames[0].periodStart, "2009-12-01");
  assert.equal(trend.frames[0].periodStart, "2010-12-01");
  assert.equal(change.frames[0].label, "2022–2025 − 2010–2013");
  assert.match(guideFor(change, manifest).use, /Dec–Feb.*2022–2025.*2010–2013/);
  assert.match(guideFor(trend, manifest).use, /Dec–Feb.*2011–2025/);
  assert.match(guideFor(trend, manifest).processing, /±50 mm per decade/);
  assert.match(guideFor(confidence, manifest).use, /2011–2025/);
  assert.equal(layerStatus(trend, manifest, null).inputs[0].access.label, "Public catalogue");
});

test("wildfire details count only records in the active selection", () => {
  const manifest = { wildfires: { available: true, regional: { available: true },
    sources: [{ name: "Original", records: 21 }] } };
  const sources = wildfireSources(["REDIAM", "Copernicus EFFIS", "REDIAM"].map(source => ({ properties: { source } })));
  const item = { id: "wildfires", sources };
  assert.equal(guideFor(item).source, "REDIAM, Copernicus EFFIS");
  assert.deepEqual(layerStatus(item, manifest, null).inputs.map(row => row.onDisk.detail), ["2 records", "1 record"]);
  assert.deepEqual(layerStatus({ ...item, sources: [] }, manifest, null).inputs, []);
});
