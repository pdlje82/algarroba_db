import test from "node:test";
import assert from "node:assert/strict";
import { corners, groupRuns, visibleRuns, focusRun, overlap, preferences, resultItems } from "../src/result-layers.js";
import { fogPixels, observedRange, scaleSpec } from "../src/result-scale.js";
import { fieldCatalogue, matchesLayer, migrateLibrary } from "../src/field-library.js";
import { gridXY } from "../src/landscape.js";

const run = (region,key,created,kind="fog") => ({region,key,created,name:"Same name",kind});
const a=run("a","first","2023"), b=run("b","other","2024"), c=run("a","last","2025");

test("saved overlays live in the regular search, fields and favourites",()=>{
  const fields=fieldCatalogue(resultItems);
  const {included}=migrateLibrary({},resultItems);
  for (const [id,field,group] of [["result-terrain","land","local-terrain"],["result-fog","water","fog"]]) {
    const item=fields.find(f=>f.id===field).groups.find(g=>g.id===group).items[0];
    assert.equal(item.id,id);
    assert.ok(included.has(id));
    assert.ok(matchesLayer(item,"saved result"));
  }
});

test("fog stretches raw valid percentages, clips both ends and preserves the no-data mask",()=>{
  const values=[-9999,NaN,0,1.85,4,9.27,100,101];
  assert.deepEqual(observedRange(values),[0,100]);
  const local=observedRange(values.slice(3,6));
  assert.deepEqual(scaleSpec("fog","all",a,local,{style:"local"}).domain,[1.85,9.27]);
  const domain=scaleSpec("fog","all",a,local,{style:"custom",custom:[3,5]}).domain;
  const pixels=new Uint8ClampedArray(values.length*4);
  fogPixels(pixels,values,domain);
  const at=i=>Array.from(pixels.slice(i*4,i*4+4));
  for (const i of [0,1,7]) assert.deepEqual(at(i),[0,0,0,0]);
  for (const i of [2,3]) assert.deepEqual(at(i),[22,51,74,255]);
  assert.deepEqual(at(4),[55,143,142,255]);
  for (const i of [5,6]) assert.deepEqual(at(i),[88,235,209,255]);
  assert.deepEqual(scaleSpec("fog","all",a,[0,0],{style:"local"}).domain,[0,100]);
  assert.equal(observedRange([-9999,NaN]),null);
});

test("scale choices persist by product and reject invalid ranges",()=>{
  const local={style:"local"}, custom={style:"custom",custom:[1.85,9.27]};
  const stored=preferences({fog:{scales:{all:custom,radiation:local,advection:{style:"custom",custom:[1,101]}}},
    terrain:{scales:{relief:local,area:{style:"custom",custom:[0,1]},flow:custom}}});
  assert.deepEqual(preferences(JSON.parse(JSON.stringify(stored))),stored);
  assert.deepEqual(stored.fog.scales,{all:custom,radiation:local,advection:{style:"full"}});
  assert.deepEqual(stored.terrain.scales,{relief:local,area:{style:"full"}});
  const terrain=observedRange([-20,-1,.2,15,NaN],[255,1,3,0,1]);
  assert.deepEqual(terrain,[-1,.2]);
  assert.deepEqual(scaleSpec("terrain","relief",a,terrain,local).domain,terrain);
  assert.deepEqual(scaleSpec("terrain","area",a,null).domain,[1,100000]);
  assert.deepEqual(scaleSpec("terrain","flow",a,terrain,local).domain,[0,8]);
});

test("regions are grouped by stable identity, with only one edition drawn",()=>{
  const rows = [a,b,c,run("a","terrain","2026","terrain")];
  const options = preferences().fog;
  const groups = groupRuns(rows,"fog",options);
  assert.equal(groups.length,2);
  assert.equal(groups[0].runs.length,2);
  assert.equal(groups[0].selected,c);
  assert.deepEqual(visibleRuns(groups,"b"),[c,b]);
  const earlier = focusRun(options,a,c);
  assert.deepEqual(visibleRuns(groupRuns(rows,"fog",earlier),earlier.focus),[b,a]);
  assert.equal(groupRuns([b,c],"fog",earlier)[1].selected,c);
  const latest = focusRun(earlier,c,c);
  const future = run("a","new","2027");
  assert.equal(groupRuns([...rows,future],"fog",latest)[0].selected,future);
});

test("hidden regions, priorities and layer styles survive a round trip independently",()=>{
  const state = preferences({active:"terrain",fog:{enabled:true,hidden:["a"],mode:"radiation",opacity:0},
    terrain:{enabled:true,mode:"shade",opacity:46,minScore:65,streams:true,minArea:500}});
  assert.deepEqual(preferences(JSON.parse(JSON.stringify(state))),state);
  const groups = groupRuns([c,b],"fog",state.fog);
  assert.deepEqual(visibleRuns(groups,"a"),[b]);
  assert.deepEqual(focusRun(state.fog,c,c).hidden,[]);
  assert.equal(preferences({terrain:{mode:"unknown",opacity:198}}).terrain.opacity,100);
});

test("map corners invert the analysis grid at half-metre precision or better",()=>{
  for (const metres of [.5,5,30]) {
    const row={metres,bounds:[511012,4072212,512212,4073112]};
    const expected=[[0,0],[1200,0],[1200,900],[0,900]];
    corners(row).forEach(([lng,lat],i)=>{
      const xy=gridXY({...row,resolution:metres},lng,lat);
      xy.forEach((v,j)=>assert.ok(Math.abs(v*metres-expected[i][j])<.001));
    });
  }
});

test("overlap erasure respects grid spacing, origin and the north-up row direction",()=>{
  const target={metres:5,bounds:[500,0,800,400]};
  assert.deepEqual(overlap(target,{bounds:[600,100,900,250]}),[20,30,60,30]);
  assert.deepEqual(overlap(target,{bounds:[400,-10,650,450]}),[-20,-10,50,92]);
  assert.equal(overlap(target,{bounds:[800,0,1000,400]}),null);
});
