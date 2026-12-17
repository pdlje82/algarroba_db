import assert from "node:assert/strict";
import test from "node:test";
import { cell, coordinates, distance, nearestChannel, profile, rank, reading, trace } from "../src/lidar.js";

const info={width:6,height:5,corners:[[-2.7,37],[-2.68,36.999],[-2.681,36.98],[-2.701,36.981]]};

test("cell centres survive the survey transform, including the outer rows",()=>{
  for (let i=0;i<30;i++) assert.equal(cell(info,coordinates(info,i)),i);
  assert.equal(cell(info,[1,40]),-1);
  assert.equal(distance(0,5,6),2.5);
});

function grid() {
  const flow = new Uint8Array(30).fill(8);
  // 6 and 8 converge at 13, then drain south. One donor outside the ROI.
  flow[6]=1; flow[8]=3; flow[13]=2; flow[19]=2;
  const flags=new Uint8Array(30).fill(1);
  flags[6]=0; flags[13]=3; flags[28]=255;
  const depth=new Float32Array(30);
  depth[13]=1; depth[12]=.5;
  const height=Float32Array.from(flow,(_,i)=>50-i);
  const area=new Float32Array(30);
  area[13]=100; area[19]=120; area[8]=24;
  return {flow,flags,depth,height,area};
}

test("trace includes upstream context, reverse diagonals and open outlets",()=>{
  const data=grid(), t=trace(info,data,13);
  assert.deepEqual(t.path,[13,19,25]);
  assert.equal(t.cells,3);
  assert.equal(t.mask[6],1);
  assert.ok(t.cut);
  assert.equal(t.volume,.375);
  assert.equal(t.pondCells,2);
  assert.equal(trace(info,data,28),null);
  assert.equal(trace(info,data,6),null);
  assert.equal(trace(info,data,-1),null);
  const samples=profile(info,data,t,false);
  assert.deepEqual(samples.map(p=>p.i),[8,13,19,25]);
  assert.equal(samples[1].d,0);
  assert.equal(samples[2].z,31);
  assert.equal(profile(info,data,t,true)[30].i,13);
});

test("snapping is optional and cannot reach across a missing tile or survey edge",()=>{
  const data=grid();
  assert.equal(nearestChannel(info,data,12,100),13);
  assert.equal(nearestChannel(info,data,12,100,0),12);
  assert.equal(nearestChannel(info,data,12,500),12);
  assert.equal(nearestChannel(info,data,28,100),-1);
  assert.equal(nearestChannel(info,data,6,100),-1);
  assert.equal(reading("flow",255),"No data");
  assert.equal(reading("height",NaN),"No data");
});

test("reweighting uses the common scoring engine without modifying original evidence",()=>{
  const report={terms:["step","span"],hits:[{i:7,terms:[.5,1]},{i:9,terms:[1,0]}]};
  assert.equal(rank(report,{step:80,span:20})[0].i,9);
  assert.equal(rank(report,{step:0,span:10})[0].i,7);
  assert.equal(rank(report,{step:50,span:50})[0].score,75);
  assert.deepEqual(rank(report,{step:0,span:0}),[]);
  assert.equal(report.hits[0].score,undefined);
});
