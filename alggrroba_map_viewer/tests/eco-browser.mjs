// Run with node tests/eco-browser.mjs after preparing the local Andarax pilot.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { monthlyId, pilots } from "../src/eco.js";

const origin = "http://127.0.0.1:18775";
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const server = spawn(python, ["-B", "server.py", "--port", "18775"], { stdio: "inherit", windowsHide: true });
const directory=await mkdtemp(join(tmpdir(),"andarax-notes-test-"));
const notesOrigin="http://127.0.0.1:18776";
const notes=spawn(python,["-B","server.py","--port","18776","--data-dir",directory],{stdio:"inherit",windowsHide:true});
let browser,page;
try {
  await mkdir("test-results", { recursive: true });
  for (let i = 0; i < 40; ++i) {
    if (await fetch(origin + "/api/archives").then(r => r.ok, () => false)
      && await fetch(notesOrigin + "/api/map-notes").then(r => r.ok, () => false)) break;
    await sleep(250);
  }
  const manifest = await fetch(origin + "/api/archives/andarax").then(r => r.json());
  const find = id => manifest.layers.find(l => l.id === id);
  assert.ok(find(monthlyId) && find("eco-annual"), "Run with regional vegetation dynamics prepared.");
  const errors = [];
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.setDefaultTimeout(20_000);
  page.on("pageerror", e => { errors.push(e.message); console.error(e.message); });
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route("**/*", async route => {
    const url = route.request().url();
    if (!url.startsWith(origin + "/") && !/^(blob|data):/.test(url)) return route.abort();
    if (url.endsWith("/api/eco/label") || url.endsWith("/api/eco/start")) return route.abort();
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
  const task = name => page.getByRole("tab", { name, exact: true }).click();
  const dock = page.getByRole("region", { name: "Analysis", exact: true });
  const sidebar = page.locator(".sidebar");
  const save = async name => {
    await page.mouse.move(1500, 40);
    await sleep(1000);
    await page.screenshot({path: "test-results/eco-" + name + ".png"});
  };
  await page.goto(origin + "/?area=andarax");
  await page.locator(".scrubber").waitFor();
  await save("explore");
  await button("All layers").click();
  await page.getByRole("searchbox", { name: "Search layers" }).fill(find("eco-annual").title);
  await button(find("eco-annual").title, sidebar).click();
  await button("Compare layers").click();
  await page.getByLabel("Reference layer", {exact: true}).selectOption(monthlyId);
  await save("compare");
  await button("Compare layers").click();
  await task("Fire recovery");
  await dock.locator(".eco-chart svg").waitFor();
  const study = page.getByLabel("Fire study", { exact: true });
  assert.equal(await study.inputValue(), pilots[0]);
  await save("fire");
  const history = page.waitForEvent("download");
  await button("Download history as CSV", dock).click();
  assert.ok((await history).suggestedFilename().endsWith("-history.csv"));
  await study.selectOption(pilots[1]);
  await page.getByLabel("Chart metric").selectOption("Recovery");
  await dock.getByText(/Dashed line/).waitFor();
  await save("recovery");
  await button("Before / after", sidebar).click();
  await page.locator(".maps.split").waitFor();
  await button("Close wildfire details").click();
  await task("Trees");
  if (find("eco-hatch")) {
    const hatch = page.getByLabel(/Hatch low support/);
    const pattern = page.waitForResponse(r => r.url().includes("/eco-hatch-") && r.ok());
    await hatch.check();
    await pattern;
    await hatch.uncheck();
  }
  await button("Tree model", sidebar).click();
  await page.getByLabel("Experiment name").fill("Local test");
  await button("Save", dock).click();
  await save("model");
  await button("Apply", dock).click();
  await dock.getByText("Preparation preview").waitFor();
  await save("prepare");
  await button("Review samples", dock).click();
  await dock.locator(".eco-review").waitFor();
  await save("review");
  if (await page.getByLabel("Sample class").count()) {
    await page.getByLabel("Sample class").selectOption("tree");
    assert.ok(await button("Save label", dock).isDisabled(), "a label requires a loaded aerial photo");
  }
  await button("Close analysis", dock).click();
  await task("Explore");
  await button("Fit area").click();
  await sleep(950);
  const canvas = page.locator(".map-panel canvas").first();
  const box = await canvas.boundingBox();
  await canvas.click({ position: { x: box.width * .49, y: box.height / 2 } });
  assert.equal(await dock.count(),0,"Navigation never adds a sample");
  const readout = page.getByLabel("Pixel readout");
  await page.getByLabel("Timeline position",{exact:true}).fill("136");
  await page.getByTestId("display-date").filter({hasText:"May 2019"}).waitFor();
  await button("Inspect pixels").click();
  await canvas.click({position:{x:box.width*.50,y:box.height*.48}});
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
  await button(find("eco-rain-trend").title,sidebar).click();
  await button("Inspect pixels").click();
  await canvas.click({position:{x:box.width*.5,y:box.height*.5}});
  await readout.locator(".probe-reading b").filter({hasText:/\d/}).waitFor();
  await readout.getByText(/95% interval/).waitFor();
  await save("rain-reading");
  await page.getByLabel("Rainfall map", {exact:true}).selectOption("eco-rain-difference");
  await readout.getByText(/Earlier mean/).waitFor();
  await readout.getByText(/Later mean/).waitFor();
  await button("Navigate").click();
  await button(find(monthlyId).title,sidebar).click();
  await button("Inspect pixels").click();
  await canvas.hover({position:{x:box.width*.50,y:box.height*.48}});
  await readout.locator(".probe-reading b").waitFor();
  await readout.locator(".probe-terrain").waitFor();
  await canvas.click({position:{x:box.width*.50,y:box.height*.48}});
  await button("Save as marker").waitFor();
  await save("inspect");
  await button("Save as marker").click();
  await page.getByLabel("Marker name").fill("Inspection test");
  await button("Save marker").click();
  await button("Map notes").click();
  await button("Analyze Inspection test").click();
  await dock.locator(".eco-chart svg").waitFor();
  await save("marker");
  await button("Close analysis",dock).click();
  await button("Terrain filters").click();
  await button("North-facing").click();
  await save("compass");
  await button("Apply filter").click();
  await save("north");
  await button("Open analysis",sidebar).click();
  await page.getByLabel("Analyze location").selectOption("region");
  await dock.locator(".eco-chart svg").waitFor({timeout:95000});
  await dock.getByText(/317,812 of 1,101,352/).waitFor();
  await button("Terrain filters").click();
  await button("Compare terrain").click();
  await dock.locator(".terrain-summary").waitFor({timeout:95000});
  await dock.getByText(/438,565 cells/).waitFor();
  await save("slopes");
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
  await button("Indicators", dock).click();
  await dock.locator(".eco-values button").first().waitFor();
  await save("indicators");
  await task("Trees");
  await sleep(800);
  await page.reload();
  await page.locator('.eco-tabs [aria-selected="true"]').filter({hasText: "Trees"}).waitFor();
  await button("Tree model", sidebar).click();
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
