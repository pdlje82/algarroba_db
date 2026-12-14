// Read-only Edge smoke test against the 72-municipality PTI archive.
// Optionally capture the tour at high resolution, without altering the user's session.
import { once } from "node:events";
import { spawn } from "node:child_process";
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const output = process.env.MAP_VIEWER_TOUR;
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const readOnly = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in ('/api/eco/pixels','/api/eco/regional-history','/api/eco/surface') else self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", readOnly, "--port", "0"], {
  stdio: ["ignore", "pipe", "inherit"], windowsHide: true,
});
let browser, page;
try {
  const ready = await Promise.race([once(server.stdout, "data"), sleep(10000, null, {ref:false})]);
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  browser = await chromium.launch({ channel: "msedge", headless: true });
  page = await browser.newPage({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: output ? 1.5 : 1, serviceWorkers: "block" });
  page.setDefaultTimeout(15000);
  const errors = [], markers = {}, assets = new Set();
  page.on("pageerror", e => { errors.push(e.message); console.error(e.message); });
  page.on("response", r => {
    if (r.url().includes("-rainlive-")) {
      if (!r.ok()) errors.push(r.status() + " " + r.url());
      else assets.add(r.url().match(/-rainlive-(\w+)-/)[1]);
    }
  });
  await page.route("**/*", route => {
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url) || url.startsWith(home + "/")) return route.continue();
    return route.abort();
  });
  await page.goto(home + "/?area=andarax");
  const button = name => page.getByRole("button", {name, exact:true});
  const toolbar = page.locator(".rain-tools");
  const select = id => page.getByLabel("Rainfall map", {exact:true}).selectOption("eco-rain-" + id);
  const periods = () => toolbar.getByRole("button", {name:/Months & years/}).click();
  const summary = page.locator(".area-estimate");
  const capture = async (name, selector, delay=800) => {
    if (name !== "inspect") await page.mouse.move(10,12);
    await sleep(delay);
    console.log(name, await summary.count() ? await summary.innerText().then(s=>s.replace(/\s+/g," ")) : "");
    if (!output) return;
    if (selector) {
      const box = await page.locator(selector).first().boundingBox();
      markers[name] = [box.x,box.y,box.width,box.height].map(Math.round);
    }
    await page.screenshot({path:output+"/"+name+".png",animations:"disabled"});
    await writeFile(output+"/markers.json",JSON.stringify(markers));
  };
  await page.locator(".sidebar .layer-button").first().waitFor();
  const fires = page.getByRole("checkbox",{name:"Wildfires",exact:true});
  if (await fires.count() && await fires.isEnabled()) await fires.uncheck();
  await button("Annual rainfall").click();
  await page.mouse.move(10,12);
  await page.getByLabel("Timeline position").press("Home");
  await page.locator('[aria-label="Timeline position"][aria-valuetext^="1961"]').waitFor();
  await capture("annual",".timeline",1600);
  await select("trend");
  await summary.filter({hasText:"95% interval"}).waitFor();
  await capture("trend",".rain-key",1600);
  await periods();
  await page.getByLabel("Trend first year").selectOption("2008");
  await summary.filter({hasText:/-\d/}).waitFor();
  await capture("period",".climate-panel");
  await button("Done").click();
  await select("relative");
  await capture("relative",".rain-key");
  assert.match(await summary.innerText(), /% per decade/);
  await page.getByLabel("Dim uncertain").check();
  await capture("confidence",".climate-dim");
  await button("Inspect pixels").click();
  const map = await page.locator(".maps").boundingBox();
  await page.mouse.move(map.x + map.width*.41, map.y + map.height*.46);
  await page.locator(".probe-reading").filter({hasText:"95% interval"}).waitFor();
  await page.locator(".probe-terrain").waitFor({timeout:30000});
  await capture("inspect",".probe-card");
  assert.match(await page.locator(".probe-reading").innerText(), /%\/decade/);
  await button("Navigate").click();
  await page.getByLabel("Dim uncertain").uncheck();
  await select("difference");
  await periods();
  const preset = name => toolbar.getByRole("button",{name:new RegExp(name)}).click();
  await preset("Climate normals");
  await capture("normals",".climate-presets");
  assert.match(await summary.innerText(), /mm.*%/);
  await preset("Recent years");
  await button("Done").click();
  await capture("recent",".area-estimate");
  assert.match(await summary.innerText(), /-\d/);
  await select("share");
  await periods();
  await preset("Climate normals");
  await button("Done").click();
  await capture("seasons",".season-table");
  assert.equal(await page.locator(".season-table button").count(),4);
  await toolbar.getByRole("button",{name:/Spring/}).click();
  await capture("spring",".season-table button[aria-pressed=true]");
  await select("trend");
  await periods();
  await button("Full record").click();
  await page.getByLabel("Trend first year").selectOption("2020");
  await toolbar.getByRole("alert").waitFor();
  assert.match(await page.locator(".climate-range").innerText(),/1961/);
  await button("Full record").click();
  await page.getByLabel("Rainfall cycle").selectOption("winter");
  assert.match(await page.locator(".climate-range").innerText(),/1962/);
  await button("Jan").click();
  await button("View totals").click();
  assert.equal(await page.getByLabel("Rainfall map",{exact:true}).inputValue(),"eco-rain-custom");
  await page.locator('[aria-label="Timeline position"][aria-valuetext^="19"], [aria-label="Timeline position"][aria-valuetext^="20"]').waitFor();
  await button("Trend for these months").click();
  await page.getByLabel("Rainfall cycle").selectOption("annual");
  await button("Full record").click();
  await button("Done").click();
  await button("3D").click();
  await capture("close",null,7200);
  for (const mode of ["trend","relative","relativedim","difference","share","total"]) assert.ok(assets.has(mode),mode);
  assert.deepEqual(errors,[]);
  console.log("Verified live maps, intervals, custom totals, seasonal shares, pixel values and terrain.");
} catch (error) {
  await page?.screenshot({path:(output || "test-results")+"/error.png"});
  throw error;
} finally {
  server.kill();
  await browser?.close();
}
