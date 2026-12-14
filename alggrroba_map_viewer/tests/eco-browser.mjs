// Run with node tests/eco-browser.mjs after preparing the local Andarax pilot.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { monthlyId, pilots } from "../src/eco.js";

const origin = "http://127.0.0.1:18775";
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const server = spawn(python, ["-B", "server.py", "--port", "18775"], { stdio: "inherit", windowsHide: true });
let browser;
try {
  await mkdir("test-results", { recursive: true });
  for (let i = 0; i < 40; ++i) {
    if (await fetch(origin + "/api/archives").then(r => r.ok, () => false)) break;
    await sleep(250);
  }
  const manifest = await fetch(origin + "/api/archives/andarax").then(r => r.json());
  const find = id => manifest.layers.find(l => l.id === id);
  assert.ok(find(monthlyId) && find("eco-annual"), "Run with regional vegetation dynamics prepared.");
  const errors = [];
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.setDefaultTimeout(20_000);
  page.on("pageerror", e => { errors.push(e.message); console.error(e.message); });
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route("**/*", route => {
    const url = route.request().url();
    if (!url.startsWith(origin + "/") && !/^(blob|data):/.test(url)) return route.abort();
    if (url.endsWith("/api/eco/label") || url.endsWith("/api/eco/start")) return route.abort();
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
  await dock.locator(".eco-chart svg").waitFor();
  await save("pixel");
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
} finally {
  server.kill();
  await browser?.close();
}
