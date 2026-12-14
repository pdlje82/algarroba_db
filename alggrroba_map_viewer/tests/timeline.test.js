import assert from "node:assert/strict";
import test from "node:test";
import { playCachedTimeline } from "../src/playback-cache.js";
import { entryTitle, frameDescription, hasSatelliteGaps, layerYears, nextPlayableIndex, slots, timeline, upcomingFrames } from "../src/timeline.js";

const manifest = {
  start: "2017-01-01", end: "2017-01-20",
  coverage: [["2017-01-01", "2017-01-20"]],
};

function capture(date, coverage) {
  return { asset: "observation-" + date, captured: date, label: date, coverage };
}

test("look-ahead buffers distinct prepared captures and wraps only in loop mode", () => {
  const first = capture("2017-01-02", 90);
  const second = capture("2017-01-05", 96);
  const third = capture("2017-01-12", 80);
  const series = [
    { frame: first, status: "observed" }, { frame: second, status: "observed" },
    { frame: second, status: "reused" }, { status: "unprepared" }, { frame: third, status: "observed" },
  ];
  assert.deepEqual(upcomingFrames(series, 1, false, 3), [third]);
  assert.deepEqual(upcomingFrames(series, 4, true, 2), [first, second]);
  assert.deepEqual(upcomingFrames(series, 4, false, 2), []);
});

test("sparse Landsat months remain available for inspection and can be skipped during playback", async () => {
  const june = { ...capture("2011-06-15", 70), interval: "month", periodStart: "2011-06-01", periodEnd: "2011-06-30" };
  const august = { ...capture("2011-08-15", 46.59), interval: "month", periodStart: "2011-08-01", periodEnd: "2011-08-31",
    acquisitions: [{ platform: "landsat-7" }], dataSource: "USGS Landsat" };
  const sentinel = { ...capture("2017-01-02", 25), interval: "3-day", periodStart: "2017-01-01", periodEnd: "2017-01-03" };
  const layer = { kind: "satellite", mixedCadence: true, ndviSeries: {}, frames: [june, august, sentinel] };
  const series = timeline(layer, manifest);
  assert.deepEqual(series.map(({ frame }) => frame), [june, august, sentinel]);
  assert.match(frameDescription(series[1], layer), /46\.6% coverage · Landsat 7 scan-line gaps/);
  assert.equal(nextPlayableIndex(series, 0, 1), 1);
  assert.equal(nextPlayableIndex(series, 0, 1, true), 2);
  assert.deepEqual(upcomingFrames(series, 0, false, 3, true), [sentinel]);

  const visited = [];
  const cache = { lookAhead: 2, decode: async () => ({ close() {} }) };
  await playCachedTimeline(cache, series, 0, {
    fps: 25, loop: false, signal: new AbortController().signal, skipSparseMonths: true,
    present: (index) => visited.push(index),
  });
  assert.deepEqual(visited, [0, 2]);
});

test("year choices come from the layer and can skip intervening surveys", () => {
  const layer = { kind: "event", frames: ["2007-04-01", "1956-06-01", "1977-08-03", "2007-05-01"].map(day => capture(day)) };
  assert.deepEqual(layerYears(layer), ["1956", "1977", "2007"]);
  assert.deepEqual(timeline(layer, manifest, { years: ["2007", "1956"] }).map(entry => entry.date),
    ["1956-06-01", "2007-04-01", "2007-05-01"]);
  assert.equal(timeline(layer, manifest, { years: [] }).length, 4);
});

test("rainfall playback includes 1961 and ignores the satellite archive's later start date", () => {
  const frames = Array.from({length: 65 * 12 + 8}, (_, i) =>
    capture(new Date(Date.UTC(1961, i, 1)).toISOString().slice(0, 10)));
  const rain = {kind: "event", frames};
  assert.equal(layerYears(rain).length, 66);
  assert.equal(timeline(rain, manifest)[0].date, "1961-01-01");
  assert.equal(timeline(rain, manifest, {years: ["1961", "2026"]}).length, 20);
  assert.equal(timeline(rain, manifest, {from: "1961-01-01", through: "1990-12-31"}).length, 360);
  assert.equal(layerYears({frames: frames.slice(47 * 12)})[0], "2008");
});

