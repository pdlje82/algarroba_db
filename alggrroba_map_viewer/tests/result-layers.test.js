import test from "node:test";
import assert from "node:assert/strict";
import { corners, groupRuns, visibleRuns, focusRun, overlap, preferences } from "../src/result-layers.js";
import { gridXY } from "../src/landscape.js";

const run = (region,key,created,kind="fog") => ({region,key,created,name:"Same name",kind});
const a=run("a","first","2023"), b=run("b","other","2024"), c=run("a","last","2025");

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
