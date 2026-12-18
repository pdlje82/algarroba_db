// Run from the viewer folder. This browser fixture never opens the archive or contacts providers.
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { createServer } from "vite";

let html;
const server = await createServer({ logLevel:"error", server:{host:"127.0.0.1",hmr:false},
  plugins:[{name:"fog-local-test",configureServer(dev) {
    dev.middlewares.use((req,res,next)=>{
      if(req.url!=="/") return next();
      res.setHeader("Content-Type","text/html");
      res.end(html);
    });
  }}]});
let browser;
try {
  await server.listen();
  const home=server.resolvedUrls.local[0];
  html=await server.transformIndexHtml("/index.html", `<!doctype html>
    <div class="eco-workspace"><div class="eco-dock" data-tool="fogLocal"><div id="root" class="eco-content"></div></div></div>
    <script type="module">
    import React, {useState} from "react";
    import {createRoot} from "react-dom/client";
    import "./src/style.css";
    import "./src/eco.css";
    import "./src/field-layout.css";
    import {LocalFog} from "./src/fog-local.jsx";
    function Test(){
      const [setup,setSetup]=useState(true);
      const [scales,setScales]=useState({});
      const frame={periodStart:"2021-02-01",hour:0,asset:"fog-h2-test-fff-26-800-1200"};
      return React.createElement(LocalFog,{setup,setSetup,token:"fixture",mechanism:"all",frame,
        scales,setScale:(_,type,value)=>setScales(prev=>({...prev,[type]:value})),
        regions:[{id:"a",properties:{name:"Garden"},geometry:{type:"Polygon"}}]});
    }
    createRoot(document.querySelector("#root")).render(React.createElement(Test));
    </script>`);
  browser=await chromium.launch({channel:"msedge",headless:true});
  const page=await browser.newPage({viewport:{width:1280,height:800}});
  const errors=[], starts=[];
  page.on("pageerror",error=>errors.push(error.message));
  page.setDefaultTimeout(7500);
  const available={first:"2021-01-01T00",last:"2021-02-28T23",months:2,total:60};
  let job={state:"idle"}, saved=[];
  await page.route("**/*",route=>{
    const req=route.request();
    if(!req.url().startsWith(home)) return route.abort();
    const path=new URL(req.url()).pathname;
    if(path.endsWith(".png")) return route.fulfill({contentType:"image/svg+xml",
      body:'<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><rect width="50" height="50" fill="#58ebd1"/></svg>'});
    if(!path.startsWith("/api/eco/fog-local-")) return route.continue();
    assert.equal(req.headers()["x-map-import-token"],"fixture");
    const body=req.postDataJSON();
    const hours=body.mode==="all"?1416:1;
    const key=body.mode ? body.mode+"-"+body.metres : body.key;
    if(path.endsWith("-start")){
      starts.push(body);
      job={state:"running",key,total:hours,done:0,stage:"Checking terrain"};
    }
    if(path.endsWith("-status") && job.state==="running" && key===job.key && key!=="range-5") {
      const row=starts.at(-1), n=job.total;
      const stats={hits:Array.from({length:n},(_,i)=>i%5),valid:Array(n).fill(5),frequency:40,coverage:100,extrapolated:0,scale:[2,8]};
      saved.unshift({...row,hours:n,cells:5,name:"Garden",...(n>1?available:{}),terrain:{width:5,height:1,source:"Terrain"},
        series:{all:stats,radiation:stats,orographic:stats,advection:stats}});
      job={state:"complete",key};
    }
    if(path.endsWith("-cancel")) job={state:"cancelled",key,stage:"Stopped."};
    return route.fulfill({json:{available,job,key,estimate:{hours,areaM2:120000,cells:body.metres===5?4800:133},
      results:saved.map(({series,terrain,...s})=>s),result:saved.find(s=>s.key===key)}});
  });
  const button = name=>page.getByRole("button",{name,exact:true});
  const dialog=page.getByRole("dialog",{name:"Local fog setup"});
  const fits = async target=>assert.ok(await target.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.goto(home);
  await dialog.waitFor();
  assert.equal(await dialog.getByLabel("Event date UTC").inputValue(),"2021-01-31");
  assert.equal(await dialog.getByLabel("Event hour UTC").inputValue(),"23");
  await button("5 m").click();
  await fits(page.locator(".lf-scroll"));
  if(process.env.LOCAL_PREVIEW) await dialog.screenshot({path:process.env.LOCAL_PREVIEW+"setup.png"});
  await button("Run analysis").click();
  await page.locator(".lf-raster img").waitFor();
  assert.equal(starts[0].metres,5);
  assert.equal(starts[0].first,starts[0].last);
  await button("Try 30 m").click();
  await button("All available").click();
  await button("Run analysis").click();
  await page.locator(".ft-plot").waitFor();
  assert.equal(starts[1].mode,"all");
  assert.equal(starts[1].metres,30);
  assert.equal(await page.locator(".ft-bar").count(),59);
  await page.getByLabel("Local fog chart interval").selectOption("clock");
  assert.equal(await page.locator(".ft-bar").count(),24);
  const localScale=button("Local scale");
  assert.equal(await localScale.getAttribute("aria-pressed"),"false");
  await localScale.click();
  assert.ok((await page.locator(".lf-raster img").getAttribute("src")).endsWith("all-detail.png"));
  assert.match(await page.locator(".lf-map-key").textContent(),/2%8%/);
  await button("0–100%").click();
  assert.ok((await page.locator(".lf-raster img").getAttribute("src")).endsWith("all.png"));
  await button("Zoom in on local fog map").click();
  assert.equal(await button("Fit local fog map").textContent(),"2×");
  await fits(page.locator(".lf-panel"));
  if(process.env.LOCAL_PREVIEW) await page.locator(".lf-panel").screenshot({path:process.env.LOCAL_PREVIEW+"done.png"});
  await page.setViewportSize({width:370,height:780});
  await fits(page.locator(".lf-panel"));
  await button("New analysis").click();
  await button("5 m").click();
  await button("Date range").click();
  await fits(page.locator(".lf-scroll"));
  await button("Run analysis").click();
  await button("Stop run").click();
  await page.getByText("Stopped.",{exact:true}).waitFor();
  await page.getByLabel("Saved local fog results").selectOption("hour-5");
  await page.locator(".lf-interpret").waitFor();
  assert.equal(starts.length,3);
  assert.deepEqual(errors,[]);
  console.log("Local fog passed hourly timing, batch, 30 and 5 m, Madrid hours, cancellation, reopening and both layouts.");
} finally {
  await browser?.close();
  await server.close();
}