test("year filters use the playback date while keeping the original observation for a slot", () => {
  const archive = { start: "2016-12-29", end: "2017-01-05", coverage: [["2016-12-29", "2017-01-05"]] };
  const layer = { kind: "satellite", frames: [capture("2016-12-29", 90), capture("2017-01-05", 95)] };
  const entries = timeline(layer, archive, { years: ["2017"] });
  assert.deepEqual(entries.map(entry => entry.date), ["2017-01-02", "2017-01-05"]);
  assert.equal(entries[0].status, "reused");
  assert.equal(entries[0].frame.captured, "2016-12-29");
  assert.deepEqual(timeline(layer, archive, { years: ["2016"], filter: "winter" }).map(entry => entry.date),
    ["2016-12-29"]);
});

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

test("gap-filled maps report same-day observations and the date of a held composite", () => {
  const layer = { kind: "satellite" };
  const frame = { ...capture("2017-01-05", 99), gapQuality: { observed: 63, areaPixels: 100 } };
  assert.equal(frameDescription({ frame, status: "observed" }, layer),
    "Composite 5 Jan 2017 · 99.0% coverage · 63.0% same day");
  assert.equal(frameDescription({ frame, status: "reused", age: 4 }, layer),
    "Held composite from 5 Jan 2017 · 4 days old");
});

test("additional NDVI observations play by capture date and preserve the original twice-weekly selection", () => {
  const original = capture("2017-01-03", 62);
  const supplemental = { ...capture("2017-01-05", 67), supplemental: true, pixelsAdded: 40 };
  const layer = { kind: "satellite", frames: [original, supplemental] };
  const captures = timeline(layer, manifest, { cadence: "captures" });
  assert.deepEqual(captures.map(({ frame }) => frame), [original, supplemental]);
  assert.equal(frameDescription(captures[1], layer), "Additional capture 5 Jan 2017 · 40 new pixels");
  assert.equal(timeline(layer, manifest)[1].frame, original);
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

test("three-day NDVI keeps blank windows and matches the same calendar day across years", () => {
  function window(periodStart, captured, periodEnd, coverage = 90) {
    return { ...capture(captured, coverage), interval: "3-day", periodStart, periodEnd };
  }
  const layer = {
    kind: "satellite", ndviSeries: { days: 3 },
    frames: [window("2019-02-27", "2019-02-28", "2019-03-01"),
      window("2020-02-28", "2020-02-29", "2020-03-01", 0),
      window("2021-02-28", "2021-03-01", "2021-03-02")],
  };
  assert.equal(hasSatelliteGaps(layer, manifest), false);
  assert.equal(timeline(layer, manifest).length, 3);
  const matched = timeline(layer, manifest, { cadence: "same-season", monthDay: "02-29", from: "2020-01-01" });
  assert.deepEqual(matched.map((entry) => entry.date), ["2020-02-29", "2021-02-28"]);
  assert.match(frameDescription(matched[0], layer), /No supported NDVI/);
  assert.equal(matched[1].frame.captured, "2021-03-01");
  const years = ["2021", "2019"];
  assert.deepEqual(timeline(layer, manifest, { cadence: "same-season", monthDay: "02-29", years })
    .map(entry => entry.date), ["2019-02-28", "2021-02-28"]);
});

test("monthly NDVI preserves blank frames and compares the same calendar month", () => {
  function month(captured, start, end, coverage) {
    return { ...capture(captured, coverage), interval: "month", periodStart: start, periodEnd: end };
  }
  const february = month("2008-02-15", "2008-02-01", "2008-02-29", 87);
  const march = month("2008-03-16", "2008-03-01", "2008-03-31", 0);
  const nextFebruary = month("2009-02-14", "2009-02-01", "2009-02-28", 95);
  const layer = {
    title: "Greenness · Monthly NDVI since 2008", kind: "satellite", ndviSeries: { cadence: "monthly" },
    frames: [february, march, nextFebruary],
  };
  const regular = timeline(layer, manifest, { cadence: "regular" });
  assert.equal(regular.length, 3);
  assert.equal(nextPlayableIndex(regular, 0, 1), 1);
  assert.equal(entryTitle(regular[1], layer), "March 2008");
  assert.deepEqual(layerYears(layer), ["2008", "2009"]);
  assert.deepEqual(timeline(layer, manifest, { years: ["2008"], filter: "2" }).map(entry => entry.frame), [february]);
  assert.deepEqual(timeline(layer, manifest, { years: ["2009"], filter: "3" }), []);
  assert.match(frameDescription(regular[1], layer), /1 Mar 2008 to 31 Mar 2008 · No supported NDVI/);
  const sameMonth = timeline(layer, manifest, { cadence: "same-season", monthDay: "02-29" });
  assert.deepEqual(sameMonth.map(({ date, frame }) => [date, frame]),
    [["2008-02-29", february], ["2009-02-28", nextFebruary]]);
});
