// Read-only Edge regression using one municipality's prepared regional rainfall.
// Port 0 keeps the user's running viewer and its import jobs out of this check.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";
import { workspaceKey } from "../src/eco.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const reads = ["/api/eco/regional-history", "/api/eco/rain-events"];
const fixture = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.PILOT[:1]",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in "+JSON.stringify(reads)+" else self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", fixture, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});

let browser;
try {
  const ready = await once(server.stdout, "data", { signal: AbortSignal.timeout(15000) });
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results", { recursive:true });
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1540, height: 980 }, serviceWorkers: "block" });
  page.setDefaultTimeout(30000);
  await page.addInitScript(key => localStorage.setItem(key, JSON.stringify({ layerId: "eco-rain" })), workspaceKey);

  const errors = [], requests = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    if (req.method() !== "GET") {
      const path = new URL(url).pathname;
      if (req.method() !== "POST" || !reads.includes(path)) return route.abort();
      requests.push(path);
    }
    return route.continue();
  });
  const button = name => page.getByRole("button", { name, exact: true });
  const field = name => page.getByLabel(name, { exact: true });
  const date = page.getByTestId("display-date");
  const history = page.locator(".history-plot svg");
  const events = page.locator(".rain-event-plots");
  const full = { x: 0, y: 0, w: 1, h: 1 };
  const view = svg => svg.evaluate(({dataset:d}) =>
    ({ x: +d.xStart, y: +d.yStart, w: +d.xSpan, h: +d.ySpan }));
  const ticks = (svg, side) => svg.locator('text[text-anchor="'+side+'"]').allTextContents();
  async function drag(svg, area, direction = 1) {
    await svg.scrollIntoViewIfNeeded();
    const {x,y,width:w,height:h} = await svg.boundingBox();
    const [sx,sy,dx,dy] = area === "x" ? [.44*w,h-8,.28*w,0] :
      area === "y" ? [23,.68*h,0,-.52*h] : [.47*w,.45*h,.085*w,.11*h];
    await page.mouse.move(x+sx,y+sy);
    await page.mouse.down();
    await page.mouse.move(x+sx+direction*dx,y+sy+direction*dy,{steps:8});
    await page.mouse.up();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    return view(svg);
  }
  async function navigate(svg, paired) {
    const years = await ticks(svg,"middle");
    const amounts = await ticks(svg,"end");
    const before = await date.innerText();
    assert.deepEqual(await view(svg),full);
    const horizontal = await drag(svg,"x");
    assert.ok(horizontal.w < 1 && horizontal.w > 0,"Drag right along the time axis to zoom in");
    assert.equal(horizontal.h,1);
    assert.notDeepEqual(await ticks(svg,"middle"),years,"The year labels update");
    assert.deepEqual(await ticks(svg,"end"),amounts);
    const vertical = await drag(svg,"y");
    assert.ok(vertical.h < 1 && vertical.h > 0,"Drag up along the value axis to zoom in");
    assert.equal(vertical.w,horizontal.w);
    assert.equal(vertical.x,horizontal.x);
    assert.notDeepEqual(await ticks(svg,"end"),amounts,"The value labels update");
    const moved = await drag(svg,"plot");
    assert.equal(moved.w,vertical.w);
    assert.equal(moved.h,vertical.h);
    assert.ok(moved.x < vertical.x && moved.y > vertical.y,"Dragging right and down moves data with the pointer");
    if (paired) assert.deepEqual(await view(paired),{...moved, y:0, h:1},"Shared time, independent value axes");
    assert.equal(await date.innerText(),before,"Dragging does not jump to a different map date");
  }
  // Aim at the actual position of a year label after zooming, independently
  // of the chart's pointer calculation and the normalized viewport state.
  async function yearPoint(svg) {
    return svg.evaluate(el => {
      const {x,y,width,height} = el.getBoundingClientRect();
      const labels = Array.from(el.querySelectorAll('text[text-anchor="middle"]'), node =>
        ({ year: node.textContent, x: node.getBoundingClientRect().x + node.getBoundingClientRect().width/2 }));
      const tick = labels.find(t => /^(19|20)\d\d$/.test(t.year) && t.x > x + width*.25 && t.x < x + width*.7);
      return { ...tick, y:y+height*.46 };
    });
  }

  await page.goto(home+"/?area=andarax");
  await date.waitFor();
  await button("Open analysis").click();
  await button("Totals").click();
  await history.waitFor();
  for (let i=0; i<3; i++) await drag(history,"x");
  assert.ok((await ticks(history,"middle")).some(t => /^[A-Z][a-z]{2}/.test(t)),
    "Monthly history shows month names at high zoom");
  const box = await history.boundingBox();
  await page.mouse.dblclick(box.x + box.width/2, box.y + box.height - 8);
  assert.deepEqual(await view(history),full);
  await field("Chart period").selectOption("annual");
  const stats = field("Chart statistics");
  const originalStats = await stats.innerText();
  await navigate(history);
  assert.equal(await stats.innerText(),originalStats,"Zoom preserves the full trend computation");
  const point = await yearPoint(history);
  assert.ok(point.year);
  await page.mouse.move(point.x,point.y);
  assert.ok((await history.getAttribute("aria-valuetext")).startsWith(point.year));
  await page.locator(".eco-chart").screenshot({path:"test-results/navigation-history.png"});
  await page.mouse.click(point.x,point.y);
  await date.filter({hasText:point.year}).waitFor();
  await button("Reset zoom").click();
  assert.deepEqual(await view(history),full);
  const zoomed = await drag(history,"x");
  const wider = await drag(history,"x",-.5);
  assert.ok(wider.w > zoomed.w && wider.w < 1,"Dragging left zooms back out");
  await history.press("0");
  assert.deepEqual(await view(history),full);
  console.log("History axes, pan, hover, map date, trend statistics and zoom reset passed.");

  await field("Chart metric").selectOption("Rainfall events");
  const tracks = events.locator(".event-track svg");
  await tracks.last().waitFor();
  assert.equal(await tracks.count(),2);
  await navigate(tracks.last(),tracks.first());
  await events.screenshot({path:"test-results/navigation-tracks.png"});
  await button("Reset zoom").click();
  for (const track of await tracks.all()) assert.deepEqual(await view(track),full);
  for (const mode of ["frequency","volume"]) {
    await field("Event view").selectOption(mode);
    const heat = events.locator(".event-heatmap svg");
    await navigate(heat);
    const cell = await yearPoint(heat);
    assert.ok(cell.year);
    const depth = heat.locator('text[text-anchor="end"]').first();
    const box = await depth.boundingBox();
    await page.mouse.move(cell.x,box.y + box.height/2);
    assert.equal(await events.getAttribute("aria-valuenow"),cell.year);
    assert.ok((await events.getAttribute("aria-valuetext")).includes(await depth.textContent()));
    await events.screenshot({path:"test-results/navigation-"+mode+".png"});
    await button("Reset zoom").click();
    assert.deepEqual(await view(heat),full);
  }
  assert.deepEqual(requests,reads,"Navigation reuses loaded observations");
  assert.deepEqual(errors,[]);
  console.log("Paired chart synchronization and both rainfall heatmaps passed.");
} finally {
  server.kill();
  await browser?.close();
}
