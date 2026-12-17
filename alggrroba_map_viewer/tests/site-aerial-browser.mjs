// Run from the viewer folder with node tests/site-aerial-browser.mjs.
// No archive, API credentials or imagery service needed. All data are synthetic.
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { createServer } from "vite";

let html;
const fixture = {
  name: "site-photo-test",
  configureServer(dev) {
    dev.middlewares.use((request, response, next) => {
      if (request.url !== "/") return next();
      response.setHeader("Content-Type", "text/html");
      response.end(html);
    });
  },
};
const server = await createServer({ plugins: [fixture], server: { host: "127.0.0.1", hmr: false }, logLevel: "error" });
let browser;
try {
  await server.listen();
  const home = server.resolvedUrls.local[0];
  html = await server.transformIndexHtml("/index.html", `<!doctype html>
    <div id="root" class="map-toolbar-actions" style="position:absolute;right:12px;top:15px;z-index:9"></div>
    <div id="map" style="height:600px"></div>
    <script type="module">
    import React, { useEffect, useState } from "react";
    import { createRoot } from "react-dom/client";
    import { MapNotesMenu, useMapNotes } from "./src/map-notes.jsx";
    import { MapImports } from "./src/map-imports.jsx";
    import { MapPlayer } from "./src/map-player.js";
    import "./src/style.css";
    import "./src/map-toolbar.css";
    const bounds = [-2.7, 36.8, -2.4, 37.1];
    const boundary = {type:"Polygon",coordinates:[[[-2.7,36.8],[-2.4,36.8],[-2.4,37.1],[-2.7,37.1],[-2.7,36.8]]]};
    const fail = message => { throw new Error(message); };
    const player = new MapPlayer(document.querySelector("#map"), "andarax",
      { bounds, boundary, contextMap:true, layers:[], revision:"test" },
      { references:[], onMove(){}, onViewportChange(){}, onError:fail, onTerrainError:fail });
    window.mapView = player.map;
    window.enable3D = () => player.setTerrain({
      dem:{revision:"demo", minZoom:7,maxZoom:14,tileSize:256,encoding:"terrarium",context:boundary,
        bounds,tiles:[location.origin+"/demo/{z}/{x}/{y}"]},
      settings:{enabled:true, focalLength:36, exaggeration:1, shading:false}, showContext:false
    });
    function Panel() {
      const [photo, changePhoto] = useState(null);
      const notes = useMapNotes();
      useEffect(() => player.setSitePhoto(photo), [photo]);
      return React.createElement(MapNotesMenu, {notes, photo, changePhoto, analyze(){},
        locatePhoto:bounds=>player.locateBounds(bounds)});
    }
    createRoot(document.querySelector("#root")).render(
      React.createElement(MapImports.Provider,{value:{status:{token:"fixture"}}}, React.createElement(Panel)));
    </script>`);
  browser = await chromium.launch({ channel: "msedge", headless: true });
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
  page.setDefaultTimeout(15000);
  const errors = [], starts = [], maps = [];
  page.on("pageerror", error => { errors.push(error.message); console.error(error.message); });
  const tile = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 256;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#800000";
    ctx.fillRect(0, 0, 256, 256);
    return canvas.toDataURL().split(",")[1];
  });
  const point = { id:"p", type:"Feature", properties:{name:"Terrace"}, geometry:{type:"Point",coordinates:[-2.57,36.95]} };
  const roi = { id:"r", type:"Feature", properties:{name:"Garden"}, geometry:{type:"Polygon",
    coordinates:[[[-2.57,36.95],[-2.56,36.95],[-2.57,36.96],[-2.57,36.95]]]} };
  const bounds = [-2.58,36.94,-2.56,36.96];
  let job = {state:"idle"};
  const asset = id => "site-aerial-" + (id === "p" ? "a" : "b").repeat(16);
  await page.route("**/*", route => {
    const request = route.request();
    if (/^(blob:|data:)/.test(request.url())) return route.continue();
    if (!request.url().startsWith(home)) return route.abort();
    const path = new URL(request.url()).pathname;
    if (path === "/api/map-notes") return route.fulfill({ json:{notes:{features:[point,roi]}, probeBatch:true} });
    if (path.startsWith("/api/eco/site-aerial-")) {
      assert.equal(request.headers()["x-map-import-token"], "fixture");
      const body = request.postDataJSON();
      const plan = { asset:asset(body.id), areaKm2:0.785, resolution:1, bytes:24000000,
        blocked:body.radius === 2000 ? "Test site exceeds bounds" : null };
      if (path.endsWith("-start")) {
        starts.push(body);
        job = {state:"running", asset:body.asset, stage:"Saving", done:1,total:2};
      }
      if (path.endsWith("-status")) {
        const last = starts.at(-1);
        maps.unshift({...last, label:last.id === "p" ? "Terrace" : "Garden", coverage:95, bounds, minZoom:7, maxZoom:17});
        job = {state:"complete", asset:last.asset};
        return route.fulfill({json:{job,maps}});
      }
      return route.fulfill({json:{job,maps,plan}});
    }
    if (path.startsWith("/demo/") || path.startsWith("/api/archives/andarax/tiles/test/site-aerial-"))
      return route.fulfill({contentType:"image/png", body:Buffer.from(tile,"base64")});
    if (request.method() !== "GET") return route.abort();
    return route.continue();
  });
  await page.goto(home);
  const click = name => page.getByRole("button", {name,exact:true}).click();
  const dropdown = name => page.getByRole("combobox",{name,exact:true});
  const select = (name, value) => dropdown(name).selectOption(value);
  await click("Probes & Regions");
  await click("Aerial photos for Terrace");
  await page.getByText(/24 MB on disk/).waitFor();
  await select("Radius","2000");
  await page.getByText("Test site exceeds bounds").waitFor();
  assert.equal(await page.getByText("Download site photo").count(),0);
  await select("Radius","1000");
  assert.equal(starts.length,0);
  await click("Download site photo");
  await page.getByRole("progressbar").waitFor();
  await click("Probes & Regions");
  await click("Probes & Regions");
  assert.equal(await dropdown("Radius").inputValue(), "1000");
  await page.getByText(/95% covered/).waitFor();
  assert.deepEqual(starts, [{id:"p", radius:1000, period:"1956", asset:asset("p")}]);
  const loaded = page.waitForRequest(req => req.url().includes("/tiles/test/"+asset("p")));
  await click("Show photo on map");
  await loaded;
  await page.evaluate(() => window.enable3D());
  await page.waitForFunction(() => window.mapView.getTerrain() && window.mapView.getPitch() > 0);
  await click("Probes & Regions");
  await page.getByLabel("Photo opacity").press("ArrowLeft");
  await page.waitForFunction(() => window.mapView.getPaintProperty("site-aerial","raster-opacity") === .99);
  await click("Aerial photos for Garden");
  assert.equal(await dropdown("Radius").count(), 0);
  await select("Survey", "current");
  await click("Download site photo");
  await click("Show photo on map");
  assert.deepEqual(starts.at(-1), {id:"r",period:"current",asset:asset("r")});
  await page.waitForFunction(id => window.mapView.getSource("site-aerial")?.serialize().tiles[0].includes(id), asset("r"));
  await click("Probes & Regions");
  await click("Hide photo");
  await page.waitForFunction(() => !window.mapView.getSource("site-aerial"));
  await page.reload();
  await click("Probes & Regions");
  await click("View or download");
  await select("Saved on this PC", asset("r"));
  await page.waitForFunction(id => window.mapView.getSource("site-aerial")?.serialize().tiles[0].includes(id), asset("r"));
  assert.equal(starts.length,2);
  assert.deepEqual(errors,[]);
  console.log("Site photos passed for probes, regions, limits, 2D and 3D overlays, opacity and reopening.");
} finally {
  await browser?.close();
  await server.close();
}
