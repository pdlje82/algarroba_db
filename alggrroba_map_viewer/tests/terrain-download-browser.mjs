// Run after npm run build with Andarax prepared. Simulate all account,
// download and GIS requests in memory, without accessing CNIG or saving data.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {chromium} from "playwright";

const python = process.env.MAP_VIEWER_PYTHON || (process.platform === "win32" ? "../.venv/Scripts/python.exe" : "python");
const args = process.env.MAP_VIEWER_DATA_DIR ? ["--data-dir",process.env.MAP_VIEWER_DATA_DIR] : [];
const fixture = [
  "import archive,sqlite3",
  "archive.readonly=lambda path: sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)",
  "archive.preparation_active=lambda *a, **kw: False",
  "import server,fog",
  "fog.status=lambda root: None",
  "server.Handler.do_POST=lambda s:s.send_error(405)",
  "server.main()",
].join("; ");
const host = spawn(python,["-B","-c",fixture,"--port","0",...args],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
let browser;
try {
  const [ready] = await once(host.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const origin = String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(origin);
  browser = await chromium.launch({channel:process.env.MAP_VIEWER_BROWSER || "msedge",headless:true,
    args:["--disable-crash-reporter","--disable-crashpad"]});
  const page = await browser.newPage({viewport:{width:1440,height:940},serviceWorkers:"block"});
  page.setDefaultTimeout(20000);
  const errors = [], starts = [], cancellations = [], actions = [];
  page.on("pageerror",error=>errors.push(error.message));
  const region = "qa-terrain", name = "Test ridge";
  const corners = [[-2.59,36.98],[-2.58,36.98],[-2.58,36.97],[-2.59,36.97]];
  const feature = {type:"Feature",id:region,properties:{name},
    geometry:{type:"Polygon",coordinates:[[...corners,corners[0]]]}};
  const sheets = [1,2].map(n=>"MDT50CM-ETRS89-H30-1044-7-"+n+"-COB3-V1.tif");
  const key = count=>String(count).repeat(24);
  let count=0, job={state:"failed",region,key:key(0),label:"Retrying CNIG 1/2 · "+sheets[0],
    error:"Could not complete the CNIG request. Check the portal and retry."};
  let account={available:true,state:"idle",connected:false};
  let finishLogin=false;
  const estimate = ()=>({region,name, key:key(count), cells:40000,covered:count*20000, margin:150,
    width:800,height:800,metres:.5,marginCells:600000,marginCovered:count*300000,
    index:true,missing:sheets.slice(count),sources:sheets.slice(0,count).map(name=>({name,year:2024})),
    catalogue:"https://centrodedescargas.cnig.es/CentroDescargas/modelo-digital-terreno-mdt50cm",
    downloadBytes:110e6*(2-count),maxBytes:30e6});
  await page.route("**/*",route=>{
    const req = route.request(), url = req.url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(origin+"/")) return route.abort();
    const path = new URL(url).pathname;
    const respond = json=>route.fulfill({json});
    if (req.method()==="GET") {
      if (path==="/api/map-notes") return respond({notes:{type:"FeatureCollection",features:[feature,
        {...feature,id:"valley",properties:{name:"Test valley"}}]}});
      if (path.startsWith("/api/eco/lidar/")) {
        assert.ok(path.startsWith("/api/eco/lidar/"+key(2)+"/"),"Open only the final, recomputed study");
        if (path.endsWith("report.json")) return respond({...estimate(),terms:[],weights:[],hits:[],corners,range:[10,90]});
        const bytes = /\/(flags|flow)\.bin$/.test(path) ? 1 : 4;
        return route.fulfill({contentType:"application/octet-stream",body:Buffer.alloc(800*800*bytes,1)});
      }
      return route.continue();
    }
    if (req.method()!=="POST" || !path.startsWith("/api/eco/")) return route.abort();
    const action = path.slice("/api/eco/".length), body = req.postDataJSON();
    if (!req.headers()["x-map-import-token"]) errors.push("Missing viewer token on "+action);
    if (action.startsWith("cnig-")) {
      assert.deepEqual(body,{},"The viewer never handles account credentials");
      if (action!=="cnig-status") actions.push(action);
      if (action==="cnig-connect") account.state="connecting";
      if (action==="cnig-cancel") account.state="idle";
      if (action==="cnig-disconnect") account.connected=false;
      if (action==="cnig-status" && account.state==="connecting" && finishLogin) {
        account={available:true,state:"idle",connected:true};
      }
      return respond(account);
    }
    if (action==="lidar-plan" && body.region==="valley") {
      return route.fulfill({status:400,json:{error:[
        "Choose a smaller polygon or split this region.",
        "The 0.5 m grid covers the bounding rectangle plus 150 m on each side.",
        "Grid 43,920,384 / 9,000,000 cells · 34,920,384 cells over (388.0%)",
        "Width (east–west) 3,364 / 2,048 m · 1,316 m over (64.3%)",
        "Height (north–south) 3,264 / 2,048 m · 1,216 m over (59.4%)",
        "Try sections under 1,200 m wide and high before margins.",
      ].join("\n")}});
    }
    if (action==="lidar-plan") return respond({plan:estimate(),job,ready:count===2,previous:[]});
    if (action==="lidar-start") {
      starts.push(body);
      job={state:"running",key:body.key,region,label:"Downloading terrain",step:0};
      return respond(job);
    }
    if (action==="lidar-cancel") {
      cancellations.push(body);
      count=1; // One sheet has finished. The original job key no longer matches the plan.
      job={...job,state:"cancelled",label:"Download cancelled"};
      return respond(job);
    }
    if (action==="lidar-status") {
      if (starts.length===2) job={...job,state:"failed",needsAuth:true,error:"Please sign in again."};
      if (starts.length===3) job={...job,state:"failed",needsAuth:false,
        error:"Opening the CNIG 0.5 m catalogue\nThe connection closed without a response (ERR_EMPTY_RESPONSE).\nWait a few minutes, then select Download & analyse.",
        transfer:{number:1,total:1,attempt:2,sheet:sheets[1],previousError:"CNIG reported a server error (HTTP 503)."}};
      if (starts.length===4) {
        count=2;
        job={...job,state:"complete",resultKey:key(count),step:7};
      }
      return respond(job);
    }
    if (action==="lidar-reviews") return respond({});
    return route.abort();
  });

  const button = (where,name)=>where.getByRole("button",{name,exact:true});
  const panel = page.getByRole("region",{name:"Map import",exact:true});
  const dock = page.locator(".eco-dock");
  const login = async where=>{
    await button(where,"Cancel sign-in").waitFor();
    finishLogin=true;
    await where.getByText("Session saved",{exact:true}).waitFor();
    finishLogin=false;
  };
  await page.goto(origin+"/?area=andarax");
  await button(page,"Map import").click();
  await button(panel,"Data providers").click();
  await button(panel,"Connect account").click();
  await button(panel,"Cancel sign-in").click();
  await button(panel,"Connect account").click();
  await login(panel);
  await button(panel,"Disconnect").click();
  await panel.getByText("Guest",{exact:true}).waitFor();
  await button(page,"Map import").click();

  await button(page,"Probes & Regions").click();
  await button(page,"Select region Test valley").click();
  await button(page.locator(".field-library"),"Open analysis").click();
  await dock.getByRole("button",{name:/^Landscape/}).click();
  await dock.getByRole("button",{name:/^Terrain .*0\.5 m/}).click();
  const download=button(dock,"Download & analyse");
  const place=dock.getByLabel("Local terrain region");
  const warning=dock.getByRole("alert").filter({hasText:"34,920,384 cells over"});
  await warning.waitFor();
  assert.equal(await warning.locator(".lidar-check").count(),3);
  assert.match(await warning.innerText(),/1,316 m over[\s\S]*1,216 m over[\s\S]*before margins/);
  assert.equal(await download.count(),0);
  for (const [width,height] of [[420,900],[1440,940]]) {
    await page.setViewportSize({width,height});
    assert.ok(await warning.evaluate(el=>el.scrollWidth<=el.clientWidth && el.scrollHeight<=el.clientHeight));
  }
  await place.selectOption(region);
  await dock.getByText("Est. 220 MB",{exact:true}).waitFor();
  const previous=dock.getByRole("alert").filter({hasText:"earlier attempt did not record the cause"});
  await previous.waitFor();
  assert.match(await previous.innerText(),/Sheet 1 of 2 · Retried once/);
  assert.ok((await previous.innerText()).includes(sheets[0]));
  assert.equal(await warning.count(),0);
  assert.equal(await button(dock,"Prepare available area").count(),0);
  assert.deepEqual(starts,[],"Planning never starts a download");
  await download.click();
  await button(page,"Probes & Regions").click();
  await button(page,"Select region Test valley").click();
  assert.equal(await place.inputValue(),region);
  assert.ok(await place.isDisabled());
  await button(dock,"Stop calculation").click();
  await dock.getByText("Download cancelled",{exact:true}).waitFor();
  await dock.getByText("Est. 110 MB",{exact:true}).waitFor();
  await button(dock,"Prepare available area").waitFor();
  assert.deepEqual(cancellations,[{key:key(0)}]);
  await download.click();
  await dock.getByText("Please sign in again.",{exact:true}).waitFor();
  await button(dock,"Reconnect").waitFor();
  assert.equal(await download.isDisabled(),true);
  await button(dock,"Reconnect").click();
  await login(dock);
  await download.click();
  const problem=dock.getByRole("alert").filter({hasText:"ERR_EMPTY_RESPONSE"});
  await problem.waitFor();
  assert.match(await problem.innerText(),/Opening the CNIG[\s\S]*Wait a few minutes[\s\S]*Sheet 1 of 1 · Retried once/);
  assert.ok((await problem.innerText()).includes(sheets[1]));
  await problem.getByText("First attempt",{exact:true}).click();
  assert.match(await problem.innerText(),/HTTP 503/);
  for (const [width,height] of [[420,900],[1440,940]]) {
    await page.setViewportSize({width,height});
    assert.ok(await problem.evaluate(el=>el.scrollWidth<=el.clientWidth && el.scrollHeight<=el.clientHeight));
  }
  assert.equal(await problem.getByRole("link").getAttribute("href"),estimate().catalogue);
  assert.equal(await download.isEnabled(),true,"Network errors do not require another login");
  await download.click();
  await button(dock,"Fit survey").waitFor();
  assert.equal(await place.inputValue(),region);
  await button(page,"Clear selected location").click();
  assert.equal(await place.inputValue(),region);
  assert.equal(await button(dock,"Link local terrain to toolbar selection").getAttribute("aria-pressed"),"false");
  await button(dock,"Survey").click();
  assert.match(await dock.innerText(),/100% surveyed/);
  assert.equal(await download.count(),0);
  assert.deepEqual(starts,[0,1,1,1].map(n=>({region,key:key(n),covered:n*20000,download:true})));
  assert.deepEqual(actions,["cnig-connect","cnig-cancel","cnig-connect","cnig-disconnect","cnig-connect"]);
  assert.deepEqual(errors,[]);
  console.log("CNIG account controls, empty cache, cancelled transfer, changed plan, authentication retry and final study passed.");
} finally {
  await browser?.close();
  host.kill();
}
