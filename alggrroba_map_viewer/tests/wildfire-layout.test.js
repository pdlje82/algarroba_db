import assert from "node:assert/strict";
import test from "node:test";
import { leaderStart, placeCallouts, studyCoverage, terrainTarget } from "../src/wildfire-layout.js";

const ring = (left, top, right, bottom) => [
  { x: left, y: top }, { x: right, y: top }, { x: right, y: bottom },
  { x: left, y: bottom }, { x: left, y: top },
];
const fire = (x, y) => ({ point: { x, y }, w: 160, h: 48 });
const overlaps = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test("3D projection adds 500 metres to the local terrain, scaling only the offset", () => {
  // A camera with a known vertical scale, centre at 1000 m and perspective divisor 2.
  const transform = {
    worldSize: 1024, width: 800, height: 600,
    modelViewProjectionMatrix: [
      1/512, 0, 0, 0, 0, 1/512, 0, 0, 0, 0.001, 1, 0, -1, -2, 0, 2,
    ],
  };
  const middle = { x: 0.5, y: 0.5 };
  assert.deepEqual(terrainTarget(transform, middle, 1000), { x: 400, y: 225 });
  assert.deepEqual(terrainTarget(transform, middle, 1000, 2), { x: 400, y: 150 });
  assert.deepEqual(terrainTarget(transform, middle, 1500), { x: 400, y: 150 });
});

test("3D labels track the elevated point through camera changes and return to 2D margins", () => {
  const item = { ...fire(380, 240), target: { x: 372.5, y: 175.5 } };
  const [first] = placeCallouts(800, 500, [item], []);
  assert.equal(first.x + first.w / 2, item.target.x);
  assert.deepEqual(leaderStart(first, item.point), item.target);
  item.previous = first;
  item.target = { x: 371, y: 168 };
  const [next] = placeCallouts(800, 500, [item], []);
  assert.deepEqual(leaderStart(next, item.point), item.target);
  item.target = null;
  const [flat] = placeCallouts(800, 500, [item], [], () => 1);
  assert.equal(flat.y, 10);
});

test("3D arrows remain readable from directly overhead and shorten at the top", () => {
  const item = fire(320, 220);
  for (const [target, expected] of [[item.point, 196], [{ x: 320, y: -450 }, 58]]) {
    const [label] = placeCallouts(800, 500, [{ ...item, target }], []);
    assert.deepEqual(leaderStart(label, item.point), { x: 320, y: expected });
  }
});

test("nearby 3D callouts avoid each other, the fire positions and map controls", () => {
  const items = [370, 375, 379].map(x => ({ ...fire(x, 245), target: { x, y: 185 } }));
  const control = { x: 290, y: 90, w: 200, h: 60 };
  const labels = placeCallouts(800, 500, items, [control]);
  for (const [i, label] of labels.entries()) {
    assert.ok(label && label.x >= 10 && label.y >= 10 && label.x + label.w <= 790 && label.y + label.h <= 490);
    assert.ok(![control, ...labels.slice(0, i)].some(other => overlaps(label, other)));
    assert.ok(!items.some(({ point }) => overlaps(label, { ...point, w: 1, h: 1 })));
  }
});

test("manual labels follow the fire, stay on screen and return to the saved offset", () => {
  const offset = Object.freeze({ dx: -175.5, dy: 90 });
  for (const target of [null, { x: 440, y: 80 }]) {
    const item = { ...fire(440, 200), offset, target };
    const position = () => placeCallouts(800, 500, [item], [])[0];
    const original = position();
    assert.deepEqual(original, { x: 184.5, y: 266, w: 160, h: 48 });
    item.point = { x: 215, y: 440 };
    assert.deepEqual(position(), { x: 10, y: 442, w: 160, h: 48 });
    // At the corner the edge placement would hide the fire itself.
    item.point = { x: 112, y: 440 };
    assert.equal(position().y, 379);
    item.point = { x: 440, y: 200 };
    assert.deepEqual(position(), original);
  }
});

test("saved labels keep priority over automatic positions and yield to controls", () => {
  const moved = { ...fire(410, 260), offset: { dx: -10, dy: -226, priority: 1 } };
  const automatic = fire(400, 200);
  const control = { x: 310, y: 0, w: 180, h: 70 };
  const [other, saved] = placeCallouts(800, 500, [automatic, moved], [control], () => 1);
  assert.deepEqual(saved, { x: 320, y: 78, w: 160, h: 48 });
  assert.ok(other && !overlaps(saved, other));
  assert.equal(placeCallouts(800, 500, [moved], [])[0].y, 10);
});

test("the newest drag wins a collision, and neither label covers a fire", () => {
  const older = { ...fire(310, 310), offset: { dx: 90, dy: -110, priority: 0 } };
  const recent = { ...fire(480, 310), offset: { dx: -80, dy: -110, priority: 1 } };
  const [one, two] = placeCallouts(800, 500, [older, recent], []);
  assert.deepEqual(two, { x: 320, y: 176, w: 160, h: 48 });
  assert.ok(!overlaps(one, two));
  recent.offset = { dx: 0, dy: 0 };
  const [adjusted] = placeCallouts(800, 500, [recent], []);
  assert.ok(Math.abs(leaderStart(adjusted, recent.point).y - recent.point.y) >= 13);
});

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
