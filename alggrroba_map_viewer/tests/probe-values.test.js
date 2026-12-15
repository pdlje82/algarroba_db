import assert from "node:assert/strict";
import test from "node:test";
import { pixelFrame, pixelText, probeReader, readProbes, showReadings } from "../src/probe-values.js";

const frame = {archive:"andarax", asset:"rainfall", layer:"eco-rain", captured:"2020-06-01", interval:"month", mode:"rain"};
const points = Array.from({length:65}, (_, i) => ({lon:-3+i/100, lat:37}));
const key = n => JSON.stringify({...frame, points:points.slice(0,n)});
const cell = (point, value) => ({...point, available:true, width:1, height:1, unit:"mm",
  x:[0,1,0,0,0,0], y:[0,0,-1,0,0,0], values:[value]});

test("probes display through 4 fps and resume on pause even at high speed", () => {
  for (const fps of [1, 4, 4.1, 12, 25]) {
    assert.equal(showReadings(true, fps), fps <= 4);
    assert.equal(showReadings(false, fps), true);
  }
});

test("read keys identify date, interval, mode and regional tile even when the map asset is reused", () => {
  const {asset, captured, interval, mode} = frame;
  const source = {frame:{asset, captured, interval}, layer:{id:frame.layer}, mode};
  assert.deepEqual(pixelFrame(frame.archive, source), frame);
  source.frame.regionalTile = "regional";
  source.mode = "trend";
  assert.deepEqual(pixelFrame(frame.archive, source), {...frame, asset:"regional", mode:"trend"});
});

test("vegetation probes refresh on an expanded map and distinguish interrupted local trend years", async () => {
  const source = {frame:{regionalTile:"rg-1-trend-2025-12-31", captured:"2025-12-31", regionalRevision:"first"},
    layer:{id:"eco-trend"},mode:"ndvi"};
  const request = () => JSON.stringify({...pixelFrame("andarax",source),points:points.slice(0,1)});
  const first=request();
  source.frame.regionalRevision="second";
  assert.notEqual(request(),first);
  const [reading]=await readProbes(request(),new AbortController().signal,"token",true,async (path,body) => {
    assert.equal(body.regionalRevision,"second");
    return {readings:[{...cell(points[0],-.0123), unit:"NDVI/decade", provisional:true,
      eligibleYears:[2008,2009,2010,2011,2012,2014,2021,2022,2023]}]};
  });
  assert.deepEqual(reading,{text:"-0.0123 NDVI/decade",info:"Provisional · Local map years 2008–2012, 2014, 2021–2023"});
});

test("readings retain zero, category labels and unit-specific precision", () => {
  assert.equal(pixelText({unit:"mm"}, {raw:0}), "0 mm");
  assert.equal(pixelText({unit:"dimensionless"}, {raw:.46666}), "0.4667");
  assert.equal(pixelText({unit:"%/decade"}, {raw:-2.37}), "-2.4 %/decade");
  assert.equal(pixelText({unit:"percentage points"}, {raw:1.26}), "1.3 percentage points");
  assert.equal(pixelText({}, {raw:2,label:"Linear estimate"}), "Linear estimate");
  for (const raw of [null, undefined, NaN]) assert.equal(pixelText({}, {raw}), "No data");
});

test("batches are bounded, authenticated and ordered across the 64-point boundary", async () => {
  const {signal} = new AbortController();
  let offset = 0;
  const result = await readProbes(key(65), signal, "token", true, async (path, body, token, passedSignal) => {
    assert.equal(path, "pixels");
    assert.equal(token, "token");
    assert.equal(passedSignal, signal);
    assert.deepEqual(body, {...frame, compact:true, points:points.slice(offset,offset+64)});
    return {readings:body.points.map(point => cell(point,offset++))};
  });
  assert.deepEqual(result.map(r => r.text), points.map((_,i) => i+" mm"));
  await assert.rejects(readProbes(key(2), signal, "token", true, async () => ({readings:[]})), /Incomplete/);
});

