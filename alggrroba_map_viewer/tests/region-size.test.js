import test from "node:test";
import assert from "node:assert/strict";
import { notePoint, regionMeasure, terrainSize } from "../src/region-size.js";

const a = [-2.65,36.95], b = [-2.64,36.95], c = [-2.64,36.96], d = [-2.65,36.96];

test("the proposed corner measures the same polygon as a click without changing placed points", () => {
  const points = [a,b];
  const measure = regionMeasure(points);
  assert.equal(regionMeasure([])(),null);
  assert.equal(regionMeasure([a])(),null);
  assert.equal(measure().squareMetres,null);
  const next = notePoint({wrap:()=>({toArray:()=>[-2.64000001,36.96000002]})});
  assert.deepEqual(next,c);
  assert.deepEqual(measure(next),regionMeasure([a,b,c])());
  assert.deepEqual(points,[a,b]);
  assert.equal(measure().squareMetres,null);
  const box = regionMeasure([a,b,c,d])();
  assert.ok(Math.abs(box.squareMetres-988044.68)<.01);
  assert.deepEqual(box.grid,{width:1196,height:1414,cells:6764576,fits:true});
  assert.equal(box.squareMetres,regionMeasure([d,c,b,a])().squareMetres);
});

test("a crossing suppresses area until it is removed", () => {
  const preview = regionMeasure([a,c,b]);
  assert.equal(preview(d).invalid,true);
  assert.equal(regionMeasure([a,c,b,d])().squareMetres,null);
  assert.ok(preview().squareMetres>0);
  assert.ok(!regionMeasure([a,b,c])(d).invalid);
});

test("terrain includes the rounded rectangle and four margins, with independent side limits", () => {
  assert.deepEqual(terrainSize(501100.2,4085000.2,504163.8,4087963.8),
    {width:3364,height:3264,cells:43920384,fits:false});
  assert.equal(terrainSize(0,0,1200,1200).fits,true);
  assert.equal(terrainSize(0,0,1200.01,1200).fits,false);
  assert.equal(terrainSize(0,0,1748,200).fits,true);
  for (const [w,h] of [[1749,200],[200,1749]]) {
    const grid = terrainSize(0,0,w,h);
    assert.ok(grid.cells<9000000);
    assert.equal(grid.fits,false);
  }
});
