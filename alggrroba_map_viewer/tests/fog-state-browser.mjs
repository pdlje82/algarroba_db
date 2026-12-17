// Run from the viewer folder. Simulate note edits and a failed status request
// without touching the map archive or contacting a weather provider.
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { createServer } from "vite";

// Synthetic winter days use Madrid UTC+1 throughout. The first local
// midnight predates the archive. Keep a missing hour in every cycle.
function timelineData({first,last,site}) {
  const hour = date => (Date.parse(date)-Date.UTC(2021,0,1))/3600000;
  const start = Math.max(0,hour(first)-1);
  const utc = Array.from({length:hour(last)+23-start},(_,i)=>start+i);
  const cells = site.all ? 10 : site.roiId ? 5 : 1;
  const local = utc.map(t=>t+1);
  const valid = local.map(t=>t%24===12 ? 0 : cells);
  const hits = local.map((t,i)=>t%24 < 6 ? valid[i] : 0);
  return {first,last,resolution:490,cells,note:"",utc,local,valid,hits};
}

async function checkTimeline(page,requests) {
  const a = page.getByLabel("Fog timeline location A",{exact:true});
  const b = page.getByLabel("Fog timeline location B",{exact:true});
  const grouping = page.getByLabel("Fog time grouping",{exact:true});
  const season = page.getByLabel("Fog season",{exact:true});
  const measure = page.getByLabel("Fog measure",{exact:true});
  const plot = page.locator(".ft-plot svg").first();
  await plot.waitFor();
  assert.ok(await page.getByRole("button",{name:"Fog timeline",exact:true}).isVisible());
  assert.equal(await a.inputValue(),"all");
  assert.equal(await b.inputValue(),"");
  assert.ok(requests.some(r=>r.site.all && r.region==="" && r.type==="all" &&
    r.first==="2021-01-01" && r.last==="2021-02-28"));
  const initialReads = requests.length;
  for (const [step,bars,missing] of [["day",31,0],["hour",22,2],["season",1,0],["clock",23,1],["month",2,0]]) {
    await grouping.selectOption(step);
    await plot.waitFor();
    assert.equal(await grouping.inputValue(),step);
    assert.equal(await plot.locator(".ft-bar").count(),bars);
    assert.equal(await plot.locator(".ft-missing").count(),missing);
  }
  await season.selectOption("summer");
  await page.getByText("No summer dates in this window.",{exact:false}).waitFor();
  await season.selectOption("winter");
  for (const value of ["hours","widespread","frequency"]) {
    await measure.selectOption(value);
    await plot.waitFor();
    assert.equal(await measure.inputValue(),value);
  }
  await season.selectOption("all");
  await page.getByLabel("Fog chart start",{exact:true}).fill("2021-02-01");
  assert.equal(await plot.locator(".ft-bar").count(),1);
  await page.getByRole("button",{name:"Map dates",exact:true}).click();
  assert.equal(await plot.locator(".ft-bar").count(),2);
  assert.equal(requests.length,initialReads,"Grouping, seasons and measures reuse the hourly data");
  const selectSite = async (control,value,match) => {
    const [response] = await Promise.all([
      page.waitForResponse(r=>r.url().endsWith("/api/eco/fog-timeline") && match(r.request().postDataJSON().site)),
      control.selectOption(value),
    ]);
    assert.ok(response.ok());
    assert.equal(await control.inputValue(),value);
    await plot.waitFor();
  };
  await selectSite(a,"probe-p",site=>site.lon===-2.51 && site.lat===37);
  await selectSite(b,"roi-other",site=>site.roiId==="other");
  await page.locator('.ft-values [data-slot="1"]').waitFor();
  assert.equal(await plot.locator(".ft-bar").count(),4);
  const desktop = page.viewportSize();
  await page.setViewportSize({width:370,height:740});
  await plot.waitFor();
  await page.waitForFunction(()=>{
    const box = document.querySelector(".ft-plot svg")?.getBoundingClientRect();
    return box?.width > 0 && box.right <= innerWidth+1;
  },null,{timeout:3000});
  assert.ok(await b.isVisible());
  await page.setViewportSize(desktop);
  await b.selectOption("");
  await a.selectOption("all");
  await page.getByRole("button",{name:"Site comparison",exact:true}).click();
}