test("cell evidence and source dates survive beside unavailable or failed readings", async () => {
  const result = await readProbes(key(4), new AbortController().signal, "token", true, async () => ({readings:[
    {...cell(points[0],12.39), evidence:[2], evidenceLabels:{2:"Estimated"},
      epoch:"2020-06-01", firstDay:[1], lastDay:[4], sourceDates:["2020-06-01"]},
    {available:false}, {available:false,error:"Read failed"},
    {...cell(points[3],7), sourceDates:["2020-06-03"]},
  ]}));
  assert.deepEqual(result[0], {text:"12.4 mm", info:"Estimated · 2020-06-02 – 2020-06-05"});
  assert.equal(result[1].text, "—");
  assert.deepEqual(result[2], {text:"Unavailable", info:"Read failed", failed:true});
  assert.deepEqual(result[3], {text:"7 mm", info:"2020-06-03"});
});

test("older servers receive individual points and one failed request does not drop the next", async () => {
  const calls = [];
  const {signal} = new AbortController();
  const result = await readProbes(key(3), signal, "token", false, async (...args) => {
    calls.push(args);
    if (calls.length === 2) throw new Error("Missing file");
    return cell(points[calls.length-1], calls.length);
  });
  assert.deepEqual(calls, points.slice(0,3).map(p => ["pixels", {...frame, compact:true, ...p}, "token", signal]));
  assert.deepEqual(result.map(r => r.text), ["1 mm", "Unavailable", "3 mm"]);
  assert.equal(result[1].failed, true);
});

test("aborting a read prevents further requests on both current and older servers", async () => {
  for (const batch of [true,false]) {
    const controller = new AbortController();
    let calls = 0;
    await assert.rejects(readProbes(key(65), controller.signal, "token", batch, async (_, body) => {
      calls++;
      controller.abort();
      if (!batch) throw new Error("Request cancelled");
      return {readings:body.points.map(point => cell(point,0))};
    }), {name:"AbortError"});
    assert.equal(calls, 1);
  }
});

test("playback waits for the current read, skips intermediate frames and publishes only the latest", async () => {
  const started = [], published = [];
  const reader = probeReader(id => new Promise(resolve => started.push({id,resolve})));
  const publish = rows => published.push(rows);
  for (const id of ["A","B","C"]) reader.request(id,publish);
  assert.deepEqual(started.map(s => s.id), ["A"]);
  started[0].resolve([{text:"A"}]);
  await Promise.resolve();
  assert.deepEqual(started.map(s => s.id), ["A","C"]);
  assert.deepEqual(published, []);
  started[1].resolve([{text:"C"}]);
  await Promise.resolve();
  assert.deepEqual(published, [[{text:"C"}]]);
  assert.deepEqual(reader.cached("A"), [{text:"A"}]);
  reader.request("A",publish);
  assert.equal(started.length, 2);
});

test("hiding values cancels the in-flight and queued reads and discards late results", async () => {
  const calls = [], published = [];
  const reader = probeReader((id,signal) => new Promise(resolve => calls.push({signal,resolve})));
  reader.request("A", rows => published.push(rows));
  reader.request("B", rows => published.push(rows));
  reader.request(null);
  assert.equal(calls[0].signal.aborted, true);
  calls[0].resolve([{text:"A"}]);
  await Promise.resolve();
  assert.equal(reader.cached("A"), undefined);
  assert.equal(calls.length, 1);
  assert.deepEqual(published, []);
});

test("failed requests and batches with individual errors are retried, successful frames are bounded", async () => {
  let count = 0;
  const reader = probeReader(async id => {
    if (++count === 1) throw new Error("Offline");
    if (count === 2) return [{text:id}, {failed:true}];
    return [{text:id}];
  });
  const read = id => new Promise(resolve => reader.request(id,resolve));
  assert.deepEqual(await read("A"), [{text:"Unavailable", info:"Offline", failed:true}]);
  assert.equal(reader.cached("A"), undefined);
  assert.equal((await read("A"))[1].failed, true);
  assert.equal(reader.cached("A"), undefined);
  assert.deepEqual(await read("A"), [{text:"A"}]);
  for (let i=0; i<32; ++i) await read(String(i));
  assert.equal(reader.cached("A"), undefined);
  assert.deepEqual(reader.cached("31"), [{text:"31"}]);
});
