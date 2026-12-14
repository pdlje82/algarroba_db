import assert from "node:assert/strict";
import test from "node:test";
import { placeCallouts, studyCoverage } from "../src/wildfire-layout.js";

const ring = (left, top, right, bottom) => [
  { x: left, y: top }, { x: right, y: top }, { x: right, y: bottom },
  { x: left, y: bottom }, { x: left, y: top },
];
const fire = (x, y) => ({ point: { x, y }, w: 160, h: 48 });
const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test("study coverage excludes holes and estimates partial overlap", () => {
  const coverage = studyCoverage(800, 500, [ring(100, 50, 700, 450), ring(300, 150, 500, 350).reverse()]);
  assert.ok(coverage({ x: 150, y: 170, w: 100, h: 60 }) > 0.95);
  assert.ok(coverage({ x: 340, y: 170, w: 100, h: 60 }) < 0.05);
  assert.ok(Math.abs(coverage({ x: 50, y: 170, w: 100, h: 60 }) - 0.5) < 0.1);
});

test("a zoomed boundary can fill the viewport with every vertex offscreen", () => {
  const coverage = studyCoverage(800, 500, [ring(-300, -400, 1400, 900)]);
  assert.ok(coverage({ x: 20, y: 20, w: 760, h: 460 }) > 0.95);
});

test("fires near opposite edges use the free space above and below the study area", () => {
  const coverage = studyCoverage(800, 500, [ring(-50, 100, 850, 400)]);
  const [bottom, top] = placeCallouts(800, 500, [fire(400, 360), fire(400, 140)], [], coverage);
  assert.ok(bottom && bottom.y >= 395);
  assert.ok(top && top.y + top.h <= 105);
});

test("a tall study area leaves both side margins available for labels", () => {
  const coverage = studyCoverage(800, 500, [ring(210, -50, 590, 550)]);
  const [left, right] = placeCallouts(800, 500, [fire(250, 250), fire(550, 250)], [], coverage);
  assert.ok(left && left.x + left.w <= 215);
  assert.ok(right && right.x >= 585);
});

test("nearby fires share free space without covering each other or the map controls", () => {
  const coverage = studyCoverage(800, 500, [ring(0, 100, 800, 400)]);
  const obstacles = [{ x: 250, y: 0, w: 300, h: 85 }, { x: 0, y: 400, w: 300, h: 100 }];
  const items = [fire(385, 135), fire(390, 140), fire(395, 138), fire(402, 136)];
  const labels = placeCallouts(800, 500, items, obstacles, coverage);
  assert.equal(labels.length, items.length);
  for (const [i, label] of labels.entries()) {
    assert.ok(label && label.x >= 0 && label.y >= 0 && label.x + label.w <= 800 && label.y + label.h <= 500);
    assert.ok(!obstacles.some(box => overlaps(label, box)));
    assert.ok(!labels.slice(0, i).some(box => overlaps(label, box)));
  }
});

test("when the map fills the viewport, labels move to the outer edge", () => {
  const [label] = placeCallouts(800, 500, [fire(380, 240)], [], () => 1);
  assert.ok(label);
  const gap = Math.min(label.x, label.y, 800 - label.x - label.w, 500 - label.y - label.h);
  assert.ok(gap >= 0 && gap <= 15);
});
