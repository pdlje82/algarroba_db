import test from "node:test";
import assert from "node:assert/strict";
import { allTerrain, north, south } from "../src/landscape.js";
import {
  areasFor, bandEdges, directionLabel, presetConfig, resolveComparison,
  pairedMonths, profilePeriods, summariseBands, elevationGradient, csvText,
} from "../src/comparison.js";

const region={ids:["a","b"],municipalities:[{id:"a",name:"West"},{id:"b",name:"East"}]};
const point={type:"Point",coordinates:[-2.7,36.9]};
const polygon={type:"Polygon",coordinates:[[[-3,37],[-2.8,37],[-3,37.1],[-3,37]]]};
const areas=areasFor(region,[{id:"p",geometry:point,properties:{name:"Field"}}],
  [{id:"f",geometry:polygon,properties:{start:"2019-07-13",name:"Fire"}}]);
const start=(mode,area="region",filter=allTerrain)=>presetConfig(mode,area,filter,areas);
const resolve=draft=>resolveComparison(draft,areas);

test("North and south share the original range and municipality, without changing map filters",()=>{
  const filter={...allTerrain,minElevation:400,maxElevation:899,minSlope:15};
  const config=start("slopes","municipality:b",filter);
  const {request,labels}=resolve({...config,match:true});
  assert.equal(request.matchElevation,true);
  assert.deepEqual(labels,{north:"A · North",south:"B · South"});
  assert.deepEqual(request.groups.map(g=>g.municipalities),[["b"],["b"]]);
  assert.deepEqual(request.groups.map(g=>g.terrain),[{...filter,directions:north},{...filter,directions:south}]);
  assert.equal(filter.directions.length,9);
  assert.equal(directionLabel([7,0,1]),"North");
});

test("Elevation ranges are inclusive and cannot be matched across disjoint heights",()=>{
  const c=start("elevation","region",{...allTerrain,minElevation:400,maxElevation:1299});
  assert.deepEqual(resolve(c).request.groups.map(g=>[g.terrain.minElevation,g.terrain.maxElevation]),[[400,899],[900,1299]]);
  assert.match(resolve({...c,match:true}).error,/overlapping/);
  c.groups[0].terrain.minElevation="";
  assert.match(resolve(c).error,/elevation range/);
  c.groups[0].terrain.minElevation="450";
  assert.equal(resolve(c).request.groups[0].terrain.minElevation,450);
  c.groups[1].terrain.directions=[];
  assert.match(resolve(c).error,/direction/);
});

test("Probe and fire selections are restricted to active municipalities",()=>{
  const c=start("places","note:p");
  c.groups[1].area="fire:f";
  const {request,descriptions}=resolve(c);
  assert.deepEqual(request.groups.map(g=>g.geometry),[point,polygon]);
  assert.deepEqual(request.groups.map(g=>g.municipalities),[region.ids,region.ids]);
  assert.match(descriptions.south,/2019-07-13/);
  assert.match(resolve({...c,profile:true}).error,/point/);
  c.groups[1].area="note:p";
  assert.match(resolve(c).error,/identical/);
  c.groups[1].area="note:deleted";
  assert.match(resolve(c).error,/location/);
});

test("Custom and equal elevation boundaries use unique sorted, non-overlapping intervals",()=>{
  const c=start("profile");
  assert.deepEqual(resolve(c).request.bands,[0,400,900,1300,1700,2000,2700,4001]);
  assert.equal(resolve(c).request.groups.length,1);
  assert.deepEqual(bandEdges("custom","250, 450 810"),[0,250,450,810,4001]);
  for(const s of ["","0","4000","980,900","900,900","5.5","x"]) assert.equal(bandEdges("custom",s),null);
  for(const step of [100,200,250,500]) {
    const edges=bandEdges(String(step));
    assert.equal(edges.length,4000/step+1);
    assert.equal(edges.at(-1),4001);
    assert.equal(edges[1],step);
  }
});

test("Monthly chart keeps gaps in the time axis and uses common measured months, including zero",()=>{
  const groups={
    north:{series:[{date:"2020-01-15",rain:0},{date:"2020-03-15",rain:2}]},
    south:{series:[{date:"2020-01-01",rain:4},{date:"2020-04-01",rain:0}]}};
  assert.deepEqual(pairedMonths(groups,"rain"),[
    {date:"2020-01-01",north:0,south:4},
    ...["02","03","04"].map(m=>({date:"2020-"+m+"-01",north:null,south:null})),
  ]);
});

test("Profile computes winter totals on identical complete years and keeps unsupported pairs blank",()=>{
  const winter=(y,mm)=>[y-1+"-12",y+"-01",y+"-02"].map(date=>({date,rain:mm}));
  const north={series:[...winter(2019,0),...winter(2020,5),...winter(2021,3)]};
  const south={series:[...winter(2019,1),...winter(2020,12).slice(1),...winter(2021,5)]};
  const values=profilePeriods([{comparison:{north,south}}],"rain","winter");
  const [band]=summariseBands(values,2019,2021,true);
  assert.deepEqual(band.years,[2019,2021]);
  assert.deepEqual(band.means,[4.5,9]);
  assert.equal(band.diff,4.5);
  assert.deepEqual(summariseBands(values,2020,2020,true)[0].means,[null,null]);
});

test("Rainfall gradient uses actual mean elevations, a common set of years and a minimum of three bands",()=>{
  const rows=[100,400,900].map(elevation=>({
    years:elevation===400?[2019]:[2019,2020],
    comparison:{north:{terrain:{elevation}},south:{terrain:{elevation}}},
    values:{north:new Map([[2019,100+.2*elevation],[2020,999]]),
      south:new Map([[2019,300-.1*elevation],[2020,999]])},
  }));
  const result=elevationGradient(rows,true);
  assert.deepEqual(result.years,[2019]);
  assert.deepEqual(result.slopes.map(v=>Math.round(v)),[20,-10]);
  assert.equal(elevationGradient(rows.slice(1),false),null);
  rows[2].years=[2020];
  assert.equal(elevationGradient(rows,true),null);
});

test("Greenness estimates are opt-in, summer uses a mean, dry periods retain valid zero-day years",()=>{
  const north={series:[6,7,8].map(m=>({date:"2020-0"+m,ndvi:m===7?null:.4,includingEstimates:.5}))};
  const summer=estimated=>profilePeriods([{comparison:{north}}],"ndvi","summer",estimated);
  assert.equal(summer(false)[0].values.north.size,0);
  assert.deepEqual(summariseBands(summer(true),2020,2020,false)[0].means,[.5]);
  const dry=profilePeriods([{comparison:{north:{series:[{year:2020,days:0},{year:2021,days:null}]}}}],"dry","annual");
  assert.deepEqual(summariseBands(dry,2020,2021,false)[0].means,[0]);
  assert.equal(csvText('A, "B"'),'"A, ""B"""');
});
