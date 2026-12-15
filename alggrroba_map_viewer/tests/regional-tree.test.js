import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest } from "../src/regional.js";
import { timeline } from "../src/timeline.js";

const town = (overlap, proposed = true) => ({
  area: 10, overlap, proposed,
  geometry: { type: "MultiPolygon", coordinates: [[[[-3,37],[-2,37],[-2,37.5],[-3,37.5],[-3,37]]]] },
});
const original = { asset: "eco-score-2014", captured: "2014-12-31", year: 2014, interval: "year" };
const mainland = { asset: "eco-widescore-2020", captured: "2020-12-31", year: 2020, interval: "year",
  regionalTile: "eco-widescore-2020", regionalTree: true, coverage: 82, values: {path: "region.tif"} };

test("tree model retains its published mainland grid and excludes old surveys outside Andarax", () => {
  for (const id of ["eco-score", "eco-support", "eco-hatch", "eco-canopy", "eco-height"]) {
    const layer = {id, regionalTree: true, frames: [original, mainland], kind: "event", note: "Input"};
    const select = municipality => regionalManifest({
      layers: [layer], regional: { municipalities: [municipality] },
    }).layers[0];
    const mixed = select(town(1));
    assert.deepEqual(timeline(mixed, {}).map(row => row.date), ["2014-12-31", "2020-12-31"]);
    const added = select(town(0));
    assert.deepEqual(added.frames, [mainland]);
    assert.equal(added.partialArea, true);
    assert.match(added.note, /full approved mainland/);
    const preview = select(town(0, false));
    assert.equal(preview.kind, undefined);
    assert.deepEqual(preview.frames, []);
    assert.deepEqual(layer.frames, [original, mainland]);
  }
});
