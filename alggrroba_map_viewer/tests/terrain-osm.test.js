import test from "node:test";
import assert from "node:assert/strict";
import { firstOsmLayer, osmDefaults, setOsm } from "../src/terrain-osm.js";
import { osmStatus } from "../src/layer-status.js";

function fakeMap() {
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
  return { map, sources, layers, visible, groups };
}

test("the overlay can upgrade an older surroundings-only snapshot in place", () => {
  const { map, sources, layers, visible, groups } = fakeMap();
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

test("surroundings and reference details use complementary municipal filters", () => {
  const { map, layers, visible } = fakeMap();
  const meta = { revision: "region", municipal: true, studyOverlay: true, ids: ["a", "b"], tiles: ["both"],
    bounds: [-3.54, 35.76, -1.64, 37.48] };
  const overlay = { ...osmDefaults, enabled: true };
  const selection = { ids: ["b"], key: "2" };
  const included = ["in", ["get", "nationalcode"], ["literal", ["b"]]];
  const show = (context, options, area) => setOsm(map, meta, context, options, "study-outline", area);
  show(true, overlay, selection);
  const south = map.getSource("terrain-osm").bounds[1];
  assert.ok(south > 36.12 && south < 36.5, "avoid fetching offshore labels without affecting the coast");
  assert.equal(meta.bounds[1], 35.76);
  assert.equal(firstOsmLayer(map), "terrain-osm-settlements");
  assert.deepEqual(layers.get("terrain-osm-main-neighbour").filter, ["!", included]);
  assert.deepEqual(layers.get("terrain-osm-study-water").filter, included);
  assert.deepEqual(layers.get("terrain-osm-places-neighbour").filter,
    ["all", ["<=", ["get", "label_zoom"], ["zoom"]], ["!", included]]);
  show(true, osmDefaults, selection);
  assert.ok(visible().every(layer => !layer.id.includes("-study-") && !layer.id.includes("water")));
  show(false, overlay, selection);
  assert.ok(visible().every(layer => layer.id.includes("-study-")));
  show(true, overlay, { ids: meta.ids, key: "3" });
  assert.ok(!visible().some(layer => layer.id.endsWith("-neighbour")));
  show(true, overlay, { ids: ["a","preview"], key: "5" });
  assert.equal(firstOsmLayer(map), "terrain-osm-settlements-neighbour");
  assert.ok(!layers.has("terrain-osm-main"));
  setOsm(map, { ...meta, revision: "old", municipal: false }, true, osmDefaults, "study-outline", selection);
  assert.equal(visible().length, 0);
});
