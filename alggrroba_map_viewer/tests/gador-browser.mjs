// Run after npm run build on an archive with the study area and terrain prepared.
import assert from "node:assert/strict";
import { revealField } from "./field-navigation.mjs";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const fixture = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "server.read_notes = lambda root: dict(type='FeatureCollection', features=[])",
  "server.Handler.do_POST = lambda self: self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-u", "-c", fixture, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser, page;
try {
  const [ready] = await once(server.stdout, "data", { signal: AbortSignal.timeout(15000) });
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results", { recursive: true });
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1540, height: 980 }, serviceWorkers: "block" });
  page.setDefaultTimeout(25000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + r.url()); });
  await page.route("**/*", route => {
    const url = route.request().url();
    return url.startsWith(home + "/") || /^(blob:|data:)/.test(url) ? route.continue() : route.abort();
  });
  const panel = page.locator(".field-inspector");
  const records = panel.locator(".field-gador select");
  const follow = panel.getByRole("switch", { name: "Follow map date" });
  const row = group => page.locator('.field-row[data-layer-id="gador-' + group + '"]');
  const overlay = group => row(group).getByRole("switch");
  const groups = { plantations: 5, projects: 7, restoration: 2 };
  async function showLayers() {
    await revealField(page, "restoration", "Planting history");
    await revealField(page, "restoration", "Post-fire work");
  }
  async function inspect(group) {
    await row(group).locator(".field-info").click();
    await records.locator("option").first().waitFor({ state: "attached" });
    assert.equal(await records.locator("option").count(), groups[group]);
  }
  await page.goto(home + "/?area=andarax");
  await showLayers();
  for (const group of Object.keys(groups)) {
    assert.equal(await overlay(group).getAttribute("aria-checked"), "false");
    await overlay(group).click();
    await records.locator("option").first().waitFor({ state: "attached" });
    assert.equal(await records.locator("option").count(), groups[group]);
  }
  assert.ok(await follow.isChecked());
  await inspect("projects");
  await records.selectOption("gador-north96");
  assert.match(await panel.innerText(), /No mapped location/);
  assert.equal(await panel.locator("article button").count(), 0);
  await inspect("restoration");
  await records.selectOption("terque-2022");
  assert.match(await panel.innerText(), /Reconstructed overlap/);
  await follow.uncheck();
  await page.locator(".gador-all-dates").waitFor();
  await panel.locator("article button").click();
  await page.waitForTimeout(1700);
  assert.equal(await page.locator(".viewer .error").count(), 0);
  await page.screenshot({path: "test-results/gador-2d.png"});
  await inspect("projects");
  await records.selectOption("gador-gatuna");
  await panel.locator("article button").click();
  // Keep the map width fixed while testing that picking switches inspector groups.
  await inspect("restoration");
  const map = page.locator(".map-pane[aria-label=Map] .maplibregl-canvas");
  await page.waitForTimeout(1500);
  await map.click();
  // The previous group's select is already attached while the map click
  // travels through the inspector's selection effect.
  await records.locator('option[value="gador-gatuna"]').waitFor({state:"attached"});
  assert.equal(await records.inputValue(), "gador-gatuna");
  assert.match(await panel.innerText(), /Location only/);
  await inspect("plantations");
  await records.selectOption("gador-mfe50-aleppo-pine");
  await panel.locator("article button").click();
  await page.waitForTimeout(600);
  await page.getByRole("button", {name: "3D", exact: true}).click();
  await page.getByRole("group", {name: "3D navigation"}).waitFor();
  await page.waitForTimeout(2000);
  assert.equal(await page.locator(".viewer .error").count(), 0);
  await page.screenshot({path: "test-results/gador-3d.png"});
  await page.reload();
  await showLayers();
  for (const group of Object.keys(groups)) assert.equal(await overlay(group).getAttribute("aria-checked"), "true");
  await inspect("plantations");
  assert.equal(await follow.isChecked(), false);
  await overlay("plantations").click();
  assert.equal(await overlay("plantations").getAttribute("aria-checked"), "false");
  await inspect("restoration");
  await follow.check();
  await page.locator(".gador-all-dates").waitFor({state: "detached"});
  await panel.getByText(/2 later than the map date/).waitFor();
  await inspect("projects");
  await panel.getByText(/3 later than the map date/).waitFor();
  assert.deepEqual(errors, []);
  console.log("Gádor records, map hit, 2D, 3D and saved overlay settings passed.");
} catch (error) {
  if (page) {
    console.error((await page.locator(".field-inspector").innerText({timeout:2000}).catch(() => "")));
    await page.screenshot({path:"test-results/gador-error.png",timeout:3000}).catch(() => {});
  }
  throw error;
} finally {
  server.kill();
  server.stdout.destroy();
  await Promise.race([browser?.close(), new Promise(resolve => setTimeout(resolve, 6000).unref())]);
}
