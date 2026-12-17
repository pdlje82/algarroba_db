import React, { useEffect, useRef, useState } from "react";
import { rank, surface } from "./lidar.js";
import { corners, overlap } from "./result-layers.js";
import { firstOsmLayer } from "./terrain-osm.js";

async function asset(url, signal) {
  const response = await fetch(url,{signal});
  if (!response.ok) throw new Error("Cannot read the saved map. Check the local archive.");
  return response;
}

async function readSurface(row, {mode,streams,minArea,minScore,weights}, signal) {
  if (row.kind === "fog") {
    const file = await asset("/api/eco/fog-local/"+row.key+"/"+mode+".png",signal);
    // Always use the fixed 0–100% colour scale across regions, never a
    // per-region detail stretch. The original PNG already masks missing cells.
    const picture = await createImageBitmap(await file.blob());
    const canvas = document.createElement("canvas");
    canvas.width = picture.width;
    canvas.height = picture.height;
    canvas.getContext("2d").drawImage(picture,0,0);
    picture.close();
    if (canvas.width !== row.width || canvas.height !== row.height) throw new Error("Unexpected fog grid.");
    return {canvas, hits:[]};
  }
  const base = "/api/eco/lidar/"+row.key+"/";
  const keys = new Set(["flags",mode]);
  if (streams) keys.add("area");
  const bands = {};
  await Promise.all([...keys].map(async name => {
    const data = await (await asset(base+name+".bin",signal)).arrayBuffer();
    bands[name] = name === "flags" || name === "flow" ? new Uint8Array(data) : new Float32Array(data);
    if (bands[name].length !== row.width*row.height) throw new Error("Unexpected terrain grid.");
  }));
  const report = await (await asset(base+"report.json",signal)).json();
  signal.throwIfAborted();
  const hits = weights ? rank(report,weights) : report.hits;
  return {canvas:surface(row,bands,mode,minArea,streams), hits:hits.filter(h => h.score >= minScore)};
}

function cutOverlap(image, higher) {
  if (!higher.length) return;
  const dest = image.canvas.getContext("2d");
  let masked = false;
  dest.save();
  dest.imageSmoothingEnabled = false;
  dest.globalCompositeOperation = "destination-out";
  for (const other of higher) {
    const rect = overlap(image.row, other.row);
    if (rect) {
      dest.drawImage(other.canvas,...rect);
      masked = true;
    }
  }
  dest.restore();
  // Avoid a synchronous GPU read for each candidate, especially when
  // inspecting thousands of low-scoring steps.
  if (masked && image.hits.length) {
    const {width,height} = image.canvas;
    const pixels = dest.getImageData(0,0,width,height).data;
    image.hits = image.hits.filter(h => pixels[h.i*4+3]);
  }
}

// Raster sources use the native grid. Applying opacity in the map style makes
// the slider independent of network I/O and avoids recolouring millions of cells.
function paint(map, ids, settings) {
  for (const id of ids) {
    if (!map.getLayer(id)) continue;
    const dots = id.endsWith("-walls");
    const {opacity, walls} = settings;
    const alpha = opacity/100;
    if (dots) {
      map.setLayoutProperty(id,"visibility",walls && alpha ? "visible" : "none");
      map.setPaintProperty(id,"circle-opacity",alpha);
      map.setPaintProperty(id,"circle-stroke-opacity",alpha);
    } else map.setPaintProperty(id,"raster-opacity",alpha);
  }
}

function ResultSurface({player,kind,rows,options,top,hide,notify}) {
  const ids = useRef([]);
  const [stamp, setStamp] = useState(0);
  const settings = useRef(null);
  settings.current = {...options, opacity:hide ? 0 : options.opacity};
  const {mode,streams,minArea,minScore,weights} = options;
  const keys = rows.map(r => r.key).join(",");
  useEffect(() => {
    if (!player || !keys) {
      notify(kind,"");
      return;
    }
    const {map} = player;
    const control = new AbortController();
    const {signal} = control;
    const layers = [];
    ids.current = layers;
    const clear = () => {
      if (player.closed) return;
      for (const id of [...layers].reverse()) {
        if (map.getLayer(id)) map.removeLayer(id);
        if (map.getSource(id)) map.removeSource(id);
      }
      layers.length = 0;
    };
    async function draw() {
      notify(kind,"Loading local maps…");
      await player.ready;
      signal.throwIfAborted();
      const higher = [];
      const failures = [];
      // Work from the foreground down, one survey at a time. Discard its
      // numeric bands before reading the next one.
      for (const row of [...rows].reverse()) {
        try {
          const image = {...await readSurface(row,options,signal),row};
          signal.throwIfAborted();
          cutOverlap(image,higher);
          higher.push(image);
        } catch (e) {
          signal.throwIfAborted();
          failures.push(row.name+" · "+e.message);
        }
      }
      if (player.closed || signal.aborted) return;
      for (const {row,canvas,hits} of higher.reverse()) {
        const id = "result-"+kind+"-"+row.key;
        layers.push(id);
        map.addSource(id,{type:"canvas",canvas,coordinates:corners(row),animate:false});
        map.addLayer({id,source:id,type:"raster",paint:{"raster-resampling":"nearest",
          "raster-opacity-transition":{duration:0},"raster-fade-duration":0}},firstOsmLayer(map) || "study-outline");
        if (hits.length) {
          const dots = id+"-walls";
          const features = hits.map(h => ({type:"Feature",geometry:{type:"Point",coordinates:h.point},properties:{score:h.score}}));
          layers.push(dots);
          map.addSource(dots,{type:"geojson",data:{type:"FeatureCollection",features}});
          map.addLayer({id:dots,source:dots,type:"circle",paint:{
            "circle-radius":["interpolate",["linear"],["zoom"],12,2,16,4,18,6],
            "circle-color":["step",["get","score"],"#ffde91",80,"#ff935f",90,"#ff627e"],
            "circle-opacity-transition":{duration:0},"circle-stroke-opacity-transition":{duration:0},
            "circle-stroke-width":1.4,"circle-stroke-color":"#331e29",
          }},firstOsmLayer(map) || "study-outline");
        }
      }
      paint(map,layers,settings.current);
      notify(kind,failures.join(" · "));
      setStamp(v => v+1);
    }
    draw().catch(e => {
      if (!signal.aborted) { clear(); notify(kind,e.message); }
    });
    return () => { control.abort(); clear(); };
  },[player,kind,keys,mode,streams,minArea,minScore,weights,notify]);

  useEffect(() => {
    if (!player || player.closed || !ids.current.length) return;
    const {map} = player;
    paint(map,ids.current,settings.current);
  },[stamp,player,hide,options.opacity,options.walls]);

  useEffect(() => {
    if (!player || player.closed || !ids.current.length) return;
    const {map} = player;
    const anchor = firstOsmLayer(map) || "study-outline";
    const above = map.getStyle().layers.find(layer => layer.id.startsWith("result-"+top+"-"));
    for (const id of ids.current) {
      if (map.getLayer(id)) map.moveLayer(id,kind === top ? anchor : above?.id || anchor);
    }
  },[stamp,player,top,kind]);
  return null;
}

export function ResultMaps({player,results,editing}) {
  if (!player || editing) return null;
  return ["terrain","fog"].map(kind => <ResultSurface key={kind} kind={kind} player={player}
    options={results.state[kind]} rows={results.state[kind].enabled ? results.visible[kind] : []}
    hide={results.look === "base"} top={results.state.active} notify={results.notify}/>);
}
