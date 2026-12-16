import test from "node:test";
import assert from "node:assert/strict";
import { ndviDates, orderedProducts, orderedSeries, weatherStatus } from "../src/import-order.js";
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
