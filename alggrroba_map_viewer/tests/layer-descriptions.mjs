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
      const inspector = page.locator(".field-inspector");
      const heading = inspector.locator(".field-intro h2");
      const description = inspector.locator(".field-intro .layer-description");
      const legend = page.locator(".legend h3");
      const map = title => sidebar.locator(".field-row").getByRole("button", { name: title, exact: true });
      const originalMap = await legend.textContent();
      const search = sidebar.getByRole("searchbox", { name: "Search layers" });
      const field = sidebar.getByLabel("Layer field");
      const availability = sidebar.getByLabel("Layer availability");
      await button("All layers").click();
      await search.fill("rainfall");
      await field.selectOption("water");
      await availability.selectOption("ready");

      // Preview before pinning. Neither looking at a description nor inspecting
      // an archive entry should change the displayed layer.
      await map("Rainfall change").hover();
      await description.filter({ hasText: /minus the average/ }).waitFor();
      assert.equal(await legend.textContent(), originalMap);
      await button("Inspect Annual rainfall").click();
      await heading.filter({ hasText: "Annual rainfall" }).waitFor();
      assert.equal(await button("Inspect Annual rainfall").getAttribute("aria-pressed"), "true");
      await map("Rainfall change").hover();
      await sleep(600); // Wait beyond the preview delay to exercise the pin.
      assert.equal(await heading.textContent(), "Annual rainfall");
      assert.equal(await legend.textContent(), originalMap);
      await page.keyboard.press("Escape");
      await heading.waitFor({ state: "hidden" });
      for (const title of ["Annual rainfall", "Rainfall change"]) {
        await map(title).click();
        assert.equal(await map(title).getAttribute("aria-pressed"), "true");
        assert.equal(await button("All layers").getAttribute("aria-pressed"), "true");
        assert.equal(await search.inputValue(), "rainfall");
        assert.equal(await field.inputValue(), "water");
        assert.equal(await availability.inputValue(), "ready");
      }

      // Filtering expands every group, including those normally collapsed.
      // Visit every real map and overlay, skipping analysis-only actions.
      const currentMap = await legend.textContent();
      const checked = new Set();
      await availability.selectOption("");
      await search.fill("");
      for (const key of ["refs", "land", "water", "veg", "restoration", "risk"]) {
        await field.selectOption(key);
        const rows = sidebar.locator(".field-row:has(.field-info)");
        const count = await rows.count();
        assert.ok(count > 0, "Empty field " + key);
        for (let i = 0; i < count; ++i) {
          const row = rows.nth(i);
          const layer = await row.getAttribute("data-layer-id");
          const title = await row.locator(".layer-button").getAttribute("aria-label");
          assert.ok(!checked.has(layer), "Duplicate layer " + layer);
          checked.add(layer);
          await row.getByRole("button", { name: "Inspect " + title, exact: true }).click();
          await heading.filter({ hasText: title }).waitFor();
          assert.equal(await legend.textContent(), currentMap, "Inspecting " + title + " changed the map");
          const text = await description.innerText();
          assert.ok(text.length > 20, title);
          assert.doesNotMatch(text, /undefined|NaN|no description|alongside its legend/);
          assert.ok(await description.evaluate(el => {
            const bounds = el.getBoundingClientRect();
            const panel = el.closest(".field-inspector").getBoundingClientRect();
            return bounds.top >= panel.top && bounds.bottom <= panel.bottom;
          }), title + " description should be visible immediately");
          if (layer.startsWith("cerra-") || layer.startsWith("fog-")) {
            const tips = inspector.locator(".fog-guide");
            await tips.getByRole("heading",{name:layer.startsWith("cerra-") ? "Try it on the map" : "How to read this map"}).waitFor();
            assert.ok((await tips.innerText()).length>120,title);
            continue;
          }
          const reading=inspector.locator(".reading-guide").first();
          await reading.locator("summary").click();
          assert.ok((await reading.locator(".reading-entry").count())>=2, title);
          assert.doesNotMatch(await reading.innerText(),/undefined|NaN|no description/,title);
          await reading.locator("summary").click();
          if (layer.startsWith("gador-")) {
            await inspector.locator(".field-gador .event-symbols").waitFor();
            continue;
          }
          const processing = inspector.locator(".layer-processing");
          await processing.locator("summary").click();
          assert.deepEqual(await processing.locator("dt").allTextContents(),
            ["Source data", "Pre-processing", "Viewer processing", "Compare with"], title);
          if (["ndmi", "ndvi-3day-hls", "eco-rain"].includes(layer)) {
            const source = processing.getByRole("link", { name: /Source documentation/ });
            assert.match(await source.getAttribute("href"), /^https?:\/\//, title);
            assert.equal(await source.getAttribute("target"), "_blank");
          }
        }
      }
      for (const layer of ["result-fog","result-terrain","wildfires", "gador-restoration", "ndmi", "eco-rain", "ndvi-3day-hls"]) {
        assert.ok(checked.has(layer), "Missing inspector for " + layer);
      }
      await field.selectOption("veg");
      const monthly=sidebar.locator('[data-layer-id="ndvi-monthly-fused"]');
      await monthly.locator(".layer-button").click();
      await monthly.locator(".field-info").click();
      const reading=inspector.locator(".reading-guide");
      await reading.locator("summary").click();
      for (const [view,example] of [["observed",/directly observed/],["difference",/same calendar month/],
        ["evidence",/linear estimates/],["ndvi",/Grass after rain/]]) {
        await page.getByLabel("Monthly NDVI view",{exact:true}).selectOption(view);
        assert.match(await reading.innerText(),example);
        assert.equal(await reading.locator(".reading-key i").count(),await page.locator(".legend-values li").count());
      }
      console.log(id, checked.size, "layer inspectors checked");
      continue;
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
      await dialog.locator(".reading-guide summary").click();
      assert.ok(await dialog.locator(".reading-entry").count()>=2,title);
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
  try {
    await Promise.race([browser?.close(),sleep(6000,null,{ref:false})]);
    assert.ok(!browser?.isConnected(),"Browser should have disconnected");
  } finally { server.kill(); }
}
