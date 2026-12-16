import test from "node:test";
import assert from "node:assert/strict";
import { era5InputAction, era5InputStatus, ndviDates, orderedProducts, orderedSeries, weatherStatus } from "../src/import-order.js";
import { seriesDetail } from "../src/ndvi-workflow.js";

test("weather card separates saved coverage, incomplete products and provider checks", () => {
  const product = { id: "pti-weather", layers: ["rain", "min", "max"] };
  const status = { through: "2026-12-16", weatherChecks: {}, layerOutputs: {
    rain: { through: "2026-09-30" }, min: { through: "2026-08-31" },
  }};
  assert.equal(weatherStatus(status, product).through, null);
  status.layerOutputs.max = status.layerOutputs.rain;
  assert.deepEqual(weatherStatus(status, product), { through: "2026-08-31", checked: null, needsCheck: true });
  status.weatherChecks[product.id] = status.through;
  assert.equal(weatherStatus(status, product).needsCheck, false);
  status.through = "2026-12-17";
  assert.equal(weatherStatus(status, product).needsCheck, true);
  assert.equal(weatherStatus(status, { ...product, id: "rgb" }), null);
});

test("staged ERA5-Land observations can be newer than one or more published maps", () => {
  const product = { id: "era5-land-weather", layers: ["rain", "min", "max"] };
  const status = { through: "2026-12-16", weatherChecks: { [product.id]: "2026-12-16" },
    era5Inputs: { through: "2026-12-11", consolidated: "2026-09-30", checked: "2026-12-16" },
    layerOutputs: { rain: { through: "2026-12-11" }, min: { through: "2021-12-31" }, max: { through: "2026-12-11" } } };
  const old = weatherStatus(status, product);
  assert.deepEqual(old, { through: "2021-12-31", checked: null, needsCheck: true });
  assert.equal(era5InputStatus(status, old.through, null).ready, true);
  assert.equal(era5InputStatus(status, null, null).ready, true);
  status.layerOutputs.min = status.layerOutputs.max;
  const published = weatherStatus(status, product);
  assert.equal(published.needsCheck, false);
  assert.equal(era5InputStatus(status, published.through, null).ready, false);
});

test("revised provisional ERA5-Land data need publication even on the same end date", () => {
  const product = { id: "era5-land-weather", layers: ["rain", "min", "max"] };
  const date = { through: "2026-12-11" };
  const status = { state: "complete", through: "2026-12-16", weatherChecks: { [product.id]: "2026-12-16", "pti-weather": "2026-12-16" },
    era5Inputs: { ...date, checked: "2026-12-16", needsPublication: true },
    layerOutputs: { rain: date, min: date, max: date } };
  assert.deepEqual(weatherStatus(status, product), { through: date.through, checked: null, needsCheck: true });
  assert.equal(era5InputStatus(status, date.through, null).ready, true);
  assert.equal(weatherStatus(status, { ...product, id: "pti-weather" }).needsCheck, false);
  status.era5Inputs.needsPublication = false;
  assert.equal(weatherStatus(status, product).needsCheck, false);
  assert.equal(era5InputStatus(status, date.through, null).ready, false);
  delete status.era5Inputs;
  assert.equal(weatherStatus(status, product).needsCheck, false);
});

test("weather retries check the preview again and require explicit confirmation", () => {
  assert.equal(era5InputAction(null, false).path, "preview");
  assert.deepEqual(era5InputAction(null, true), { path: "preview", label: "Retry weather preview" });
  assert.equal(era5InputAction({ blocked: "Storage" }, false).path, "preview");
  assert.deepEqual(era5InputAction({ steps: ["Check weather"] }, true), { path: "start", label: "Confirm weather download" });
});

test("ERA5-Land input progress stays separate from satellites and other analysis jobs", () => {
  const status = { state: "running", products: ["ndvi"], era5Inputs: null };
  const active = { state: "running", jobs: ["era5Inputs"], done: 2, total: 4 };
  assert.equal(era5InputStatus(status, null, null).running, false);
  const weather = era5InputStatus(status, null, active);
  assert.equal(weather.job.done, 2);
  assert.equal(weather.running, true);
  assert.equal(weather.ready, false);
  assert.equal(era5InputStatus(status, null, { ...active, state: "failed" }).failed, true);
  const trees = era5InputStatus(status, null, { ...active, jobs: ["trees"] });
  assert.equal(trees.otherJob, true);
  assert.equal(trees.job, null);
});

test("the original NDVI total is independent of batch progress and supplemental screening", () => {
  const status = {
    products: ["ndvi"], captures: 669, checkedWindows: 1039, extraNdvi: { imported: 379 },
    layerOutputs: { ndvi: { frames: 1048 } },
  };
  assert.deepEqual(ndviDates(status), { total: 1048, regular: 669, extra: 379 });
  for (const products of [["ndvi", "rgb"], ["rgb"]]) {
    assert.deepEqual(ndviDates({ ...status, products }), { total: 1048 });
  }
  assert.deepEqual(ndviDates({ ...status, captures: 666 }), { total: 1048 });
  assert.deepEqual(ndviDates({ layerOutputs: { ndvi: { frames: 14 } } }), { total: 14 });
  assert.deepEqual(ndviDates({}), { total: 0 });
});

test("products follow sidebar groups, keeping packages together and unlisted products available", () => {
  const layer = (id) => ({ id });
  const product = (id, layers = [id]) => ({ id, layers });
  const catalogue = [
    { label: "Climate", items: [product("weather", ["rain", "temperature"])] },
    { label: "Images", items: [product("rgb"), product("legacy"), product("ndvi")] },
  ];
  const sidebar = [
    ["Vegetation", [layer("ndvi"), layer("saved-series"), layer("rgb")]],
    ["Water", [layer("rain"), layer("temperature")]],
  ];
  const result = orderedProducts(catalogue, sidebar);
  assert.deepEqual(result.map(({ label, items }) => [label, ...items.map(({ id }) => id)]),
    [["Vegetation", "ndvi", "rgb"], ["Water", "weather"], ["Images", "legacy"]]);
  assert.deepEqual(orderedProducts(catalogue, []), catalogue);
});

test("regular series follow the available sidebar entries with a stable fallback during loading", () => {
  const series = { monthly: { layer: "m" }, saved: { layer: "s" }, hls: { layer: "h" } };
  assert.deepEqual(orderedSeries(series), ["hls", "monthly"]);
  assert.deepEqual(orderedSeries(series, [["Greenness", [{ id: "m" }, { id: "h" }, { id: "s" }]]]),
    ["monthly", "hls"]);
  assert.deepEqual(orderedSeries({ hls: series.hls }), ["hls"]);
});

test("a previous HLS conflict is distinguished from a current lock or download failure", () => {
  const detail = "Map preparation stopped. Three-day HLS is already running. Wait for it to finish, then start this build.";
  assert.match(seriesDetail({ detail }, null), /was running/);
  assert.equal(seriesDetail({ detail }, "hls"), detail);
  assert.equal(seriesDetail({ detail: "Offline" }, null), "Offline");
});
