// Read-only browser check against the published archives, including regional rainfall.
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
  page.setDefaultTimeout(10000);
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (url.startsWith(home + "/") && route.request().method() === "GET") return route.continue();
    return route.abort();
  });
  const sidebar = page.locator(".sidebar");
  const button = name => sidebar.getByRole("button", { name, exact: true });
  const dialog = page.locator(".layer-status-card");
  const summary = dialog.locator(".layer-description");
  const archives = (await (await page.request.get(home + "/api/archives")).json()).archives;
  assert.ok(archives.some(area => area.id === "andarax"));
  for (const { id } of archives.filter(area => ["andarax", "al20", "alhama"].includes(area.id))) {
    await page.goto(home + "/?area=" + id);
    await sidebar.locator(".layer-button").first().waitFor();
    if (id === "andarax") {
      await button("Rainfall change").hover();
      await summary.filter({ hasText: /minus the average/ }).waitFor();
      await button("Pin Rainfall change details").click();
      await dialog.locator("summary").first().click();
      await dialog.screenshot({path: "test-results/rainfall-change-guide.png"});
      await button("Greenness · Monthly NDVI since 2008").hover();
      await sleep(550);
      assert.equal(await dialog.count(), 1);
      assert.match(await summary.innerText(), /minus the average/);
      await page.keyboard.press("Escape");
      await button("Pin Greenness · Monthly NDVI since 2008 details").click();
      await sidebar.getByRole("switch", { name: "OpenStreetMap", exact: true }).hover();
      await sleep(550);
      assert.equal(await dialog.count(), 1);
      assert.match(await summary.innerText(), /monthly greenness since 2008/);
      await page.keyboard.press("Escape");
      await button("All layers").click();
      await sidebar.locator(".eco-catalogue").waitFor();
      const search = sidebar.getByRole("searchbox", { name: "Search layers" });
      const topic = sidebar.getByLabel("Layer topic");
      const availability = sidebar.getByLabel("Layer availability");
      await search.fill("rainfall");
      await topic.selectOption({ label: "Water, moisture and climate" });
      await availability.selectOption("ready");
      for (const title of ["Annual rainfall", "Rainfall change"]) {
        await button(title).click();
        assert.equal(await button(title).getAttribute("aria-pressed"), "true");
        assert.equal(await button("All layers").getAttribute("aria-pressed"), "true");
        assert.equal(await search.inputValue(), "rainfall");
        assert.equal(await topic.inputValue(), "Water, moisture and climate");
        assert.equal(await availability.inputValue(), "ready");
      }
      await button("All layers").click();
      assert.equal(await search.isVisible(), false);
      assert.equal(await button("Rainfall change").getAttribute("aria-pressed"), "true");
      await button("All layers").click();
      assert.equal(await search.inputValue(), "rainfall");
      await search.fill("");
      await topic.selectOption("");
      await availability.selectOption("");
    }
    const pins = sidebar.locator(".layer-detail-toggle");
    const count = await pins.count();
    assert.ok(count > 0);
    for (let i = 0; i < count; ++i) {
      const pin = pins.nth(i);
      const title = (await pin.getAttribute("aria-label")).slice(4, -8);
      await pin.click();
      await page.getByRole("dialog", { name: title, exact: true }).waitFor();
      const description = await summary.innerText();
      assert.ok(description.length > 20, title);
      assert.doesNotMatch(description, /undefined|NaN|no description|alongside its legend/);
      assert.ok(await summary.evaluate(el => {
        const bounds = el.getBoundingClientRect();
        const card = el.closest(".layer-status-card").getBoundingClientRect();
        return bounds.top >= card.top && bounds.bottom <= card.bottom;
      }), title + " description should be visible immediately");
      await dialog.locator(".layer-processing summary").click();
      const sections = dialog.locator(".layer-processing dt");
      assert.deepEqual(await sections.allTextContents(),
        ["Source data", "Pre-processing", "Viewer processing", "Compare with"], title);
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
    }
    console.log(id, count, "layer popups checked");
  }
  assert.deepEqual(errors, []);
} finally {
  server.kill();
  await browser?.close();
}
