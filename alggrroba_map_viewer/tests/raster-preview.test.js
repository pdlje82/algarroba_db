import test from "node:test";
import assert from "node:assert/strict";
import { stillView, viewportTiles } from "../src/playback-cache.js";

test("the WebGL-free preview puts west and north at the upper left and keeps holes", () => {
  const edge = [[-3, 37], [-2, 37], [-2, 36], [-3, 36], [-3, 37]];
  const hole = [[-2.8, 36.3], [-2.7, 36.3], [-2.7, 36.2], [-2.8, 36.3]];
  const polygon = stillView([-3,36,-2,37], {type:"Polygon", coordinates:[edge, hole]});
  assert.ok(polygon.path.startsWith("M0.00,0.00 "));
  assert.equal(polygon.path.split("Z").length, 3);
  assert.ok(polygon.path.includes(polygon.width.toFixed(2) + "," + polygon.height.toFixed(2)));
  assert.equal(polygon.height, 850);
  assert.ok(polygon.width < polygon.height);
  const multi = stillView([-3,36,-2,37], {type:"MultiPolygon", coordinates:[[edge, hole]]});
  assert.deepEqual(multi, polygon);
});

test("a mainland still uses a bounded tile grid at the saved zoom", () => {
  const view = stillView([-3.3,36.6,-1.8,37.4]);
  const tiles = viewportTiles(view, {minZoom:6,maxZoom:14});
  assert.equal(view.width,1152);
  assert.ok(tiles.length > 0 && tiles.length < 50);
  assert.equal(view.path, "");
  assert.ok(tiles[0].destination[0] <= 0 && tiles[0].destination[1] <= 0);
  assert.ok(tiles.every(t => t.z === view.level && t.x < 2 ** (t.z-1) && t.y < 2 ** (t.z-1)));
});
