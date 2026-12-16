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
    assert.ok(await page.locator(".detail-scroll").evaluate(el => el.scrollWidth <= el.clientWidth + 1),
      "Layer details must fit without horizontal paging at " + width);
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
  await button("Close analysis").click();

  const inspector = page.locator(".field-inspector");
  const dock = page.locator(".eco-dock");
  async function checkLayout(tool, width, height) {
    await page.setViewportSize({width, height});
    await page.locator('.eco-dock[data-tool="' + tool + '"]').waitFor();
    await page.waitForFunction(() => {
      const el = document.querySelector(".eco-dock");
      const map = document.querySelector(".maps").getBoundingClientRect();
      const timeline = document.querySelector(".timeline")?.getBoundingClientRect();
      const box = el.getBoundingClientRect();
      const details = document.querySelector(".detail-scroll");
      return box.bottom <= innerHeight && box.top >= (timeline ?? map).bottom - 1 &&
        map.height > 60 && box.width > innerWidth * .9 &&
        [el,details,...el.querySelectorAll(".eco-dock-tabs, .eco-content, .calc-row, .wildfire-panel")]
          .every(n => !n || n.scrollWidth <= n.clientWidth + 1);
    }, null, {timeout: 5000});
    assert.equal(await dock.count(), 1);
    assert.ok(await canvas.evaluate(el => el.isConnected));
  }
  async function inspect(id, name, action) {
    await search.fill(name);
    await library.locator('[data-layer-id="' + id + '"] .field-info').click();
    const primary = inspector.getByRole("button", { name: action, exact: true });
    await primary.waitFor();
    assert.ok(await primary.evaluate(el => {
      const box = el.getBoundingClientRect();
      const pane = el.closest(".detail-scroll").getBoundingClientRect();
      return box.left >= pane.left && box.top >= pane.top && box.right <= pane.right &&
        box.bottom <= pane.bottom && box.width < 130;
    }), action + " is compact and in view before scrolling");
    await primary.click();
  }
  await page.setViewportSize({width:1080, height:1920});
  await page.locator('.field-inspector[data-dock=bottom]').waitFor();
  await inspect("eco-score", "Tree evidence score", "Edit model");
  const draft = page.getByLabel("Experiment name", {exact:true});
  await draft.fill("Keep while browsing");
  for (const [w,h] of [[1080,1920],[1366,768],[390,844],[360,640],[844,390],[1440,900]])
    await checkLayout("model",w,h);
  if (archive.wildfires?.available) {
    await inspect("wildfires", "Wildfires", "Browse fires");
    await page.getByRole("complementary", {name:"Wildfire details"}).waitFor();
    await checkLayout("fires",1440,900);
    await checkLayout("fires",390,844);
    await dock.getByLabel("Layer tool").selectOption("model");
    await checkLayout("model",390,844);
    assert.equal(await draft.inputValue(), "Keep while browsing");
    await button("Close analysis").click();
    await page.locator('.field-inspector[data-collapsed=false][data-dock=bottom]').waitFor();
    await inspect("eco-score", "Tree evidence score", "Edit model");
    assert.equal(await draft.inputValue(), "");
  }
  console.log("Compact actions and shared panel fit in landscape and portrait.");
  assert.deepEqual(errors, []);
} finally {
  server.kill();
  await browser?.close();
}
