// Read-only Edge regression using synthetic, same-named features inside Alhama.
// The private server serves the fixture in memory. It cannot save map notes.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";
import { workspaceKey } from "../src/eco.js";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const code = "34010404011", name = "Alhama de Almería";
const municipality = "municipality:"+code, roi = "note:test-roi", probe = "note:test-probe";
const reads = ["/api/eco/regional-history","/api/eco/terrain-analysis"];
const fixture = [
  "import server, regional_runtime as region",
  "region.active = lambda root: ['"+code+"',region.PILOT[1]]",
  "note = lambda k,t,c: dict(type='Feature', id='test-'+k, properties=dict(name=region.ITEMS['"+code+"']['name']), geometry=dict(type=t,coordinates=c))",
  "point = note('probe','Point',[-2.572,36.955])",
  "area = note('roi','Polygon',[[[-2.574,36.953],[-2.57,36.953],[-2.57,36.957],[-2.574,36.957],[-2.574,36.953]]])",
  "server.read_notes = lambda root: dict(type='FeatureCollection',features=[area,point])",
  "post = server.Handler.do_POST",
  "server.Handler.do_POST = lambda self: post(self) if self.path in "+JSON.stringify(reads)+" else self.send_error(405)",
  "server.main()",
].join("; ");
const server = spawn(python, ["-B","-c",fixture,"--port","0"], {
  stdio:["ignore","pipe","inherit"], windowsHide:true,
});

let browser;
try {
  const ready = await once(server.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const home = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  await mkdir("test-results",{recursive:true});
  browser = await chromium.launch({ channel:"msedge",headless:true });
  const page = await browser.newPage({viewport:{width:1440,height:940},serviceWorkers:"block"});
  page.setDefaultTimeout(45000);
  await page.addInitScript(key=>localStorage.setItem(key,JSON.stringify({layerId:"eco-rain"})), workspaceKey);

  const errors = [], comparisons = [];
  page.on("pageerror", e=>errors.push(e.message));
  await page.route("**/*",route=>{
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home+"/")) return route.abort();
    if (req.method()!=="GET") {
      const path = new URL(url).pathname;
      if (req.method()!=="POST" || !reads.includes(path)) return route.abort();
      if (path===reads[1]) comparisons.push(req.postDataJSON().groups);
    }
    return route.continue();
  });
  const dock = page.locator(".eco-dock");
  const dialog = page.getByRole("dialog",{name:"Compare terrain and locations"});
  const field = name=>page.getByLabel(name,{exact:true});
  const button = name=>page.getByRole("button",{name,exact:true});
  const submit = dialog.getByRole("button",{name:"Compare groups",exact:true});
  const alert = dock.getByRole("alert");
  async function loaded(target) {
    await target.or(alert).first().waitFor();
    assert.equal(await alert.count(),0,await dock.innerText());
  }
  async function choices(label) {
    const select = field(label);
    await select.locator('option[value="'+probe+'"]').waitFor({state:"attached"});
    const options = await select.evaluate(el=>Object.fromEntries(Array.from(el.options,o=>
      [o.value,{label:o.label,group:o.parentElement.label}])));
    const expected = [[probe,"Probes",/\bProbe\b/],[roi,"Regions of interest",/ROI.*15\.8\s*ha\b/],
      [municipality,"Municipalities",/Municipality.*\d\s*km²/]];
    for (const [id,group,type] of expected) {
      assert.equal(options[id]?.group,group,label+" separates saved locations and municipalities");
      assert.ok(options[id].label.includes(name),label+" retains location name");
      assert.match(options[id].label,type);
    }
  }
  async function capture(label) {
    const content = dock.locator(".eco-content");
    await content.evaluate(el=>{el.scrollTop=0;});
    await dock.screenshot({path:"test-results/location-"+label+".png"});
    assert.ok(await content.evaluate(el=>el.scrollWidth<=el.clientWidth+1),label+" fits without sideways scrolling");
  }

  await page.goto(home+"/?area=andarax");
  await button("Open analysis").click();
  await button("Totals").click();
  const history = dock.locator(".history-readout");
  await loaded(history);
  await choices("Analyze location");
  await button("Compare groups").click();
  await choices("Study location");
  await dialog.getByRole("button",{name:"Locations",exact:true}).click();
  await choices("Location A");
  await choices("Location B");
  await field("Location A").selectOption(roi);
  await field("Location B").selectOption(municipality);
  assert.deepEqual(await dialog.locator(".location-badge svg").evaluateAll(icons=>
    icons.map(icon=>icon.parentElement.dataset.kind)),["ROI","Municipality"]);
  await dialog.screenshot({path:"test-results/location-editor.png"});
  await submit.click();
  await loaded(history);
  assert.match(comparisons.at(-1)[0].geometry.type,/Polygon$/);
  assert.deepEqual(comparisons.at(-1)[1].municipalities,[code]);
  assert.equal(comparisons.at(-1)[1].geometry,undefined);
  for (const legend of [history,dock.locator(".cmp-strip"),dock.locator(".cmp-evidence")]) {
    const label = await legend.innerText();
    assert.match(label,/\bROI\b/i);
    assert.match(label,/\bMunicipality\b/i);
  }
  await capture("history");
  assert.match(await dock.locator(".cmp-evidence").innerText(),/Area average/);

  await button("Edit groups").click();
  await field("Location B").selectOption(probe);
  await dialog.screenshot({path:"test-results/location-probe-editor.png"});
  await submit.click();
  await loaded(history.filter({hasText:/\bProbe\b/i}));
  assert.match(await history.innerText(),/\bROI\b/i);
  assert.equal(comparisons.at(-1)[1].geometry.type,"Point");
  assert.match(await dock.locator(".cmp-evidence").innerText(),/1 rain cell · Value at probe/);
  assert.deepEqual(await dock.locator(".cmp-strip .location-badge").evaluateAll(badges=>
    badges.map(b=>b.dataset.kind)),["ROI","Probe"]);
  await page.setViewportSize({width:1060,height:800});
  await capture("compact");
  await field("Chart metric").selectOption("Rainfall events");
  const legend = dock.locator(".event-group-key");
  await loaded(legend);
  assert.match(await legend.innerText(),/\bROI\b/i);
  assert.match(await legend.innerText(),/\bProbe\b/i);
  const eventGroup = field("Group for rainfall events");
  assert.match(await eventGroup.locator('option[value="north"]').innerText(),/\bROI\b/i);
  assert.match(await eventGroup.locator('option[value="south"]').innerText(),/\bProbe\b/i);
  await capture("events");
  await field("Chart metric").selectOption("Rainfall");
  await button("End comparison").click();
  await field("Analyze location").selectOption(probe);
  await loaded(history.locator(".history-location"));
  assert.match(await history.innerText(),/\bProbe\b/i);
  await capture("single-probe");
  assert.deepEqual(errors,[]);
  console.log("Distinct same-named locations passed in selectors, chart legends, rainfall events and narrow layout.");
} finally {
  server.kill();
  await browser?.close();
}
