import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { clipRecords, eligibleRecords, restorationView, overlaySettings, through } from "../src/gador.js";

const items = ["plantations", "projects", "postfire"].flatMap(name =>
  JSON.parse(readFileSync(new URL("../data/gador-" + name + ".geojson", import.meta.url))).features);
const all = overlaySettings({ plantations: true, projects: true, restoration: true });
const box = (x, y, w) => [[x,y], [x+w,y], [x+w,y+w], [x,y+w], [x,y]];
const district = { type: "Polygon", coordinates: [box(-3.1, 36.5, 1)] };

test("the three local overlays keep verified activity distinct from mapped boundaries", () => {
  const clipped = clipRecords(items, district);
  assert.equal(clipped.length, 14);
  assert.equal(clipped.filter(r => r.geometry).length, 11);
  assert.equal(clipped.filter(r => r.properties.evidence === "documented").length, 0);
  const projects = eligibleRecords(clipped, overlaySettings({projects:true}));
  assert.equal(projects.length, 4);
  assert.ok(projects.every(r => r.geometry.type === "Point"));
  const [hill, reference] = eligibleRecords(clipped, overlaySettings({restoration:true}));
  assert.equal(hill.geometry.type, "Point");
  assert.equal(reference.properties.evidence, "context");
  assert.equal(reference.properties.areaHa, 702.5);
  assert.equal(reference.properties.forests.length, 3);
  assert.throws(() => clipRecords([{...hill, geometry: district}], district));
  assert.throws(() => clipRecords([hill, hill], district));
});

test("records follow each pane's date and rewind without leaking future planting sites", () => {
  const available = eligibleRecords(items, all);
  assert.deepEqual(eligibleRecords(items, overlaySettings()), []);
  assert.equal(through(available, "", true), 0);
  for (const [date, count] of [["2008-01-01",6], ["2016-11-01",7], ["2018-12-29",8],
    ["2019-07-13",8], ["2022-04-01",9], ["2023-02-24",10], ["2023-02-25",11], ["2012-01-01",6]]) {
    assert.equal(through(available, date, true), count, date);
  }
  assert.equal(through(available, "2008-01-01", false), 11);
  const main = restorationView(items, available, 11, "gador-gatuna");
  const reference = restorationView(items, available, 6, "gador-gatuna");
  assert.equal(main.visible.get("gador-gatuna"), "selected");
  assert.equal(main.catalogue, reference.catalogue);
  assert.ok(!reference.visible.has("gador-gatuna"));
  assert.equal(restorationView(items, available, 0), null);
});

test("municipal clipping respects holes and preserves the full record and reported areas", () => {
  const area = { type: "MultiPolygon", coordinates: [[box(0,0,4), box(1,1,1).reverse()]] };
  const make = (id, evidence, geometry) => ({ type: "Feature", geometry,
    properties:{id, evidence, group:"projects", start:"2000-01-01", areaHa:25, source:"test", url:"https://example.org"} });
  const result = clipRecords([
    make("inside","location",{type:"Point",coordinates:[3,3]}),
    make("hole","location",{type:"Point",coordinates:[1.5,1.5]}),
    make("partial","documented",{type:"Polygon",coordinates:[box(3,3,3)]}),
    make("unknown","record",null),
  ], area);
  assert.equal(result[1].outside,true);
  assert.equal(result[1].geometry,null);
  assert.equal(result[3].outside,undefined);
  assert.equal(result[2].properties.areaHa,25);
  assert.deepEqual(result[2].geometry.coordinates, [[box(3,3,1)]]);
  assert.equal(eligibleRecords(result,all).length,2);
});
