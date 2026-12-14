import assert from "node:assert/strict";
import test from "node:test";
import {
  DEFAULT_FOCAL_LENGTH, ORIGINAL_FOCAL_LENGTH, validFocalLength, verticalFieldOfView,
} from "../src/camera-lens.js";

test("the 3D lens covers wide to long and reproduces the original MapLibre perspective", () => {
  assert.equal(DEFAULT_FOCAL_LENGTH, 24);
  assert.equal(ORIGINAL_FOCAL_LENGTH, 36);
  assert.ok(Math.abs(verticalFieldOfView(ORIGINAL_FOCAL_LENGTH) - 36.869898) < 1e-6);
  assert.ok(Math.abs(verticalFieldOfView(24) - 53.130102) < 1e-6);
  for (let mm = 18; mm <= 120; mm++) {
    assert.ok(validFocalLength(mm));
    assert.ok(verticalFieldOfView(mm) < verticalFieldOfView(mm - 1));
  }
});

test("missing and damaged lens preferences are rejected", () => {
  for (const mm of [undefined, null, "24", 24.5, 17, 121, NaN, Infinity]) {
    assert.equal(validFocalLength(mm), false);
  }
});
