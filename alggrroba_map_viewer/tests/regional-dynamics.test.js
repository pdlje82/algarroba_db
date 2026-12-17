import test from "node:test";
import assert from "node:assert/strict";
import { regionalManifest } from "../src/regional.js";
import { dynamicsBadge, dynamicsFrameText, dynamicsInputText, dynamicsRule, scopeDynamicsLayer,
  trendEvidence, yearRuns } from "../src/regional-dynamics.js";
import { layerStatus } from "../src/layer-status.js";
import { entryTitle, frameDescription, timeline } from "../src/timeline.js";
import { fieldCatalogue } from "../src/field-library.js";
import { guideFor } from "../src/layer-descriptions.js";
import { pixelFrame, readProbes } from "../src/probe-values.js";

const ids = ["eco-annual","eco-amplitude","eco-summer","eco-trend","eco-median","eco-sensitivity",
  "eco-stability","eco-winter","eco-contrast","eco-quality"];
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

test("all ten vegetation layers retain the original dates and show partial coverage separately",()=>{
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

test("regional vegetation labels distinguish observation periods from output years and preserve map keys",()=>{
  const periods = {
    "eco-winter":["Dec 2019–Feb 2020",/January and February/,/preceding December/],
    "eco-contrast":["Dec 2019–Feb 2020 minus Jul–Sep 2020",/\+0.15 NDVI/,/greener winters/],
    "eco-stability":["2018–2020",/standard deviation/,/three consecutive valid years without a mapped fire/],
    "eco-quality":["Jan–Dec 2020",/divides by 12/,/zero observed months/],
  };
  for (const [id,[label,method,rule]] of Object.entries(periods)) {
    const sample = extended(2020);
    delete sample.values;
    sample.regionalOnly = true;
    sample.asset = sample.regionalTile;
    const legend = [{text:"0",color:"#123456"}];
    const item = scopeDynamicsLayer({...layer(id,[original(2019),sample]),legend},outside);
    assert.deepEqual(item.legend,legend);
    const [row] = timeline(item,{}, {years:["2020"]});
    assert.equal(entryTitle(row,item),label);
    assert.equal(row.frame.vegetationPeriod,label);
    assert.equal(row.frame.values,undefined);
    assert.equal(row.date,"2020-12-31");
    assert.equal(sample.label,"2020");
    assert.equal(dynamicsBadge(item,row.frame).label,"2020 · Provisional");
    assert.match(guideFor(item).processing,method);
    assert.match(dynamicsRule(id),rule);
    assert.deepEqual(pixelFrame("andarax",{layer:item,frame:row.frame,mode:"filled"}),{
      archive:"andarax",layer:id,asset:"regional-2020",regionalRevision:"revision",
      mode:"ndvi",interval:"year",captured:"2020-12-31",
    });
  }
});

test("observation quality distinguishes zero observed months from missing data in probe readings",async()=>{
  const points=[0,1,2].map(n=>({lon:-2.3+n/100,lat:37}));
  const signal=new AbortController().signal;
  const readings=await readProbes(JSON.stringify({points}),signal,null,true,async()=>({
    readings:[0,100*8/12,null].map((value,i)=>({...points[i],available:true,width:1,height:1,
      layer:"eco-quality",provisional:i===1,unit:"%",x:[0,1,0,0,0,0],y:[0,0,-1,0,0,0],values:[value]})),
  }));
  assert.deepEqual(readings,[
    {text:"0 %",info:"0 of 12 months observed"},
    {text:"66.7 %",info:"Provisional · 8 of 12 months observed"},
    {text:"No data",info:""},
  ]);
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

test("the selected date distinguishes original, partial, provisional and validated coverage",()=>{
  const source = layer("eco-annual",[original(2019), extended(2020,0,false), extended(2021,1), extended(2022,0,true)]);
  source.dynamicsInputs = {blocks:3,fullYears:2,validated:1};
  const result = scopeDynamicsLayer(source,region);
  assert.equal(dynamicsBadge(result).label,"Provisional");
  assert.deepEqual(result.frames.map(f=>dynamicsBadge(result,f).label),
    ["2019 · Original area","2020 · Partial area","2021 · Provisional","2022 · Ready"]);
  assert.match(dynamicsInputText(result),/2 of 3 saved blocks.*1 of 3 validated/);
  const added = scopeDynamicsLayer(source,outside);
  assert.deepEqual(added.dynamicsScope.missingYears,[2019]);
  assert.equal(added.frames.length,3);
});

test("trend evidence distinguishes year gaps and variable annual support",()=>{
  const frame = extended(2025);
  const counts = {2008:2,2009:2,2010:2,2011:2,2012:2,2020:2,2021:2,2022:1,2023:2,2024:2,2025:2};
  Object.assign(frame.regionalDynamics,{firstYear:2008,lastYear:2025,minYears:10,maxYears:11,yearBlockCounts:counts});
  const result = scopeDynamicsLayer(layer("eco-trend",[frame]),outside);
  assert.equal(yearRuns([2009,2008,2009,2012]),"2008–2009, 2012");
  const evidence = trendEvidence(frame.regionalDynamics);
  assert.equal(evidence.gaps,"2013–2019");
  assert.equal(evidence.range,"10–11");
  assert.deepEqual(evidence.rows.find(row=>row.year === 2022),{year:2022,blocks:1});
  assert.match(dynamicsFrameText(result,frame),/2008–2012, 2020–2025/);
  assert.doesNotMatch(dynamicsFrameText(result,frame),/2008–2025/);
  assert.equal(trendEvidence({firstYear:2008,lastYear:2025}),null);
});
