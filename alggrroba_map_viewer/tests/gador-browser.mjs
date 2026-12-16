// Run after npm run build on an archive with the study area and terrain prepared.
import assert from "node:assert/strict";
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
  const panel = page.locator(".gador");
  const checkbox = name => panel.getByRole("checkbox", { name, exact: true });
  const browse = panel.getByRole("button", { name: "Browse restoration records" });
  const records = panel.locator("select");
  await page.goto(home + "/?area=andarax");
  await panel.waitFor();
  assert.equal(await panel.locator("input:checked").count(), 0);
  for (const name of ["Historical plantations", "Planting projects", "Post-fire restoration"]) await checkbox(name).check();
  await browse.click();
  await records.waitFor();
  assert.equal(await records.locator("option").count(), 14);
  assert.ok(await checkbox("Follow map date").isChecked());
  await records.selectOption("gador-north96");
  assert.match(await panel.innerText(), /No mapped location/);
  assert.equal(await panel.locator("article button").count(), 0);
  await records.selectOption("terque-2022");
  assert.match(await panel.innerText(), /Reconstructed overlap/);
  await checkbox("Follow map date").uncheck();
  await panel.getByText("11 records on map").waitFor();
  await page.locator(".gador-all-dates").waitFor();
  await panel.locator("article button").click();
  await page.waitForTimeout(1700);
  assert.equal(await page.locator(".viewer .error").count(), 0);
  await page.screenshot({path: "test-results/gador-2d.png"});
  await records.selectOption("gador-gatuna");
  await panel.locator("article button").click();
  await browse.click();
  const map = page.locator(".map-pane[aria-label=Map] .maplibregl-canvas");
  await page.waitForTimeout(1500);
  await map.click();
  await records.waitFor();
  assert.equal(await records.inputValue(), "gador-gatuna");
  assert.match(await panel.innerText(), /Location only/);
  await records.selectOption("gador-mfe50-aleppo-pine");
  await panel.locator("article button").click();
  await page.waitForTimeout(600);
  await page.getByRole("button", {name: "3D", exact: true}).click();
  await page.getByRole("group", {name: "3D navigation"}).waitFor();
  await page.waitForTimeout(2000);
  assert.equal(await page.locator(".viewer .error").count(), 0);
  await page.screenshot({path: "test-results/gador-3d.png"});
  await page.reload();
  await panel.getByText("11 records on map").waitFor();
  assert.equal(await checkbox("Follow map date").isChecked(), false);
  await checkbox("Historical plantations").uncheck();
  await panel.getByText("6 records on map").waitFor();
  await checkbox("Follow map date").check();
  await page.locator(".gador-all-dates").waitFor({state: "detached"});
  await panel.getByText("1 shown · 5 later").waitFor();
  assert.deepEqual(errors, []);
  console.log("Gádor records, map hit, 2D, 3D and saved overlay settings passed.");
} catch (error) {
  if (page) {
    console.error((await page.locator(".gador").innerText({timeout:2000}).catch(() => "")));
    await page.screenshot({path:"test-results/gador-error.png",timeout:3000}).catch(() => {});
  }
  throw error;
} finally {
  server.kill();
  await browser?.close();
}
