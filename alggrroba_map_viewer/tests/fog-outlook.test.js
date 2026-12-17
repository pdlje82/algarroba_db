import test from "node:test";
import assert from "node:assert/strict";
import {freshness, localHour, visitWindows} from "../src/fog-outlook.js";

const start = Date.parse("2025-03-30T00:00:00Z");
const hour = 3600000;
const time = index => new Date(start + index * hour).toISOString();
const forecast = values => values.map((both,i) => ({time:time(i), both, either:95, coverage:100}));

test("visit windows require actual agreement and rank duration before mean area", () => {
  const hours = forecast([25,25,25,10,95,60,null,90,90,0]);
  const top = visitWindows(hours,25,start);
  assert.deepEqual(top.map(w => w.index), [0,7,4]);
  assert.equal(top[0].duration,3);
  assert.equal(top[0].end,start + 3*hour);
  assert.deepEqual(visitWindows(hours,91,start).map(w=>w.index), [4]);
  assert.equal(visitWindows(hours,96,start).length,0);
});

test("data gaps, missing hours and elapsed windows are excluded", () => {
  const hours = forecast([50,50,50,50,50,50]);
  hours[2].coverage = 0;
  hours.splice(4,1);
  assert.deepEqual(visitWindows(hours,25,start + 1.5*hour).map(w=>w.duration),[1,1,1]);
  assert.deepEqual(visitWindows(hours,25,start + 6*hour),[]);
});

test("Madrid daylight saving changes the clock without cutting the episode", () => {
  assert.match(localHour(time(0)),/01:00/);
  assert.match(localHour(time(1)),/03:00/);
  assert.equal(visitWindows(forecast([50,50]),25,start)[0].duration,2);
  assert.equal(localHour(null),"Unknown time");
});

test("forecast age uses retrieval while expiry uses the final valid hour", () => {
  const snapshot = {retrieved:time(0),start:time(0)};
  assert.equal(freshness(snapshot,start + hour),"");
  assert.equal(freshness(snapshot,start + 12*hour),"Refresh advised");
  assert.equal(freshness(snapshot,start + 48*hour),"Expired");
  assert.equal(freshness({...snapshot,hours:forecast([5,1])},start + 2*hour),"Expired");
  assert.equal(freshness({},start),"Check time");
});
