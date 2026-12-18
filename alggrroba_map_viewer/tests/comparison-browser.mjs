// Real, prepared terrain and rainfall from a separate read-only viewer on a temporary port.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile } from "node:fs/promises";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { workspaceKey } from "../src/eco.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const reads = ["/api/eco/regional-history", "/api/eco/terrain-analysis"];
const fixture = [
  "import server, regional_runtime",
  "regional_runtime.active = lambda root: regional_runtime.APPROVED",
  "probe = lambda key, lon, lat: dict(type='Feature', id=key, properties=dict(name=key), geometry=dict(type='Point',coordinates=[lon,lat]))",
  "server.read_notes = lambda root: dict(type='FeatureCollection', features=[probe('Terrace',-2.572,36.955),probe('Ridge',-2.81,37.01)])",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in "+JSON.stringify(reads)+" else self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B", "-c", fixture, "--port", "0"], {
  stdio:["ignore","pipe","inherit"], windowsHide:true,
});
let browser, page;
try {
  const ready = await once(server.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results",{recursive:true});
  browser = await chromium.launch({channel:"msedge",headless:true});
  page = await browser.newPage({viewport:{width:1540,height:940},serviceWorkers:"block"});
  page.setDefaultTimeout(45000);
  await page.addInitScript(key=>localStorage.setItem(key,JSON.stringify({layerId:"eco-rain"})), workspaceKey);

  const errors = [], requests = [];
  let release, paused = true;
  const cancel = new Promise(resolve=>{ release=resolve; });
  page.on("pageerror", e=>errors.push(e.message));
  await page.route("**/*",async route=>{
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    if (req.method()==="POST") {
      const path = new URL(url).pathname;
      if (!reads.includes(path)) return route.abort();
      const body = req.postDataJSON();
      // Hold only the first events request in the browser so cancellation is deterministic.
      if (body.kind==="events" && paused) {
        paused=false;
        await cancel;
        return route.abort();
      }
      requests.push(body);
    }
    return route.continue();
  });
  const button = name=>page.getByRole("button",{name,exact:true});
  const field = name=>page.getByLabel(name,{exact:true});
  const dialog = page.getByRole("dialog",{name:"Compare terrain and locations"});
  const dock = page.locator(".eco-dock");
  const metric = field("Chart metric");
  const history = dock.locator(".history-plot");
  const plots = dock.locator(".rain-event-plots");
  const alert = dock.getByRole("alert");
  async function loaded(target) {
    await target.or(alert).first().waitFor();
    assert.equal(await alert.count(),0,await dock.innerText());
  }
  async function capture(name) {
    await dock.locator(".eco-content").evaluate(el=>{el.scrollTop=0;});
    await dock.screenshot({path:"test-results/comparison-"+name+".png"});
    assert.ok(await dock.locator(".eco-content").evaluate(el=>el.scrollWidth<=el.clientWidth+1),name+" chart fits in dock");
  }
  await page.goto(home+"/?area=andarax");
  await button("Open analysis").click();
  await button("Totals").click();
  await loaded(history);
  assert.equal(await metric.inputValue(),"Rainfall");
  const chartHelp=dock.locator(".reading-guide");
  await chartHelp.locator("summary").click();
  assert.match(await chartHelp.innerText(),/one rainfall cell/);
  await chartHelp.locator("summary").click();
  assert.equal(requests[0].rainOnly,true);

  await button("Compare groups").click();
  assert.equal(await dialog.getByRole("button",{name:"North vs south"}).getAttribute("aria-pressed"),"true");
  const municipality = "municipality:34010404013";
  await field("Study location").selectOption(municipality);
  await field("Match elevation distributions").check();
  await dialog.getByRole("button",{name:"Compare groups"}).click();
  await loaded(history.filter({hasText:"A · North"}));
  assert.match(await history.innerText(),/B · South/);
  await chartHelp.locator("summary").click();
  assert.match(await chartHelp.innerText(),/B − A is positive/);
  await chartHelp.locator("summary").click();
  assert.equal(requests.at(-1).matchElevation,true);
  assert.equal(requests.at(-1).kind,"rain");
  await capture("rain");

  const pending = page.waitForRequest(req=>req.url()===home+reads[1] && req.postDataJSON()?.kind==="events");
  await metric.selectOption("Rainfall events");
  await pending;
  await dock.getByRole("progressbar").waitFor();
  await button("Cancel analysis").click();
  release();
  await alert.waitFor();
  assert.match(await alert.innerText(),/cancelled/);
  await dock.getByRole("button",{name:"Retry",exact:true}).click();
  await loaded(plots);
  assert.equal(requests.at(-1).kind,"events");
  const group = field("Group for rainfall events");
  assert.equal(await group.inputValue(),"both");
  assert.equal(await plots.locator(".event-track").count(),2);
  for (const selector of ["g.event-group-a rect","g.event-group-b rect"])
    assert.ok(await plots.locator(selector).count()>10);
  await plots.press("Home");
  const first = await plots.getAttribute("aria-valuenow");
  await plots.press("ArrowRight");
  assert.equal(await plots.getAttribute("aria-valuenow"),String(+first+1));
  assert.equal(await plots.locator(".event-reading").filter({hasText:"B − A"}).count(),2);
  await dock.locator(".event-groups table").waitFor();
  await capture("events");
  const download = page.waitForEvent("download");
  await button("Download rainfall events as CSV").click();
  const csv = await readFile(await (await download).path(),"utf8");
  assert.match(csv,/^A · North,\d{4},/m);
  assert.match(csv,/^B · South,\d{4},/m);
  assert.match(csv,/,selection,matched_band_m,rain_weight_overlap_pct/);
  assert.match(csv,/ · North · .*?,100,\d+/);

  const before = requests.length;
  await field("Period first year").selectOption("2008");
  await field("Period last year").selectOption("2020");
  assert.match(await dock.locator(".event-groups").innerText(),/of 13 years complete/);
  await page.setViewportSize({width:1060,height:800});
  for (const mode of ["frequency","volume"]) {
    await field("Event view").selectOption(mode);
    assert.equal(await plots.locator(".event-heatmap").count(),2);
    const scales = await plots.locator(".event-scale").allInnerTexts();
    assert.equal(scales[0],scales[1]);
    assert.match(await plots.innerText(),/B − A/);
    await capture(mode);
  }
  await group.selectOption("south");
  assert.equal(await plots.locator(".event-heatmap").count(),1);
  await field("Compare event periods").waitFor();
  await group.selectOption("both");
  assert.equal(requests.length,before);

  await page.setViewportSize({width:1540,height:940});
  await metric.selectOption("Longest dry spell");
  await loaded(history.filter({hasText:"days"}));
  assert.equal(requests.at(-1).kind,"daily");
  assert.match(await history.innerText(),/B · South/);
  await capture("dry");
  await button("Edit groups").click();
  await field("Show both groups as elevation profiles").check();
  await dialog.getByRole("button",{name:"Build profile"}).click();
  const profile = dock.locator("table.cmp-profile tbody tr");
  await loaded(profile.first());
  assert.equal(requests.at(-1).kind,"dry");
  assert.equal(requests.at(-1).groups.length,2);
  assert.ok(await profile.count()>1);
  await capture("dry-profile");

  await metric.selectOption("Rainfall");
  await loaded(profile.first());
  assert.equal(requests.at(-1).kind,"rain");
  assert.deepEqual(requests.at(-1).bands,[0,400,900,1300,1700,2000,2700,4001]);
  await capture("rain-profile");
  await button("End comparison").click();
  await button("Elevation profile").click();
  await field("Study location").selectOption("municipality:34010404011");
  await dialog.getByRole("combobox",{name:/Elevation intervals/}).selectOption("500");
  await dialog.getByRole("button",{name:"Build profile"}).click();
  await loaded(profile.first());
  assert.equal(requests.at(-1).groups.length,1);
  assert.equal(requests.at(-1).bands[1],500);
  await capture("single-profile");
  const gradient = await dock.locator(".cmp-gradient").innerText();
  assert.match(gradient,/3 equally weighted bands.*30 shared years/);
  const bands = [];
  for (const row of await profile.all()) {
    await row.getByRole("button").click();
    const coverage = await dock.locator(".cmp-evidence").innerText();
    const height = +coverage.match(/([\d,]+) m mean elevation/)[1].replaceAll(",","");
    bands.push({height,mm:+await row.locator("td span").innerText()});
  }
  // Recompute the slope from pairwise differences of the rounded on-screen values.
  let cross = 0, squares = 0;
  for (const a of bands) for (const b of bands) {
    cross += (a.height-b.height)*(a.mm-b.mm);
    squares += (a.height-b.height)**2;
  }
  const shown = +gradient.match(/([+-]?[\d.]+) mm per 100 m/)[1];
  assert.ok(Math.abs(shown-100*cross/squares)<.15,"Profile slope should reflect the measured band heights");
  console.log("Alhama · rainfall per 100 m",shown,bands);
  await metric.selectOption("Greenness");
  await field("Profile period").selectOption("summer");
  await loaded(profile.first());
  assert.equal(requests.at(-1).kind,"ndvi");
  assert.equal(await field("Profile period").inputValue(),"summer");
  assert.ok(await profile.locator("td i").count()>0,"Alhama summer greenness has observations");
  await capture("greenness-profile");
  const csvProfile=page.waitForEvent("download");
  await button("Download comparison as CSV").click();
  const annual=await readFile(await (await csvProfile).path(),"utf8");
  assert.match(annual,/^0,499,\d{4},summer,NDVI,/m);
  await metric.selectOption("Rainfall");
  await loaded(profile.first());
  await button("End comparison").click();
  await loaded(history);

  await button("Compare groups").click();
  await dialog.getByRole("button",{name:"Elevation",exact:true}).click();
  await field("Study location").selectOption("municipality:34010404011");
  assert.equal(await field("A min elevation").inputValue(),"400");
  assert.equal(await field("B max elevation").inputValue(),"1299");
  await dialog.screenshot({path:"test-results/comparison-editor.png"});
  await dialog.getByRole("button",{name:"Compare groups"}).click();
  await loaded(history.filter({hasText:"A · 400–899 m"}));
  assert.match(await history.innerText(),/B · 900–1299 m/);
  await field("Chart period").selectOption("summer");
  const csvPeriods=page.waitForEvent("download");
  await button("Download comparison as CSV").click();
  const periods=await readFile(await (await csvPeriods).path(),"utf8");
  assert.match(periods,/B_minus_A/);
  assert.match(periods,/1961-08,/);
  await button("Edit groups").click();
  await dialog.getByRole("button",{name:"Locations"}).click();
  await field("Location A").selectOption("note:Terrace");
  await field("Location B").selectOption("note:Ridge");
  await dialog.getByRole("button",{name:"Compare groups"}).click();
  await loaded(history.filter({hasText:"A · Terrace"}));
  assert.match(await history.innerText(),/B · Ridge/);
  assert.deepEqual(requests.at(-1).groups.map(g=>g.geometry.type),["Point","Point"]);
  const queried=requests.length;
  await button("Probes & Regions").click();
  await button("Select probe Ridge").click();
  await button("Change selection, Probe · Ridge").waitFor();
  assert.match(await history.innerText(),/A · Terrace/);
  assert.match(await history.innerText(),/B · Ridge/);
  await button("Edit groups").click();
  assert.equal(await field("Location A").inputValue(),"note:Terrace");
  assert.equal(await field("Location B").inputValue(),"note:Ridge");
  await dialog.screenshot({path:"test-results/linked-groups.png"});
  await button("Use selection for Location A").click();
  assert.equal(await field("Location A").inputValue(),"note:Ridge");
  assert.equal(await field("Location B").inputValue(),"note:Ridge");
  await dialog.getByRole("button",{name:"Cancel",exact:true}).click();
  assert.equal(requests.length,queried,"A toolbar selection cannot re-run the comparison");
  assert.match(await history.innerText(),/A · Terrace/);
  await button("Edit groups").click();
  await dialog.getByRole("button",{name:"Custom",exact:true}).click();
  await field("Location A").selectOption("municipality:34010404011");
  await field("Location B").selectOption(municipality);
  await field("Link elevation and slope limits").check();
  await field("A max elevation").fill("950");
  assert.equal(await field("B max elevation").inputValue(),"950");
  await dialog.getByRole("button",{name:"Compare groups"}).click();
  await loaded(history.filter({hasText:"A · Custom A"}));
  assert.match(await history.innerText(),/B · Custom B/);
  assert.deepEqual(errors,[]);
  console.log("Matched groups, cancellation and retry, events, CSV, heatmaps, dry spells, rainfall and summer greenness profiles passed.");
} catch(error) {
  if (page) {
    console.error((await page.locator(".eco-dock").innerText({timeout:2000}).catch(()=>"")).slice(-700));
    await page.screenshot({path:"test-results/comparison-browser-error.png",timeout:3000}).catch(()=>{});
  }
  throw error;
} finally {
  server.kill();
  await Promise.race([browser?.close(),sleep(6000,null,{ref:false})]);
  assert.ok(!browser?.isConnected(),"Edge should have disconnected");
}
setTimeout(()=>process.exit(process.exitCode ?? 0),1000).unref();
