import assert from "node:assert/strict";
import test from "node:test";
import { blendSurvey, decodeTile, encodeTile, footprint, intersects, regionalChild,
  surveyGrid, surveyPyramid, terrainSurveys } from "../src/terrain-elevation.js";

const row={kind:"terrain",key:"complete",region:"A",created:"2026-03",covered:40000,
  metres:.5,width:800,height:800,left:0,top:400};

test("Use the newest local grid per region, preferring the study under inspection",()=>{
  const grid=surveyGrid(row);
  assert.deepEqual(grid.bounds,[0,0,400,400]);
  const earlier={...grid,key:"earlier",created:"2026-01"};
  const other={...grid,key:"other",region:"B",created:"2026-02"};
  const runs=[grid,earlier,other,{...grid,region:"C",kind:"fog"},
    {...grid,region:"D",metres:5},{...grid,region:"E",covered:0}];
  assert.deepEqual(terrainSurveys(runs),[other,grid]);
  assert.deepEqual(terrainSurveys(runs,earlier),[other,earlier]);
  assert.deepEqual(terrainSurveys([],grid),[grid]);
});

function patch(partial=false) {
  const z=new Float32Array(800*800).fill(960), flags=new Uint8Array(z.length);
  for (let y=300;y<500;y++) for (let x=300;x<500;x++) flags[y*800+x]=y<400?1:3;
  if (partial) {
    z.fill(NaN,0,400*800);
    flags.fill(255,0,400*800);
  }
  const grid=surveyGrid({...row,covered:partial ? 20000 : 40000});
  return {grid,levels:surveyPyramid(grid,z,flags)};
}

test("Use original ground inside the ROI, fade across its margin and preserve untouched ground outside",()=>{
  const {grid,levels}=patch();
  const tile=new Float32Array(256**2).fill(800);
  blendSurvey(tile,[[136,264],[264,264],[136,136],[264,136]],grid,levels,18);
  assert.equal(tile[128*256+128],960);
  assert.equal(tile[32*256+128],960);
  assert.ok(tile[0]>800 && tile[0]<960);
  // Vertex 255 lies at 75.25 m, halfway to the first surveyed cell centre (150.25 m).
  blendSurvey(tile.fill(800),[[-52.25,264],[75.75,264],[-52.25,136],[75.75,136]],grid,levels,18);
  assert.equal(tile[128*256+105],800);
  assert.ok(Math.abs(tile[128*256+255]-880)<1);
  assert.deepEqual(levels.map(l=>l.w),[800,400,200,100,50]);
});

test("Missing sheets transition to regional heights, including at reduced resolution",()=>{
  const {grid,levels}=patch(true);
  const tile=new Float32Array(256**2).fill(800);
  blendSurvey(tile,[[136,264],[264,264],[136,136],[264,136]],grid,levels,18);
  const at=y=>tile[y*256+128];
  assert.equal(at(127),800);
  assert.ok(at(128)>=800 && at(128)<at(137) && at(137)<960);
  assert.equal(at(148),960);
  for (const {z,weight} of levels) {
    assert.ok(z.every((height,i)=>!weight[i] || height===960));
  }
  assert.throws(()=>surveyPyramid(row,new Float32Array(5),new Uint8Array(5)),/Incomplete/);
  assert.throws(()=>surveyPyramid(row,new Float32Array(800*800),new Uint8Array(800*800)),/coverage/);
});

test("Neighbour tiles meet in projected coordinates and resample across regional parent edges",()=>{
  const west=footprint(18,129000,102030), east=footprint(18,129001,102030);
  assert.deepEqual(west.corners[1],east.corners[0]);
  assert.deepEqual(west.corners[3],east.corners[2]);
  assert.ok(intersects(west.bounds,west.bounds));
  assert.ok(!intersects(west.bounds,[0,0,400,400]));
  const padded=x=>Float32Array.from({length:258**2},(_,i)=>x+i%258+2*Math.floor(i/258));
  const a=regionalChild(padded(0),8,7,5), b=regionalChild(padded(256),8,0,5);
  assert.equal(b[0],padded(256)[(5*32+1)*258+1]);
  for (let j=0;j<256;j++) assert.equal(b[j*256]-a[j*256+255],1/8);
});

test("Terrarium heights round-trip to within half an encoding step, even below sea level",()=>{
  const z=Float32Array.from({length:256**2},(_,i)=>i/14-10.2);
  const bytes=new Uint8ClampedArray(4*z.length);
  encodeTile(z,bytes);
  assert.ok(decodeTile(bytes).every((v,i)=>Math.abs(v-z[i])<=1/512 && bytes[4*i+3]===255));
});
