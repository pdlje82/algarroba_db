// After npm run build, use a local survey with more than 100 candidates.
// The server accepts only reads, with no account, download, review or job writes.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {chromium} from "playwright";
import {rank} from "../src/lidar.js";

const python=process.env.MAP_VIEWER_PYTHON || (process.platform==="win32" ? "../.venv/Scripts/python.exe" : "python");
const reads=["lidar-reviews","lidar-plan","pixels","surface"].map(id=>"/api/eco/"+id);
const fixture=[
  "import server", "post=server.Handler.do_POST",
  "server.Handler.do_POST=lambda s: post(s) if s.path in "+JSON.stringify(reads)+" else s.send_error(405)",
  "server.main()",
].join("; ");
const host=spawn(python,["-B","-c",fixture,"--port","0"],{windowsHide:true,stdio:["ignore","pipe","inherit"]});
let browser;
try {
  const ready=await once(host.stdout,"data",{signal:AbortSignal.timeout(15000)});
  const home=String(ready).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(home);
  const inventory=await fetch(home+"/api/eco/analysis-results").then(r=>r.json());
  const row=inventory.runs.filter(r=>r.kind==="terrain" && (!process.env.TERRAIN_KEY || r.key===process.env.TERRAIN_KEY))
    .sort((a,b)=>b.covered-a.covered)[0];
  assert.ok(row);
  const info=await fetch(home+"/api/eco/lidar/"+row.key+"/report.json").then(r=>r.json());
  const weights=Object.fromEntries(info.terms.map((k,i)=>[k,info.weights[i]]));
  const all=rank(info,weights);
  let hits=all.filter(h=>h.score>=80);
  assert.ok(hits.length>100,"Use a saved study with over 100 steps at score 80.");
  browser=await chromium.launch({channel:process.env.MAP_VIEWER_BROWSER || "msedge",headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:940},serviceWorkers:"block"});
  page.setDefaultTimeout(30000);
  const errors=[],starts=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.route("**/*",route=>{
    const request=route.request(), url=new URL(request.url());
    if (/^(blob:|data:)/.test(url.protocol)) return route.continue();
    if (url.origin!==home) return route.abort();
    if (url.pathname.endsWith("/lidar-start")) starts.push(request.postDataJSON());
    if (request.method()==="POST" && !reads.includes(url.pathname)) return route.abort();
    return route.continue();
  });
  const dock=page.locator(".eco-dock"), viewer=dock.locator(".lidar-work");
  const button=name=>dock.getByRole("button",{name,exact:true});
  const path="/?area=andarax&terrain=";
  await page.goto(home+path+"000000000000000000000000");
  await dock.getByText(/This terrain study is unavailable/).waitFor();
  const link=dock.getByRole("link",{name:"Open terrain viewer for "+row.name+" in a new tab"});
  assert.equal(await link.getAttribute("href"),path.slice(1)+row.key);
  await page.goto(home+path+row.key);
  const range=viewer.getByLabel("Jump to candidate range");
  await range.waitFor();
  assert.equal(await viewer.getByLabel("Local terrain region").inputValue(),row.region);
  assert.equal(await viewer.getByLabel("Local terrain map").inputValue(),"relief");
  assert.equal(await viewer.getByRole("checkbox",{name:"Flow lines",exact:true}).isChecked(),true);
  const verify=async index=>{
    const hit=hits[index];
    await viewer.locator(".lidar-finding").getByText(new RegExp(hit.point[1].toFixed(6)+", "+hit.point[0].toFixed(6))).waitFor();
    assert.equal(await viewer.locator(".lidar-pager [role=status]").innerText(),
      (index+1).toLocaleString("en-GB")+" of "+hits.length.toLocaleString("en-GB"));
    assert.equal(await range.inputValue(),String(Math.floor(index/100)*100));
  };
  await button("Next terrain step").click();
  await verify(0);
  assert.ok(await button("Previous terrain step").isDisabled());
  await range.selectOption("100");
  await verify(100);
  await button("Previous terrain step").click();
  await verify(99);
  await button("Next terrain step").click();
  await verify(100);
  await viewer.getByLabel("Profile direction").selectOption("cross");
  await viewer.getByRole("img",{name:"Unfilled terrain elevation profile in metres"}).waitFor();
  if (process.env.TERRAIN_PREVIEW) await page.screenshot({path:process.env.TERRAIN_PREVIEW});
  await range.selectOption(String(Math.floor((hits.length-1)/100)*100));
  await viewer.locator(".lidar-list button").last().click();
  await verify(hits.length-1);
  assert.ok(await button("Next terrain step").isDisabled());
  const last=hits.at(-1), initialCount=hits.length;
  await viewer.getByLabel("Minimum candidate score").press("Home");
  hits=all;
  await verify(initialCount-1);
  await button("Scoring").click();
  await viewer.locator(".lidar-weights input").first().press("Home");
  await button("Candidates").click();
  hits=rank(info,{...weights,[info.terms[0]]:0});
  await verify(hits.findIndex(h=>h.i===last.i));
  await button("Scoring").click();
  await button("Reset weights").click();
  await button("Candidates").click();
  hits=all;
  await verify(initialCount-1);
  await range.selectOption(String(Math.floor((hits.length-1)/100)*100));
  await viewer.locator(".lidar-list button").last().click();
  await verify(hits.length-1);
  await page.setViewportSize({width:420,height:900});
  assert.ok(await viewer.locator(".lidar-pager").evaluate(el=>el.scrollWidth<=el.clientWidth));
  assert.deepEqual(starts,[]);
  assert.deepEqual(errors,[]);
  console.log("Terrain link, exact study, profile, navigation and rescoring passed for",row.key,initialCount,"default,",hits.length,"total");
} finally {
  await browser?.close();
  host.kill();
}
