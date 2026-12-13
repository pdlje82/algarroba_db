import test from "node:test";
import assert from "node:assert/strict";
import { layerStatus } from "../src/layer-status.js";

test("the saved HLS build and a failed NASA refresh retain separate sources and dates", () => {
  const item = {
    id: "ndvi-3day-hls", kind: "satellite",
    ndviSeries: { sourceArchive: "public-mirror", acquisitionDates: 1306 },
    archiveStatus: { start: "2020-01-01", through: "2026-12-11", preparedAt: "2026-12-12T00:35:00Z" },
    frames: [{ periodStart: "2020-01-01", periodEnd: "2020-01-03" }],
  };
  const manifest = { layers: [item], ndviSeriesRevisions: { hls: "loaded" } };
  const status = { ndviSeries: { hls: {
    state: "failed", earthdata: true, revision: "loaded", start: "2017-01-01", through: "2026-12-13",
    lastAttemptAt: "2026-12-13T18:35:38Z", detail: "NASA Earthdata reported HTTP 502.",
  } } };
  const result = layerStatus(item, manifest, status);

  assert.equal(result.ready, true);
  assert.equal(result.badge.label, "Update failed");
  assert.equal(result.inputs[0].provider, "Microsoft Planetary Computer");
  assert.equal(result.inputs[0].onDisk.label, "Input cache unverified");
  assert.equal(result.update.nextProvider, "NASA Earthdata (LP DAAC)");
  assert.equal(result.update.checkedDate, "2026-12-13T18:35:38Z");
  assert.equal(result.history.through, "2026-12-11");
  assert.equal(result.history.targetFrom, "2017-01-01");
});

test("a local monthly pilot and a token do not imply a built monthly layer", () => {
  const item = { id: "ndvi-monthly-fused" };
  const pilot = { start: "2025-06-01", through: "2025-06-30", frames: 1 };
  const manifest = { layers: [
    { id: "ndvi", kind: "satellite" },
    { id: "ndvi-3day-hls", kind: "satellite", ndviSeries: { sourceArchive: "public-mirror" } },
  ] };
  const status = { ndviSeries: { monthly: {
    state: "blocked", start: "2008-01-01", through: "2026-11-30", earthdata: true, pilot,
  } } };
  const result = layerStatus(item, manifest, status);

  assert.equal(result.ready, false);
  assert.equal(result.history.through, null);
  assert.equal(result.history.targetThrough, "2026-11-30");
  assert.deepEqual(result.history.pilot, pilot);
  assert.equal(result.inputs[0].name, "NASA HLS v2.0");
  assert.equal(result.inputs[0].access.label, "Token detected");
  assert.equal(result.inputs[0].onDisk.label, "Public-mirror maps saved");
  manifest.layers[1].archiveStatus = { inputCache: { saved: 64, recorded: 120 } };
  const shared = layerStatus(item, manifest, status).inputs[0];
  assert.equal(shared.onDisk.label, "Some crops saved");
  assert.equal(shared.onDisk.detail, "64 of 120 recorded crop files");
  assert.ok(result.inputs.every((source) => source.inMaps.label === "Build pending"));
});

test("raw layers attribute new saved output and job failures only to the matching layer", () => {
  const ndvi = { id: "ndvi", kind: "satellite", frames: [{ captured: "2026-12-10" }] };
  const rainfall = { id: "era5-land-rain" };
  const manifest = { layers: [ndvi], revision: "old" };
  const status = {
    state: "failed", revision: "new", products: ["ndvi"],
    productGroups: [{ items: [
      { id: "ndvi", layers: ["ndvi"] },
      { id: "era5-land-weather", layers: ["era5-land-rain"] },
    ] }],
    layerOutputs: { "era5-land-rain": { frames: 12, through: "2026-12-11" } },
  };
  assert.equal(layerStatus(ndvi, manifest, status).badge.label, "Update failed");

  const result = layerStatus(rainfall, manifest, status);
  assert.equal(result.badge.label, "Ready to load");
  assert.equal(result.history.through, null);
  assert.equal(result.update.through, "2026-12-11");
  assert.equal(result.inputs[0].onDisk.label, "Maps saved");
});

test("gap-filled history compares capture dates including supplemental dates between matching endpoints", () => {
  const raw = { id: "ndvi", kind: "satellite", frames: [
    { captured: "2017-02-15" }, { captured: "2024-07-12", supplemental: true },
    { captured: "2025-03-19" }, { captured: "2026-12-10" },
  ] };
  const filled = { id: "ndvi-filled", kind: "satellite", frames: [
    { captured: "2017-02-15" }, { captured: "2024-07-12" }, { captured: "2026-12-10" },
  ] };
  const manifest = { layers: [raw, filled], gapFillRevision: "built" };
  const status = {
    state: "running", products: ["ndvi"],
    productGroups: [{ items: [{ id: "ndvi", layers: ["ndvi"] }] }],
    gapFill: { state: "idle", revision: "built", captures: 3, sourceCaptures: 4 },
  };
  const original = layerStatus(raw, manifest, status);
  const result = layerStatus(filled, manifest, status);
  assert.equal(original.badge.label, "Updating");
  assert.equal(original.productId, "ndvi");
  assert.equal(result.ready, true);
  assert.equal(result.badge.label, "Update needed");
  assert.equal(result.badge.tone, "warning");
  assert.match(result.update.detail, /1 saved capture is missing/);
  assert.equal(result.history.missingCaptures, 1);
  assert.deepEqual(result.history.sourceDates, original.history.sourceDates);
  assert.deepEqual(result.history.processedDates, ["2017-02-15", "2024-07-12", "2026-12-10"]);

  status.gapFill.sourceCaptures = 5;
  assert.equal(layerStatus(filled, manifest, status).history.missingCaptures, 2);
});

