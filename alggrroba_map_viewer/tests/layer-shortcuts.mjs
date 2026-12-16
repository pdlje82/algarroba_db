// Layer shortcuts are local browser preferences. Use the approved region without changing the saved selection.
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
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/") && route.request().method() === "GET") return route.continue();
    return route.abort();
  });
  const sidebar = page.locator(".sidebar");
  const button = name => sidebar.getByRole("button", { name, exact: true });
  const row = id => sidebar.locator('.field-row[data-layer-id="' + id + '"]');
  const star = name => button("Include " + name + " in My layers");
  const legend = page.locator(".legend h3");
  const all = button("All layers"), mine = button("My layers"), customize = button("Customize");
  const search = sidebar.getByRole("searchbox", { name: "Search layers" });
  const field = sidebar.getByLabel("Layer field");
  const availability = sidebar.getByLabel("Layer availability");
  const moisture = "Vegetation moisture · NDMI", fluctuation = "Seasonal fluctuation";
  await page.goto(home + "/?area=andarax");
  await all.click();
  const original = await legend.textContent();
  await search.fill("NDMI");
  await field.selectOption("water");
  await availability.selectOption("ready");
  await row("ndmi").getByRole("button", { name: "Inspect " + moisture, exact: true }).click();
  await page.locator(".field-inspector").filter({ hasText: "NDMI" }).waitFor();
  assert.equal(await legend.textContent(), original, "Inspecting a layer keeps the current map");
  await row("ndmi").locator(".layer-button").click();
  assert.equal(await button(moisture).getAttribute("aria-pressed"), "true");
  assert.equal(await all.getAttribute("aria-pressed"), "true");
  assert.equal(await search.inputValue(), "NDMI");
  assert.equal(await field.inputValue(), "water");
  assert.equal(await availability.inputValue(), "ready");
  await customize.click();
  assert.equal(await star(moisture).getAttribute("aria-pressed"), "true", "NDMI is a default shortcut");
  await star(moisture).click();
  assert.equal(await star(moisture).getAttribute("aria-pressed"), "false");
  assert.equal(await button(moisture).getAttribute("aria-pressed"), "true", "Unstarring keeps the active map");

  await field.selectOption("");
  await availability.selectOption("");
  await search.fill(fluctuation);
  assert.equal(await star(fluctuation).getAttribute("aria-pressed"), "false");
  await star(fluctuation).click();
  await button("Done").click();
  await mine.click();
  await search.fill(fluctuation);
  await button(fluctuation).click();
  assert.equal(await mine.getAttribute("aria-pressed"), "true");
  await search.fill("NDMI");
  assert.equal(await row("ndmi").count(), 0, "My layers excludes removed stars");

  await page.reload();
  await mine.click();
  await search.fill(fluctuation);
  await button(fluctuation).waitFor();
  await search.fill("NDMI");
  assert.equal(await row("ndmi").count(), 0, "Saved preferences survive a reload");
  await all.click();
  await customize.click();
  await button("Restore defaults").click();
  await mine.click();
  await search.fill("NDMI");
  await button(moisture).click();
  await search.fill(fluctuation);
  assert.equal(await row("eco-amplitude").count(), 0, "Restoring defaults removed the extra star");
  assert.deepEqual(errors, []);
  console.log("Verified layer inspection, filters, NDMI shortcut, saved stars and restore defaults.");
} finally {
  server.kill();
  await browser?.close();
}
