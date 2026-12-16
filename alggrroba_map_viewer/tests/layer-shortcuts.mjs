// Task shortcuts are local browser preferences. Use the approved region without changing the saved selection.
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
  const catalogue = sidebar.locator(".eco-catalogue");
  const task = name => sidebar.getByRole("tab", { name, exact: true }).click();
  const button = (name, scope = sidebar) => scope.getByRole("button", { name, exact: true });
  const include = name => catalogue.getByRole("checkbox", { name: "Include " + name + " in Vegetation", exact: true });
  const myLayers = sidebar.locator(".layer-group").filter({ has: page.getByRole("heading", { name: "My layers", exact: true }) });
  const legend = page.getByRole("region", { name: "Legend and source" }).locator("h3");
  const all = button("All layers");
  const search = catalogue.getByRole("searchbox", { name: "Search layers" });
  const topic = catalogue.getByLabel("Layer topic");
  const availability = catalogue.getByLabel("Layer availability");
  const moisture = "Vegetation moisture · NDMI", summer = "Summer persistence";
  await page.goto(home + "/?area=andarax");
  await task("Vegetation");
  await button(summer).waitFor();
  const original = await legend.textContent();
  await all.click();
  await search.fill("NDMI");
  await topic.selectOption({ label: "Water, moisture and climate" });
  await availability.selectOption("ready");
  assert.equal(await include(moisture).isChecked(), false);
  await include(moisture).check();
  assert.equal(await legend.textContent(), original, "Adding a shortcut keeps the current map");
  assert.equal(await button(moisture).getAttribute("aria-pressed"), "false");
  await button(moisture).click();
  assert.equal(await button(moisture).getAttribute("aria-pressed"), "true");
  assert.equal(await all.getAttribute("aria-pressed"), "true");
  assert.equal(await search.inputValue(), "NDMI");
  assert.equal(await topic.inputValue(), "Water, moisture and climate");
  assert.equal(await availability.inputValue(), "ready");
  await all.click();
  assert.equal(await all.getAttribute("aria-pressed"), "false");
  assert.equal(await button(moisture, myLayers).getAttribute("aria-pressed"), "true");

  await task("Explore");
  await button("Annual rainfall").click(); // Avoid mistaking “Also showing” for a shortcut.
  assert.equal(await button(moisture).count(), 0, "Vegetation shortcuts stay out of Explore");
  await task("Vegetation");
  await button(moisture, myLayers).waitFor();
  await page.reload();
  await button(moisture, myLayers).waitFor();
  await all.click();
  await search.fill(summer);
  assert.equal(await include(summer).isChecked(), true);
  await include(summer).uncheck();
  await all.click();
  await button(moisture, myLayers).waitFor();
  assert.equal(await button(summer).count(), 0, "Removed the default indicator");
  await all.click();
  await button("Restore defaults", catalogue).click();
  await all.click();
  await button(summer).waitFor();
  assert.equal(await button(moisture).count(), 0, "Restoring defaults removed the extra shortcut");
  assert.deepEqual(errors, []);
  console.log("Verified task-specific shortcuts, selection, catalogue filters, reload and restore defaults.");
} finally {
  server.kill();
  await browser?.close();
}
