import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest } from "../src/regional.js";
import { detailInterval, isDetailedJob, observationBadge, ndviScope } from "../src/regional-ndvi.js";
import { layerStatus } from "../src/layer-status.js";
import { frameDescription, layerYears, timeline } from "../src/timeline.js";
import { pixelFrame, readProbes } from "../src/probe-values.js";
import { api } from "../src/eco.js";

const town = { id: "town", area: 10, proposed: true, geometry: {
  type: "MultiPolygon", coordinates: [[[[-3,37],[-2,37],[-2,38],[-3,38],[-3,37]]]],
} };
const capture = (day, checked = 0, withData = 0) => ({
  captured: day, asset: "ndmi-" + day + "-original",
  regionalCoverage: { total: 1, checked, withData, provisional: 0, retained: 0 },
  ...(withData && { regionalTile: "rg-a-ndmi-" + day, regionalRevision: "r1" }),
});
function fixture(overlap, frames) {
  const layer = { id: "ndmi", kind: "satellite", resolution: "20 m", frames,
    coverage: [["2017-01-01", "2026-03-01"]], archiveStatus: { through: "2026-03-01" } };
  const manifest = regionalManifest({ regional: { municipalities: [{...town, overlap}] }, layers: [layer] });
  return { manifest, layer: manifest.layers[0] };
}

test("NDMI extensions count the original dates even before the first municipal map", () => {
  const { layer, manifest } = fixture(0, [capture("2020-02-02"), capture("2021-08-03")]);
  assert.equal(layer.kind, undefined);
  assert.deepEqual(layer.frames, []);
  assert.equal(layer.regionalNdvi, undefined);
  assert.equal(layer.regionalMoisture.job, "ndmi");
  assert.equal(layer.regionalMoisture.dates, 2);
  assert.equal(layer.regionalMoisture.checked, 0);
  assert.equal(ndviScope(layer, manifest.regional.municipalities), null);
  assert.ok(isDetailedJob(layer.regionalMoisture.job));
  assert.deepEqual(detailInterval(layer.regionalMoisture.source), {first:"2020-02-01", through:"2020-02-29"});
});

test("disjoint selections show only regional moisture dates and the original source span stays separate", () => {
  const frames = [capture("2019-01-06", 1), capture("2020-02-18", 1, 1), capture("2021-07-12")];
  const { layer, manifest } = fixture(0, frames);
  assert.deepEqual(layerYears(layer), ["2020"]);
  assert.deepEqual(layer.coverage, [["2020-02-18", "2020-02-18"]]);
  assert.equal(layerStatus(layer, manifest).history.through, "2020-02-18");
  assert.equal(layer.regionalMoisture.checked, 2);
  assert.equal(layer.regionalMoisture.available, 1);
  assert.equal(observationBadge(layer.regionalMoisture).label, "Partial area");
  assert.deepEqual(detailInterval(layer.regionalMoisture.source), {first:"2021-07-01", through:"2021-07-12"});
  const [entry] = timeline(layer, manifest, {cadence:"captures"});
  assert.equal(frameDescription(entry, layer), "1/1 area checked · 1 with data");
  assert.equal(frames.length, 3);
});

test("NDMI retries the earliest retained map even when every date has been checked", () => {
  const kept = capture("2017-03-07", 1, 1);
  kept.regionalCoverage.retained = 1;
  const { layer } = fixture(2, [capture("2017-02-15", 1), kept, capture("2017-06-08", 1, 1)]);
  assert.equal(layer.regionalMoisture.checked, 3);
  assert.equal(observationBadge(layer.regionalMoisture).label, "Previous maps kept");
  assert.deepEqual(detailInterval(layer.regionalMoisture.source), {first:"2017-03-01", through:"2017-03-31"});
});

test("mixed NDMI selections keep source dates and distinguish checked clouds from usable pixels", () => {
  const { layer, manifest } = fixture(2, [capture("2024-01-10", 1), capture("2024-03-02", 1, 1)]);
  assert.equal(layer.frames.length, 2);
  assert.equal(layer.partialArea, false);
  assert.equal(observationBadge(layer.regionalMoisture).label, "All dates checked");
  assert.match(frameDescription({frame:layer.frames[0]}, layer), /0 with data/);
  const held = {frame:layer.frames[1], status:"reused", date:"2024-03-07"};
  assert.match(frameDescription(held, layer), /Reused from 2 Mar 2024 · 1\/1 area checked/);
  const status = layerStatus(layer, manifest, { state:"complete", products:["ndmi"],
    productGroups:[{items:[{id:"ndmi",layers:["ndmi"]}]}], extraNdvi:{state:"running"} });
  assert.equal(status.jobId, "selected");
  assert.equal(status.productId, "ndmi");
  assert.equal(status.sourceSummary, "Copernicus Sentinel-2");
  assert.equal(status.history.sourceDates, undefined);
  assert.equal(fixture(10, [capture("2020-02-01")]).layer.regionalMoisture, null);
  assert.equal(fixture(2, [{captured:"2018-02-01"}]).layer.regionalMoisture, null);
});

test("probes use the exact moisture asset, revision, date and index in either archive", async () => {
  const layer = {id:"ndmi"};
  const frame = capture("2018-07-15", 1, 1);
  const original = pixelFrame("andarax", {layer, frame:capture(frame.captured), mode:"ndvi"});
  assert.equal(original.mode, "ndmi");
  assert.equal(original.asset, frame.asset);
  const source = pixelFrame("andarax", {layer, frame, mode:"difference"});
  const points = [{lon:-2.8,lat:37.1}];
  const [reading] = await readProbes(JSON.stringify({...source, points}), new AbortController().signal,
    "test", true, async (path, body) => {
      assert.equal(path, "pixels");
      assert.deepEqual(body, {archive:"andarax", layer:"ndmi", mode:"ndmi", captured:frame.captured,
        asset:frame.regionalTile, regionalRevision:"r1", points, compact:true});
      return {readings:[{...points[0],available:true,width:1,height:1,unit:"NDMI",
        x:[0,1,0,0,0,0],y:[0,0,-1,0,0,0],values:[-.204]}]};
    });
  assert.equal(reading.text, "-0.204 NDMI");
});

test("only legacy original NDMI probes retry without a view, keeping the moisture asset", async t => {
  const requests = [];
  t.mock.method(globalThis, "fetch", async (_url, {body}) => {
    requests.push(JSON.parse(body));
    return requests.length === 2 ? Response.json({unit:"NDMI"}) :
      Response.json({error:"Unknown observation view."}, {status:400});
  });
  const point = {layer:"ndmi", mode:"ndmi", asset:"ndmi-2020-02-13-x", lon:-2.8, lat:37};
  assert.equal((await api("pixels", point, "test")).unit, "NDMI");
  assert.deepEqual(requests[1], {layer:"ndmi", asset:point.asset, lon:point.lon, lat:point.lat});
  await assert.rejects(api("pixels", {...point, asset:"rg-a-ndmi-2020-02-13"}, "test"), /Unknown observation/);
  assert.equal(requests.length, 3);
});
