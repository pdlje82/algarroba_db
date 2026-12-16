import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest } from "../src/regional.js";
import { dynamicsBadge, dynamicsFrameText, dynamicsRule, scopeDynamicsLayer } from "../src/regional-dynamics.js";
import { layerStatus } from "../src/layer-status.js";
import { frameDescription, timeline } from "../src/timeline.js";
import { fieldCatalogue } from "../src/field-library.js";

const ids = ["eco-annual","eco-amplitude","eco-summer","eco-trend","eco-median","eco-sensitivity"];
const town = (x, overlap, proposed = true) => ({
  id: String(x), proposed, area: 10, overlap,
  geometry: { type:"MultiPolygon", coordinates: [[[[x,37],[x+1,37],[x+1,37.5],[x,37.5],[x,37]]]] },
});
const region = { municipalities:[town(-3,4),town(-2,0),town(-1,0,false)] };
const outside = { municipalities:[town(-2,0)] };
const original = year => ({
  asset:"original-"+year, captured:year+"-12-31", interval:"year",
  periodStart:year+"-01-01", periodEnd:year+"-12-31", coverage:98.1,
  label:String(year), values:{path:"original-value.tif"},
});
const extended = (year, provisional=1, complete=false) => ({
  ...original(year), regionalTile:"regional-"+year, regionalRevision:"revision",
  regionalDynamics:{blocks:2, municipalities:["-2"], provisional, complete},
});
const layer = (id,frames) => ({id,kind:"event",title:id,frames,regionalDynamics:true});

test("all six vegetation layers retain the original dates and show partial coverage separately",()=>{
  const vegetation = fieldCatalogue(ids.map(id => ({ id }))).find(field => field.id === "veg");
  assert.deepEqual(new Set(vegetation.groups.find(group => group.id === "dynamics").items.map(item => item.id)), new Set(ids));
  const manifest = regionalManifest({
    layers:ids.map(id=>layer(id,[original(2018),extended(2019,id==="eco-sensitivity"?0:1)])),
    regional:region,
  });
  for (const l of manifest.layers) {
    const status=layerStatus(l,manifest);
    assert.equal(status.ready,true);
    assert.equal(status.sourceSummary,"Saved monthly NDVI");
    assert.equal(status.badge.label,l.id==="eco-sensitivity"?"Partial area":"Provisional");
    const rows=timeline(l,manifest);
    assert.equal(rows.length,2);
    assert.equal(rows[1].frame.values.path,"original-value.tif");
    assert.match(l.note,/Raster downloads cover the original/);
    assert.match(frameDescription(rows[0],l),/Original area only/);
    assert.match(frameDescription(rows[1],l),/1 of 2 added areas with data/);
    assert.doesNotMatch(frameDescription(rows[1],l),/98.1/);
  }
});

test("a municipality outside the original map lists only years with additional data",()=>{
  const base=layer("eco-annual",[original(2018),extended(2019),original(2020),extended(2021)]);
  const result=scopeDynamicsLayer(base,outside);
  assert.deepEqual(timeline(result,{}).map(r=>r.date),["2019-12-31","2021-12-31"]);
  assert.equal(base.frames.length,4);
  const status=layerStatus(result,{layers:[result]});
  assert.equal(status.history.frameCount,2);
  assert.deepEqual(status.history.coverage,[["2019-01-01","2019-12-31"],["2021-01-01","2021-12-31"]]);
  assert.match(dynamicsFrameText(result,result.frames[0]),/Provisional/);
  assert.equal(dynamicsBadge(result).label,"Provisional");
});

test("validation and preview-only selections cannot appear as zero or ready",()=>{
  const base=layer("eco-sensitivity",[original(2018)]);
  const empty=scopeDynamicsLayer(base,outside);
  assert.equal(empty.kind,undefined);
  assert.equal(empty.frames.length,0);
  assert.equal(layerStatus(empty,{layers:[empty]}).ready,false);
  assert.equal(dynamicsBadge(empty).label,"Awaiting validation");
  assert.match(dynamicsRule(empty.id),/validated/);
  assert.equal(dynamicsBadge(scopeDynamicsLayer(base,{municipalities:[town(-1,0,false)]})).label,"Preview only");
  assert.equal(dynamicsBadge(scopeDynamicsLayer(base,region)).label,"Original area");
  assert.equal(scopeDynamicsLayer(base,{municipalities:[town(-3,10)]}),base);
});

test("a new trend frame carries a stable asset, regional year span and separate coverage",()=>{
  const frame=extended(2025,0,true);
  frame.regionalOnly=true;
  frame.regionalDynamics.firstYear=2008;
  frame.regionalDynamics.lastYear=2024;
  delete frame.asset;
  delete frame.values;
  const result=scopeDynamicsLayer(layer("eco-trend",[frame]),outside);
  assert.equal(result.frames[0].asset,"regional-2025");
  assert.equal(result.frames[0].values,undefined);
  assert.equal(result.partialArea,false);
  assert.equal(dynamicsBadge(result).label,"Ready");
  assert.match(dynamicsFrameText(result,result.frames[0]),/2008–2024/);
  assert.match(dynamicsRule(result.id),/eight/);
  assert.match(dynamicsRule("eco-median"),/three consecutive/);
});
