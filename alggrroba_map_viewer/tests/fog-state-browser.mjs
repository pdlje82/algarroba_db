// Run from the viewer folder. Simulate note edits and a failed status request
// without touching the map archive or contacting a weather provider.
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { createServer } from "vite";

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
    function Demo(){
      const [x,move] = useState(-2.51);
      const [y,redraw] = useState(37);
      const [sites,setPoints] = useState([null,null]);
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
          points:fogLocations(sites,probes),mechanism:"all",activeSlot:0, revision:layer.fog.status.revision}));
    }
    createRoot(document.querySelector("#root")).render(
      h(MapImports.Provider,{value:{status:{token:"fixture"}}},h(Demo)));
    </script>`);
  browser = await chromium.launch({channel:"msedge",headless:true});
  const page = await browser.newPage({serviceWorkers:"block"});
  const errors = [], reads = [];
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
  const picker = page.getByLabel("Fog profile location A");
  await picker.selectOption("roi-other");
  await page.getByText("Test reading at undefined",{exact:false}).waitFor();
  assert.deepEqual(dates,[["2021-01-01","2021-01-31"]]);
  await picker.selectOption("");
  reads.length = 0;
  await page.getByLabel("Fog study region").selectOption("r");
  await page.locator("output").filter({hasText:"fog-h2-"}).waitFor();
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
  assert.deepEqual(errors,[]);
  console.log("Verified progressive CERRA, bounded profiles, probe edits and redraws during failed checks.");
} finally {
  await browser?.close();
  await server.close();
}
