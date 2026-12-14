// Read-only rendering regression for a local archive with regional rainfall.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const readOnly = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "server.Handler.do_POST = lambda self: self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser;
try {
  const ready = await Promise.race([once(server.stdout, "data"), sleep(10000, null, { ref: false })]);
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home, "Test server did not start");
  const endpoint = home + "/api/terrain/andarax";
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, serviceWorkers: "block" });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route("**/*", route => {
    const url = route.request().url();
    if (url === endpoint + "/osm-settings") return route.fulfill({ json: { settings: null, token: "test" } });
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/") && route.request().method() === "GET") return route.continue();
    return route.abort();
  });
  // This deliberately smaller footprint reproduces the old mask even after
  // a complete regional terrain archive has replaced the original DEM.
  const status = await (await page.request.get(endpoint)).json();
  assert.ok(status.dem, "Prepare local terrain first");
  status.dem.context = { type: "Polygon", coordinates: [[
    [-3.1, 36.6], [-2.4, 36.6], [-2.4, 37.4], [-3.1, 37.4], [-3.1, 36.6],
  ]] };
  await page.route(endpoint, route => route.fulfill({ json: status }));
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      return original.call(this, kind,
        kind.startsWith("webgl") ? { ...options, preserveDrawingBuffer: true } : options);
    };
    const copy = document.createElement("canvas");
    const ctx = copy.getContext("2d", { willReadFrequently: true });
    window.coverage = () => {
      const map = document.querySelector("canvas.maplibregl-canvas");
      copy.width = map.width;
      copy.height = map.height;
      ctx.drawImage(map, 0, 0);
      const rgba = ctx.getImageData(0, 0, copy.width, copy.height).data;
      const result = new Uint8Array(rgba.length / 4);
      for (let i = 0; i < rgba.length; i += 4) {
        const sea = Math.abs(rgba[i] - 24) <= 2 && Math.abs(rgba[i+1] - 91) <= 2 && Math.abs(rgba[i+2] - 132) <= 2;
        result[i / 4] = sea ? 2 : Number(rgba[i] > 45 || rgba[i+1] > 55 || rgba[i+2] > 52);
      }
      return result;
    };
  });
  await page.goto(home + "/?area=andarax");
  const context = page.getByLabel("Show surrounding map", { exact: true });
  await page.locator(".scrubber").waitFor();
  await page.locator(".sidebar").getByRole("button", { name: "Rainfall trend", exact: true }).click();
  await page.mouse.move(1, 1);
  const choice = page.getByLabel("Rainfall map", { exact: true });
  for (const [view, layer] of [["2D", "eco-rain-annual"], ["3D", "eco-rain-trend"]]) {
    await context.uncheck();
    await choice.selectOption(layer);
    if (view === "2D") await page.locator(".scrubber").press("End");
    else await page.getByRole("button", { name: "3D", exact: true }).click();
    await page.waitForLoadState("networkidle");
    await page.waitForFunction(() => window.coverage().reduce((a, b) => a + b) > 120000);
    await sleep(1800);
    await page.evaluate(() => { window.baseline = window.coverage(); });
    await context.check();
    await page.waitForLoadState("networkidle");
    // Terrain tiles may finish compositing well after the network goes idle.
    await page.waitForFunction(() => window.coverage().includes(2), null, { polling: 300 });
    await sleep(1600);
    const counts = await page.evaluate(() => {
      const before = window.baseline, after = window.coverage();
      let active = 0, lost = 0, added = 0, sea = 0;
      for (let i = 0; i < before.length; i++) {
        if (before[i]) {
          active++;
          if (!after[i] || (after[i] === 2 && before[i] !== 2)) lost++;
        } else if (after[i]) {
          added++;
          if (after[i] === 2) sea++;
        }
      }
      return { active, lost, added, sea };
    });
    console.log(view, counts);
    assert.ok(counts.added > 1000, "Surroundings must add visible context");
    assert.ok(counts.sea > 1000 && counts.added - counts.sea > 1000, "Both blue sea and surrounding land must be visible");
    assert.ok(counts.lost < counts.active * .005, "Surroundings hid part of the active map");
    if (view === "3D") assert.ok(await page.getByLabel("3D navigation").isVisible());
  }
  assert.deepEqual(errors, []);
  await page.close();
} finally {
  server.kill();
  await browser?.close();
}
