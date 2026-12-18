import React, { useContext, useLayoutEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import maplibregl from "maplibre-gl";
import { area } from "@turf/area";
import { NoteSymbol } from "./note-symbol.jsx";
import { MapImports } from "./map-imports.jsx";
import { accepted, terrainAt } from "./landscape.js";
import { pixelFrame, probeReader, readProbes } from "./probe-values.js";
import { weatherReading } from "./timeline.js";
import "./saved-probes.css";

// MapLibre follows camera movement and terrain. Reconsider which points need
// sampling at the end of a move, independently of the timeline's frame rate.
function useLayout(player, probes, weather) {
  const [positions, setPositions] = useState(new Map());
  useLayoutEffect(() => {
    const map = player.map;
    const update = () => {
      if (player.closed) return;
      const {clientWidth:w,clientHeight:h} = map.getCanvas();
      const positions = new Map(), boxes = [];
      for (const {id,geometry,properties} of probes) {
        const {x,y} = map.project(geometry.coordinates);
        if (x<0 || y<0 || x>w || y>h || properties.showValue===false) continue;
        // Prefer a free side of the pin. Keep labels inside the pane on split maps.
        const width = Math.min(154,Math.max(weather ? 104 : 92,properties.name.length*7+18));
        const height = weather ? 55 : 40;
        const options = [[1,-1],[-1,-1],[1,1],[-1,1]].map(([dx,dy]) => {
          const left = dx>0 ? x+13 : x-13-width, top = dy<0 ? y-height-2 : y+4;
          const overlap = boxes.filter(b=>left<b.right && left+width>b.left && top<b.bottom && top+height>b.top).length;
          const outside = Math.max(0,-left,left+width-w) + Math.max(0,-top,top+height-h);
          return {left,top,right:left+width,bottom:top+height,dx,dy,score:overlap+outside};
        });
        const best = options.sort((a,b)=>a.score-b.score)[0];
        boxes.push(best);
        positions.set(id,(best.dx<0 ? " on-left" : "") + (best.dy>0 ? " below" : ""));
      }
      setPositions(positions);
    };
    update();
    map.on("moveend",update);
    map.on("resize",update);
    map.on("terrain",update);
    return () => {
      map.off("moveend",update);
      map.off("resize",update);
      map.off("terrain",update);
    };
  },[player,probes,weather]);
  return positions;
}

function useMarker(player, [lng, lat], region) {
  const [host] = useState(() => {
    const element = document.createElement("div");
    element.className = "map-note-marker";
    element.setAttribute("role","group");
    element.setAttribute("aria-label", region ? "Saved region" : "Saved probe");
    return element;
  });
  useLayoutEffect(() => {
    if (player.closed) return;
    const marker = new maplibregl.Marker({element:host,anchor:region ? "bottom-right" : "bottom"})
      .setLngLat([lng,lat]).addTo(player.map);
    return () => { marker.remove(); };
  },[player,host,lng,lat,region]);
  return host;
}

// Anchor the badge at an actual corner so it cannot be mistaken for a
// sampled point. A clipped region gets one badge on its largest fragment.
function regionCorner(geometry) {
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  const size = coordinates => area({type:"Polygon",coordinates});
  const [ring] = polygons.reduce((a,b) => size(a) >= size(b) ? a : b);
  return ring.reduce((a,b) => b[1] > a[1] || (a[1] === b[1] && b[0] < a[0]) ? b : a);
}

export const RegionBadge = React.memo(function RegionBadge({player, note, analyze, editing}) {
  const {name, showLabel = true} = note.properties;
  const corner = useMemo(() => regionCorner(note.geometry), [note.geometry]);
  const host = useMarker(player, corner, true);
  useLayoutEffect(() => {
    const {map} = player;
    // Keep the badge attached to its corner when fitting the region puts
    // that corner directly below the toolbar or near the left edge.
    const place = () => {
      if (player.closed) return;
      const {x,y} = map.project(corner);
      const width = host.offsetWidth + (host.querySelector(".saved-region-name")?.offsetWidth ?? 0) + 8;
      host.classList.toggle("region-right", x < width && x < map.getCanvas().clientWidth/2);
      host.classList.toggle("region-below", y < 60 + host.offsetHeight);
    };
    place();
    for (const event of ["moveend", "resize", "terrain"]) map.on(event, place);
    return () => {
      for (const event of ["moveend", "resize", "terrain"]) map.off(event, place);
    };
  }, [player, host, corner, name, showLabel]);
  const action = (analyze ? "Analyze region " : "Zoom to region ") + name;
  return createPortal(<button type="button" className="saved-region" disabled={editing} data-selected={note.properties.selected}
    title={action} aria-label={action} onClick={event => {
      event.stopPropagation();
      if (analyze) analyze(note);
      else player.locateFeature(note);
    }}>
    <NoteSymbol region name={"Region " + name}/>
    {showLabel && <span className="saved-region-name">{name}</span>}
  </button>, host);
});

function ProbePin({player, note, side, reading, live, source, weather, excluded, action, open, pane, editing}) {
  const {properties:{name,showSymbol=true,showValue=true}, geometry:{coordinates}} = note;
  const host = useMarker(player, coordinates, false);
  const caption = showValue && side !== undefined;
  const text = caption && live ? (reading?.text ?? "…") : "";
  const info = [name, text && source, text, text && reading?.info,
    caption && !live && "Readings pause above 4 fps", excluded && "Excluded by terrain filter",
    action+" probe"].filter(Boolean).join(" · ");

  return createPortal(<button type="button" className={"saved-probe" + (excluded ? " excluded" : "")}
    aria-label={action+" probe "+name} aria-description={info} title={info} data-selected={note.properties.selected}
    disabled={editing} onClick={event=>{event.stopPropagation();open(note,pane);}}>
    {showSymbol && <NoteSymbol name={name}/>}
    {caption && <span className={"saved-probe-label"+side}>
      <span className="saved-probe-name">{name}</span>
      {text && <span className={"saved-probe-value"+(reading?.failed ? " failed" : "")}>{text}</span>}
      {text && weather && <small>{weather.caption}</small>}
      {excluded && <small>Filtered out</small>}
    </span>}
  </button>,host);
}

export const SavedProbes = React.memo(function SavedProbes({player, probes, batch, archive, source, filter, surface, action, open, pane, editing}) {
  const live = !!source;
  const token = useContext(MapImports).status?.token;
  const weather = weatherReading(source?.layer,source?.frame);
  const positions = useLayout(player, probes, !!weather);
  const points = useMemo(()=>probes.filter(p=>positions.has(p.id)).map(({geometry})=>{
    const [lon,lat] = geometry.coordinates;
    return {lon,lat};
  }),[positions,probes]);
  const reader = useMemo(()=>probeReader((key,signal)=>readProbes(key,signal,token,batch)),[player,token,batch]);
  const [answer,setAnswer] = useState(null);
  const frame = live && pixelFrame(archive,source);
  const key = frame?.asset && points.length && token ? JSON.stringify({...frame, points}) : null;
  useLayoutEffect(()=>()=>reader.request(null),[reader]);
  useLayoutEffect(()=>{
    reader.request(key,values=>setAnswer({key,reader,values}));
  },[reader,key]);
  const readings = reader.cached(key) ?? (answer?.reader===reader && answer.key===key ? answer.values : null);
  const description = live ? [source.layer?.title, weather?.description || source.frame?.label || source.frame?.captured].filter(Boolean).join(" · ") : "";
  let index = 0;
  return probes.map(note=>{
    const side = positions.get(note.id);
    const i = side===undefined ? -1 : index++;
    const [lng,lat] = note.geometry.coordinates;
    const cell = filter && terrainAt(surface,{lng,lat});
    const excluded = cell && !accepted(surface.data,cell.index,filter);
    const reading = source?.sampleLocal ? source.sampleLocal(note) :
      !frame?.asset ? {text:"No frame"} : readings?.[i] ?? (readings?.[0]?.failed ? readings[0] : null);
    return <ProbePin key={note.id} {...{player,note,side,reading,live,weather,excluded,action,open,pane,editing}} source={description} />;
  });
});
