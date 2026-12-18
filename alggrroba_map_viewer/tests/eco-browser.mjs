// Run with node tests/eco-browser.mjs after preparing the local Andarax pilot.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { monthlyId, pilots } from "../src/eco.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const directory = await mkdtemp(join(tmpdir(),"andarax-notes-test-"));
// The original footprint's analysis normally writes a disk cache. Run the
// original worker with a private cache and only previously prepared terrain.
await writeFile(join(directory, "eco_worker.py"), [
  "import runpy, sys",
  "from pathlib import Path",
  "sys.path.insert(0, " + JSON.stringify(process.cwd()) + ")",
  "import eco_inspect, eco_terrain, regional_terrain",
  "from archive import read_record",
  "eco_inspect.DATA = Path(__file__).parent",
  "eco_terrain.prepare = lambda root: read_record(root / eco_terrain.META)",
  "regional_terrain.prepare_surface = lambda root: read_record((regional_terrain.current(root) or root / eco_terrain.META.parent) / 'terrain.json')",
  "runpy.run_module('eco_worker', run_name='__main__')",
].join("\n"));
const reads = ["pixels", "surface", "tree-preview", "preview", "inspect", "regional-history", "daily-rain"];
const fixture = [
  "import server, regional_runtime, eco_api",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "eco_api.__file__ = " + JSON.stringify(join(directory, "eco_api.py")),
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in " +
    JSON.stringify(reads.map(action => "/api/eco/" + action)) + " else self.send_error(405)",
  "server.main()",
].join("; ");
const start = args => spawn(python, ["-B", ...args, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
const server = start(["-c", fixture]);
const notes = start(["server.py", "--data-dir", directory]);
async function urlFor(host) {
  const [ready] = await once(host.stdout, "data", { signal: AbortSignal.timeout(15000) });
  const url = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(url);
  return url;
}
let browser,page;
try {
  const [origin, notesOrigin] = await Promise.all([urlFor(server), urlFor(notes)]);
  await mkdir("test-results", { recursive: true });
  const manifest = await fetch(origin + "/api/archives/andarax").then(r => r.json());
  const find = id => manifest.layers.find(l => l.id === id);
  assert.ok(find(monthlyId) && find("eco-annual"), "Run with regional vegetation dynamics prepared.");
  const errors = [];
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, serviceWorkers:"block" });
  page.setDefaultTimeout(20_000);
  page.on("pageerror", e => { errors.push(e.message); console.error(e.message); });
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route("**/*", async route => {
    const url = route.request().url();
    if (!url.startsWith(origin + "/") && !/^(blob|data):/.test(url)) return route.abort();
    if (url.startsWith(origin + "/api/eco/sample/")) return route.abort();
    if (url.startsWith(origin+"/api/map-notes")) {
      const req = route.request();
      const response = await fetch(notesOrigin+"/api/map-notes", {
        method:req.method(), body:req.postData() ?? undefined,
        headers:{"content-type":"application/json", origin:notesOrigin,
          "x-map-import-token":req.headers()["x-map-import-token"] || ""},
      });
      return route.fulfill({status:response.status, json:await response.json()});
    }
    return route.continue();
  });
  const button = (name, scope = page) => scope.getByRole("button", { name, exact: true });
  const dock = page.getByRole("region", { name: "Analysis", exact: true });
  const sidebar = page.locator(".field-library");
  const inspector = page.locator(".field-inspector");
  const search = sidebar.getByRole("searchbox", { name: "Search layers" });
  async function openLayer(id) {
    const title = id === "study" ? "Fire study" : find(id).title;
    await search.fill(title);
    await button(title, sidebar).click();
    await search.clear();
    if (id !== "study") assert.equal(await button(title, sidebar).getAttribute("aria-pressed"), "true");
  }
  const save = async name => {
    await page.mouse.move(1500, 40);
    await sleep(1000);
    await page.screenshot({path: "test-results/eco-" + name + ".png"});
  };
  await page.goto(origin + "/?area=andarax");
  await page.locator(".scrubber").waitFor();
  await save("explore");
  await button("All layers").click();
  await openLayer("eco-annual");
  await button("Compare layers").click();
  await page.getByLabel("Reference layer", {exact: true}).selectOption(monthlyId);
  await save("compare");
  await button("Compare layers").click();
  await openLayer("study");
  const study = inspector.getByRole("combobox", { name: "Fire study", exact: true });
  assert.equal(await study.inputValue(), pilots[0]);
  await button("Overview", inspector).click();
  await dock.locator(".eco-chart svg").waitFor();
  await save("fire");
  const history = page.waitForEvent("download");
  await button("Download history as CSV", dock).click();
  assert.ok((await history).suggestedFilename().endsWith("-history.csv"));
  // Opening the overview switches to monthly greenness. Return to the fire controls.
  await openLayer("study");
  assert.equal(await study.inputValue(), pilots[0]);
  await study.selectOption(pilots[1]);
  await page.getByLabel("Chart metric").selectOption("Recovery");
  await dock.getByText(/Dashed line/).waitFor();
  await save("recovery");
  assert.equal(await study.inputValue(), pilots[1]);
  await button("Before / after", inspector).click();
  await page.locator(".maps.split").waitFor();
  await button("Close wildfire details").click();
  await openLayer("eco-score");
  if (find("eco-hatch")) {
    const hatch = page.getByLabel(/Hatch low support/);
    const pattern = page.waitForResponse(r => r.ok() &&
      find("eco-hatch").frames.some(frame => r.url().includes("/" + frame.asset + "/")));
    await hatch.check();
    await pattern;
    await hatch.uncheck();
  }
  const editor = page.getByRole("region", { name: "Layer editor" });
  async function editTreeModel() {
    await button("Edit model", inspector).click();
    await editor.waitFor();
  }
  await editTreeModel();
  await editor.getByLabel("Experiment name").fill("Local test");
  await button("Save", editor).click();
  await save("model");
  await button("Review samples", dock).click();
  await dock.locator(".eco-review").waitFor();
  await save("review");
  if (await page.getByLabel("Sample class").count()) {
    await page.getByLabel("Sample class").selectOption("tree");
    assert.ok(await button("Save label", dock).isDisabled(), "a label requires a loaded aerial photo");
  }
  await editTreeModel();
  await button("Recalculate map", editor).click();
  await dock.getByText("Preparation preview").waitFor();
  await save("prepare");
  await button("Close analysis", dock).click();
  await openLayer(monthlyId);
  await button("Fit area").click();
  await sleep(950);
  const canvas = page.locator(".map-panel canvas").first();
  const box = await canvas.boundingBox();
  // The regional fit centres on a municipality with no May 2019 extension.
  // Sample the original greenness footprint west of centre in this viewport.
  const sample = { x: box.width * (manifest.regional ? .39 : .50), y: box.height * .50 };
  await canvas.click({ position: { x: box.width * .49, y: box.height / 2 } });
  assert.equal(await dock.count(),0,"Navigation never adds a sample");
  const readout = page.getByLabel("Pixel readout");
  await page.getByLabel("Timeline position",{exact:true}).fill("136");
  await page.getByTestId("display-date").filter({hasText:"May 2019"}).waitFor();
  await button("Inspect pixels").click();
  await canvas.click({position:sample});
  await readout.locator(".probe-reading b").filter({hasText:/\d/}).waitFor();
  await readout.getByText(/2019-05/).first().waitFor();
  await button("Next frame").click();
  await readout.getByText(/2019-06/).first().waitFor();
  await button("Compare dates").click();
  await readout.locator(".probe-reading b").nth(1).waitFor();
  await save("two-readings");
  await button("Compare dates").click();
  await button("Play").click();
  await sleep(1450);
  await button("Pause").click();
  await readout.locator(".probe-reading b").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await readout.count(),0);
  await button("Navigate").click();
  await button("Terrain filters").click();
  await button("South-facing").click();
  await page.getByLabel("Minimum elevation").fill("400");
  const elevation = page.getByLabel("Maximum elevation");
  await elevation.fill("");
  await elevation.pressSequentially("2500");
  assert.equal(await elevation.inputValue(), "2500");
  await button("Hide").click();
  await button("Apply filter").click();
  await button("3D").click();
  await sleep(2600);
  await button("Inspect pixels").click();
  await canvas.click({position:{x:box.width*.5,y:box.height*.5}});
  await readout.locator(".probe-terrain").waitFor();
  await save("terrain-inspect");
  await button("Navigate").click();
  await button("2D").click();
  await button("Reset terrain filters").click();
  await sleep(1100);
  await openLayer("eco-rain-trend");
  await button("Inspect pixels").click();
  await canvas.click({position:{x:box.width*.5,y:box.height*.5}});
  await readout.locator(".probe-reading b").filter({hasText:/\d/}).waitFor();
  await readout.getByText(/95% interval/).waitFor();
  await save("rain-reading");
  await page.getByLabel("Rainfall map", {exact:true}).selectOption("eco-rain-difference");
  await readout.getByText(/Earlier mean/).waitFor();
  await readout.getByText(/Later mean/).waitFor();
  await button("Navigate").click();
  await openLayer(monthlyId);
  await button("Inspect pixels").click();
  await canvas.hover({position:sample});
  await readout.locator(".probe-reading b").waitFor();
  await readout.locator(".probe-terrain").waitFor();
  await canvas.click({position:sample});
  await button("Save as probe").waitFor();
  await save("inspect");
  await button("Save as probe").click();
  await page.getByLabel("Probe name").fill("Inspection test");
  await button("Save probe").click();
  await page.getByLabel("Probe name").waitFor({state:"hidden"});
  await button("Probes & Regions").click();
  await button("Analyze Inspection test").click();
  await dock.locator(".af-location").filter({hasText:"Inspection test"}).waitFor();
  await dock.locator(".analysis-fields nav button").filter({hasText:"Vegetation"}).click();
  await button("Time series",dock).click();
  await dock.locator(".eco-chart svg").waitFor();
  await save("probe");
  await button("Close analysis",dock).click();
  await button("Terrain filters").click();
  await button("North-facing").click();
  await save("compass");
  await button("Apply filter").click();
  await save("north");
  await button("Open analysis",sidebar).click();
  await dock.locator(".analysis-fields nav button").filter({hasText:"Vegetation"}).click();
  await button("Time series",dock).click();
  // The reference terrain counts and dry spell below are for the original Andarax pilot.
  await page.getByLabel("Analyze location").selectOption(manifest.regional ? "legacy" : "region");
  await dock.locator(".eco-chart svg").waitFor({timeout:95000});
  await dock.getByText(/317,812 of 1,101,352/).waitFor();
  await button("Terrain filters").click();
  await button("Compare terrain").click();
  await dock.locator(".terrain-summary").waitFor({timeout:95000});
  await dock.getByText(/438,565 cells/).waitFor();
  await save("slopes");
  const metric = dock.getByLabel("Chart metric");
  const plot = dock.locator(".eco-chart svg");
  const statistics = dock.getByLabel("Chart statistics");
  await metric.selectOption("Rainfall");
  assert.equal(await plot.locator(".trend-line").count(),2);
  await button("Dry spells",dock).click();
  await plot.waitFor();
  assert.equal(await statistics.locator(".history-stat").count(),2);
  await metric.selectOption("Greenness");
  await page.getByLabel("Playback speed").fill("20");
  await button("Play").click();
  await page.locator(".map-status").waitFor({state:"hidden",timeout:60000});
  await sleep(950);
  await button("Pause").click();
  await save("slopes-playback");
  assert.equal(await page.locator(".viewer>.error").count(),0);
  await button("Next frame").click();
  await sleep(600);
  await button("Reset terrain filters").click();
  await dock.locator(".eco-chart svg").waitFor({timeout:95000});
  await save("region");
  const chartPeriod = dock.getByLabel("Chart period");
  assert.equal(await plot.locator(".moving-average").count(),1);
  await metric.selectOption("Rainfall");
  await plot.locator(".trend-line").waitFor();
  await dock.screenshot({path:"test-results/chart-monthly.png"});
  const mean = dock.getByRole("checkbox", { name:"12-month mean" });
  const trend = dock.getByRole("checkbox", { name:"Trend" });
  await mean.uncheck();
  await trend.uncheck();
  assert.equal(await plot.locator(".moving-average, .trend-line").count(),0);
  await mean.check();
  await trend.check();
  await chartPeriod.selectOption("annual");
  assert.equal(await mean.count(),0);
  await statistics.getByText(/mm/).first().waitFor();
  await dock.screenshot({path:"test-results/chart-annual.png"});
  await chartPeriod.selectOption("winter");
  await statistics.getByText(/Winter rainfall/).waitFor();
  await chartPeriod.selectOption("monthly");
  await button("Dry spells",dock).click();
  await statistics.getByText(/Longest in complete years/).waitFor();
  const limit = dock.getByLabel("Dry day threshold");
  assert.equal(await limit.inputValue(),"1");
  await plot.press("End");
  await plot.locator(".spell-length").filter({hasText:"152"}).first().waitFor();
  await dock.screenshot({path:"test-results/chart-dry.png"});
  const exported = page.waitForEvent("download");
  await button("Download dry spells as CSV",dock).click();
  const csv = await readFile(await (await exported).path(), "utf8");
  assert.ok(csv.includes("selected,2016,Jan-Dec,1,2016-12-31,complete,152,2016-05-13,2016-10-11,"));
  await plot.press("Home");
  for (let n = 0; n < 8; n++) await plot.press("ArrowRight");
  await dock.getByText(/152 days · 13 May 2016/).first().waitFor();
  await plot.press("Enter");
  await page.getByTestId("display-date").filter({hasText:"May 2016"}).waitFor();
  await dock.screenshot({path:"test-results/chart-dry-2016.png"});
  await limit.selectOption("5");
  await chartPeriod.selectOption("hydro");
  assert.equal(await limit.inputValue(),"5");
  await dock.getByRole("button",{name:"Rainfall",exact:true}).click();
  await metric.selectOption("Greenness");
  await plot.locator(".moving-average").waitFor();
  console.log("Verified monthly means, complete reporting periods, trend controls, dry spells, CSV and slope comparisons.");
  await button("Indicators", dock).click();
  await dock.locator(".eco-values button").first().waitFor();
  await save("indicators");
  await openLayer("eco-score");
  await sleep(800);
  await page.reload();
  await sidebar.locator('.field-row[data-layer-id="eco-score"] .layer-button[aria-pressed="true"]').waitFor();
  await editTreeModel();
  assert.equal(await page.getByLabel("Experiment name").inputValue(), "Local test");
  assert.deepEqual(errors, []);
  console.log("Andarax ecology workspace verified.");
} catch(error) {
  await page?.screenshot({path:"test-results/ecology-error.png",timeout:4000}).catch(()=>{});
  throw error;
} finally {
  // Stop both fixtures even if Edge is still draining outstanding tile requests.
  server.kill();
  notes.kill();
  await rm(directory, {force:true, recursive:true, maxRetries:3});
  // Edge can close before Playwright resolves the last routing callback.
  // Limit that wait after releasing the servers and the temporary archive.
  await Promise.race([browser?.close(), sleep(6000, null, {ref:false})]);
  assert.ok(!browser?.isConnected(), "Edge should have disconnected");
}
// Windows can retain idle Playwright handles. This only runs after success.
setTimeout(() => process.exit(process.exitCode ?? 0), 1000).unref();
