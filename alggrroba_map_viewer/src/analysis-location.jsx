import React, { useMemo, useState } from "react";
import { fogLocations } from "./fog.js";
import "./analysis-location.css";

export function LocationLink({linked, change, label, disabled, reason}) {
  const action = linked ? "Keep this location when the toolbar selection changes" : "Follow the location in Probes & Regions";
  return <button type="button" className="location-link" aria-pressed={linked}
    aria-label={"Link "+label+" to toolbar selection"} disabled={disabled}
    title={reason || action} onClick={()=>change(!linked)}>
    <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M10 14a5 5 0 0 0 7 0l4-4a5 5 0 0 0-7-7l-2 2M14 10a5 5 0 0 0-7 0l-4 4a5 5 0 0 0 7 7l2-2"/>
      {!linked && <path d="M3 3l18 18"/>}
    </svg>
    {linked ? "Linked" : "Unlinked"}
  </button>;
}

export function UseSelection({note, label, apply}) {
  if (!note) return null;
  const caption = (note.geometry.type==="Polygon" ? "Region" : "Probe")+" · "+note.properties.name;
  return <button type="button" className="location-use" aria-label={"Use selection for "+label}
    title={"Use "+caption+" for "+label} onClick={apply}>Use selection</button>;
}

// Linked profiles follow the toolbar in A. The first manual edit, including
// adding B, takes a snapshot of both slots. Keep saved IDs so renames still work.
export function useSitePair(active, probes, allowRegions=true) {
  const [custom,setCustom] = useState(null);
  const note = allowRegions || active?.geometry.type==="Point" ? active : undefined;
  const site = useMemo(()=>!note ? null : note.geometry.type==="Polygon"
    ? {roiId:note.id,name:note.properties.name} : {probeId:note.id},[note]);
  const sites = useMemo(()=>custom ?? [site,null],[custom,site]);
  const points = useMemo(()=>fogLocations(sites,probes),[sites,probes]);
  const setPoints = edit => setCustom(previous => edit(previous ?? sites));
  const pair = !!sites[1];
  return {points,setPoints,locationLink:{
    note, linked:!custom, pair,
    change:linked => { if (!pair) setCustom(linked ? null : sites); },
    apply:i=>setPoints(previous=>previous.map((point,j)=>i===j ? site : point)),
  }};
}

export function ProfileLocation({link, index, label}) {
  if (!link) return null;
  if (index===0 && !link.pair) return <LocationLink label={label} linked={link.linked} change={link.change}/>;
  return <UseSelection note={link.note} label={label} apply={()=>link.apply(index)}/>;
}
