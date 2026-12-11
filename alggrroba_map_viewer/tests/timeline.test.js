import assert from "node:assert/strict";
import test from "node:test";
import { frameDescription, hasSatelliteGaps, nextPlayableIndex, slots, timeline } from "../src/timeline.js";

const manifest = {
  start: "2017-01-01", end: "2017-01-20",
  coverage: [["2017-01-01", "2017-01-20"]],
};

function capture(date, coverage) {
  return { asset: "observation-" + date, captured: date, label: date, coverage };
}

test("weekly slots end on Mondays and Thursdays and mark the open final slot", () => {
  const values = slots("2017-01-01", "2017-01-06");
  assert.deepEqual(values, [
    { start: "2017-01-01", date: "2017-01-02", partial: false },
    { start: "2017-01-03", date: "2017-01-05", partial: false },
    { start: "2017-01-06", date: "2017-01-06", partial: true },
  ]);
});

test("valid coverage chooses the winner, then reuse preserves the real acquisition and asset", () => {
  const layer = { kind: "satellite", frames: [
    capture("2017-01-03", 90), capture("2017-01-04", 96), capture("2017-01-05", 96), capture("2017-01-08", 12),
  ] };
  const observations = timeline(layer, manifest);
  assert.equal(observations[0].status, "gap");
  assert.equal(observations[1].frame.captured, "2017-01-05");
  assert.equal(observations[2].status, "reused");
  assert.equal(observations[2].frame, observations[1].frame);
  assert.match(frameDescription(observations[2], layer), /Reused from 5 Jan 2017 · 4 days old/);
});

test("unprepared windows break carry-forward and same-month comparisons use captures", () => {
  const layer = { kind: "satellite", frames: [capture("2017-01-04", 100), capture("2017-01-18", 93)] };
  const incomplete = { ...manifest, coverage: [["2017-01-01", "2017-01-05"], ["2017-01-14", "2017-01-20"]] };
  const entries = timeline(layer, incomplete);
  assert.equal(entries.find((item) => item.date === "2017-01-09").status, "unprepared");
  assert.equal(entries.find((item) => item.date === "2017-01-16").status, "gap");
  assert.deepEqual(timeline(layer, incomplete, { filter: "1" }).map((entry) => entry.date), ["2017-01-04", "2017-01-18"]);
});

test("an isolated capture remains playable between unprepared windows", () => {
  const layer = { kind: "satellite", coverage: [["2017-01-04", "2017-01-04"], ["2017-01-14", "2017-01-20"]],
    frames: [capture("2017-01-04", 90), capture("2017-01-18", 85)] };
  assert.equal(hasSatelliteGaps(layer, manifest), true);
  assert.equal(hasSatelliteGaps({ ...layer, coverage: manifest.coverage }, manifest), false);
  assert.deepEqual(timeline(layer, manifest, { cadence: "captures" }).map((entry) => entry.date), ["2017-01-04", "2017-01-18"]);
  const entries = timeline(layer, manifest);
  const first = nextPlayableIndex(entries, -1, 1);
  const next = nextPlayableIndex(entries, first, 1);
  assert.equal(entries[first].frame.captured, "2017-01-04");
  assert.equal(entries[next].date, "2017-01-16");
  assert.equal(entries[next].status, "gap");
  assert.equal(nextPlayableIndex(entries, next, -1), first);
});

test("weather gaps cannot reuse the previous measured rainfall", () => {
  const wet = { ...capture("2017-01-05", null), interval: "slot", start: "2017-01-03", days: 3 };
  const daily = { ...capture("2017-01-05", null), interval: "daily" };
  const layer = { kind: "weather", frames: [wet, daily] };
  assert.equal(timeline(layer, manifest).find((item) => item.date === "2017-01-09").status, "weather-gap");
  assert.equal(timeline(layer, manifest, { cadence: "daily" })[0].frame, daily);
});
