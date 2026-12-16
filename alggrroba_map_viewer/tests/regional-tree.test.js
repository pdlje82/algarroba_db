import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest } from "../src/regional.js";
import { coveragePercent, timeline } from "../src/timeline.js";

test("small mainland gaps and sparse inputs remain distinguishable from full and zero coverage", () => {
  assert.deepEqual([0, 0.0004, 17.628, 99.999, 100].map(coveragePercent), ["0%", "<0.01%", "17.63%", ">99.99%", "100%"]);
});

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

test("a later mainland cover survey extends the 10 m timeline only once the map is published", () => {
  for (const id of ["eco-score", "eco-support", "eco-hatch", "eco-canopy"]) {
    const later = { ...mainland, year:2024, captured:"2024-12-31", canopySource:"Copernicus Tree Cover Density" };
    const [layer] = regionalManifest({ layers:[{id,regionalTree:true,frames:[original,mainland,later],kind:"event"}],
      eco:{treeYears:[2022,2024]}, regional:{municipalities:[town(0)]} }).layers;
    assert.deepEqual(timeline(layer,{}).map(row=>row.frame), [mainland,later]);
    assert.equal(timeline(layer,{}, {years:["2022"]}).length, 0);
    assert.equal(timeline(layer,{}, {years:["2024"]})[0].frame.canopySource, later.canopySource);
  }
});

test("historical scores and support keep their own coverage and only their actual years", () => {
  for (const id of ["eco-history-score","eco-history-support"]) {
    const frames = [2008,2010].map(year => ({
      ...mainland, year, captured:year+"-12-31", periodStart:year+"-01-01", periodEnd:year+"-12-31",
      historySources:["CSIC","Global Pasture Watch"], treeCoverage:{canopy:16,height:82}, proxyCoverage:66,
    }));
    const [layer] = regionalManifest({layers:[{id,regionalTree:true,frames,kind:"event",note:"Input"}],
      regional:{municipalities:[town(0)]}}).layers;
    assert.deepEqual(layer.coverage, [["2008-01-01","2008-12-31"],["2010-01-01","2010-12-31"]]);
    assert.equal(layer.partialArea,true);
    assert.deepEqual(timeline(layer,{}).map(row=>row.frame), frames);
    assert.equal(timeline(layer,{}, {years:["2009"]}).length, 0);
  }
});
