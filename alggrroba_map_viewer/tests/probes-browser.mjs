// Run after npm run build with Andarax regional rainfall prepared.
// Real map tiles, deliberately distinct test measurements, isolated notes.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { workspaceKey } from "../src/eco.js";

const temp = await mkdtemp(join(tmpdir(), "andarax-probes-"));
const file = join(temp, "map-notes.geojson");
const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
// Only map note writes are permitted and both halves of that API use the same scratch folder.
const fixture = [
  "import map_notes, regional_runtime, server, sys",
  "from pathlib import Path",
  "folder = Path(sys.argv.pop(1))",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "server.read_notes = lambda root: map_notes.read_notes(folder)",
  "server.SAVED_ITEMS[server.NOTES_ENDPOINT] = ('map note', 'notes', lambda root, body: map_notes.store_note(folder, body))",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path == server.NOTES_ENDPOINT else self.send_error(405)",
  "server.main()",
].join("; ");
const point = (id, name, coordinates) => ({
  type: "Feature", id, properties: {name}, geometry: {type:"Point", coordinates},
});
const original = {type:"FeatureCollection", features:[
  point("marker", "Terrace", [-2.572,36.955]), point("ridge", "Ridge", [-2.81,37.01]),
  {type:"Feature", id:"roi", properties:{name:"Upper plot"}, geometry:{type:"Polygon",
    coordinates:[[[-2.81,36.98],[-2.67,36.98],[-2.67,37.06],[-2.81,37.06],[-2.81,36.98]]]}},
  {type:"Feature", id:"lower", properties:{name:"Lower plot"}, geometry:{type:"Polygon",
    coordinates:[[[-2.57,36.87],[-2.56,36.87],[-2.56,36.88],[-2.57,36.88],[-2.57,36.87]]]}},
]};
const saved = async () => JSON.parse(await readFile(file, "utf8")).features;
// Month and longitude distinguish the values of both dates and locations.
const amount = (day, lon) => (lon < -2.7 ? 70 : 20) + Number(day.slice(5,7));
const reading = ({lon,lat}, frame) => ({
  available:true, lon, lat, asset:frame.asset, layer:frame.layer, captured:frame.captured,
  width:1, height:1, x:[0,0,0,0,0,0], y:[0,0,0,0,0,0],
  unit:"mm", values:[amount(frame.captured, lon)],
});
let server, browser, page;
try {
  await mkdir("test-results", {recursive:true});
  await writeFile(file, JSON.stringify(original));
  server = spawn(python, ["-B", "-c", fixture, temp, "--port", "0"], {
    stdio:["ignore","pipe","inherit"], windowsHide:true,
  });
  const [ready] = await once(server.stdout, "data", {signal:AbortSignal.timeout(15000)});
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  browser = await chromium.launch({channel:"msedge",headless:true,ignoreDefaultArgs:["--hide-scrollbars"]});
  page = await browser.newPage({viewport:{width:1540,height:940},serviceWorkers:"block"});
  page.setDefaultTimeout(20000);
  const errors = [], reads = [], history = [];
  const terrainPlans=[], fogPlans=[], fogStatus=[], starts=[];
  page.on("pageerror", e => errors.push(e.message));
  await page.addInitScript(key => localStorage.setItem(key,JSON.stringify({layerId:"eco-rain"})), workspaceKey);
  await page.route("**/*",route=>{
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    const path = new URL(url).pathname;
    if (path === "/api/eco/lidar-plan") {
      terrainPlans.push(req.postDataJSON().region);
      return route.fulfill({json:{job:{state:"idle"},ready:false,
        plan:{cells:100,covered:0,sources:[],missing:[],margin:50,maxBytes:1000}}});
    }
    if (path === "/api/eco/fog-local-status" || path === "/api/eco/fog-local-plan") {
      const body=req.postDataJSON();
      if (path.endsWith("-plan")) fogPlans.push(body.region);
      else fogStatus.push(body.key);
      return route.fulfill({json:{job:{state:"idle"},estimate:{cells:100,areaM2:90000,hours:1},key:"study",
        available:{first:"2021-01-01T00",last:"2021-01-31T23",months:1,total:60},
        results:[{key:"other",name:"Upper plot",region:"roi",metres:30,first:"2021-01-01T00",last:"2021-01-31T23"}]}});
    }
    if (path.endsWith("-start")) starts.push(path);
    if (path === "/api/eco/pixels") {
      const body = req.postDataJSON();
      reads.push(body);
      return route.fulfill({json:body.points
        ? {readings:body.points.map(p=>reading(p,body))} : reading(body,body)});
    }
    if (path === "/api/eco/regional-history") {
      history.push(req.postDataJSON());
      return route.fulfill({json:{rainCoverage:100,series:[
        {date:"1961-01-01",rain:21}, {date:"1961-02-01",rain:22},
      ]}});
    }
    // Avoid generating a new terrain product when the locked inspector opens.
    if (path === "/api/eco/surface") return route.fulfill({json:{
      revision:"fixture",width:1,height:1,resolution:200000,bounds:[450000,4000000,650000,4200000],missing:65535,
    }});
    if (path === "/api/eco/terrain.bin") return route.fulfill({body:Buffer.from(new Uint16Array([410,100,900]).buffer)});
    if (req.method() === "POST" && path !== "/api/map-notes") return route.abort();
    return route.continue();
  });
  const button = name => page.getByRole("button",{name,exact:true});
  const field = name => page.getByLabel(name,{exact:true});
  const dock = page.locator(".eco-dock");
  const pickField = name=>dock.locator(".analysis-fields nav button").filter({hasText:name}).click();
  const choose = name=>dock.getByRole("button",{name,exact:true}).click();
  const selectSite = async name=>{
    await button("Probes & Regions").click();
    await button("Select "+name).click();
  };
  async function browsing(name) {
    await dock.locator(".af-location").filter({hasText:name}).waitFor();
    assert.equal(await dock.getAttribute("data-tool"),"fields");
    assert.equal(await dock.locator(".eco-chart").count(),0);
  }
  const main = page.getByRole("region",{name:"Playback map"});
  const left = page.getByRole("region",{name:"Reference date map"});
  const symbol = name => main.getByRole("img",{name,exact:true});
  const label = (name, pane=main) => pane.locator(".map-note-marker").filter({hasText:name});
  const value = (name, pane) => label(name,pane).locator(".saved-probe-value");
  const badge = pane => pane.getByRole("img", {name:"Region Upper plot",exact:true});
  async function toggleRegion(option, enabled) {
    const response = page.waitForResponse(r => r.url() === home+"/api/map-notes"
      && r.request().method() === "POST" && r.request().postDataJSON().id === "roi");
    await field("Show "+option+" for Upper plot").setChecked(enabled);
    assert.ok((await response).ok());
  }
  const timeline = field("Timeline position");
  const date = () => timeline.getAttribute("aria-valuetext");
  const advance = async before => {
    before ??= await date();
    await page.waitForFunction(day=>document.querySelector('[aria-label="Timeline position"]')
      .getAttribute("aria-valuetext")!==day,before);
  };
  const expected = async (pane=main, day) => {
    day ??= await date();
    for (const {properties, geometry} of original.features) {
      if (geometry.type !== "Point") continue;
      const n = amount(day,geometry.coordinates[0]);
      await value(properties.name,pane).filter({hasText:new RegExp("\\b"+n+"\\b")}).waitFor();
    }
  };

  await page.goto(home+"/?area=andarax");
  await timeline.waitFor();
  await symbol("Terrace").waitFor();
  await value("Terrace").filter({hasText:/\d/}).waitFor();
  const first = await date();
  await expected(main,first);
  assert.deepEqual(await saved(),original.features);
  assert.ok(reads.some(r=>r.layer==="eco-rain" && r.points?.length===2),"Read both probes in one request");
  await button("Next frame").click();
  await advance(first);
  await expected();
  await button("Compare dates").click();
  await expected(left,first);
  await expected();
  await badge(main).waitFor();
  await badge(left).waitFor();
  await page.screenshot({path:"test-results/probes-compare.png"});
  const visibility = page.locator(".map-notes-control");
  await visibility.getByRole("button", {name:"Hide all", exact:true}).click();
  await page.locator(".map-note-marker").first().waitFor({state:"detached"});
  const pausedReads = reads.length;
  for (let i=0; i<2; i++) {
    const previous = await date();
    await button("Next frame").click();
    await advance(previous);
  }
  assert.equal(reads.length,pausedReads,"Hiding all probes stops measurements on both panes");
  await page.screenshot({path:"test-results/probes-hidden.png"});
  await button("Probes & Regions").click();
  await button("Analyze Upper plot").waitFor();
  await button("Analyze Terrace").waitFor();
  await button("Probes & Regions").click();
  assert.deepEqual(await saved(),original.features);
  await visibility.getByRole("button", {name:"Show all", exact:true}).click();
  await expected(left,first);
  await expected();
  await button("Probes & Regions").click();
  await toggleRegion("label", false);
  await main.locator(".saved-region-name").filter({hasText:"Upper plot"}).waitFor({state:"detached"});
  await badge(main).waitFor();
  await badge(left).waitFor();
  await toggleRegion("symbol and polygon", false);
  await badge(main).waitFor({state:"detached"});
  await badge(left).waitFor({state:"detached"});
  assert.ok(await field("Show label for Upper plot").isDisabled());
  await button("Analyze Upper plot").waitFor();
  await button("Probes & Regions").click();
  await expected();
  await page.screenshot({path:"test-results/region-hidden.png"});
  await button("Compare dates").click();

  await selectSite("probe Ridge");
  await button("Change selection, Probe · Ridge").waitFor();
  assert.equal(await label("Ridge").locator("button").getAttribute("data-selected"),"true");
  assert.equal(await dock.count(),0);
  assert.equal(history.length,0);
  await button("Clear selected location").click();
  assert.equal(await visibility.locator(".map-note-current").count(),0);
  await label("Terrace").locator(".saved-probe-name").click();
  await browsing("Probe · Terrace");
  await pickField("Landscape");
  await choose("Terrain · 0.5 m");
  assert.equal(await field("Local terrain region").inputValue(),"");
  assert.deepEqual(terrainPlans,[]);
  await choose("Browse by field");
  await pickField("Water & climate");
  assert.equal(history.length,0);
  await choose("Totals");
  await page.locator(".eco-dock .eco-chart svg").waitFor();
  assert.equal(await field("Analyze location").inputValue(),"note:marker");
  assert.deepEqual(history.at(-1).geometry,original.features[0].geometry);
  await button("Close analysis").click();

  await button("Inspect pixels").click();
  await label("Terrace").locator(".saved-probe-name").click();
  await page.locator(".probe-card.fixed .probe-position").filter({hasText:"36.95500°"}).waitFor();
  await button("Release pixel").click();
  const canvas = main.locator("canvas.maplibregl-canvas");
  const size = await canvas.boundingBox();
  await canvas.click({position:{x:size.width*.58,y:size.height*.58}});
  const locked = page.locator(".probe-card.fixed .probe-reading b");
  await locked.waitFor();
  const speed = field("Playback speed");
  await speed.fill("4");
  const slowStart = reads.length;
  await button("Play").click();
  await advance();
  await advance();
  await value("Terrace").filter({hasText:/\d/}).waitFor();
  await locked.waitFor();
  assert.ok(reads.slice(slowStart).some(r=>r.points?.length===2));
  assert.ok(reads.slice(slowStart).some(r=>!r.points));

  await speed.fill("5");
  await main.locator(".saved-probe-value").first().waitFor({state:"hidden"});
  await locked.waitFor({state:"hidden"});
  await symbol("Terrace").waitFor();
  await label("Terrace").locator(".saved-probe-name").waitFor();
  await advance();
  const fastStart = reads.length;
  await advance();
  await advance();
  assert.equal(reads.length,fastStart,"Neither saved nor locked probes read pixels above 4 fps");
  await speed.fill("4");
  await advance();
  await value("Terrace").filter({hasText:/\d/}).waitFor();
  await locked.waitFor();
  await speed.fill("12");
  await main.locator(".saved-probe-value").first().waitFor({state:"hidden"});
  await advance();
  await button("Pause").click();
  await expected();
  await locked.waitFor();
  const lastPoint = reads.findLast(r=>!r.points);
  assert.equal(lastPoint.captured,await date());
  assert.match(await locked.innerText(),new RegExp("\\b"+amount(lastPoint.captured,lastPoint.lon)+"\\b"));
  await button("Save as probe").click();
  await field("Probe name").fill("New probe");
  await button("Save probe").click();
  await field("Probe name").waitFor({state:"hidden"});
  assert.ok((await saved()).some(f=>f.properties.name==="New probe"));

  await button("Probes & Regions").click();
  await field("Show symbol for Terrace").uncheck();
  await symbol("Terrace").waitFor({state:"hidden"});
  await value("Terrace").waitFor();
  const updated = page.waitForResponse(response=>response.url()===home+"/api/map-notes"
    && response.request().method()==="POST" && response.request().postDataJSON().id==="ridge");
  await field("Show measurement for Ridge").uncheck();
  assert.ok((await updated).ok());
  await value("Ridge").waitFor({state:"hidden"});
  await symbol("Ridge").waitFor();
  await visibility.getByRole("button", {name:"Hide all", exact:true}).click();
  await page.reload();
  await visibility.getByRole("button", {name:"Show all", exact:true}).waitFor();
  await button("Change selection, Probe · Terrace").waitFor();
  await timeline.waitFor();
  assert.equal(await page.locator(".map-note-marker").count(),0);
  await visibility.getByRole("button", {name:"Show all", exact:true}).click();
  await value("Terrace").filter({hasText:/\d/}).waitFor();
  await symbol("Ridge").waitFor();
  assert.equal(await symbol("Terrace").isVisible(),false);
  assert.equal(await value("Ridge").isVisible(),false);
  const notes = await saved();
  assert.equal(notes.find(f=>f.id==="marker").properties.showSymbol,false);
  assert.equal(notes.find(f=>f.id==="ridge").properties.showValue,false);
  assert.equal(await badge(main).count(),0);
  const region = notes.find(f=>f.id==="roi");
  assert.deepEqual(region.properties, {name:"Upper plot",showSymbol:false,showLabel:false});
  assert.deepEqual(region.geometry, original.features[2].geometry);
  await button("Probes & Regions").click();
  await button("Show Upper plot on map").click();
  await badge(main).waitFor();
  assert.equal(await main.locator(".saved-region-name").filter({hasText:"Upper plot"}).count(),0);
  await button("Probes & Regions").click();
  await toggleRegion("label", true);
  await button("Probes & Regions").click();
  await main.locator(".saved-region-name").filter({hasText:"Upper plot"}).waitFor();
  const before=history.length;
  await button("Probes & Regions").click();
  await button("Analyze Lower plot").click();
  await browsing("Region · Lower plot");
  await pickField("Landscape");
  await choose("Terrain · 0.5 m");
  await dock.locator(".lidar-source").waitFor();
  assert.equal(await field("Local terrain region").inputValue(),"lower");
  assert.deepEqual(terrainPlans,["lower"]);
  const terrainLink=button("Link local terrain to toolbar selection");
  await terrainLink.click();
  await selectSite("region Upper plot");
  assert.equal(await field("Local terrain region").inputValue(),"lower");
  assert.deepEqual(terrainPlans,["lower"]);
  await terrainLink.click();
  await dock.locator(".lidar-source").waitFor();
  assert.equal(await field("Local terrain region").inputValue(),"roi");
  await selectSite("region Lower plot");
  await dock.locator(".lidar-source").waitFor();
  assert.equal(await field("Local terrain region").inputValue(),"lower");
  await field("Local terrain region").selectOption("roi");
  await dock.locator(".lidar-source").waitFor();
  await choose("Browse by field");
  await browsing("Region · Upper plot");
  await choose("Runoff paths");
  await dock.locator(".lidar-source").waitFor();
  assert.equal(await field("Local terrain region").inputValue(),"roi");
  await field("Local terrain region").selectOption("lower");
  await dock.locator(".lidar-source").waitFor();
  assert.deepEqual(terrainPlans,["lower","roi","lower","roi","roi","lower"]);
  await choose("Browse by field");
  await pickField("Water & climate");
  const planReady=page.waitForResponse(r=>r.url().endsWith("/fog-local-plan"));
  await choose("Local fog · 30 or 5 m");
  assert.equal(await field("Local fog region").inputValue(),"lower");
  await button("Run analysis").waitFor();
  await planReady;
  assert.deepEqual(fogPlans,["lower"]);
  assert.deepEqual(fogStatus,[""]);
  await button("Link local fog to toolbar selection").click();
  await field("Local fog region").selectOption("roi");
  await button("Link local fog to toolbar selection").click();
  assert.equal(await field("Local fog region").inputValue(),"lower");
  await button("Close local fog setup").click();
  await choose("Close analysis");
  assert.equal(history.length,before);
  assert.deepEqual(starts,[]);
  await button("Analyze region Upper plot").click();
  await browsing("Region · Upper plot");
  await pickField("Water & climate");
  await choose("Totals");
  await page.locator(".eco-dock .eco-chart svg").waitFor();
  assert.equal(await field("Analyze location").inputValue(),"note:roi");
  assert.deepEqual(history.at(-1).geometry,region.geometry);
  const chartLink=button("Link chart to toolbar selection");
  assert.equal(await chartLink.getAttribute("aria-pressed"),"true");
  await chartLink.click();
  const initialReads=history.length;
  await selectSite("region Lower plot");
  assert.equal(await field("Analyze location").inputValue(),"note:roi");
  assert.equal(history.length,initialReads);
  await chartLink.click();
  await dock.locator(".eco-chart svg").waitFor();
  assert.equal(await field("Analyze location").inputValue(),"note:lower");
  assert.deepEqual(history.at(-1).geometry,original.features[3].geometry);
  await selectSite("region Upper plot");
  await dock.locator(".eco-chart svg").waitFor();
  assert.equal(await field("Analyze location").inputValue(),"note:roi");
  assert.equal(await main.locator(".saved-region[data-selected=true]").count(),1);
  await page.screenshot({path:"test-results/linked-location.png"});
  await choose("Close analysis");
  await page.setViewportSize({width:390,height:844});
  await button("Probes & Regions").click();
  await button("Select region Upper plot").scrollIntoViewIfNeeded();
  await page.screenshot({path:"test-results/linked-location-narrow.png"});
  const bounds = await page.locator(".map-notes-menu").boundingBox();
  assert.ok(bounds.x>=0 && bounds.x+bounds.width<=390);
  await button("Select region Lower plot").click();
  await button("Clear selected location").click();
  await page.reload();
  await button("Probes & Regions").click();
  await button("Select region Lower plot").waitFor();
  assert.equal(await page.locator(".map-note-current").count(),0);
  assert.deepEqual(starts,[]);
  assert.deepEqual(errors,[]);
  console.log("Verified explicit analysis selection, two saved regions, local terrain and fog, probes, dates, playback and visibility across reload.");
} catch(error) {
  await page?.screenshot({path:"test-results/probes-error.png",timeout:3500}).catch(()=>{});
  throw error;
} finally {
  server?.kill();
  await Promise.race([browser?.close(),sleep(6000,null,{ref:false})]);
  await rm(temp,{recursive:true,force:true,maxRetries:3});
  assert.ok(!browser?.isConnected());
}
setTimeout(()=>process.exit(process.exitCode ?? 0),1000).unref();
