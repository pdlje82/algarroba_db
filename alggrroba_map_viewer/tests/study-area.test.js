import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { boundsOf, fitBounds, outlinePath, previewData, searchKey, selectionStats, zoomAt } from "../src/study-area.js";

const source = JSON.parse(readFileSync(new URL("../src/study-boundaries.json", import.meta.url)));
const data = previewData(source, { boundaryKey: source.boundaryKey, hasMonthly: true });
const proposal = data.items.filter(item => item.proposed);

test("the complete municipalities include both provinces, neighbours and a 72-place proposal", () => {
  assert.equal(new Set(data.items.map(item => item.id)).size, 119);
  assert.equal(proposal.length, 72);
  for (const name of ["Almería", "Tabernas", "Níjar", "Sorbas", "Bacares", "Trevélez", "Adra", "Terque"]) {
    assert.ok(proposal.find(item => item.name === name));
  }
  assert.equal(searchKey("  TREVÉLEZ "), "trevelez");
  assert.ok(data.items.every(item => item.bounds.every(Number.isFinite) && item.coverage >= 0 && item.coverage <= 1));
  assert.ok(boundsOf(proposal)[3] < 50000, "mainland framing");
  const raw = source.municipalities.find(item => item.name === "Almería");
  const mainland = raw.polygons.filter(([ring]) => ring[0][1] > 4020000);
  assert.ok(mainland.length && mainland.length < raw.polygons.length);
  assert.equal(data.items.find(item => item.name === "Almería").path, outlinePath(mainland));
});

test("estimate costs only for land outside the matching monthly footprint", () => {
  const { area, overlap, disk, transfer } = selectionStats(proposal);
  assert.equal(Math.round(area), 5527);
  assert.equal(Math.round(overlap), 991);
  assert.deepEqual(disk.map(Math.round), [45, 59]);
  assert.deepEqual(transfer.map(Math.round), [68, 159]);
  assert.deepEqual(selectionStats([]).disk, [0, 0]);
  assert.equal(selectionStats(proposal.filter(i => i.name === "Terque")).extra, 0);
  assert.equal(selectionStats(proposal.filter(i => ["Tabernas", "Almería"].includes(i.name))).overlap, 0);
  for (const hasMonthly of [false, true]) {
    const other = previewData(source, { hasMonthly, boundaryKey: "changed" });
    assert.equal(other.outline, "");
    assert.equal(other.coverageKnown, !hasMonthly);
    assert.equal(selectionStats(other.items).overlap, 0);
  }
});

test("framing honours disjoint polygons and zoom keeps the terrain under the pointer", () => {
  const items = data.items.filter(i => ["Trevélez", "Níjar"].includes(i.name));
  const bounds = boundsOf(items);
  const view = fitBounds(bounds, 800, 600);
  assert.ok((bounds[2]-bounds[0])*view.scale < 800);
  const next = zoomAt(view, 2, 45, -72, .0005);
  assert.ok(Math.abs((view.x + 45/view.scale) - (next.x + 45/next.scale)) < .01);
  assert.ok(Math.abs((view.y - 72/view.scale) - (next.y - 72/next.scale)) < .01);
});
