import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { MapImports } from "./map-imports.jsx";
import { api } from "./eco.js";
import { allTerrain, bearings, north, south, restricted, accepted, maskProjection } from "./landscape.js";

export function useSurface(enabled) {
  const token = useContext(MapImports).status?.token;
  const [surface, setSurface] = useState(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled || !token || surface) return;
    let live = true;
    setError("");
    (async () => {
      const grid = await api("surface", {}, token);
      const response = await fetch("/api/eco/terrain.bin?v=" + grid.revision);
      const raw = await response.arrayBuffer();
      if (!response.ok || raw.byteLength !== grid.width * grid.height * 6)
        throw new Error("Cannot load this terrain grid. Check the local terrain files.");
      if (live) setSurface({ ...grid, data: new Uint16Array(raw) });
    })().catch(reason => { if (live) setError(reason.message); });
    return () => { live = false; };
  }, [enabled, token, surface, attempt]);
  return { surface, error, retry: () => setAttempt(n => n + 1) };
}

const mappings = new WeakMap();
function projectedMask(grid, filter, display) {
  // Bound display texture memory. Picking and statistics use the native 30 m grid.
  if (!mappings.has(grid)) mappings.set(grid, maskProjection(grid, 4096));
  const { rows, width, height, coordinates } = mappings.get(grid);
  const rejected = new Uint8Array(grid.width * grid.height);
  for (let i=0; i<rejected.length; i++) {
    rejected[i] = grid.data[i*3] !== grid.missing && !accepted(grid.data, i, filter);
  }
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  const frame = ctx.createImageData(width, height);
  const [red,green,blue,alpha] = { hide: [28,38,35,255], dim: [9,20,28,187], grey: [133,141,143,255] }[display];
  const out = frame.data;
  for (let i=0; i<rows.length; ++i) {
    if (!rejected[rows[i]]) continue;
    const k=4*i;
    out[k]=red; out[k+1]=green; out[k+2]=blue; out[k+3]=alpha;
  }
  ctx.putImageData(frame, 0, 0);
  return {canvas, coordinates};
}

export function useSlopeOverlay(player, grid, filter, display) {
  useEffect(() => {
    if (!player || !grid || !restricted(filter)) return;
    const {map} = player;
    const id = "slope-selection";
    let stale = false;
    player.ready.then(() => {
      if (stale || player.closed) return;
      const image = projectedMask(grid, filter, display);
      map.addSource(id, {type:"canvas", ...image, animate:false});
      map.addLayer({ id, type:"raster", source:id, paint: {
        "raster-fade-duration":0, "raster-resampling":"nearest",
      }}, map.getLayer("outside-study") ? "outside-study" : "study-outline");
    });
    return () => {
      stale = true;
      if (player.closed) return;
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    };
  }, [player, grid, filter, display]);
}

export const splitTerrain = (filter, compare) => compare
  ? [{...filter, directions:north}, {...filter, directions:south}] : [filter, filter];

const presets = [["All",allTerrain.directions], ["North-facing",north], ["South-facing",south]];
function Limits({ field, unit, filter, change }) {
  const lo = "min" + field, hi = "max" + field;
  const min = filter[lo], max = filter[hi];
  const limit = allTerrain[hi], label = field.toLowerCase();
  // Let a user type e.g. 2500 one digit at a time even when the lower limit is 400.
  const input = key => e => change({[key]:e.target.value === "" ? "" : e.target.valueAsNumber});
  return <div className="facet-limits">
    <strong>{field} ({unit})</strong>
    <div><label>Min<input type="number" aria-label={"Minimum " + label} min="0" max={max} value={min}
      onChange={input(lo)} /></label>
    <label>Max<input type="number" aria-label={"Maximum " + label} min={min} max={limit} value={max}
      onChange={input(hi)} /></label></div>
  </div>;
}

