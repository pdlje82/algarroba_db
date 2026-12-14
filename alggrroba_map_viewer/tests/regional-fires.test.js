import test from "node:test";
import assert from "node:assert/strict";
import { activeFires, filterFires, fireFilters } from "../src/regional-fires.js";

const event = (id, year, status, ha) => ({
  id,
  geometry: { type: ha == null ? "Point" : "MultiPolygon" },
  properties: { start: year + "-07-04", status, mappedAreaHa: ha, studyAreaHa: ha },
});
const first = event("alhama", 2014, "Official perimeter", 300);
const second = event("terque", 2019, "Official mapped perimeter", 50);
const satellite = event("effis", 2024, "Provisional satellite perimeter", 20);
const location = event("point", 2026, "Reported location", null);
const part = (id, ha, x) => ({ id, ha, coordinates: [x, 0],
  geometry: { type: "MultiPolygon", coordinates: [[[[x, 0], [x, 1], [x + 1, 0], [x, 0]]]] },
});
const catalogue = {
  features: [first, second, satellite, location],
  parts: {
    alhama: [part("A", 150, 2), part("B", 100, 1), part("C", 50, 0)],
    terque: [part("C", 50, 0)], effis: [part("B", 20, 1)], point: [{ id: "A", ha: null }],
  },
  analysis: { alhama: { history: true, detailed: true, comparison: true }, terque: { comparison: true } },
};

test("a cross-boundary fire has one active geometry and one marker on the largest active part", () => {
  const clipped = activeFires(catalogue, ["B", "C"]);
  assert.deepEqual(clipped.map(f => f.id), ["alhama", "terque", "effis"]);
  assert.equal(clipped[0].properties.studyAreaHa, 150);
  assert.deepEqual(clipped[0].properties.coordinates, [1, 0]);
  assert.equal(clipped[0].geometry.coordinates.length, 2);
  assert.equal(first.properties.studyAreaHa, 300);
  assert.deepEqual(activeFires(catalogue, ["A", "B", "C"]), catalogue.features);
  assert.equal(activeFires(catalogue, ["A"])[1], location);
  assert.deepEqual(activeFires(catalogue, []), []);
  assert.equal(activeFires({features: catalogue.features}, ["A"]), catalogue.features);
});

test("year, municipality, full area, source and available evidence work together", () => {
  const filter = filters => filterFires(catalogue.features, { ...fireFilters, ...filters }, catalogue.parts, catalogue.analysis);
  assert.deepEqual(filter({ from: "2014", to: "2019", municipality: "C", min: "50", max: "50" }), [second]);
  assert.deepEqual(filter({ type: "official" }), [first, second]);
  assert.deepEqual(filter({ type: "satellite" }), [satellite]);
  assert.deepEqual(filter({ evidence: "detailed" }), [first]);
  assert.deepEqual(filter({ evidence: "history" }), [first]);
  assert.deepEqual(filter({ evidence: "comparison" }), [first, second]);
  assert.deepEqual(filter({ evidence: "none" }), [satellite, location]);
  assert.deepEqual(filter({ type: "location", min: "1" }), []);
});
