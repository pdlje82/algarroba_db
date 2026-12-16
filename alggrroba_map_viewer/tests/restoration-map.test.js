import test from "node:test";
import assert from "node:assert/strict";
import { validateStyleMin } from "@maplibre/maplibre-gl-style-spec";
import { RestorationMap } from "../src/restoration-map.js";
import { restorationView } from "../src/gador.js";

function pane(catalogue = [stand, place]) {
  const sources = {}, layers = [], updates = [], flags = new Map(), hits = [];
  const map = {
    getSource: id => sources[id] && { setData: data => updates.push(data) },
    addSource: (id, value) => { sources[id] = value; },
    addLayer(layer, before) {
      assert.equal(before, "region-fill", "notes stay above the restoration outlines");
      layers.push(layer);
    },
    setFeatureState: ({ id }, { focus }) => flags.set(id, focus),
    removeFeatureState: ({ id }) => flags.delete(id),
    queryRenderedFeatures(point, options) {
      assert.deepEqual(options.layers, layers.map(layer => layer.id));
      return hits;
    },
  };
  const renderer = new RestorationMap(map);
  return { sources, layers, updates, flags, hits,
    show: (...features) => renderer.update(restorationView(catalogue, features, features.length,
      features.find(f => f.properties.selected)?.properties.id)),
    replace: features => renderer.update(restorationView(features, features, features.length)),
    clear: () => renderer.update(null),
    pick: () => renderer.pick({ x: 1, y: 1 }) };
}

const place = { type: "Feature", properties: { id: "site", group: "projects", evidence: "location" },
  geometry: { type: "Point", coordinates: [-2.7, 36.9] } };
const stand = { type: "Feature", properties: { id: "stand", group: "plantations", evidence: "reconstructed" },
  geometry: { type: "Polygon", coordinates: [[[-2.8, 36.9], [-2.7, 36.9], [-2.7, 37], [-2.8, 36.9]]] } };

test("the restoration map distinguishes provenance and never fills a burn perimeter", () => {
  const { show, layers, sources } = pane();
  show();
  assert.equal(layers.length, 0);
  show(stand, place);
  assert.deepEqual(validateStyleMin({ version: 8, sources, layers }), []);
  assert.ok(layers.every(layer => layer.type !== "fill"));
  const pattern = id => layers.find(l => l.id === "restoration-" + id).paint["line-dasharray"];
  assert.equal(pattern("documented"), undefined);
  assert.ok(pattern("reconstructed")[0] > pattern("reconstructed")[1]);
  assert.ok(pattern("context")[0] < pattern("context")[1]);
  assert.equal(layers.at(-1).type, "circle");
});

test("replaying a site or changing selection uses existing vectors and only visible features respond", () => {
  const main = pane(), reference = pane();
  main.show(stand);
  reference.show(stand);
  main.show(stand, place);
  main.hits.push(place, stand);
  assert.equal(main.pick(), "site");
  assert.equal(main.updates.length, 0);
  assert.deepEqual(Object.values(main.sources)[0].data.features.map(f => f.id), ["stand", "site"]);
  main.show(stand);
  assert.equal(main.pick(), "stand");
  assert.equal(main.flags.has("site"), false);
  main.show(stand, { ...place, properties: { ...place.properties, selected: true } });
  assert.equal(main.flags.get("site"), "selected");
  assert.equal(main.updates.length, 0);
  main.clear();
  assert.equal(main.flags.size, 0);
  assert.equal(main.pick(), undefined);
  assert.equal(reference.flags.get("stand"), "shown");
});

test("changed clipping replaces geometry under the same site id", () => {
  const main = pane();
  main.show(stand);
  const clipped = { type: "MultiPolygon", coordinates: [stand.geometry.coordinates] };
  main.replace([{ ...stand, geometry: clipped }]);
  assert.equal(main.updates[0].features[0].geometry, clipped);
});