test("only a verified gap-filled revision is current, with live jobs and newer output taking priority", () => {
  const raw = { id: "ndvi", kind: "satellite", frames: [{ captured: "2021-05-01" }] };
  const filled = { id: "ndvi-filled", kind: "satellite", frames: [...raw.frames] };
  const manifest = { layers: [raw, filled], gapFillRevision: "built" };
  const badge = (state, fields) => layerStatus(filled, manifest, {
    gapFill: { state, captures: 1, sourceCaptures: 1, revision: "built", ...fields },
  }).badge;
  assert.equal(badge("complete").label, "Up to date");
  assert.equal(badge("idle").label, "Update needed");
  assert.equal(badge("idle", { preview: true }).label, "Update needed");
  assert.equal(badge("running", { sourceCaptures: 2 }).label, "Updating");
  assert.equal(badge("failed", { sourceCaptures: 2 }).tone, "failed");
  assert.equal(badge("idle", { revision: "new", sourceCaptures: 2 }).label, "Ready to load");
  assert.equal(layerStatus(filled, manifest, null).badge.label, "Saved");

  filled.frames = [{ captured: "2021-05-02" }];
  assert.match(badge("idle").detail, /1 saved capture/);
});

test("a saved three-day series compares original input dates independently of output windows", () => {
  const item = { id: "ndvi-3day-saved", kind: "satellite", mixedCadence: true,
    ndviSeries: { acquisitionDates: 576 }, frames: [{ captured: "2017-01-02" }] };
  const status = {
    ndviSeries: { saved: { state: "complete", frames: 1211 } },
    layerOutputs: { ndvi: { frames: 1041 } },
  };
  const result = layerStatus(item, { layers: [item] }, status);
  assert.equal(result.badge.label, "Update needed");
  assert.match(result.update.detail, /576 Sentinel-2 dates.*1,041/);
  status.layerOutputs.ndvi.frames = 576;
  assert.equal(layerStatus(item, { layers: [item] }, status).badge.label, "Ready");
});

test("the historical Landsat extension retains its earliest prepared frame", () => {
  const item = {
    id: "ndvi-3day-saved", kind: "satellite", mixedCadence: true, historicalThrough: "2016-12-31",
    coverage: [["2017-01-01", "2026-12-11"]],
    archiveStatus: { start: "2017-01-01", through: "2026-12-11" },
    frames: [
      { periodStart: "2017-01-01", periodEnd: "2017-01-03" },
      { periodStart: "2008-01-01", periodEnd: "2008-01-31" },
    ],
  };
  const result = layerStatus(item, { layers: [item] }, null);
  assert.equal(result.sourceSummary, "Landsat · Sentinel-2");
  assert.equal(result.history.from, "2008-01-01");
  assert.deepEqual(result.history.coverage, [["2008-01-01", "2016-12-31"], ["2017-01-01", "2026-12-11"]]);
});

test("an active supplemental import links the observations layer to the supplemental job", () => {
  const item = { id: "ndvi", kind: "satellite" };
  const manifest = { layers: [item] };
  const status = {
    state: "complete", products: ["ndvi"],
    productGroups: [{ items: [{ id: "ndvi", layers: ["ndvi"] }] }],
    extraNdvi: { state: "running" },
  };
  assert.equal(layerStatus(item, manifest, status).jobId, "extraNdvi");
  assert.equal(layerStatus(item, manifest, { ...status, state: "running" }).jobId, "selected");
});

test("wildfire status attributes the saved catalogue only to published source records", () => {
  const item = { id: "wildfires", kind: "event" };
  const manifest = { wildfires: { available: true, sources: [
    { name: "REDIAM · Junta de Andalucía", records: 13 },
    { name: "JRC GlobFire · MODIS", records: 1 },
  ] } };
  const status = layerStatus(item, manifest, null);
  assert.equal(status.sourceSummary, "REDIAM · JRC GlobFire");
  assert.deepEqual(status.inputs.map((input) => input.onDisk.detail), ["13 records", "1 record"]);
  const legacy = layerStatus(item, { wildfires: { available: true } }, null);
  assert.ok(legacy.inputs.every((input) => input.inMaps.label === "Use not recorded"));
});