export function SlopeMenu({ anchor, close, filter, display, compare, apply, reset, grid, error, retry, rainfall, disabled }) {
  const ref = useRef(null);
  const [position,setPosition] = useState({});
  const [draft,setDraft] = useState(filter);
  const [appearance,setAppearance] = useState(display);
  useEffect(() => {
    function reposition() {
      const rect = anchor.current.getBoundingClientRect();
      setPosition({ left: Math.max(8,Math.min(rect.left,window.innerWidth - 350)),
        top: Math.max(8,Math.min(rect.bottom+8,window.innerHeight - ref.current.offsetHeight - 10)) });
    }
    function outside(e) {
      if (!ref.current.contains(e.target) && !anchor.current.contains(e.target)) close();
    }
    function escape(e) { if (e.key === "Escape") { close(); anchor.current.focus(); } }
    reposition();
    const observer = new ResizeObserver(reposition);
    observer.observe(ref.current);
    window.addEventListener("resize",reposition);
    window.addEventListener("keydown",escape);
    window.addEventListener("pointerdown",outside);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize",reposition);
      window.removeEventListener("keydown",escape);
      window.removeEventListener("pointerdown",outside);
    };
  }, []);
  const invalid = ["Slope","Elevation"].find(field => {
    const low = draft["min"+field], high = draft["max"+field];
    return !Number.isFinite(low) || !Number.isFinite(high) || low < 0 || low > high || high > allTerrain["max"+field];
  });
  const matches = useMemo(() => {
    if (!grid || invalid) return 0;
    let count = 0;
    for (let i=0; i<grid.width*grid.height; i++) if (accepted(grid.data,i,draft)) count++;
    return count;
  }, [grid, draft, invalid]);
  const dirs = draft.directions;
  const change = values => setDraft(prev => ({ ...prev,...values }));
  const toggle = i => change({directions:dirs.includes(i) ? dirs.filter(v => v !== i) : [...dirs,i].sort()});
  return createPortal(<section role="dialog" aria-label="Terrain filters" ref={ref} className="slope-menu" style={position}>
    <header><strong>Terrain filters</strong><button aria-label="Close terrain filters" onClick={close}>×</button></header>
    <div className="facet-row">{presets.map(([label, values]) =>
      <button key={label} aria-pressed={String(dirs) === String(values)} onClick={() => change({directions:values})}>{label}</button>)}</div>
    <div className="facet-picker">
      <div role="group" aria-label="Slope orientation" className="facet-compass">
        {[7,0,1,6,8,2,5,4,3].map(i => <button key={i} aria-pressed={dirs.includes(i)}
          onClick={() => toggle(i)}>{bearings[i]}</button>)}
      </div>
      <div><strong>Choose directions</strong>
        <p>Each sector spans 45°. Slopes below 5° count as flat.</p>
        <button onClick={() => change({directions:[]})}>Clear directions</button>
      </div>
    </div>
    <Limits field="Slope" unit="°" filter={draft} change={change}/>
    <Limits field="Elevation" unit="m" filter={draft} change={change}/>
    <div className="facet-row"><strong>Excluded</strong>{["dim","hide","grey"].map(k =>
      <button key={k} aria-pressed={appearance===k} onClick={() => setAppearance(k)}>{k[0].toUpperCase()+k.slice(1)}</button>)}</div>
    {invalid ? <p role="alert">Enter a {invalid.toLowerCase()} range from 0 to {allTerrain["max"+invalid]}, minimum first.</p>
      : error ? <p role="alert">{error} <button onClick={retry}>Retry</button></p> : <p className="facet-count">{grid
      ? (100*matches/grid.cells).toFixed(1) + "% of mapped terrain · 30 m grid"
      : "Loading local terrain…"}</p>}
    {rainfall && <p>Rainfall has a coarser native grid. Nearby slopes can share one rainfall value.</p>}
    <div className="facet-row">
      <button onClick={() => {reset();close();}}>Reset</button>
      <button disabled={!grid || !matches} className="facet-apply"
        onClick={() => {apply(draft,appearance,false);close();}}>Apply filter</button>
    </div>
    <button className="facet-compare" disabled={!compare && (!grid || disabled || !!invalid)} aria-pressed={compare}
      onClick={() => {apply(compare && !matches ? filter : draft,appearance,!compare);close();}}>{compare ? "End terrain comparison" : "Compare terrain"}</button>
    <p>Compare north- and south-facing slopes with the same slope and elevation limits. Includes NW, NE, SW and SE.</p>
  </section>, document.body);
}
