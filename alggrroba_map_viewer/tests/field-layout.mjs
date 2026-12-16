// Rotate a real regional view without any writes to the archive.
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
  await page.goto(home + "/?area=andarax");
  const button = name => page.getByRole("button", { name, exact: true });
  const search = page.getByRole("searchbox", { name: "Search layers" });
  const refs = button("Reference maps");
  if (await refs.getAttribute("aria-expanded") !== "true") await refs.click();
  const library = page.locator(".field-library");
  const title = "IGN topography · 1:25,000";
  const topo = library.getByRole("switch", { name: title, exact: true });
  assert.equal(await library.getByRole("switch", { name: "Topographic map", exact: true }).count(), 0);
  const archive = await (await page.request.get(home + "/api/archives/andarax")).json();
  const saved = archive.layers.find(item => item.id === "mtn25");
  if (saved) {
    await topo.check();
    const coverage = saved.regionalReference ? saved.municipalities + " approved municipalities · mainland" : "Original Andarax extract";
    await page.locator(".field-inspector").getByText(coverage, { exact: true }).waitFor();
    const opacity = page.getByRole("slider", {name: title + " opacity"});
    await opacity.press("End");
    assert.equal(await opacity.inputValue(), "100");
    await topo.uncheck();
  }
  await search.fill("NDMI");
  await page.locator('[data-layer-id="ndmi"] .layer-button').click();
  await button("Clear filters").click();
  await page.getByRole("heading", { name: /Vegetation moisture/ }).first().waitFor();
  const map = page.locator(".maps");
  const date = page.getByTestId("display-date");
  await date.filter({ hasText: /\b20\d\d\b/ }).waitFor();
  const start = await date.textContent();
  const canvas = await map.locator(".maplibregl-canvas").first().elementHandle();
  for (const [width, height] of [[1920,1080], [1080,1920], [1366,768], [720,1280], [390,844], [360,640], [844,390]]) {
    await page.setViewportSize({width, height});
    const portrait = height > width;
    // Wait for the browser to deliver the orientation change before measuring the grid.
    await page.locator('.field-library[data-dock="' + (portrait ? 'top' : 'left') + '"]').waitFor();
    await page.locator('.field-inspector[data-dock="' + (portrait ? 'bottom' : 'right') + '"]').waitFor();
    const rects = await page.evaluate(() => {
      const box = selector => document.querySelector(selector).getBoundingClientRect().toJSON();
      return {layers:box(".field-library"), view:box(".viewer"), inspector:box(".field-inspector"),
        timeline:box(".timeline"), map:box(".maps"), width:document.body.scrollWidth, height:document.body.scrollHeight};
    });
    const {layers, view, inspector, timeline, map: area} = rects;
    assert.ok(rects.width <= width + 1 && rects.height <= height + 1, JSON.stringify(rects));
    assert.ok(portrait ? layers.bottom <= view.top && view.bottom <= inspector.top :
      layers.right <= view.left && view.right <= inspector.left);
    assert.ok(area.height >= 140 && area.width >= 300 && timeline.bottom <= view.bottom + 1, JSON.stringify(rects));
    if (portrait) {
      await button("Next detail").click();
      await page.waitForFunction(() => document.querySelector(".detail-scroll").scrollLeft > 20);
      await button("Previous detail").click();
      await page.waitForFunction(() => document.querySelector(".detail-scroll").scrollLeft < 1);
    }
    await button("Collapse map layers").click();
    await button(portrait ? "Collapse details" : "Close layer details").click();
    const expanded = await map.boundingBox();
    assert.ok(portrait ? expanded.height > area.height : expanded.width > area.width);
    await button("Map layers").click();
    await button("Layer details").click();
    assert.equal(await date.textContent(), start);
    assert.ok(await canvas.evaluate(el => el.isConnected), "keep the camera and rendering context");
    console.log(width, height, "map", Math.round(area.width), Math.round(area.height));
  }
  await page.setViewportSize({width:1440,height:900});
  await search.fill("dry spells");
  await button("Dry spells").click();
  await page.getByLabel("Chart metric", {exact:true}).waitFor();
  await page.waitForFunction(() => document.querySelector('[aria-label="Chart metric"]')?.value === "Longest dry spell");
  assert.equal(await date.textContent(), start);
  assert.deepEqual(errors, []);
} finally {
  server.kill();
  await browser?.close();
}
