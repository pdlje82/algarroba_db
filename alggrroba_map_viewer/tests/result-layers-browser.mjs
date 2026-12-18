// Run with a terrain survey and a multi-hour fog study with local variation.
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
  let fog, terrain, bands=0, fogReads=0, simulateOverlap=true;
  // Measure the actual colours and mask written to the native result grids.
  await page.addInitScript(()=>{
    const draw=CanvasRenderingContext2D.prototype.putImageData;
    window.rasters=[];
    CanvasRenderingContext2D.prototype.putImageData=function(image,...args){
      if (this.canvas.dataset.study) {
        let min=255,max=0,cells=0;
        for(let i=3;i<image.data.length;i+=4) if (image.data[i]) {
          min=Math.min(min,image.data[i-2]); max=Math.max(max,image.data[i-2]); cells++;
        }
        window.rasters.push({key:this.canvas.dataset.study,min,max,cells});
      }
      return draw.call(this,image,...args);
    };
  });
  await page.route("**/*",async route=>{
    const url = route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    const path = new URL(url).pathname;
    if (path.endsWith("/lidar-plan")) return route.fulfill({json:{
      plan:{...terrain,sources:[],missing:[]},ready:true,job:{state:"idle"}}});
    if (route.request().method()==="POST" && !reads.includes(path)) return route.abort();
    if (path.endsWith("/analysis-results")) {
      const response=await route.fetch();
      const data=await response.json();
      fog=data.runs.find(r=>r.kind==="fog");
      terrain=data.runs.find(r=>r.kind==="terrain");
      if (fog && simulateOverlap) data.runs.push({...fog,key:fixture,region:fixture,name:"Test overlap",
        bounds:fog.bounds.map((v,i)=>i%2 ? v : v+Math.round(fog.width/2)*fog.metres)});
      return route.fulfill({response,json:data});
    }
    if (path.includes(fixture)) return route.continue({url:url.replace(fixture,fog.key)});
    if (path.endsWith(".bin") && path.includes("/lidar/")) bands++;
    if (path.endsWith(".tif") && path.includes("/fog-local/")) fogReads++;
    return route.continue();
  });
  const button = (name,where=page.locator(".eco-dock"))=>where.getByRole("button",{name,exact:true});
  const dock = page.locator(".eco-dock"), library=page.locator(".field-library");
  const controls = dock.locator(".result-controls");
  const details = page.locator("#layer-inspector");
  const search = library.getByLabel("Search layers");
  const lastPaint = key=>page.evaluate(id=>window.rasters.findLast(r=>r.key===id),key);
  const dragLimit = async (control,dx)=>{
    await control.scrollIntoViewIfNeeded();
    const box=await control.boundingBox();
    const percent=Number(await control.inputValue())/10000;
    const x=box.x+7.5+(box.width-15)*percent, y=box.y+box.height/2;
    await page.mouse.move(x,y);
    await page.mouse.down();
    await page.mouse.move(x+dx,y,{steps:4});
    await page.mouse.up();
  };
  const slider = name=>controls.getByLabel(name+" opacity");
  const stored = ()=>page.evaluate(key=>JSON.parse(localStorage.getItem(key)),resultKey);
  const finished = ()=>controls.getByText("Loading local maps…",{exact:true}).first().waitFor({state:"hidden"});
  await page.goto(home+"/?area=andarax");
  await search.fill("local terrain");
  await library.locator('[data-field=land]').getByRole("switch",{name:"Local terrain",exact:true}).waitFor();
  await search.clear();
  await button("Open analysis",library).click();
  assert.equal(await dock.locator(".analysis-fields nav button").count(),5);
  await button("Result layers").click();
  await controls.locator(".res-run").first().waitFor();
  assert.ok(terrain && fog,"Prepare one terrain and one fog study before this check.");
  assert.equal(bands,0);
  const checkGuide=async (where,expected)=>{
    const summary=where.locator(".reading-guide summary");
    await summary.focus();
    await summary.press("Enter");
    const entries=where.locator(".reading-guide details[open] .reading-entry");
    await entries.first().waitFor();
    assert.match((await entries.allTextContents()).join(" "),expected);
    await summary.press("Enter");
  };
  await checkGuide(controls,/below the local surface/);
  const mode=controls.getByLabel("Local terrain map");
  for (const id of await mode.locator("option").evaluateAll(items=>items.map(o=>o.value))) {
    await mode.selectOption(id);
    const name=await mode.locator("option:checked").textContent();
    assert.equal(await controls.locator(".reading-guide summary").textContent(),"How to read "+name);
    if (id==="flow") assert.equal(await controls.locator(".flow-compass i").count(),9);
  }
  await mode.selectOption("relief");
  assert.equal(bands,0,"Reading an inactive layer must not trigger terrain band downloads.");
  await controls.getByLabel("Reference below results").selectOption("al20-pnoa-current");
  const firstBand=page.waitForResponse(r=>r.url().endsWith("/relief.bin") && r.ok());
  await button("Show Local terrain").click();
  await firstBand;
  await finished();
  assert.ok((await controls.textContent()).includes((100*terrain.covered/terrain.cells).toFixed(1)+"% surveyed"));
  const count = bands;
  await button("Local scale",controls).click();
  await controls.getByText("Range from ",{exact:false}).first().waitFor();
  await button("Custom",controls).click();
  await controls.getByLabel("Terrain scale minimum").fill("-0.4");
  await checkGuide(controls,/away from zero/);
  await controls.getByLabel("Terrain scale maximum").fill("0.4");
  await checkGuide(controls,/Blue lies below/);
  assert.match(await controls.locator(".reading-key").first().textContent(),/Cream · 0 m/);
  assert.deepEqual((await stored()).terrain.scales.relief.custom,[-.4,.4]);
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
  await button("Open analysis",controls).click();
  await dock.locator(".lidar-work .scale-dial").waitFor();
  await checkGuide(dock.locator(".lidar-work"),/Trace a point/);
  await dock.getByLabel("Local terrain region").waitFor();
  assert.equal(await dock.getByLabel("Local terrain region").inputValue(),terrain.region);
  assert.equal(await button("Candidates").getAttribute("aria-pressed"),"true");
  if (process.env.RESULT_PREVIEW) {
    await dock.screenshot({path:process.env.RESULT_PREVIEW+"terrain-region.png"});
  }
  assert.equal(await dock.getByLabel("Terrain scale minimum").inputValue(),"-0.4");
  await button("Local scale").click();
  await button("Show on map").click();
  await controls.waitFor();
  await finished();
  assert.equal((await stored()).terrain.scales.relief.style,"local");
  await search.fill("local fog");
  const fogSwitch=library.locator('[data-field=water]').getByRole("switch",{name:"Local fog",exact:true});
  await fogSwitch.click();
  assert.equal(await fogSwitch.getAttribute("aria-checked"),"true");
  await button("Show region Test overlap").waitFor();
  await finished();
  await button("Show region Test overlap").click();
  assert.equal((await stored()).fog.hidden.includes(fixture),true);
  await page.waitForFunction(key=>window.rasters.filter(r=>r.key===key).length>=2,fog.key);
  const initial=await lastPaint(fog.key), readsAtStart=fogReads;
  await checkGuide(details,/100 usable hours/);
  await button("Local scale",details).click();
  await page.waitForFunction(key=>window.rasters.findLast(r=>r.key===key)?.max===235,fog.key);
  const local=await lastPaint(fog.key);
  assert.equal(local.min,51);
  assert.equal(local.cells,initial.cells);
  assert.ok(local.cells>0 && local.cells<fog.width*fog.height);
  assert.equal(await button("Local scale",controls).getAttribute("aria-pressed"),"true");
  await button("Custom",details).click();
  const [min,max]=(await stored()).fog.scales.all.custom;
  await dragLimit(details.getByLabel("Fog scale lower limit"),15);
  await dragLimit(details.getByLabel("Fog scale upper limit"),-15);
  const [left,right]=(await stored()).fog.scales.all.custom;
  assert.ok(left>min && right<max && left<right,"Both handles must adjust the scale independently.");
  await details.getByLabel("Fog scale minimum").fill("0");
  await details.getByLabel("Fog scale maximum").fill("20");
  await page.waitForFunction(key=>window.rasters.findLast(r=>r.key===key)?.max<235,fog.key);
  assert.deepEqual((await stored()).fog.scales.all.custom,[0,20]);
  assert.equal(await controls.getByLabel("Fog scale maximum").inputValue(),"20");
  await controls.getByLabel("Fog scale maximum").fill("10");
  assert.equal(await details.getByLabel("Fog scale maximum").inputValue(),"10");
  assert.equal(fogReads,readsAtStart,"Dragging colour limits must not reread GeoTIFFs.");
  await button("Edit Local fog colours",page).click();
  assert.equal(await details.getByLabel("Fog scale maximum").inputValue(),"10");
  if(process.env.RESULT_PREVIEW) await page.screenshot({path:process.env.RESULT_PREVIEW+"limits.png"});
  await search.clear();
  const versions = controls.locator(".res-run select").first();
  if (await versions.count()) {
    await versions.selectOption({index:1});
    const earlier = await versions.inputValue();
    assert.ok(Object.values((await stored()).fog.versions).includes(earlier));
    await versions.selectOption({index:0});
  }
  await controls.getByLabel("Local fog map").selectOption("radiation");
  await checkGuide(controls,/sheltered hollows/);
  await slider("Local fog").press("ArrowLeft");
  await page.reload();
  await button("Result layers",library).click();
  await button("Show region Test overlap").waitFor();
  assert.equal(await button("Show region Test overlap").getAttribute("aria-pressed"),"false");
  assert.equal(await slider("Local fog").inputValue(),"69");
  assert.equal(await controls.getByLabel("Local fog map").inputValue(),"radiation");
  assert.deepEqual((await stored()).fog.scales.all.custom,[0,10]);
  assert.equal(await button("Show Local terrain").getAttribute("aria-pressed"),"true");
  await finished();
  await button("Custom",controls).click();
  for (const [width,height] of [[1920,1080],[720,1280],[390,844],[360,640],[844,390],[1440,900]]) {
    await page.setViewportSize({width,height});
    await page.waitForFunction(()=>[...document.querySelectorAll(".analysis-nav,.result-controls,.eco-content,.scale-dial")]
      .every(el=>el.scrollWidth <= el.clientWidth+1),null,{timeout:4000});
  }
  await button("Open analysis").click();
  await dock.locator(".lf-stats").waitFor();
  await checkGuide(dock.locator(".lf-raster"),/sheltered hollows/);
  await button("Custom").click();
  await dock.locator(".lf-raster canvas").waitFor();
  await button("Local scale").click();
  const preview=await dock.locator(".lf-map-key").textContent();
  await button("Show on map").click();
  await controls.waitFor();
  await finished();
  assert.equal((await stored()).active,"fog");
  assert.equal((await stored()).fog.mode,"radiation");
  await controls.getByText("Range from ",{exact:false}).first().waitFor();
  assert.equal(await controls.locator(".res-ramp").textContent(),preview);
  if (process.env.RESULT_PREVIEW) {
    // Capture only saved studies in the standalone map example.
    simulateOverlap=false;
    await button("Show Local terrain").click();
    await controls.getByLabel("Local fog map").selectOption("all");
    await button("Local scale",controls).click();
    await page.reload();
    await button("Result layers",library).click();
    await button("Fit visible",controls).click();
    await button("Close analysis").click();
    await search.fill("saved result fog");
    await button("Inspect Local fog",library).click();
    await details.getByText("Range from ",{exact:false}).first().waitFor();
    await page.waitForTimeout(1250);
    await page.screenshot({path:process.env.RESULT_PREVIEW+"local-fog.png"});
  }
  assert.deepEqual(errors,[]);
  console.log("Field overlays, raw fog colours and mask, both scale handles, opacity, overlapping regions, swipe, reload, narrow screens and reopening both studies passed.");
} finally {
  await browser?.close();
  server.kill();
}
