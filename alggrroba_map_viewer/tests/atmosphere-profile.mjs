// Exercise the real drawer and charts with isolated synthetic values. No viewer or map archive needed.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { chromium } from "playwright";

const fixture = `
import React from "react";
import {createRoot} from "react-dom/client";
import "./src/style.css";
import "./src/viewer-theme.css";
import "./src/eco.css";
import { AtmosphereProfile } from "./src/atmosphere-profile.jsx";
const slots = [null,null];
const options = {
  layer:{title:"Temperature",unit:"°C",frames:[{asset:"first"},{asset:"sample"}],atmosphere:{
    field:"temp", settings:{first:"2022-01-01",last:"2022-12-31",level:2,aggregation:"mean",threshold:30},
    status:{ready:true,first:"2022-01-01",last:"2022-12-31",revision:"test"}
  }},
  probes:[{probeId:"p",name:"Ridge",lon:-2.1,lat:36.7}],
  regions:[{id:"r",properties:{name:"Garden"},geometry:{type:"Polygon"}}],
  municipalities:[{id:"m",name:"Instinción"}],region:"",token:"fixture",asset:"sample",
  frameLabel:"June 2022",frameDate:"2022-06-01"
};
function Fixture() {
  const [points,setPoints] = React.useState(slots);
  const [activeSlot,setActiveSlot] = React.useState(0);
  return <div className="eco-workspace" style={{display:"block",padding:0,width:"100%"}}>
    <div className="eco-dock" data-tool="atmosphere"><div className="eco-content">
      <AtmosphereProfile options={{...options,points,setPoints,activeSlot,setActiveSlot}}/>
    </div></div>
  </div>;
}
window.payloads = [];
window.fetch = async (path,{body}) => {
  if (path !== "/api/eco/atmosphere-profile") throw Error("Unexpected request");
  const {site,view,threshold} = JSON.parse(body);
  window.payloads.push(JSON.parse(body));
  if (window.failOnce) {
    window.failOnce = false;
    return Response.json({error:"No cells at this elevation."},{status:400});
  }
  const vertical = [2,15,50,100,200,300,500].map(height=>({
    height,temp:18-height/100,humidity:85+height/100,liquid:height===2 ? null : height/10000
  }));
  const summary = {mean:13,min:2,max:26,validHours:300,exceedance:threshold>25?0:40};
  const series = Array.from({length:12},(_,i)=>({date:"2022-"+String(i+1).padStart(2,"0"), ...summary,mean:10+i}));
  return Response.json({cells:site.all?100:1,elevation:850,first:"2022-01-01",last:"2022-12-31",
    vertical:view==="vertical"?vertical:[],summary:view==="vertical"?null:summary,
    series:view==="vertical"?[]:series,ecology:view!=="ecology"?[]:series.map(m=>({date:m.date,ndvi:.3,rain:0,
      ndmi:site.roiId ? .1 : null,coverage:site.roiId ? {ndmi:43,rain:98} : undefined}))});
};
createRoot(document.getElementById("root")).render(<Fixture/>);`;
const bundle = await build({stdin:{contents:fixture,loader:"jsx",resolveDir:process.cwd()},
  write:false,bundle:true,outfile:"profile.js",define:{"process.env.NODE_ENV":'"production"'}});
const browser = await chromium.launch({channel:"msedge",headless:true});
try {
  const page = await browser.newPage({viewport:{width:1380,height:900}});
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*",route=>route.abort());
  await page.setContent('<div id="root"></div>');
  for (const f of bundle.outputFiles) {
    if (f.path.endsWith(".css")) await page.addStyleTag({content:f.text});
    if (f.path.endsWith(".js")) await page.addScriptTag({content:f.text});
  }
  const choose = (label,value)=>page.getByLabel(label,{exact:true}).selectOption(value);
  const button = name=>page.getByRole("button",{name,exact:true}).click();
  const next = predicate=>page.waitForFunction(predicate);
  const fit = async () => assert.equal(await page.locator(".eco-content").evaluate(el=>el.scrollWidth<=el.clientWidth+1),true);
  await page.locator(".ap-line").first().waitFor();
  await fit();
  await choose("Vertical profile variable","liquid");
  await choose("Atmosphere location B","town-m");
  await choose("Slope direction B","S");
  await next(()=>window.payloads.some(p=>p.asset==="sample" && p.site.municipality==="m" && p.filters.aspect==="S"));
  await button("Time series");
  await choose("Atmospheric time interval","hour");
  await next(()=>window.payloads.some(p=>p.asset==="first" && p.interval==="hour" && p.first==="2022-06-01" && p.last==="2022-07-01"));
  await page.getByLabel("Atmospheric threshold").fill("20");
  await next(()=>window.payloads.some(p=>p.threshold===20));
  await choose("Atmosphere location A","probe-p");
  await choose("Atmosphere location B","roi-r");
  await button("Ecology");
  await page.getByRole("alert").filter({hasText:"without terrain filters"}).waitFor();
  await choose("Slope direction B","all");
  await next(()=>window.payloads.some(p=>p.view==="ecology" && p.site.roiId==="r" && p.interval==="month"));
  await page.locator(".ap-plot svg").nth(1).waitFor();
  await choose("Ecological comparison","ndmi");
  await page.getByText("A · No data", {exact:true}).waitFor();
  await page.getByText("B · 0.1 NDMI · 43% area", {exact:true}).waitFor();
  await page.getByText("A · 0/12 full months with both readings",{exact:true}).waitFor();
  await choose("Ecological comparison","rain");
  await page.getByText("A · 0 mm", {exact:true}).waitFor();
  await page.getByText("B · 0 mm · 98% area", {exact:true}).waitFor();
  await fit();
  await page.setViewportSize({width:375,height:812});
  await fit();
  await button("Heights");
  await choose("Atmosphere location B","");
  await page.locator(".ap-line").first().waitFor();
  await page.evaluate(()=>{window.failOnce=true;});
  await choose("Atmosphere location A","all");
  await page.getByRole("alert").filter({hasText:"No cells"}).waitFor();
  await button("Retry");
  await page.locator(".ap-line").first().waitFor();
  await fit();
  assert.deepEqual(errors,[]);
  console.log("Atmosphere profile checks passed.");
} finally {
  await browser.close();
}