let html, browser;
const fixture = {
  name: "fog-state-test",
  configureServer(dev) {
    dev.middlewares.use((request, response, next) => {
      if (request.url !== "/") return next();
      response.setHeader("Content-Type", "text/html");
      response.end(html);
    });
  },
};
const server = await createServer({ plugins:[fixture], server:{host:"127.0.0.1",hmr:false}, logLevel:"error" });
try {
  await server.listen();
  const home = server.resolvedUrls.local[0];
  html = await server.transformIndexHtml("/index.html", `<!doctype html><div id="root"></div>
    <script type="module">
    import React, { createElement as h, useState } from "react";
    import { createRoot } from "react-dom/client";
    import { MapImports } from "./src/map-imports.jsx";
    import { useFog, FogTools } from "./src/fog-tools.jsx";
    import { FogProfile } from "./src/fog-profile.jsx";
    import { canProfile, fogLocations, fogProbes, withFog } from "./src/fog.js";
    import "./src/rain.css";
    import { initialAtmosphere, withAtmosphere } from "./src/atmosphere.js";
    import { AtmosphereTools, AtmosphereGuide } from "./src/atmosphere-tools.jsx";
    function WeatherDemo() {
      const [settings,change] = useState(initialAtmosphere);
      const [explorer,publish] = useState(null);
      const [field,select] = useState("temp");
      window.showField = select;
      const regions = [{id:"other",properties:{name:"Other"}}];
      const layer = withAtmosphere([],{explorer},settings).find(item=>item.atmosphere.field===field);
      return h("div",null,
        h(AtmosphereTools,{layer,settings,change:next=>{
          if (next.region !== settings.region) publish(null);
          change(next);
        },regions,publish,profile:()=>{window.profile=true;}}),
        h("output",null,layer.frames[0].asset), h("div",{id:"dates"},layer.frames.map(f=>f.label).join(",")),
        h(AtmosphereGuide,{item:layer}));
    }
    function Demo(){
      const [x,move] = useState(-2.51);
      const [y,redraw] = useState(37);
      const [sites,setPoints] = useState([null,null]);
      const [activeSlot,setActiveSlot] = useState(0);
      const probes = fogProbes(x ? [{id:"p",properties:{name:"Tree"},geometry:{type:"Point",coordinates:[x,37]}}] : []);
      const regions = ["r","other"].map(id=>({id,properties:{name:id},geometry:{type:"Polygon",
        coordinates:[[[-2.6,y],[-2.5,y],[-2.5,36.9],[-2.6,y]]]}}));
      const {settings,update,data,publish} = useFog({fog:{ready:true,revision:"legacy"}},regions);
      const [layer] = withFog([],data,settings);
      window.edit = {move,redraw};
      return h("div",null,
        h("output",null,layer.frames[0].asset), h("div",{id:"dates"},layer.frames.map(f=>f.label).join(",")),
        h(FogTools,{settings,update,publish,regions,layer}),
        canProfile(layer.fog) && h(FogProfile,{...layer.fog.view,token:"fixture",regions,probes,setPoints,
          points:fogLocations(sites,probes),mechanism:"all",activeSlot,setActiveSlot,revision:layer.fog.status.revision}));
    }
    createRoot(document.querySelector("#root")).render(
      h(MapImports.Provider,{value:{status:{token:"fixture"}}},h(location.hash==="#atmosphere" ? WeatherDemo : Demo)));
    </script>`);
  browser = await chromium.launch({channel:"msedge",headless:true});
  const page = await browser.newPage({serviceWorkers:"block"});
  const errors = [], reads = [], timelines = [];
  let regionChecks = 0, overviewChecks = 0;
  const dates = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*",route => {
    const req = route.request();
    if (!req.url().startsWith(home)) return route.abort();
    if (req.url() === home + "api/eco/fog-plan") {
      const body = req.postDataJSON();
      if (!body.region || body.region === "other") {
        const jan = !!body.region || ++overviewChecks === 1;
        const scope = "0123456789abcdef";
        const history = {ready:true,partial:true,first:"2021-01-01",last:jan?"2021-01-31":"2021-02-28",
          months:jan?1:2,revision:jan?"000000000001":"000000000002"};
        const job = {state:!body.region && jan ? "running":"cancelled",kind:"history",scope};
        return route.fulfill({json:{scope,history,cerra:{ready:false,done:history.months,total:60},job}});
      }
      if (++regionChecks > 1)
        return route.fulfill({status:503,json:{error:"Could not check the redrawn region."}});
      return route.fulfill({json:{scope:"0123456789abcdef",history:{ready:true,revision:"0123456789ab"},
        cerra:{ready:true},job:{state:"idle"}}});
    }
    if (req.url() === home + "api/eco/fog-timeline") {
      const body = req.postDataJSON();
      timelines.push(body);
      return route.fulfill({json:timelineData(body)});
    }
    if (req.url() === home + "api/eco/fog-profile") {
      const {lon,first,last} = req.postDataJSON();
      dates.push([first,last]);
      reads.push(lon);
      return route.fulfill({status:400,json:{error:"Test reading at " + lon}});
    }
    return req.method() === "GET" ? route.continue() : route.abort();
  });
  await page.goto(home);
  await page.getByText("Partial · Jan 2021",{exact:true}).waitFor();
  assert.equal(await page.locator("#dates").innerText(),"January 2021");
  assert.equal(await page.getByLabel("Fog perspective").inputValue(),"history");
  assert.equal(await page.getByLabel("Fog time step").inputValue(),"month");
  assert.equal(await page.getByLabel("Last fog year").locator("option").last().isDisabled(),true);
  await page.getByText("January 2021,February 2021",{exact:true}).waitFor();
  await page.getByLabel("Fog time step").selectOption("hour");
  assert.equal(await page.getByLabel("Historical Madrid day").getAttribute("max"),"2021-02-28");
  await page.getByLabel("Fog time step").selectOption("month");
  await page.locator(".fx-summary").click();
  assert.ok(await page.getByRole("button",{name:"Resume CERRA & calculate"}).isEnabled());
  await page.getByRole("button",{name:"Close fog data"}).click();
  await checkTimeline(page,timelines);
  const picker = page.getByLabel("Fog profile location A");
  await picker.selectOption("roi-other");
  await page.getByText("Test reading at undefined",{exact:false}).waitFor();
  assert.deepEqual(dates,[["2021-01-01","2021-01-31"]]);
  await picker.selectOption("");
  reads.length = 0;
  await page.getByLabel("Fog study region").selectOption("r");
  await page.locator("output").filter({hasText:"fog-h2-"}).waitFor();
  if (!await picker.count()) await page.getByRole("button",{name:"Site comparison",exact:true}).click();
  await picker.selectOption("probe-p");
  await page.getByText("Test reading at -2.51",{exact:false}).waitFor();
  await page.evaluate(() => window.edit.move(-2.52));
  await page.getByText("Test reading at -2.52",{exact:false}).waitFor();
  assert.equal(await picker.inputValue(),"probe-p");
  await page.evaluate(() => window.edit.move(null));
  await page.getByText("Test reading at -2.52",{exact:false}).waitFor({state:"hidden"});
  assert.equal(await picker.inputValue(),"");
  assert.deepEqual(reads,[-2.51,-2.52]);
  await page.evaluate(() => window.edit.redraw(37.02));
  await page.getByText("Could not check the redrawn region.",{exact:false}).waitFor();
  assert.equal(await page.locator("output").textContent(),"fog-empty");
  assert.equal(await picker.count(),0);
  await page.goto(home+"#atmosphere");
  await page.reload();
  await page.getByText("January 2021,February 2021",{exact:true}).waitFor();
  assert.equal(await page.getByLabel("Last atmosphere month").getAttribute("max"),"2021-02");
  await page.getByRole("button",{name:"Interpolated"}).click();
  await page.getByLabel("Height above model ground").selectOption("200");
  await page.getByLabel("Atmosphere statistic").selectOption("below");
  await page.getByLabel("Atmosphere threshold").fill("-3.5");
  await page.getByLabel("Atmosphere threshold").press("Enter");
  await page.locator("output").filter({hasText:"-temp-200-blend-below-m3.5-"}).waitFor();
  await page.getByLabel("Atmosphere time step").selectOption("hour");
  assert.equal(await page.getByLabel("Atmosphere Madrid day").getAttribute("max"),"2021-02-28");
  await page.getByLabel("Atmosphere perspective").selectOption("annual");
  await page.getByText("January,February",{exact:true}).waitFor();
  await page.getByLabel("Atmosphere perspective").selectOption("daily");
  assert.ok(await page.getByLabel("Daily cycle month").locator('[value="3"]').isDisabled());
  await page.evaluate(()=>window.showField("vpd"));
  await page.locator("output").filter({hasText:"-vpd-2-terrain-below-1.5-"}).waitFor();
  await page.getByLabel("Atmosphere study region").selectOption("other");
  await page.locator("output").filter({hasText:"-20210101-20210131-"}).waitFor();
  assert.ok(await page.getByRole("button",{name:"Resume CERRA & calculate"}).isEnabled());
  await page.getByRole("button",{name:"Close atmosphere data"}).click();
  await page.getByRole("button",{name:"Profile"}).click();
  assert.ok(await page.evaluate(()=>window.profile));
  await page.setViewportSize({width:370,height:740});
  await page.locator(".atm-expand").click();
  assert.ok(await page.getByLabel("Atmosphere statistic").isVisible());
  assert.ok(await page.locator(".atmosphere-tools").evaluate(el=>el.scrollWidth <= el.clientWidth));
  assert.deepEqual(errors,[]);
  console.log("Verified progressive CERRA, fog timeline, bounded profiles, probe edits, region redraws and desktop and mobile atmosphere controls.");
} finally {
  await browser?.close();
  await server.close();
}
