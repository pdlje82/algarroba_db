import assert from "node:assert/strict";
import test from "node:test";
import { accepted, allTerrain, gridXY, north, pixelDetails, pixelIndex, restricted, sector, south } from "../src/landscape.js";

test("terrain sectors wrap north, separate flats and honour inclusive slope and height limits", () => {
  assert.deepEqual([sector(49, 1800), sector(50, 3374), sector(50, 3375),
    sector(50, 3599), sector(50, 224), sector(50, 225)], [8, 7, 0, 0, 0, 1]);
  const data = new Uint16Array([500, 60, 3500, 1000, 150, 1350, 900, 49, 300, 65535, 65535, 65535]);
  const limits = {...allTerrain, minElevation:500, maxElevation:1000, minSlope:6, maxSlope:15};
  const mask = filter => [0,1,2,3].map(i => accepted(data, i, filter));
  assert.deepEqual(mask(allTerrain), [true,true,true,false]);
  assert.deepEqual(mask({...limits, directions:north}), [true,false,false,false]);
  assert.deepEqual(mask({...limits, directions:south}), [false,true,false,false]);
  assert.equal(restricted(allTerrain), false);
  assert.equal(restricted(limits), true);
});

test("Andarax projection agrees with both opposite UTM grid corners", () => {
  const grid = {bounds:[493590,4076130,557430,4107810], resolution:30};
  for (const [lng, lat, col, row] of [[-3.0721521647510506, 37.11660225054546, 0, 0],
    [-2.3559861634650443, 36.829301662399295, 2128, 1056]]) {
    const [x,y] = gridXY(grid, lng, lat);
    assert.ok(Math.abs(x-col) < .001 && Math.abs(y-row) < .001);
  }
});

test("inspection reuses only in-bounds cells and retains missing values, zeros and dated evidence", () => {
  const block = {available:true, width:2, height:2, lon:0, lat:0,
    x:[0,1,0,0,0,0], y:[0,0,-1,0,0,0], values:[0,null,.3,.2],
    epoch:"2020-02-28", firstDay:[1,null,1,2], lastDay:[1,null,2,2],
    evidence:[1,0,2,1], evidenceLabels:{1:"Observed",2:"Estimated",0:"Missing"}};
  assert.equal(pixelIndex(block,{lng:-.001,lat:0}),-1);
  assert.equal(pixelIndex(block,{lng:2,lat:-1}),-1);
  assert.equal(pixelIndex(block,{lng:.01,lat:-1.9}),2);
  assert.equal(pixelDetails(block,-1),null);
  assert.equal(pixelDetails(block,0).raw,0);
  assert.deepEqual(pixelDetails(block,0).dates,["2020-02-29"]);
  assert.equal(pixelDetails(block,1).raw,null);
  assert.deepEqual(pixelDetails(block,1).dates,[]);
  assert.equal(pixelDetails(block,2).status,"Estimated");
  assert.deepEqual(pixelDetails(block,2).dates,["2020-02-29","2020-03-01"]);
});
