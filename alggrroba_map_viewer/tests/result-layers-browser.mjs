// Run against an archive with at least one local terrain and local fog study.
// The extra overlapping fog region exists only in intercepted browser responses.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {chromium} from "playwright";
import {resultKey} from "../src/result-layers.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform==="win32" ? "../.venv/Scripts/python.exe" : "python");
const reads = ["fog-local-status","lidar-reviews","pixels","surface"].map(s=>"/api/eco/"+s);
const script = [
  "import server", "post=server.Handler.do_POST",
  "server.Handler.do_POST=lambda s: post(s) if s.path in "+JSON.stringify(reads)+" else s.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python,["-B","-c",script,"--port","0"],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
let browser;
try {
  const ready = await once(server.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  browser = await chromium.launch({channel:"msedge",headless:true});
  const page = await browser.newPage({viewport:{width:1440,height:900},serviceWorkers:"block"});
  page.setDefaultTimeout(20000);
  const errors = [];
  page.on("pageerror",error=>errors.push(error.message));
  const fixture = "extra-region";
  let fog, terrain, bands=0;
  await page.route("**/*",async route=>{
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    const path = new URL(url).pathname;
    if (route.request().method()==="POST" && !reads.includes(path)) return route.abort();
    if (path.endsWith("/analysis-results")) {
      const response=await route.fetch();
      const data=await response.json();
      fog=data.runs.find(r=>r.kind==="fog");
      terrain=data.runs.find(r=>r.kind==="terrain");
      if (fog) data.runs.push({...fog,key:fixture,region:fixture,name:"Test overlap",
        bounds:fog.bounds.map((v,i)=>i%2 ? v : v+Math.round(fog.width/2)*fog.metres)});
      return route.fulfill({response,json:data});
    }
    if (path.includes(fixture)) return route.continue({url:url.replace(fixture,fog.key)});
    if (path.endsWith(".bin") && path.includes("/lidar/")) bands++;
    return route.continue();
  });
  const button = (name,where=page.locator(".eco-dock"))=>where.getByRole("button",{name,exact:true});
  const dock = page.locator(".eco-dock"), library=page.locator(".field-library");
  const controls = dock.locator(".result-controls");
  const slider = name=>controls.getByLabel(name+" opacity");
  const stored = ()=>page.evaluate(key=>JSON.parse(localStorage.getItem(key)),resultKey);
  const finished = ()=>controls.getByText("Loading local maps…",{exact:true}).first().waitFor({state:"hidden"});
  await page.goto(home+"/?area=andarax");
  await button("Open analysis",library).click();
  assert.equal(await dock.locator(".analysis-fields nav button").count(),5);
  await button("Result layers").click();
  await controls.locator(".res-run").first().waitFor();
  assert.ok(terrain && fog,"Prepare one terrain and one fog study before this check.");
  assert.equal(bands,0);
  await controls.getByLabel("Reference below results").selectOption("al20-pnoa-current");
  const firstBand=page.waitForResponse(r=>r.url().endsWith("/relief.bin") && r.ok());
  await button("Show Local terrain").click();
  await firstBand;
  await finished();
  assert.ok((await controls.textContent()).includes((100*terrain.covered/terrain.cells).toFixed(1)+"% surveyed"));
  const count = bands;
  await slider("Local terrain").press("Home");
  await slider("Local terrain").press("ArrowRight");
  await slider("Local terrain").press("End");
  assert.equal((await stored()).terrain.opacity,100);
  await button("Base only").click();
  await button("Results only").click();
  assert.equal(await button("Results only").getAttribute("aria-pressed"),"true");
  const reference = controls.getByLabel("Reference below results");
  if (await reference.locator('option[value="mtn25"]').count()) {
    await reference.selectOption("mtn25");
    assert.equal(await reference.inputValue(),"mtn25");
    await reference.selectOption("al20-pnoa-current");
  }
  await button("Swipe").click();
  const divider = page.getByRole("slider",{name:"Swipe between reference and results"});
  await divider.press("ArrowRight");
  assert.equal(await divider.getAttribute("aria-valuenow"),"52");
  await button("Blend").click();
  await divider.waitFor({state:"detached"});
  assert.equal(bands,count,"Blending or swiping must reuse the computed raster.");
  await button("Show Local fog").click();
  await button("Show region Test overlap").waitFor();
  await finished();
  await button("Show region Test overlap").click();
  assert.equal((await stored()).fog.hidden.includes(fixture),true);
  const versions = controls.locator(".res-run select").first();
  if (await versions.count()) {
    await versions.selectOption({index:1});
    const earlier = await versions.inputValue();
    assert.ok(Object.values((await stored()).fog.versions).includes(earlier));
    await versions.selectOption({index:0});
  }
  await controls.getByLabel("Local fog map").selectOption("radiation");
  await slider("Local fog").press("ArrowLeft");
  await page.reload();
  await button("Result layers",library).click();
  await button("Show region Test overlap").waitFor();
  assert.equal(await button("Show region Test overlap").getAttribute("aria-pressed"),"false");
  assert.equal(await slider("Local fog").inputValue(),"69");
  assert.equal(await controls.getByLabel("Local fog map").inputValue(),"radiation");
  assert.equal(await button("Show Local terrain").getAttribute("aria-pressed"),"true");
  for (const [width,height] of [[1920,1080],[720,1280],[390,844],[360,640],[844,390],[1440,900]]) {
    await page.setViewportSize({width,height});
    await page.waitForFunction(()=>[...document.querySelectorAll(".analysis-nav,.result-controls,.eco-content")]
      .every(el=>el.scrollWidth <= el.clientWidth+1),null,{timeout:4000});
  }
  await button("Open analysis").click();
  await dock.locator(".lf-stats").waitFor();
  await button("Show on map").click();
  await controls.waitFor();
  await finished();
  assert.equal((await stored()).active,"fog");
  assert.equal((await stored()).fog.mode,"radiation");
  assert.deepEqual(errors,[]);
  console.log("Field navigation, transparent layers, multiple regions, swipe, reload, narrow screens and study round trip passed.");
} finally {
  await browser?.close();
  server.kill();
}
