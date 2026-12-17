import React, { useContext, useEffect, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { api, number } from "./eco.js";
import { accepted, pixelDetails, pixelIndex, terrainAt } from "./landscape.js";
import { pixelFrame, pixelText, vegetationDetail } from "./probe-values.js";
import { weatherReading } from "./timeline.js";

const paths = {
  hand: "M5 12V6a1.6 1.6 0 0 1 3.2 0v5V3.8a1.6 1.6 0 0 1 3.2 0V11 3a1.6 1.6 0 0 1 3.2 0v8-6a1.6 1.6 0 0 1 3.2 0v7l1.4-2a1.7 1.7 0 0 1 2.8 2l-4.1 7a6 6 0 0 1-5.3 3h-1A6 6 0 0 1 6 18l-3.5-6a1.5 1.5 0 0 1 2.5 0Z",
  inspect: "M12 2v6m0 8v6M2 12h6m8 0h6M5 12a7 7 0 1 0 14 0a7 7 0 1 0-14 0M12 12h.1",
  marker: "M12 22S4.5 14 4.5 9.5a7.5 7.5 0 1 1 15 0C19.5 14 12 22 12 22ZM9 9.5a3 3 0 1 0 6 0a3 3 0 1 0-6 0Z",
  roi: "M3 5h4v4H3ZM17 3h4v4h-4ZM13 17h4v4h-4ZM7 7l10-2m2 2-4 10M5 9l8 10",
  slopes: "M2 19 9 5l4 7 3-4 6 11ZM5.5 12H13m0 0 4 7",
};

export function ToolIcon({name}) {
  return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.7" aria-hidden="true"><path d={paths[name]} /></svg>;
}

export function MapTools({inspect, setInspect, notes, begin, children}) {
  const active = notes.draft?.kind || (inspect ? "inspect" : "hand");
  const modes = [["hand","Navigate"],["inspect","Inspect pixels"],["marker","Place probe"],["roi","Draw region"]];
  return <div role="toolbar" aria-label="Map tools" className="map-tools">
    {modes.map(([id,label]) => <button key={id} type="button" aria-label={label} title={label}
      aria-pressed={id===active} disabled={!!notes.draft || (!notes.ready && ["marker","roi"].includes(id))}
      onClick={() => id==="marker" || id==="roi" ? begin(id) : setInspect(id==="inspect")}>
      <ToolIcon name={id} /></button>)}
    {children}
  </div>;
}

function Reading({token, frame, layer, archive, point, mode, playing, prefix}) {
  const cache = useRef([]);
  const [, refresh] = useState(0);
  const [failure,setFailure] = useState(null);
  const source = pixelFrame(archive,{frame,layer,mode});
  const key = JSON.stringify(source);
  // An unavailable regional tile at one probe says nothing about another municipality.
  const cached = cache.current.find(item => item.key === key && (item.data.available
    ? pixelIndex(item.data, point) >= 0 : item.lng === point.lng && item.lat === point.lat));
  useEffect(() => {
    if (!token || cached || !source.asset) return;
    let active = true;
    const controller = new AbortController();
    // In a moving timeline a point read is cheaper than an entire neighbourhood.
    // Nearby cursor movement on a paused image is resolved in memory.
    const request = () => api("pixels", {
      ...source, lon:point.lng, lat:point.lat, compact:playing,
    },token,controller.signal).then(data => {
      if (!active) return;
      cache.current.unshift({key,data,lng:point.lng,lat:point.lat});
      cache.current.length = Math.min(cache.current.length, 8);
      setFailure(null);
      refresh(n=>n+1);
    }).catch(reason => { if (active) setFailure({key,point,message:reason.message}); });
    const timer = setTimeout(request, playing || point.frozen ? 0 : 35);
    return () => {active=false; clearTimeout(timer); controller.abort();};
  }, [key, token, point, cached, playing]);
  const data = cached?.data;
  const detail = data && pixelDetails(data,pixelIndex(data,point));
  const weather = weatherReading(layer,frame);
  const when = weather?.description || frame?.label || frame?.captured || "";
  const native = String(layer?.resolution || "").startsWith("~") ? layer.resolution
    : data?.resolution ? number(data.resolution, 4) + (data.resolutionUnit || " m") : "";
  const value = Number.isFinite(detail?.raw);
  const share = data?.unit === "percentage points";
  const dateList = detail?.dates.length ? detail.dates : data?.sourceDates ?? [];
  const vegetation = vegetationDetail(data,detail);
  const failed = failure?.key===key && failure.point===point;
  return <div className="probe-reading">
    <strong>{prefix}{layer?.title || "Wildfire comparison"}</strong>
    <div>{[when, native].filter(Boolean).join(" · ")}</div>
    {!source.asset ? "No frame" : failed ? failure.message :
      !data ? "Reading…" : !data.available ? (layer?.atmosphere ? "No usable CERRA estimate here for this map and time" :
        layer?.fog ? "No usable fog estimate here for this map and time" : weather ? "Outside the selected weather grid" :
        layer?.dynamicsScope ? "No vegetation map here for this period" : "No numerical raster for this layer") : <>
        <b>{pixelText(data,detail)}</b>
        {data.fogDetails?.map(line => <div key={line}>{line}</div>)}
        {vegetation && <div>{vegetation}</div>}
        {detail?.status && detail.label !== detail.status && (value || detail.status !== "Missing") && <span>{detail.status}</span>}
        {value && Number.isFinite(detail.lower) && <div>95% interval · {number(detail.lower,1)} to {number(detail.upper,1)} {data.unit === "%/decade" ? "%/decade" : "mm/decade"} · {detail.years} years</div>}
        {value && Number.isFinite(data.mean?.[0]) && <div>Period mean · {number(data.mean[0],1)} mm</div>}
        {value && Number.isFinite(detail.earlier) && <div>Earlier {share ? "share" : "mean"} · {number(detail.earlier,1)}{share ? "%" : " mm"}<br/>
          Later {share ? "share" : "mean"} · {number(detail.later,1)}{share ? "%" : " mm"}</div>}
        {dateList.length > 0 && <div>Source · {dateList.join(" – ")}</div>}
      </>}
  </div>;
}

// The pointer state lives here so mouse movement never rerenders the map player.
export function PixelInspector({ players, archive, main, left, surface, error, onFreeze, onSave, playing, filters, compare, live, initialPoint }) {
  const token = useContext(MapImports).status?.token;
  const [point,setPoint] = useState(initialPoint);
  const [position,setPosition] = useState(null);
  const root = useRef(null);
  const frozen = point?.frozen || false;
  const {main: rightMap,left: leftMap} = players;
  useEffect(() => {
    const clean = [];
    function release(e) { if (e.key==="Escape") setPoint(null); }
    window.addEventListener("keydown",release);
    onFreeze.current = (coord, pane) => setPoint({...coord,pane,frozen:true});
    for (const [pane,player] of [["main",rightMap],["left",leftMap]]) {
      if (!player) continue;
      const map=player.map, target=map.getCanvas();
      target.classList.add("probe-cursor");
      const follow = e => { if (!frozen && !map.isMoving()) setPoint({...e.lngLat,pane}); };
      const clear = () => { if (!frozen) setPoint(null); };
      map.on("mousemove",follow);
      map.on("movestart",clear);
      target.addEventListener("mouseleave",clear);
      clean.push(() => {
        target.classList.remove("probe-cursor");
        target.removeEventListener("mouseleave",clear);
        map.off("mousemove",follow); map.off("movestart",clear);
      });
    }
    return () => { clean.forEach(f=>f()); onFreeze.current=null; window.removeEventListener("keydown",release); };
  }, [rightMap,leftMap,frozen,onFreeze]);
  useEffect(() => {
    if (!point) return;
    const player = point.pane==="left" && leftMap ? leftMap : rightMap;
    if (!player) return;
    const map=player.map;
    const update = () => {
      if (!root.current || player.closed) return;
      const {x,y}=map.project([point.lng,point.lat]);
      const rect=map.getCanvas().getBoundingClientRect(), box=root.current.getBoundingClientRect();
      setPosition({ x:x+rect.left-box.left,y:y+rect.top-box.top,
        width:box.width,height:box.height,out:x<0 || y<0 || x>rect.width || y>rect.height });
    };
    update();
    map.on("move",update); map.on("resize",update);
    return () => {map.off("move",update);map.off("resize",update);};
  }, [point,rightMap,leftMap]);
  const cell=terrainAt(surface,point);
  const terrain=filters?.[point?.pane==="left" ? 0 : 1];
  const excluded=cell && terrain && !accepted(surface.data,cell.index,terrain);
  const pos=position;
  const w=Math.min(283,(pos?.width ?? 300)-16);
  const x = pos?.x ?? 0, y = pos?.y ?? 0;
  return <div ref={root} className="probe-root">
    {point && pos && (live || frozen) && <>
      {!pos.out && frozen && <div className="probe-target" style={{left:x,top:y}}/>}
      <section aria-label="Pixel readout" className={"probe-card"+(frozen?" fixed":"")}
        style={{width:w, left:Math.max(8,Math.min(pos.width-w-8,x+w+27<pos.width?x+18:x-w-18)),
          top:Math.max(6,Math.min(pos.height-(left?375:266),y-42))}}>
        <header><span>{frozen ? "Location locked" : "Inspect"}</span>
          {frozen ? <button aria-label="Release pixel" onClick={()=>setPoint(null)}>Release · Esc</button> : <small>Click to lock</small>}</header>
        {live ? <>
          <div className="probe-position">{point.lat.toFixed(5)}°, {point.lng.toFixed(5)}° {pos.out && " · Off map"}</div>
          {excluded && <p>Excluded by terrain filter</p>}
          {left && !compare && <Reading {...left} archive={archive} token={token} prefix="Left · " point={point} playing={playing}/>}
          <Reading {...main} archive={archive} token={token} prefix={left && !compare?"Right · ":""} point={point} playing={playing}/>
          {cell ? <div className="probe-terrain"><span>Elevation<b>{number(cell.elevation)} m</b></span>
            <span>Slope<b>{cell.slope}°</b></span><span>Aspect<b>{cell.direction}{cell.direction!=="Flat" && " "+cell.aspect+"°"}</b></span></div>
            : archive==="andarax" && <div>{error || (surface ? "Outside study grid" : "Loading terrain…")}</div>}
        </> : <small>Readings pause above 4 fps</small>}
        {frozen && <button className="probe-save" onClick={()=>onSave(point)}>Save as probe</button>}
      </section>
    </>}
  </div>;
}
