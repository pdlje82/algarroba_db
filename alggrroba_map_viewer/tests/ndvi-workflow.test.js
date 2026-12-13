import test from "node:test";
import assert from "node:assert/strict";
import { layerStatus } from "../src/layer-status.js";
import { monthlyStep, monthlySteps, otherBuild, seriesState, startLabel } from "../src/ndvi-workflow.js";

const monthly = { id: "ndvi-monthly-fused" };
const hls = { id: "ndvi-3day-hls" };

test("only an active build writing the shared HLS cache prevents the other job from starting", () => {
  const series = { hls: { state: "running" }, monthly: { state: "paused", earthdata: true } };
  const status = { state: "running", products: ["ndvi"], ndviSeries: series };
  assert.equal(otherBuild("monthly", series), "hls");
  assert.equal(otherBuild("saved", series), null);
  assert.equal(layerStatus(monthly, {}, status).badge.label, "Waiting for HLS");
  assert.equal(layerStatus(hls, {}, status).badge.label, "Importing");

  series.hls.state = "idle";
  assert.equal(otherBuild("monthly", series, "hls"), "hls");
  assert.equal(otherBuild("monthly", series), null);
  assert.equal(otherBuild("monthly", { monthly: series.monthly }), null);
  assert.equal(layerStatus(monthly, {}, status).badge.label, "Paused");
  series.monthly.state = "running";
  assert.equal(otherBuild("hls", series), "monthly");
  assert.equal(layerStatus(hls, {}, status).badge.label, "Waiting for monthly build");
  assert.equal(layerStatus(monthly, {}, status).badge.label, "Importing");
});

test("prior releases can still load while a different build uses HLS", () => {
  for (const [source, other, item] of [["hls", "monthly", hls], ["monthly", "hls", monthly]]) {
    const ndviSeries = { [source]: { state: "complete", revision: "published" }, [other]: { state: "running" } };
    const status = layerStatus(item, {}, { ndviSeries });
    assert.equal(status.loadable, true);
    assert.equal(status.badge.label, "Ready to load");
    assert.equal(otherBuild(source, ndviSeries), other);
  }
});

test("the deliberate pause marker only overrides the matching interrupted monthly run", () => {
  const job = {
    state: "failed", stage: "Monthly preparation paused", lastAttemptAt: "2026-12-13T20:20:52+01:00",
    pausedProcessStarted: Date.parse("2026-12-13T19:20:52.254Z") * 1e6,
  };
  assert.equal(seriesState("monthly", job), "paused");
  assert.equal(startLabel("monthly", job), "Resume monthly NDVI");
  assert.equal(seriesState("hls", job), "failed");
  assert.equal(seriesState("monthly", { ...job, state: "running" }), "running");
  job.lastAttemptAt = "2026-12-13T20:25:52+01:00";
  assert.equal(seriesState("monthly", job), "failed");
  assert.equal(startLabel("monthly", job), "Retry monthly NDVI");
  assert.equal(startLabel("monthly", { state: "complete", revision: "saved" }), "Update monthly NDVI");
});

test("the phase indicator distinguishes checking coverage from extra downloads and publication", () => {
  const phase = (workflowStep) => monthlyStep({ state: "running", workflowStep });
  assert.equal(phase(undefined), -1);
  assert.equal(phase("baseline"), 0);
  assert.equal(phase("coverage"), 1);
  assert.equal(phase("supplements"), 2);
  assert.equal(phase("validation"), 3);
  assert.equal(phase("render"), 3);
  assert.equal(monthlyStep({ state: "complete", revision: "ready" }), monthlySteps.length);
});
