// Exercise the real map and WebGL path, including the fast/slow playback threshold.
// Report achieved speeds rather than assuming a specific GPU or display refresh rate.
import assert from "node:assert/strict";
import { revealField } from "./field-navigation.mjs";
import { spawn } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const port = 18779;
const origin = "http://127.0.0.1:" + port;
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const readOnly = [
  "import server",
  "server.read_notes = lambda root: dict(type='FeatureCollection', features=[])",
  "server.Handler.do_POST = lambda self: self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", String(port)], { stdio: "inherit", windowsHide: true });
let browser;
try {
  let manifest;
  for (let i = 0; i < 30 && !manifest; i++) {
    await sleep(250);
    assert.equal(server.exitCode, null);
    manifest = await fetch(origin + "/api/archives/andarax").then(r => r.json()).catch(() => null);
  }
  const layer = manifest.layers.find(layer => layer.id === "ndvi");
  const dates = layer.frames.map(item => item.captured).sort().slice(-16);
  assert.equal(dates.length, 16);
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  page.setDefaultTimeout(45000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route(/^https?:/, route => {
    const url = route.request().url();
    if (url.startsWith(origin + "/")) return route.continue();
    errors.push(url);
    return route.abort();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const speed = page.getByLabel("Playback speed", { exact: true });
  await page.goto(origin + "/?area=andarax");
  await revealField(page, "veg", "Greenness");
  await button(layer.title).click();
  await page.mouse.move(900, 200);
  await button("Exact dates").click();
  await page.getByLabel("Start date", { exact: true }).fill(dates[0]);
  await page.getByLabel("Loop", { exact: true }).uncheck();
  await page.waitForFunction(first => document.querySelector(".scrubber")?.getAttribute("aria-valuetext") === first, dates[0]);
  // Start every timed run from the end to include the first date in the samples.
  await page.getByRole("slider", { name: "Timeline position" }).press("End");
  await page.waitForFunction(last => document.querySelector(".scrubber")?.getAttribute("aria-valuetext") === last, dates.at(-1));
  await button("3D").click();
  await page.getByLabel("Map tilt", { exact: true }).waitFor();
  await page.waitForLoadState("networkidle");
  const width = await page.locator(".maplibregl-canvas").evaluate(canvas => canvas.width);
  for (const [fps, detail] of [[5], [12], [20], [25], [12, true]]) {
    if (detail) {
      await button("Terrain").click();
      await button("Maximum detail").click();
      await button("Close terrain settings").click();
    }
    await speed.fill(String(fps));
    await page.evaluate(() => {
      const field = document.querySelector(".scrubber");
      window.samples = [];
      window.listener?.disconnect();
      window.listener = new MutationObserver(() => {
        window.samples.push({ date: field.getAttribute("aria-valuetext"), time: performance.now(),
          width: document.querySelector(".maplibregl-canvas").width });
      });
      window.listener.observe(field, { attributes: true, attributeFilter: ["aria-valuetext"] });
    });
    await page.locator("button.play").click();
    await page.waitForFunction(last => window.samples.length && window.samples.at(-1).date === last, dates.at(-1));
    await page.waitForFunction(w => document.querySelector(".maplibregl-canvas").width === w &&
      document.querySelector("button.play").textContent.includes("Play"), width);
    const samples = await page.evaluate(() => window.samples);
    assert.deepEqual(samples.map(s => s.date), dates, "every capture is displayed in order");
    assert.ok(detail ? samples.every(s => s.width === width) : samples.some(s => s.width < width));
    const rate = (samples.length - 1) * 1000 / (samples.at(-1).time - samples[0].time);
    console.log(`${detail ? "Detail" : "Smooth"} · ${fps} fps target · ${rate.toFixed(2)} fps measured · ${samples.length} dates`);
    assert.equal(await button("3D").getAttribute("aria-pressed"), "true");
    assert.equal(await page.locator(".viewer > .error").count(), 0);
  }
  assert.deepEqual(errors, []);
} finally {
  try { await Promise.race([browser?.close(), sleep(6000, null, {ref:false})]); }
  finally { server.kill(); }
}
