import test from "node:test";
import assert from "node:assert/strict";
import { osmDefaults, setOsm } from "../src/terrain-osm.js";
import { osmStatus } from "../src/layer-status.js";

test("the overlay can upgrade an older surroundings-only snapshot in place", () => {
  const sources = new Map(), layers = new Map();
  const map = {
    on() {}, off() {},
    getSource: id => sources.get(id),
    addSource: (id, value) => sources.set(id, value),
    removeSource: id => sources.delete(id),
    getLayer: id => layers.get(id),
    addLayer: layer => layers.set(layer.id, structuredClone(layer)),
    removeLayer: id => layers.delete(id),
    getLayoutProperty: (id, key) => layers.get(id).layout[key],
    setLayoutProperty: (id, key, value) => { layers.get(id).layout[key] = value; },
    setPaintProperty: (id, key, value) => { (layers.get(id).paint ??= {})[key] = value; },
  };
  const visible = () => [...layers.values()].filter(layer => layer.layout.visibility === "visible");
  const groups = () => new Set(visible().map(layer => layer["source-layer"]));
  const ring = { revision: "old", tiles: ["ring"] };
  const current = { revision: "new", tiles: ["both"], studyOverlay: true };
  const overlay = { ...osmDefaults, enabled: true, opacity: 65 };
  const context = new Set(["main", "roads", "streets", "paths", "settlements", "places"]);

  assert.equal(osmStatus({ osm: ring }).ready, false);
  assert.equal(osmStatus({ osm: current }).ready, true);
  setOsm(map, ring, false, overlay);
  assert.equal(sources.size, 0);
  setOsm(map, ring, true, overlay);
  assert.deepEqual(groups(), context);

  setOsm(map, current, true, overlay);
  assert.equal(sources.size, 1);
  assert.deepEqual([...sources.values()][0].tiles, ["both"]);
  assert.deepEqual(groups(), new Set([...context, "study-water", "study-places"]));
  setOsm(map, current, false, overlay);
  assert.deepEqual(groups(), new Set(["study-water", "study-places"]));
  for (const { type, paint } of visible()) {
    assert.equal(paint[type === "symbol" ? "icon-opacity" : "line-opacity"], 0.65);
  }
  setOsm(map, current, false, { ...overlay, roads: true, places: false, water: false });
  assert.deepEqual(groups(), new Set(["study-roads", "study-main"]));
  setOsm(map, current, true, { ...overlay, opacity: 0 });
  assert.deepEqual(groups(), context);
  setOsm(map, null, false, overlay);
  assert.equal(sources.size + layers.size, 0);
});
