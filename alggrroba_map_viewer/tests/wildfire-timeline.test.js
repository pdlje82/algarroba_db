import assert from "node:assert/strict";
import test from "node:test";
import { frameDescription, timeline } from "../src/timeline.js";
import { firesCrossed, firesInWindow, visibleFires, wildfireDay } from "../src/wildfire-timeline.js";

const event = (id, start, visibleFrom) => ({ id, properties: { start, visibleFrom } });
const features = [
  event("first", "2014-03-25", "2014-03-30"),
  event("second", "2019-07-13", "2019-07-16"),
  event("third", "2020-05-04", "2020-05-04"),
];

test("a playback interval reports every crossed start and a loop resets at the first displayed window", () => {
  assert.deepEqual(firesCrossed(features, "2019-07-12", "2019-07-13"), [features[1]]);
  assert.deepEqual(firesCrossed(features, "2014-04-01", "2020-05-07"), features.slice(1));
  assert.deepEqual(firesCrossed(features, "2020-05-07", "2014-03-31", "2014-03-01"), features.slice(0, 1));
  assert.deepEqual(firesCrossed(features, "2020-05-07", "2008-01-31", "2008-01-01"), []);
  assert.deepEqual(firesCrossed(features, "2019-07-13", "2019-07-13"), []);
});

test("automatic fire alerts skip omitted years and keep events in the selected years", () => {
  assert.deepEqual(firesCrossed(features, "2014-04-01", "2020-05-07", "2020-05-01", ["2014", "2020"]), [features[2]]);
  assert.deepEqual(firesCrossed(features, "2014-04-01", "2020-05-07", "2020-05-01", []), features.slice(1));
});

test("only fires that overlap the displayed window are active, even before mapping", () => {
  const last = { ...features[1], properties: { ...features[1].properties, end: "2019-07-15" } };
  const events = [features[0], last, features[2]];
  const july = { date: "2019-07-12", frame: { periodStart: "2019-07-11", periodEnd: "2019-07-13" } };
  assert.deepEqual(firesInWindow(events, july), [last]);
  assert.deepEqual(firesInWindow(events, { ...july, comparison: true }), []);
  assert.deepEqual(firesInWindow(events, { date: "2019-07-15" }), [last]);
  assert.deepEqual(firesInWindow(events, { date: "2019-07-16" }), []);
  assert.deepEqual(firesInWindow(events, null), []);
});

test("a reported location uses its available date and weekly slots use the whole interval", () => {
  const report = event("report", null, "2020-05-04");
  assert.deepEqual(firesInWindow([report], { start: "2020-05-04", date: "2020-05-07" }), [report]);
  assert.deepEqual(firesInWindow([report], { date: "2020-05-07" }), []);
});

test("mapped perimeters remain visible from their availability date, independently of notices", () => {
  assert.equal(visibleFires(features, "2014-03-25").size, 0);
  assert.equal(visibleFires(features, "2014-03-30").get("first"), "past");
  assert.deepEqual([...visibleFires(features, "2018-01-01").keys()], ["first"]);
  assert.deepEqual([...visibleFires(features, "2019-07-16").keys()], ["first", "second"]);
});

test("rewinding hides later fires even with a selection or an unexpired notice", () => {
  const events = [event("old", "2013-02-06", "2013-02-06"), features[0],
    event("july", "2014-07-19", "2014-07-19"), features[1]];
  const options = { selectedId: "second", activeIds: new Set(["first", "july"]) };
  assert.deepEqual([...visibleFires(events, "2014-07-31", options)],
    [["old", "past"], ["first", "active"], ["july", "active"]]);
  assert.deepEqual([...visibleFires(events, "2014-03-25", options)], [["old", "past"], ["first", "active"]]);
  assert.deepEqual([...visibleFires(events, "2014-01-31", options)], [["old", "past"]]);
  assert.equal(visibleFires(events, "", options).size, 0);
  assert.deepEqual([...visibleFires(events, "", { ...options, comparison: true })], [["second", "selected"]]);
});

test("a calendar month and later three-day map share regular and same-season timelines", () => {
  const historical = { asset: "landsat", captured: "2016-01-16", periodStart: "2016-01-01",
    periodEnd: "2016-01-31", interval: "month", dataSource: "USGS Landsat", coverage: 87 };
  const satellite = { asset: "sentinel", captured: "2017-01-02", periodStart: "2017-01-01",
    periodEnd: "2017-01-03", interval: "3-day", coverage: 94 };
  const layer = { kind: "satellite", ndviSeries: {}, mixedCadence: true, frames: [historical, satellite] };
  const manifest = { start: "2017-01-01", end: "2017-01-03" };
  const regular = timeline(layer, manifest, { cadence: "regular", filter: "winter" });
  assert.deepEqual(regular.map((entry) => entry.frame.asset), ["landsat", "sentinel"]);
  assert.match(frameDescription(regular[0], layer), /USGS Landsat/);
  assert.match(frameDescription(regular[1], layer), /Sentinel-2/);
  const seasonal = timeline(layer, manifest, { cadence: "same-season", monthDay: "01-01" });
  assert.deepEqual(seasonal.map((entry) => entry.date), ["2016-01-01", "2017-01-01"]);
  assert.equal(wildfireDay(seasonal[0]), "2016-01-01");
  assert.equal(wildfireDay(regular[0]), "2016-01-31");
});
