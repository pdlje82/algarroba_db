import test from "node:test";
import assert from "node:assert/strict";
import { fullAxis, panAxis, plotZone, revealValue, timeTicks, zoomAxis } from "../src/chart-window.js";

test("axis zoom stays anchored to the starting date or value and reverses", () => {
  const view = {start:.125, span:.5};
  const next = zoomAxis(view, .75, 2, .01);
  assert.equal(next.span, .125);
  assert.equal(next.start + .75 * next.span, view.start + .75 * view.span);
  assert.deepEqual(zoomAxis(next, .75, -2, .01),view);
  assert.deepEqual(zoomAxis(next, .75, -20, .01),fullAxis);
  assert.equal(zoomAxis(next, 0, 100, 1/6).span,1/6);
  assert.deepEqual(zoomAxis(fullAxis, .5, 1, 2), fullAxis);
});

test("pan follows the pointer in domain space and keeps data on screen", () => {
  const window = zoomAxis(fullAxis,.5,1,.05);
  assert.deepEqual(panAxis(window,.25),{start:.125,span:.5});
  assert.deepEqual(panAxis(window,2),{start:0,span:.5});
  assert.deepEqual(panAxis(window,-2),{start:.5,span:.5});
  assert.deepEqual(panAxis(fullAxis,.25),fullAxis);
});

test("keyboard navigation reveals off-screen observations without changing zoom", () => {
  const window = {start:.4,span:.25};
  assert.equal(revealValue(window,.5),window);
  assert.deepEqual(revealValue(window,0),{start:0,span:.25});
  assert.deepEqual(revealValue(window,1),{start:.75,span:.25});
});

test("axes accept gestures without swallowing thin bars at the edges", () => {
  const bounds = {left:48,right:768,top:16,bottom:112};
  assert.equal(plotZone(18,70,bounds),"y");
  assert.equal(plotZone(550,120,bounds),"x");
  assert.equal(plotZone(48.4,111.7,bounds),"plot");
  assert.equal(plotZone(760,16,bounds),"plot");
  assert.equal(plotZone(776,55,bounds),null);
});

test("history labels switch from years to months and only appear in the visible range", () => {
  const rows = Array.from({length:24},(_,i)=>({date:new Date(Date.UTC(2020,i)).toISOString().slice(0,7)}));
  const wide = timeTicks(rows,true,i=>i*5,5,0,120);
  assert.deepEqual(wide.map(t=>t.label),["2020","2021"]);
  const detail = timeTicks(rows,true,i=>(i-10)*62,62,0,150);
  assert.deepEqual(detail.map(t=>t.label),["Nov ’20","Dec ’20","Jan ’21"]);
  assert.deepEqual(detail.map(t=>t.pos),[0,62,124]);
});
