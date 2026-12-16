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
    window.mapPixels = () => {
      const map = document.querySelector("canvas.maplibregl-canvas");
      copy.width = map.width;
      copy.height = map.height;
      ctx.drawImage(map, 0, 0);
      return ctx.getImageData(0, 0, copy.width, copy.height).data;
    };
    window.coverage = () => {
      const rgba = window.mapPixels();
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
  const button = name => page.getByRole("button", { name, exact: true });
  const shade = page.getByRole("switch", { name: "Terrain shading" });
  const strength = page.getByRole("slider", { name: "Shading intensity" });
  for (const [view, layer] of [["2D", "eco-rain-annual"], ["3D", "eco-rain-trend"]]) {
    await context.uncheck();
    await choice.selectOption(layer);
    if (view === "2D") await page.locator(".scrubber").press("End");
    else await page.getByRole("button", { name: "3D", exact: true }).click();
    await page.waitForLoadState("networkidle");
    await page.waitForFunction(() => window.coverage().reduce((a, b) => a + b) > 120000);
    await sleep(1800);
    await button("Terrain").click();
    if (view === "2D") {
      assert.equal(await shade.isChecked(), true, "2D shading starts on");
      assert.equal(await strength.inputValue(), "0.35");
      await page.evaluate(() => { window.shaded = window.mapPixels(); });
      await shade.uncheck();
      await page.waitForFunction(() => {
        const after = window.mapPixels();
        let changed = 0;
        for (let i = 1; i < after.length; i += 4) {
          if (Math.abs(window.shaded[i] - after[i]) > 3) changed++;
        }
        return changed > 5000;
      });
      assert.equal(await strength.count(), 0);
      await shade.check();
      await strength.fill("0.5");
      await shade.uncheck();
    } else {
      assert.equal(await shade.isChecked(), false, "3D has its own shading default");
      await shade.check();
      assert.equal(await strength.inputValue(), "0.35");
      await shade.uncheck();
    }
    await button("Close terrain settings").click();
    await sleep(500);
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
  await button("2D").click();
  // Use the real cached DEM and a test camera centred on Alborán.
  await page.unroute(endpoint);
  await page.route(home + "/api/archives/andarax", async route => {
    const manifest = await (await route.fetch()).json();
    manifest.bookmarks.push({ label: "Offshore check", position: [-3.035, 35.94], zoom: 8 });
    await route.fulfill({ json: manifest });
  });
  await page.reload();
  await button("Terrain").click();
  await shade.waitFor();
  assert.equal(await shade.isChecked(), false, "2D switch survives reload");
  await shade.check();
  assert.equal(await strength.inputValue(), "0.5", "2D intensity survives both mode changes and reload");
  await button("Reset 2D terrain settings").click();
  assert.equal(await strength.inputValue(), "0.35");
  await button("Close terrain settings").click();
  await context.check();
  await page.locator(".map-toolbar-places summary").click();
  assert.equal(await page.locator(".map-toolbar-place-list").getByText(/Alborán/).count(), 0);
  await button("Offshore check").click();
  for (const view of ["2D", "3D"]) {
    if (view === "3D") await button("3D").click();
    await sleep(900);
    await page.waitForLoadState("networkidle");
    const clear = await page.evaluate(() => {
      const pixels = window.coverage();
      const { width, height } = document.querySelector("canvas.maplibregl-canvas");
      for (let y = -40; y <= 40; y++) {
        const centre = (Math.floor(height/2)+y)*width + Math.floor(width/2);
        if (pixels.subarray(centre-40, centre+41).some(Boolean)) return false;
      }
      return true;
    });
    assert.ok(clear, view + " should have no island or sea disc");
    console.log(view, "offshore area clear");
  }
  assert.deepEqual(errors, []);
  await page.close();
} finally {
  server.kill();
  await browser?.close();
}
