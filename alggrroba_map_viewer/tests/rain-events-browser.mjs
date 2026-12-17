// Read-only check against a prepared regional PTI archive in a separate viewer.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const readOnly = [
  "import server, regional_runtime, regional_stats",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  // Keep the large unrelated NDVI scan out of this read-only rainfall fixture.
  "regional_stats.history = lambda root,ids,**kw: dict(series=[],municipalities={},missing=ids)",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in ('/api/eco/regional-history','/api/eco/rain-events','/api/eco/daily-rain') else self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser;
try {
  const ready = await Promise.race([once(server.stdout, "data"), sleep(10000, null, { ref: false })]);
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results", {recursive:true});
  browser = await chromium.launch({channel:"msedge",headless:true});
  const page = await browser.newPage({viewport:{width:1440,height:900},serviceWorkers:"block"});
  const errors = [];
  let releaseHistory;
  const historyReady = new Promise(resolve=>{ releaseHistory=resolve; });
  page.on("pageerror", e => { errors.push(e.message); console.error(e.message); });
  page.setDefaultTimeout(40000);
  await page.route("**/*",async route=>{
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    if (route.request().method()==="POST" && !/\/api\/eco\/(regional-history|rain-events|daily-rain)$/.test(url))
      return route.abort();
    // The events shortcut must work before the full vegetation history is ready.
    if (url.endsWith("/api/eco/regional-history")) await historyReady;
    return route.continue();
  });
  const button = name=>page.getByRole("button",{name,exact:true});
  const field = name=>page.getByLabel(name,{exact:true});
  const plots = page.locator(".rain-event-plots");
  const dock = page.locator(".eco-dock");
  async function loaded() {
    await plots.or(dock.getByRole("alert")).waitFor();
    assert.equal(await dock.getByRole("alert").count(),0,await dock.innerText());
  }
  await page.goto(home+"/?area=andarax");
  await button("Open analysis").click();
  await dock.locator(".analysis-fields nav button").filter({hasText:"Water & climate"}).click();
  await button("Totals").click();
  await field("Chart metric").selectOption("Rainfall");
  await button("Rainfall events").click();
  await loaded();
  releaseHistory();
  const hint = page.locator(".layer-hint-bubble");
  await field("Event view").hover();
  await hint.waitFor({timeout:3000});
  assert.match(await hint.innerText(),/Compare two measures/);
  await page.keyboard.press("Escape");
  await hint.waitFor({state:"hidden"});
  assert.equal(await page.locator(".event-track").count(),2);
  const table=page.locator(".event-comparison table");
  const titles=plots.locator(".event-track .event-measure");
  const metric=field("Lower event metric");
  const options=await metric.locator("option").evaluateAll(nodes=>nodes.map(node=>[node.value,node.label]));
  assert.equal(options.length,8);
  for (const [key,label] of options) {
    await metric.selectOption(key);
    assert.equal(await titles.last().innerText(),label);
    await titles.last().hover();
    await hint.waitFor({timeout:3000});
    const text=await hint.innerText();
    assert.ok(text.length>50);
    assert.equal(await metric.getAttribute("aria-description"),text);
    await table.getByRole("rowheader").filter({hasText:label}).hover();
    await hint.waitFor({timeout:3000});
    assert.equal(await hint.innerText(),text);
  }
  await field("Upper event metric").selectOption("frequency");
  await metric.selectOption("depth");
  assert.equal(await titles.first().innerText(),"Wet spells");
  assert.equal(await titles.last().innerText(),"Rain per spell");
  await titles.first().hover();
  await hint.waitFor({timeout:3000});
  assert.match(await hint.innerText(),/How many wet spells/);
  await page.keyboard.press("Escape");
  await hint.waitFor({state:"hidden"});
  console.log(await table.innerText());
  assert.match(await table.innerText(),/7.73\s+8.74/);
  await field("Event moving average").selectOption("30");
  await field("Trend first year").selectOption("2010");
  await field("Trend last year").selectOption("2017");
  assert.match(await dock.getByRole("alert").innerText(),/at least ten years/);
  await field("Trend first year").selectOption("1961");
  await field("Trend last year").selectOption("2026");
  await plots.press("End");
  assert.match(await plots.innerText(),/1.03 spells/);
  assert.match(await plots.innerText(),/6.32 mm/);
  await dock.screenshot({path:"test-results/events-pair.png"});
  await field("Compare event periods").selectOption("Latest 30");
  assert.match(await table.innerText(),/7.73\s+6.32/);
  await field("Compare event periods").selectOption("custom");
  await field("Later first year").selectOption("1991");
  await field("Later last year").selectOption("2020");
  assert.match(await table.innerText(),/7.73\s+8.74/);
  await page.getByText(/Influence of the wettest year/).click();
  assert.match(await dock.innerText(),/6.89 mm/);
  await field("Event view").selectOption("frequency");
  await field("Event view").focus();
  await page.keyboard.press("Tab");
  await hint.waitFor({timeout:3000});
  assert.match(await hint.innerText(),/How often.*row shows 4/);
  await page.keyboard.press("Escape");
  await hint.waitFor({state:"hidden"});
  await plots.press("Home");
  await plots.press("ArrowUp");
  assert.match(await plots.getAttribute("aria-valuetext"),/1961, 5–<10 mm/);
  await field("Event view").selectOption("volume");
  await button("Explain Heatmap · rain share").hover();
  await hint.waitFor({timeout:3000});
  assert.match(await hint.innerText(),/60%.*30 of the summer’s 50 mm/);
  await page.screenshot({path:"test-results/events-help.png"});
  await plots.hover();
  await hint.waitFor({state:"hidden"});
  await plots.press("End");
  assert.match(await plots.innerText(),/% of all rain/);
  assert.match(await plots.innerText(),/mm of [\d.]+ mm \([\d.]+%\)/);
  assert.match(await plots.getAttribute("aria-valuetext"),/mm of [\d.]+ mm/);
  await dock.screenshot({path:"test-results/events-heat.png"});
  const downloading = page.waitForEvent("download");
  await button("Download rainfall events as CSV").click();
  const csv = await readFile(await (await downloading).path(),"utf8");
  assert.ok(csv.includes("selected,2026,2026-08-31,true"));
  assert.ok(csv.trim().split("\n").length>=67);
  await field("Event view").selectOption("charts");
  await field("Lower event metric").selectOption("heavyShare");
  await button("Event rules").click();
  await field("Dry days to split").selectOption("2");
  await field("Spell total from").selectOption("5");
  await field("Heavy spell from").selectOption("50");
  await button("Apply").click();
  await loaded();
  assert.match(await dock.innerText(),/Split after 2 dry days/);
  await titles.last().hover();
  await hint.waitFor({timeout:3000});
  assert.match(await hint.innerText(),/at least 50 mm.*50 mm out of 100 mm/);
  const box=await hint.boundingBox();
  const viewport=page.viewportSize();
  assert.ok(box.x>=0 && box.y>=0 && box.x+box.width<=viewport.width && box.y+box.height<=viewport.height);
  await page.screenshot({path:"test-results/events-measure.png"});
  await page.keyboard.press("Escape");
  assert.equal(await field("Compare event periods").inputValue(),"custom");
  assert.equal(await field("Later first year").inputValue(),"1991");
  await field("Event season").selectOption("winter");
  await loaded();
  assert.equal(await plots.getAttribute("aria-valuemin"),"1962");
  await field("Event season").selectOption("custom");
  await button("Feb").click();
  await button("Apply").click();
  await loaded();
  assert.match(await dock.innerText(),/Dec, Jan/);
  await field("Analyze location").selectOption("municipality:34010404013");
  await loaded();
  await page.setViewportSize({width:1060,height:800});
  await dock.screenshot({path:"test-results/events-narrow.png"});
  assert.ok(await dock.locator(".eco-content").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await field("Chart metric").selectOption("Rainfall");
  await dock.locator(".history-plot").waitFor();
  assert.deepEqual(errors,[]);
  console.log("Event analysis, period switches, heatmaps, rules, municipality and export passed.");
} finally {
  server.kill();
  await Promise.race([browser?.close(), sleep(6000,null,{ref:false})]);
  assert.ok(!browser?.isConnected(),"Edge should have disconnected");
}
// As in eco-browser.mjs, release idle Playwright handles after successful checks on Windows.
setTimeout(()=>process.exit(process.exitCode ?? 0),1000).unref();
