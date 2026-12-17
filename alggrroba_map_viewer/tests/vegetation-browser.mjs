// Read-only regression against a prepared local regional archive. A private port
// keeps the desktop watcher off. Delay one published year only in this browser.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { workspaceKey } from "../src/eco.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const fixture = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "server.Handler.do_POST = lambda self: self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", fixture, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser, page;
try {
  const ready = await once(server.stdout, "data", { signal: AbortSignal.timeout(15000) });
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results", { recursive: true });
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, serviceWorkers: "block" });
  page.setDefaultTimeout(30000);
  await page.addInitScript(key => localStorage.setItem(key, JSON.stringify({ layerId: "eco-annual" })), workspaceKey);

  const errors = [], tiles = new Set();
  const ids = ["eco-annual", "eco-amplitude", "eco-summer", "eco-median", "eco-trend", "eco-sensitivity",
    "eco-stability", "eco-winter", "eco-contrast", "eco-quality"];
  const status = { state: "running", revision: "initial", done: 1, total: 2, detail: "Testing regional update" };
  let release, delayed, publish = false, updates = 0, manifests = 0, revision;
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => {
    if (r.status() >= 400) errors.push(r.status() + " " + r.url());
    if (r.ok() && r.url().includes("/tiles/")) tiles.add(r.url());
  });
  await page.route("**/*", async route => {
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home + "/") || req.method() !== "GET") return route.abort();
    const path = new URL(url).pathname;
    if (path === "/api/archives/andarax") {
      manifests++;
      const manifest = await (await route.fetch()).json();
      revision = manifest.revision;
      manifest.regional.dynamics = status;
      const layers = structuredClone(manifest.layers.filter(l => ids.includes(l.id)));
      release = { layers, key: manifest.regional.key, dynamics: { ...status, state: "waiting", revision: "published", done: 2 } };
      const annual = manifest.layers.find(l => l.id === "eco-annual");
      const first = annual.frames.findIndex(f => f.regionalTile);
      delayed = annual.frames.findIndex((f, index) => index > first && f.regionalTile && !f.regionalOnly);
      if (delayed > 0) {
        const f = annual.frames[delayed];
        delete f.regionalTile;
        delete f.regionalRevision;
        delete f.regionalDynamics;
      }
      return route.fulfill({ json: manifest });
    }
    if (path === "/api/eco/dynamics-status") return route.fulfill({ json: publish ? release.dynamics : status });
    if (path === "/api/eco/dynamics-layers") {
      updates++;
      return route.fulfill({ json: release });
    }
    return route.continue();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const note = page.getByTestId("capture-note");
  const inventory = page.locator(".regional-coverage .region-inventory").first();
  const slider = page.getByLabel("Timeline position", { exact: true });
  const capture = name => page.screenshot({ path: "test-results/vegetation-" + name + ".png" });
  const year = f => f.captured.slice(0, 4);
  const links = f => [...tiles].filter(url => url.includes("/" + (f.regionalTile || f.asset) + "/"));
  async function checkMap(layer, f) {
    await inventory.locator("summary").filter({ hasText: layer.title + " · " + year(f) }).waitFor();
    await note.filter({ hasText: layer.title }).waitFor();
    const info = f.regionalDynamics;
    const label = !info ? "Original area only" : info.complete ? "All areas prepared" : info.municipalities.length + " of ";
    const text = await note.innerText();
    assert.ok(text.includes(label), text);
    assert.equal(text.includes("Provisional"), !!info?.provisional);
    if (layer.id === "eco-trend" && info) {
      assert.ok(text.includes(String(info.firstYear)) && text.includes(String(info.lastYear)));
      if (info.yearBlockCounts && Object.keys(info.yearBlockCounts).length < info.lastYear - info.firstYear + 1)
        assert.ok(!text.includes(info.firstYear + "–" + info.lastYear), "Keep missing trend years visible");
    }
    assert.ok(links(f).length, layer.title + " loaded tiles");
    if (info) assert.ok(links(f).every(url => url.includes("/tiles/" + f.regionalRevision + "/")));
  }

  await page.goto(home + "/?area=andarax");
  await note.waitFor();
  assert.equal(release.layers.length, ids.length);
  assert.ok(delayed > 0, "Prepare two or more annual maps extending the original regional archive first");
  await page.locator(".field-extra > summary").filter({hasText:"municipalities"}).click();
  await page.getByLabel("Vegetation blocks prepared").waitFor();
  const annual = release.layers.find(l => l.id === "eco-annual");
  for (const id of ids) {
    const layer = release.layers.find(l => l.id === id);
    const target = button(layer.title);
    if (id !== "eco-annual") await target.click();
    await page.mouse.move(1, 1);
    await page.keyboard.press("Escape");
    const i = layer.frames.findIndex(f => f.regionalTile);
    if (id !== "eco-sensitivity") assert.ok(i >= 0, "Prepare regional " + layer.title + " first");
    else assert.ok(layer.frames.every(f => !f.regionalDynamics?.provisional), "Gap sensitivity requires validated maps");
    const f = layer.frames[Math.max(i, 0)];
    if (i < 0) assert.match(await target.innerText(), /Original area/);
    await note.filter({ hasText: layer.title }).waitFor();
    if (layer.frames.length > 1) await slider.fill(String(Math.max(i, 0)));
    await checkMap(layer, f);
    if (f.regionalDynamics?.provisional) assert.match(await target.innerText(), /Provisional/);
    await button("Inspect " + layer.title).click();
    const guide = page.getByLabel("Regional vegetation coverage");
    await guide.waitFor();
    const description = await guide.innerText();
    assert.ok(description.includes("automatically"), description);
    assert.ok(description.includes(year(f)), description);
    if (layer.frames.length > 1) {
      assert.equal(await guide.getByRole("group", { name: /Prepared map history/ }).count(), 1);
      assert.equal(await page.locator(".field-inspector .layer-history").count(), 0, "One regional coverage timeline");
      const current = guide.locator('.dynamics-years [data-active="true"]');
      assert.ok((await current.getAttribute("aria-label")).includes(year(f)));
    }
    if (id === "eco-sensitivity") assert.match(description, /validated gap fills/);
    if (id === "eco-stability") assert.match(description, /three consecutive valid years/);
    if (id === "eco-quality") assert.match(description, /zero observed months/);
    if (id === "eco-winter" || id === "eco-contrast") {
      const period = await page.getByTestId("display-date").innerText();
      assert.ok(period.includes("Dec " + (Number(year(f))-1) + "–Feb " + year(f)), period);
    }
    await button("Check regional monthly NDVI").waitFor();
    if (id === "eco-annual") await capture("coverage");
    await button("Close layer details").click();
    console.log(layer.title, await note.innerText());
  }

  await button(annual.title).click();
  await page.mouse.move(1, 1);
  await page.keyboard.press("Escape");
  await note.filter({ hasText: annual.title }).waitFor();
  await slider.fill(String(delayed));
  const pending = annual.frames[delayed];
  await inventory.locator("summary").filter({ hasText: year(pending) }).waitFor();
  await note.filter({ hasText: "Original area only" }).waitFor();
  await button("3D").click();
  const tilt = page.getByRole("slider", { name: "Map tilt" });
  await tilt.fill("53");
  await page.waitForFunction(key => JSON.parse(localStorage.getItem(key))?.camera?.pitch === 53, workspaceKey);
  const camera = () => page.evaluate(key => JSON.parse(localStorage.getItem(key)).camera, workspaceKey);
  const before = await camera(), date = await page.getByTestId("display-date").innerText();
  const canvas = await page.locator(".maplibregl-canvas").elementHandle();
  await capture("before");
  publish = true;
  await note.filter({ hasText: /added areas with data|All areas prepared/ }).waitFor();
  await checkMap(annual, pending);
  await sleep(650);
  assert.equal(updates, 1);
  assert.equal(manifests, 1);
  assert.equal(await slider.inputValue(), String(delayed));
  assert.equal(await page.getByTestId("display-date").innerText(), date);
  assert.equal(await tilt.inputValue(), "53");
  assert.deepEqual(await camera(), before);
  assert.ok(await canvas.evaluate(el => el.isConnected), "Map was not remounted");
  await capture("after");
  await inventory.locator("summary").click();
  assert.equal(await inventory.getByText("Added data", { exact: true }).count(), pending.regionalDynamics.municipalities.length);

  // Check real pixels outside the original footprint, independent of labels
  // and of the 3D terrain and reference overlays.
  const extra = await page.evaluate(async ({ urls, revision, frame }) => {
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const pixels = async url => {
      const bitmap = await createImageBitmap(await (await fetch(url)).blob());
      ctx.canvas.width = ctx.canvas.height = 256;
      ctx.drawImage(bitmap, 0, 0, 256, 256);
      bitmap.close();
      return ctx.getImageData(0, 0, 256, 256).data;
    };
    for (const url of urls) {
      const regional = await pixels(url);
      const original = await pixels(url.replace(frame.regionalRevision + "/" + frame.regionalTile, revision + "/" + frame.asset));
      let added = 0;
      for (let i = 3; i < regional.length; i += 4) if (regional[i] && !original[i]) added++;
      if (added > 20) return added;
    }
    return 0;
  }, { urls: links(pending), revision, frame: pending });
  assert.ok(extra > 20, "Regional map adds observed pixels beyond the original area");
  assert.deepEqual(errors, []);
  console.log("New regional pixels in one tile", extra, "· preserved 3D view and date", date);
} catch (error) {
  if (page) await page.screenshot({ path: "test-results/vegetation-error.png" }).catch(() => {});
  throw error;
} finally {
  await browser?.close();
  server.kill();
}
