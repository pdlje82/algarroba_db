// Real saved grids, read-only viewer server, isolated browser. Inspect the
// renderer itself so a higher-resolution colour overlay cannot pass this test.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { coordinates } from "../src/lidar.js";
import { terrainSurveys } from "../src/terrain-elevation.js";

const python=process.env.MAP_VIEWER_PYTHON || (process.platform==="win32" ? "../.venv/Scripts/python.exe" : "python");
const readsOnly=["/api/eco/lidar-reviews","/api/eco/lidar-plan","/api/eco/pixels","/api/eco/surface"];
const fixture=["import server","post=server.Handler.do_POST",
  "server.Handler.do_POST=lambda s: post(s) if s.path in "+JSON.stringify(readsOnly)+" else s.send_error(405)",
  "server.main()"].join("; ");
const host=spawn(python,["-B","-c",fixture,
  "--port","0"],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
let browser;
try {
  const ready=await once(host.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const api=String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(api);
  const {runs}=await fetch(api+"/api/eco/analysis-results").then(r=>r.json());
  const surveys=terrainSurveys(runs).filter(row=>row.covered>50000);
  assert.ok(surveys.length,"Prepare a local terrain study first.");
  const home=api+"/";
  browser=await chromium.launch({channel:process.env.MAP_VIEWER_BROWSER || "msedge",headless:true});
  const page=await browser.newPage({viewport:{width:1360,height:840},serviceWorkers:"block"});
  const errors=[],reads=[];
  page.setDefaultTimeout(45000);
  page.on("pageerror",error=>{ errors.push(error.message); console.error(error); });
  let blocked="";
  await page.route("**/*",async route=>{
    const url=route.request().url();
    if (/^(blob:|data:)/.test(url)) return route.continue();
    if (!url.startsWith(home) || (route.request().method()==="POST" && !readsOnly.includes(new URL(url).pathname))) return route.abort();
    // Capture only the test page's MapLibre instance, without a debug API in the app.
    if (/\/assets\/index-[\w-]+\.js$/.test(url)) {
      const response=await route.fetch();
      const body=(await response.text()).replace(/([\w$]+)\.addSource\("terrain-dem",/,
        '(window.testMap=$1).addSource("terrain-dem",');
      assert.ok(body.includes("window.testMap="));
      return route.fulfill({response,body});
    }
    if (url.endsWith("/height.bin")) {
      reads.push(url);
      if (blocked && url.includes(blocked)) return route.fulfill({status:404});
    }
    return route.continue();
  });
  const button=name=>page.getByRole("button",{name,exact:true});
  const settle=async local=>{
    await page.waitForFunction(local=>{
      const m=window.testMap;
      return m?.getTerrain() && m.getSource("terrain-dem")?.serialize().tiles[0].startsWith("studyground:")===local &&
        m.areTilesLoaded() && !m.isMoving() && m.getCenterElevation()>0;
    },local,{timeout:20000}).catch(async error=>{
      console.error("Terrain readiness",await page.evaluate(()=>{
        const m=window.testMap;
        return {source:m?.getTerrain(),loaded:m?.areTilesLoaded(),moving:m?.isMoving(),zoom:m?.getZoom(),
          elevation:m?.getCenterElevation(),tile:m?.getSource("terrain-dem")?.serialize().tiles[0],
          alerts:[...document.querySelectorAll(".terrain-error,.viewer > .error,[role=alert]")].map(el=>el.textContent),
          pending:Object.keys(m?.style?.tileManagers || {}).filter(id=>!m.isSourceLoaded(id))};
      }));
      if (process.env.TERRAIN_PREVIEW) await page.screenshot({path:process.env.TERRAIN_PREVIEW});
      throw error;
    });
  };
  await page.goto(home+"?area=andarax");
  await button("3D").click();
  await settle(true);
  assert.equal(reads.length,0,"The regional overview must not read the local height grids.");
  await button("Terrain").click();
  const enhanced=button("Enhanced · 0.5 m"), regional=button("Regional · 5 m");
  assert.equal(await enhanced.getAttribute("aria-pressed"),"true");
  await page.getByRole("switch",{name:"Terrain shading"}).check();
  await button("Close terrain settings").click();
  const sample=points=>page.evaluate(points=>points.map(point=>window.testMap.queryTerrainElevation(point)),points);
  const camera=()=>page.evaluate(()=>[window.testMap.getZoom(),window.testMap.getPitch(),window.testMap.getBearing(),
    ...window.testMap.getCenter().toArray()]);
  let last;
  for (const row of surveys.slice(-2)) {
    const root=api+"/api/eco/lidar/"+row.key+"/";
    const info=await fetch(root+"report.json").then(r=>r.json());
    const grid=new Float32Array(await fetch(root+"height.bin").then(r=>r.arrayBuffer()));
    const hit=info.hits[Math.floor(info.hits.length/2)];
    assert.ok(hit,"Use a saved study with step candidates.");
    const points=[],heights=[];
    for (let r=-24;r<=24;r+=3) for (let c=-24;c<=24;c+=3) {
      const i=hit.i+r*info.width+c;
      if (Number.isFinite(grid[i])) {points.push(coordinates(info,i));heights.push(grid[i]);}
    }
    const centre=coordinates(info,hit.i);
    for (const zoom of [16,19]) {
      await page.evaluate(({center,zoom})=>{
        const m=window.testMap;
        m.jumpTo({center,zoom,pitch:40,bearing:12,elevation:m.queryTerrainElevation(center)});
      },{center:centre,zoom});
      await settle(true);
    }
    console.log("Close-up",await camera());
    assert.ok(reads.some(url=>url.includes(row.key)),row.name+" survey was never read.");
    const error=values=>values.reduce((sum,z,i)=>sum+Math.abs(z-heights[i]),0)/values.length;
    const fine=await sample(points);
    if (process.env.TERRAIN_PREVIEW) await page.screenshot({path:process.env.TERRAIN_PREVIEW.replace(".png","-"+row.key+".png")});
    await button("Terrain").click();
    await regional.click();
    await settle(false);
    const coarse=await sample(points);
    const view=await camera();
    console.log(row.name,points.length,"samples. Mean absolute error in metres", {enhanced:error(fine),regional:error(coarse)},view);
    assert.ok(view.every((v,i)=>Math.abs(v-[19,40,12,...centre][i])<1e-5),"Changing sources moved the camera.");
    assert.ok(error(fine)<.35 && error(fine)<error(coarse),"Enhanced heights should follow the raw 0.5 m survey.");
    last={row,points,coarse};
    if (row!==surveys.at(-1)) {
      await enhanced.click();
      await settle(true);
      await button("Close terrain settings").click();
    }
  }
  // Failed study reads must leave regional elevation intact and explain why.
  blocked=last.row.key;
  await enhanced.click();
  await page.locator(".terrain-panel").getByText(/Could not read the survey/).waitFor();
  await settle(true);
  const fallback=await sample(last.points);
  const diff=fallback.reduce((sum,v,i)=>sum+Math.abs(v-last.coarse[i]),0)/fallback.length;
  console.log("Regional fallback difference",diff);
  assert.ok(diff<.02,"Regional fallback must match the original grid at the same camera position.");
  await regional.click();
  await page.reload();
  await button("Terrain").click();
  assert.equal(await regional.getAttribute("aria-pressed"),"true");
  await button("Reset 3D terrain settings").click();
  assert.equal(await enhanced.getAttribute("aria-pressed"),"true");
  await button("2D").click();
  await page.waitForFunction(()=>!window.testMap.getTerrain());
  blocked="";
  // Open the actual survey viewer and fly straight to a step. Keep the
  // chosen magnification when a lower-resolution parent tile loads first.
  await page.goto(home+"?area=andarax&terrain="+last.row.key);
  await page.locator(".lidar-work").getByLabel("Local terrain map").waitFor();
  console.log("Opened study",last.row.name);
  await button("3D").click();
  await settle(true);
  console.log("Before step",await camera());
  await button("Next terrain step").click();
  await page.waitForFunction(()=>window.testMap.getZoom()>=18.99 && !window.testMap.isMoving(),null,{timeout:15000})
    .catch(async e=>{console.error("After step",await camera());throw e;});
  await settle(true);
  console.log("After step",await camera());
  assert.ok(Math.abs((await camera())[0]-19)<.01);
  await button("Terrain").click();
  const menu=page.locator(".terrain-panel");
  assert.ok(await menu.evaluate(el=>el.getBoundingClientRect().bottom<=el.closest(".viewer").getBoundingClientRect().bottom),
    "Keep the elevation settings in the available map pane while the local study is open.");
  if (process.env.TERRAIN_PREVIEW) await page.screenshot({path:process.env.TERRAIN_PREVIEW.replace(".png","-settings.png")});
  await page.getByRole("slider",{name:"Vertical exaggeration"}).fill("10");
  await page.waitForFunction(()=>window.testMap.getTerrain()?.exaggeration===10);
  await button("Reset 3D terrain settings").click();
  await settle(true);
  assert.equal(await page.evaluate(()=>window.testMap.getTerrain().exaggeration),1);
  console.log("Verified close-up navigation from Local terrain and the exaggeration control.");
  assert.deepEqual(errors,[]);
  await page.close();
} finally {
  try { await Promise.race([browser?.close(),sleep(6000,null,{ref:false})]); }
  finally { host.kill(); }
}
