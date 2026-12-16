// Run after the Andarax DEM has been prepared. This test never starts imports.
import assert from "node:assert/strict";
import { browseFires, revealField } from "./field-navigation.mjs";
import { spawn } from "node:child_process";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { niceDate } from "../src/timeline.js";
import { verifyCameraPositions } from "./camera-positions.mjs";
import { verifyOsmOverlay } from "./osm-overlay.mjs";

const port = 18778;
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
  const endpoint = origin + "/api/terrain/andarax";
  let status;
  for (let i = 0; i < 40 && !status; i++) {
    await sleep(250);
    assert.equal(server.exitCode, null, "isolated terrain server exited");
    status = await fetch(endpoint).then((response) => response.json()).catch(() => null);
  }
  assert.ok(status?.dem, "Prepare the Andarax 3D terrain before running this real-data test.");
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: "block" });
  page.setDefaultTimeout(30_000);
  const failures = [];
  let demTiles = 0, osmTiles = 0;
  await page.route("**/*", (route) => {
    const request = route.request();
    const url = request.url();
    // Keep the rendering checks independent of the user's display settings.
    if (url === endpoint + "/osm-settings") {
      const settings = request.method() === "POST" ? request.postDataJSON() : null;
      return route.fulfill({ json: { settings, token: "test" } });
    }
    // The automatic 500 m test must be independent of saved user overrides.
    if (url === origin + "/api/archives/andarax/wildfire-labels" && request.method() === "GET") {
      return route.fulfill({ json: { positions: [] } });
    }
    if (url.startsWith("blob:") || url.startsWith("data:")) return route.continue();
    if (url.startsWith(origin + "/") && ["GET", "HEAD"].includes(request.method())) return route.continue();
    failures.push("Blocked " + request.method() + " " + url);
    return route.abort();
  });
  page.on("pageerror", (e) => failures.push(e.message));
  page.on("response", (response) => {
    const url = response.url();
    if (response.status() >= 400) failures.push(response.status() + " " + url);
    if (!response.ok() || !(Number(response.headers()["content-length"]) > 0)) return;
    if (url.startsWith(endpoint + "/dem/") && response.headers()["content-type"] === "image/png") demTiles++;
    if (url.startsWith(endpoint + "/osm/") && response.headers()["content-type"].includes("vector-tile")) osmTiles++;
  });

  // Compare the rendered landscape itself, excluding any floating date panels and controls.
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(kind, options) {
      return original.call(this, kind, kind.startsWith("webgl") ? { ...options, preserveDrawingBuffer: true } : options);
    };
    const thumb = document.createElement("canvas");
    thumb.width = 64;
    thumb.height = 48;
    const context = thumb.getContext("2d", { willReadFrequently: true });
    // Average fine-grained hillshade pixels across the two slightly different pane widths.
    context.imageSmoothingQuality = "high";
    window.landscape = (pane = "Map") => {
      const canvas = document.querySelector(`.map-pane[aria-label="${pane}"] canvas.maplibregl-canvas`);
      context.clearRect(0, 0, thumb.width, thumb.height);
      context.drawImage(canvas, 0, 0, thumb.width, thumb.height);
      return Array.from(context.getImageData(0, 0, thumb.width, thumb.height).data);
    };
    window.difference = (a, b) => a.reduce((sum, channel, i) => sum + Math.abs(channel - b[i]), 0) / a.length;
    window.hasImagery = (pixels) => pixels.filter((channel, i) => i % 4 === 1 && channel > 90).length > 100;
  });

  const button = (name) => page.getByRole("button", { name, exact: true });
  const screenshot = async (name) => {
    if (!process.env.MAP_VIEWER_SCREENSHOTS) return;
    // Terrain meshes and hillshade can finish drawing well after the network goes idle.
    await page.waitForFunction(async () => {
      const before = window.landscape();
      await new Promise((resolve) => setTimeout(resolve, 1200));
      return window.hasImagery(before) && window.difference(before, window.landscape()) < 0.1;
    });
    await page.screenshot({ path: "test-results/terrain-" + name + ".png" });
  };
  // The regional catalogue can exceed the browser inspector's response cache.
  const manifest = await fetch(origin + "/api/archives/andarax").then(response => response.json());
  await page.goto(origin + "/?area=andarax");
  await revealField(page, "veg", "Greenness");
  const layer = manifest.layers.find((item) => item.id === "ndvi");
  const frame = layer.frames.reduce((best, item) => item.coverage >= (best?.coverage ?? 90) ? item : best, null);
  assert.ok(frame, "a clear Sentinel-2 date is available");
  await button(layer.title).click();
  await page.mouse.move(1100, 220);
  await button("Exact dates").click();
  await page.getByLabel("Start date", { exact: true }).fill(frame.captured);
  const date = page.getByTestId("display-date");
  await date.filter({ hasText: niceDate(frame.captured) }).waitFor();
  await page.waitForFunction(() => window.hasImagery(window.landscape()));
  const flat = await page.evaluate(() => window.landscape());
  assert.equal(await button("2D").getAttribute("aria-pressed"), "true");
  await Promise.all([
    page.waitForResponse((response) => response.url().startsWith(endpoint + "/dem/") && response.ok()),
    button("3D").click(),
  ]);
  const navigation = page.getByRole("group", { name: "3D navigation" });
  const tilt = navigation.getByRole("slider", { name: "Map tilt" });
  await tilt.waitFor();
  await page.waitForFunction((before) => window.hasImagery(window.landscape()) &&
    window.difference(window.landscape(), before) > 3, flat);
  assert.ok(demTiles > 0, "observed a local DEM PNG tile in the tilted view");
  assert.equal(await date.textContent(), niceDate(frame.captured));
  await screenshot("overview");
  await verifyOsmOverlay(page, status);
  const lens = navigation.getByRole("slider", { name: "Focal length" });
  assert.equal(await lens.inputValue(), "24");
  const changeLens = async mm => {
    const before = await page.evaluate(() => window.landscape());
    await lens.fill(String(mm));
    await page.waitForFunction(previous => window.hasImagery(window.landscape()) &&
      window.difference(previous, window.landscape()) > 1, before);
  };
  await changeLens(120);
  await changeLens(18);
  await changeLens(24);
  assert.equal(await tilt.inputValue(), "45");
  assert.equal(await date.textContent(), niceDate(frame.captured));
  // Read back the map itself. A clock can advance while a terrain texture is frozen.
  // Two consecutive supplementary captures can each cover less than 0.01% of
  // the area. Select a contiguous run with enough imagery to compare thumbnails.
  const sorted = [...layer.frames].sort((a, b) => a.captured.localeCompare(b.captured));
  const start = sorted.findLastIndex((item, index) => index + 8 <= sorted.length &&
    sorted.slice(index, index + 8).every(capture => capture.coverage > 25));
  assert.ok(start >= 0);
  const recent = sorted.slice(start, start + 8).map(item => item.captured);
  await page.getByLabel("Start date", { exact: true }).fill(recent[0]);
  await page.getByLabel("End date", { exact: true }).fill(recent.at(-1));
  await page.getByLabel("Playback speed", { exact: true }).fill("25");
  await page.getByLabel("Loop", { exact: true }).uncheck();
  await date.filter({ hasText: niceDate(recent[0]) }).waitFor();
  // Replay from the end so the observer records the first frame too.
  await page.getByRole("slider", { name: "Timeline position" }).press("End");
  await date.filter({ hasText: niceDate(recent.at(-1)) }).waitFor();
  await page.evaluate(() => {
    const scrubber = document.querySelector(".scrubber");
    window.rendered = [];
    window.observeDates = new MutationObserver(() => {
      window.rendered.push({ date: scrubber.getAttribute("aria-valuetext"), image: window.landscape() });
    });
    window.observeDates.observe(scrubber, { attributes: true, attributeFilter: ["aria-valuetext"] });
  });
  await page.locator("button.play").click();
  await page.waitForFunction(last => window.rendered.at(-1)?.date === last, recent.at(-1));
  const playback = await page.evaluate(() => {
    window.observeDates.disconnect();
    return window.rendered.map(({ date, image }, i) => ({
      date, delta: i ? window.difference(image, window.rendered[i-1].image) : null,
    }));
  });
  assert.deepEqual(playback.map(item => item.date), recent);
  assert.ok(playback.slice(1).every(item => item.delta > .05),
    "each new capture changed the rendered landscape " + JSON.stringify(playback));
  await page.getByLabel("End date", { exact: true }).fill("");
  await page.getByLabel("Start date", { exact: true }).fill(frame.captured);
  await date.filter({ hasText: niceDate(frame.captured) }).waitFor();
  await tilt.press("ArrowRight");
  await page.waitForFunction(() => document.querySelector('[aria-label="Map tilt"]').value === "46");
  const ring = navigation.getByRole("button", { name: "Reset north" });
  const bounds = await ring.boundingBox();
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + 6);
  await page.mouse.down();
  await page.mouse.move(bounds.x + bounds.width - 6, bounds.y + bounds.height / 2, { steps: 6 });
  await page.mouse.up();
  await page.waitForFunction(() => Math.abs(parseFloat(document.querySelector(".terrain-ring svg").style.transform.slice(7))) > 60);
  await ring.click();
  await page.waitForFunction(() => document.querySelector(".terrain-ring svg").style.transform === "rotate(0deg)");

  const context = page.getByRole("checkbox", { name: "Show surrounding map" });
  const vector = status.osm && !osmTiles && page.waitForResponse((response) => response.url().startsWith(endpoint + "/osm/") &&
    response.ok() && Number(response.headers()["content-length"]) > 0);
  await context.check();
  if (status.osm) {
    if (vector) await vector;
    await page.getByRole("link", { name: /OpenStreetMap/ }).first().waitFor();
    assert.ok(osmTiles > 0, "loaded a nonempty offline surroundings vector tile");
  }
  await button("Terrain").click();
  const shade = page.getByRole("switch", { name: "Terrain shading" });
  assert.equal(await shade.isChecked(), false);
  await shade.check();
  await page.getByRole("slider", { name: "Shading intensity" }).press("ArrowRight");
  await page.getByRole("slider", { name: "Vertical exaggeration" }).press("ArrowRight");
  await button("Maximum detail").click();
  assert.equal(await button("Maximum detail").getAttribute("aria-pressed"), "true");
  await button("Close terrain settings").click();
  await screenshot("surroundings");

  // Give both panes identical imagery. A misaligned camera will move valleys and the boundary apart.
  await context.uncheck();
  await button("Compare dates").click();
  await page.getByRole("combobox", { name: "Reference date" }).selectOption(frame.asset);
  await page.getByText("Showing " + (frame.label || niceDate(frame.captured)), { exact: true }).waitFor();
  const aligned = () => page.waitForFunction(() => {
    const main = window.landscape();
    return window.hasImagery(main) && window.difference(main, window.landscape("Reference map")) < 4;
  });
  await aligned();
  assert.equal(await tilt.inputValue(), "46", "opening a comparison keeps the current tilt");
  await changeLens(72);
  await aligned();
  for (const control of ["Zoom in", "Pan right"]) {
    const previous = await page.evaluate(() => window.landscape());
    await navigation.getByRole("button", { name: control }).click();
    await sleep(350); // Wait for the camera transition to finish before checking both panes.
    await page.waitForFunction((before) => window.difference(window.landscape(), before) > 5, previous);
    await aligned();
  }
  await screenshot("comparison");
  await button("Compare dates").click();
  // Exercise terrain hit-testing without writing anything to the user's notes.
  const canvas = page.locator(".map-pane[aria-label=Map] .maplibregl-canvas");
  const size = await canvas.boundingBox();
  const clickGround = (x, y) => canvas.click({ position: { x: x * size.width, y: y * size.height } });
  await button("Probes & Regions").click();
  await button("Add probe").click();
  await clickGround(.45, .55);
  await page.getByText("Save this probe or click again to move it.").waitFor();
  await button("Cancel").click();
  if (!await button("Draw ROI").isVisible()) await button("Probes & Regions").click();
  await button("Draw ROI").click();
  for (const point of [[.42, .47], [.56, .54], [.48, .64]]) await clickGround(...point);
  await page.locator(".map-note-instruction").filter({ hasText: "3 corners" }).waitFor();
  await button("Cancel").click();
  await page.keyboard.press("Escape");
  await revealField(page, "refs");
  const topo = page.locator(".field-library").getByRole("switch", { name: "IGN topography · 1:25,000", exact: true });
  const beforeOverlay = await page.evaluate(() => window.landscape());
  await topo.check();
  await page.mouse.move(900, 260);
  await page.waitForFunction(before => window.difference(before, window.landscape()) > 1, beforeOverlay);
  await topo.uncheck();
  await page.mouse.move(900, 260);
  assert.equal(await tilt.inputValue(), "46", "changing a reference overlay preserves the camera");
  if (process.env.MAP_VIEWER_SCREENSHOTS) {
    await context.check();
    for (const place of ["Sierra Nevada", "Gádor slopes", "Terque", "Serbalillo"]) {
      await page.locator(".map-toolbar-places summary").click();
      await button(place).click();
      await sleep(450); // Let the 350 ms bookmark transition reach its destination.
      await page.waitForLoadState("networkidle");
      await screenshot(place.toLowerCase().replaceAll(" ", "-"));
    }
  }
  await button("2D").click();
  await navigation.waitFor({ state: "hidden" });
  assert.equal(await lens.count(), 0);
  assert.equal(await date.textContent(), niceDate(frame.captured));
  assert.deepEqual(await page.locator(".viewer > .error, .terrain-error, .app-message[role=alert]").allTextContents(), []);
  await page.reload();
  assert.equal(await button("2D").getAttribute("aria-pressed"), "true");
  await button("3D").click();
  await button("Terrain").click();
  assert.equal(await button("Maximum detail").getAttribute("aria-pressed"), "true");
  assert.equal(await shade.isChecked(), true);
  assert.equal(await page.getByRole("slider", { name: "Vertical exaggeration" }).inputValue(), "1.1");
  assert.deepEqual(failures, []);
  await button("Close terrain settings").click();
  await button("2D").click();
  // A tiny perimeter needs a large jump in terrain detail. Check that the
  // selected fire stays centred at both ends of the tilt control after zooming.
  if (manifest.wildfires?.available && layer.frames.some(item => item.captured >= "2023-11-28")) {
    await button("3D").click();
    await tilt.waitFor();
    assert.equal(await lens.inputValue(), "72", "the lens survives a reload");
    await browseFires(page);
    const list = page.getByRole("combobox", { name: "Wildfire event" });
    const dalias = list.locator("option").filter({ hasText: /28 Nov 2023.*Dalías/ }).first();
    await list.selectOption(await dalias.getAttribute("value"));
    await button("Zoom to perimeter").click();
    const checkFire = async (minimumRise) => page.waitForFunction(min => {
      const line = document.querySelector(".wildfire-leader[d]");
      const card = document.querySelector(".wildfire-notice");
      if (!line || !card || card.style.visibility !== "visible") return false;
      const tip = line.getPointAtLength(0);
      const pane = line.ownerSVGElement.getBoundingClientRect();
      const bounds = card.getBoundingClientRect();
      const rise = tip.y + pane.top - bounds.bottom;
      return Math.abs(tip.y - pane.height / 2) < 60 && Math.abs(tip.x - pane.width / 2) < 60 &&
        Math.abs(tip.x + pane.left - bounds.left - bounds.width / 2) < 50 &&
        bounds.top >= pane.top && rise >= min && (min > 24 || rise < 30);
    }, minimumRise);
    await checkFire(90);
    await lens.fill("24");
    await checkFire(90);
    await tilt.press("Home");
    await checkFire(22);
    await tilt.press("End");
    await checkFire(90);
    await button("2D").click();
    await button("Close wildfire details").click();
    await navigation.waitFor({ state: "hidden" });
    assert.deepEqual(failures, []);
  }
  await page.route("**/api/terrain/andarax/dem/**", route => route.fulfill({ status: 503 }));
  await button("3D").click();
  await page.getByText(/Returned to 2D/).first().waitFor();
  assert.equal(await button("2D").getAttribute("aria-pressed"), "true");
  await button("Terrain").click();
  const offline = page.getByRole("region", { name: "Offline terrain" });
  await offline.getByRole("alert").filter({ hasText: /Returned to 2D/ }).waitFor();
  // Only legacy terrain tiles can be repaired from the original IGN blocks.
  if (!manifest.regional && !status.dem.regional) await button("Repair terrain tiles").waitFor();
  else {
    assert.equal(await button("Repair terrain tiles").count(), 0);
    if (!status.dem.regional) await button("Prepare regional terrain").waitFor();
  }
  console.log(`Verified 3D navigation and date alignment with ${demTiles} local terrain responses and ${osmTiles} nonempty OSM responses.`);
  // Release the terrain page before Edge cleans up its temporary files on
  // Windows, then use a fresh profile for the restart and drag tests.
  await page.close();
  await Promise.race([browser.close(), sleep(6000, null, {ref:false})]);
  browser = await chromium.launch({ channel: "msedge", headless: true });
  await verifyCameraPositions(browser, origin, python);
} finally {
  // Edge can keep temporary profile handles open after it disconnects.
  try { await Promise.race([browser?.close(), sleep(6000, null, {ref:false})]); }
  finally { server.kill(); }
}
