// Read-only Andarax regression. The local terrain must exist. No provider traffic leaves Playwright.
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
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  const terrain = home + "/api/terrain/andarax";
  assert.ok((await (await page.request.get(terrain)).json()).dem, "Prepare local terrain first");
  const magenta = await page.evaluate(() => {
    const tile = document.createElement("canvas");
    tile.width = tile.height = 256;
    const ctx = tile.getContext("2d");
    ctx.fillStyle = "#ff00ff";
    ctx.fillRect(0, 0, 256, 256);
    return tile.toDataURL().split(",")[1];
  });
  const png = Buffer.from(magenta, "base64");
  let offline = true;
  const tiles = [], errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (url === terrain + "/osm-settings") return route.fulfill({ json: { settings: null, token: "test" } });
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/")) return route.request().method() === "GET" ? route.continue() : route.abort();
    const match = url.match(/^https:\/\/tms-pnoa-ma\.idee\.es\/1\.0\.0\/pnoa-ma\/(\d+)\/(\d+)\/(\d+)\.jpeg$/);
    if (!match) {
      errors.push("Unexpected external request " + url);
      return route.abort();
    }
    tiles.push(match.slice(1).map(Number));
    if (offline) return route.abort("internetdisconnected");
    return route.fulfill({ contentType: "image/png", body: png, headers: { "Access-Control-Allow-Origin": "*" } });
  });
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      return original.call(this, kind, kind.startsWith("webgl") ? { ...options, preserveDrawingBuffer: true } : options);
    };
    const thumb = document.createElement("canvas");
    thumb.width = 160;
    thumb.height = 100;
    const ctx = thumb.getContext("2d", { willReadFrequently: true });
    window.magentaPixels = () => {
      ctx.drawImage(document.querySelector("canvas.maplibregl-canvas"), 0, 0, 160, 100);
      const rgba = ctx.getImageData(0, 0, 160, 100).data;
      let n = 0;
      for (let i = 0; i < rgba.length; i += 4) {
        if (rgba[i] > 170 && rgba[i+1] < 65 && rgba[i+2] > 170) n++;
      }
      return n;
    };
  });
  await page.goto(home + "/?area=andarax");
  const name = "Satellite RGB · online";
  const imagery = page.getByRole("switch", { name, exact: true });
  const button = name => page.getByRole("button", { name, exact: true });
  await button("Reference maps").click();
  const pin = button("Inspect " + name);
  const opacity = page.getByRole("slider", { name: name + " opacity" });
  const credit = page.locator(".terrain-credit").filter({ hasText: "PNOA" });
  await imagery.waitFor();
  assert.equal(await imagery.isChecked(), false);
  await pin.click();
  assert.equal(await opacity.inputValue(), "100");
  await opacity.press("Escape");
  await page.waitForLoadState("networkidle");
  assert.deepEqual(errors, []);
  assert.equal(tiles.length, 0, "Opening details must not fetch imagery");
  assert.equal(await credit.count(), 0);

  // An immediate connection failure may switch the layer off again before the click resolves.
  await imagery.click();
  await page.mouse.move(1, 1);
  const retry = button("Retry imagery");
  await retry.waitFor();
  assert.ok(tiles.length > 0, "Offline request reached the mocked provider");
  await page.waitForLoadState("networkidle");
  offline = false;
  await retry.click();
  await retry.waitFor({ state: "hidden" });
  await credit.waitFor();
  assert.equal(await imagery.isChecked(), true);
  assert.equal(await button("2D").getAttribute("aria-pressed"), "true");
  await page.waitForFunction(() => window.magentaPixels() > 200);
  // The regional overview must request the TMS row covering central Almería.
  const mercator = Math.asinh(Math.tan(37 * Math.PI / 180)) / Math.PI;
  assert.ok(tiles.some(([z, x, y]) => x === Math.floor((180 - 2.6) / 360 * 2 ** z)
    && y === Math.floor((1 + mercator) / 2 * 2 ** z)), "Expected a south-origin TMS row at 37° N");
  await pin.click();
  await opacity.fill("0");
  await page.waitForFunction(() => window.magentaPixels() < 5);
  await opacity.press("Escape");
  await button("3D").click();
  await page.getByLabel("3D navigation").waitFor();
  await pin.click();
  assert.equal(await opacity.inputValue(), "0");
  await opacity.fill("100");
  await opacity.press("Escape");
  await page.waitForFunction(() => window.magentaPixels() > 200);
  await credit.waitFor();
  await imagery.uncheck();
  await page.waitForFunction(() => window.magentaPixels() < 5);
  await credit.waitFor({ state: "hidden" });
  // Restore a non-default blend in a browser with only the flat preview.
  await imagery.check();
  await pin.click();
  await opacity.fill("63");
  await opacity.press("Escape");
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      return kind.includes("webgl") ? null : original.call(this, kind, options);
    };
  });
  await page.reload();
  await page.locator(".preview-notice").waitFor();
  await credit.waitFor();
  assert.equal(await imagery.isChecked(), true);
  await pin.click();
  assert.equal(await opacity.inputValue(), "63");
  await opacity.press("Escape");
  const preview = page.locator('canvas[aria-label="Online satellite imagery"]');
  await preview.waitFor();
  await page.waitForLoadState("networkidle");
  const covered = await preview.evaluate(canvas => {
    const { width, height } = canvas;
    const rgba = canvas.getContext("2d").getImageData(0, 0, width, height).data;
    let count = 0;
    for (let i = 3; i < rgba.length; i += 4) if (rgba[i]) count++;
    return count / (width * height);
  });
  assert.ok(covered > .1 && covered < .9, "Still preview must clip imagery to the study area");
  await imagery.uncheck();
  await preview.waitFor({ state: "detached" });
  assert.deepEqual(errors, []);
  console.log("Verified imagery, TMS orientation, retry, opacity, credits, 2D, 3D and restored still preview.");
} finally {
  server.kill();
  await browser?.close();
}
