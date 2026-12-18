import React, { useEffect, useRef, useState } from "react";
import { rank, surface } from "./lidar.js";
import { corners, overlap } from "./result-layers.js";
import { firstOsmLayer } from "./terrain-osm.js";
import { drawFog, readFog, observedRange, scaleSpec } from "./result-scale.js";

async function asset(url, signal) {
  const response = await fetch(url,{signal});
  if (!response.ok) throw new Error("Cannot read the saved map. Check the local archive.");
  return response;
}

async function readSurface(row, {mode,streams,minArea,minScore,weights}, signal) {
  const canvas = document.createElement("canvas");
  canvas.dataset.study = row.key;
  canvas.width = row.width;
  canvas.height = row.height;
  if (row.kind === "fog") {
    const values = await readFog("/api/eco/fog-local/"+row.key+"/"+mode,row,signal);
    return {canvas, hits:[], range:observedRange(values), draw:domain=>drawFog(canvas,values,domain)};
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
  return {canvas, hits:hits.filter(h => h.score >= minScore), range:observedRange(bands[mode],bands.flags),
    draw:domain=>surface(row,bands,mode,minArea,streams,null,domain,canvas)};
}

function cutOverlap(image, higher, checkHits) {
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
  if (checkHits && masked && image.hits.length) {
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

function ResultSurface({player,kind,rows,options,top,hide,notify,reportRange}) {
  const ids = useRef([]);
  const recolour = useRef(null);
  const [stamp, setStamp] = useState(0);
  const settings = useRef(null);
  settings.current = {...options, opacity:hide ? 0 : options.opacity};
  const {mode,streams,minArea,minScore,weights} = options;
  const scale = options.scales[mode];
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
      // Keep just the displayed bands for re-colouring without fetching
      // a survey again. The focused run is first in this array.
      for (const row of [...rows].reverse()) {
        try {
          const image = {...await readSurface(row,options,signal),row};
          signal.throwIfAborted();
          higher.push(image);
        } catch (e) {
          signal.throwIfAborted();
          failures.push(row.name+" · "+e.message);
        }
      }
      if (player.closed || signal.aborted) return;
      const focused = rows.at(-1);
      const range = higher.find(image=>image.row.key===focused.key)?.range;
      reportRange(kind,focused.key,mode,range);
      let previous;
      recolour.current = () => {
        const {domain} = scaleSpec(kind,mode,focused,range,settings.current.scales[mode]);
        if (previous && domain.every((value,i)=>value===previous[i])) return;
        const drawn = [];
        for (const image of higher) {
          image.draw(domain);
          cutOverlap(image,drawn,!previous);
          drawn.push(image);
          // A static canvas source takes a new snapshot when paused.
          const source = map.getSource("result-"+kind+"-"+image.row.key);
          if (source) { source.play(); source.pause(); }
        }
        previous = domain;
      };
      recolour.current();
      for (const {row,canvas,hits} of [...higher].reverse()) {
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
    return () => { control.abort(); recolour.current=null; clear(); };
  },[player,kind,keys,mode,streams,minArea,minScore,weights,notify,reportRange]);

  useEffect(() => {
    if (!player || player.closed || !recolour.current) return;
    const frame = requestAnimationFrame(()=>{ if (!player.closed) recolour.current?.(); });
    return ()=>cancelAnimationFrame(frame);
  },[player,scale]);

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
    hide={results.look === "base"} top={results.state.active} notify={results.notify} reportRange={results.reportRange}/>);
}
