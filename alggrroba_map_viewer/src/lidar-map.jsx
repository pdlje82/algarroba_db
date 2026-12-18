import React, { useEffect, useMemo, useRef, useState } from "react";
import { cell, coordinates, distance, nearestChannel, profile, reading, surface, trace } from "./lidar.js";
import { firstOsmLayer } from "./terrain-osm.js";
import { number } from "./eco.js";

const routeId = "lidar-water", faceId = "lidar-steps", pixelId = "lidar-surface";
const focusId = "lidar-focus";

function attach(player, make, onError) {
  if (!player) return;
  let live=true, ids=[];
  const map=player.map;
  const clear=()=>{
    if (player.closed) return;
    for (const id of ids.reverse()) {
      if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(id)) map.removeSource(id);
    }
    ids=[];
  };
  player.ready.then(()=>{
    if (!live || player.closed) return;
    make(map, (id,source,layer,before)=>{
      ids.push(id);
      map.addSource(id,source);
      map.addLayer({id,source:id,...layer}, before);
    });
  }).catch(e=>{ if (live) { clear(); onError(e.message); } });
  return ()=>{live=false;clear();};
}

const points = features => ({type:"geojson", data:{type:"FeatureCollection",features}});
const point = (coordinates, properties={}) => ({type:"Feature",geometry:{type:"Point",coordinates},properties});
const line = coordinates => ({type:"Feature",geometry:{type:"LineString",coordinates},properties:{}});

export function useTerrainOverlay({player,click,info,data,mode,domain,minArea,streams,opacity,visible,active,
  target,select,tool,profileMode,hover,fail}) {
  const [message,setMessage] = useState("");
  const focus=useMemo(()=>data && target!=null ? trace(info,data,target) : null,[data,info,target]);
  const samples=useMemo(()=>focus ? profile(info,data,focus,profileMode==="cross",active) : [],
    [info,data,focus,profileMode,active]);
  const values=data?.[mode];
  const alpha=useRef(opacity);
  alpha.current=opacity;
  const stretch=useRef(domain);
  stretch.current=domain;
  useEffect(()=>{
    if (!values) return;
    return attach(player,(map, add)=>{
      const canvas=surface(info, data, mode, minArea, streams, focus,stretch.current);
      add(pixelId,{type:"canvas", canvas, animate:false, coordinates:info.corners},
        {type:"raster", paint:{"raster-opacity":alpha.current/100,"raster-resampling":"nearest","raster-fade-duration":0}},
        firstOsmLayer(map) || "study-outline");
    },fail);
  },[player,info,values,mode,minArea,streams,focus,fail,data]);
  useEffect(()=>{
    if (!player || player.closed || !values || !player.map.getSource(pixelId)) return;
    const frame=requestAnimationFrame(()=>{
      if (player.closed) return;
      const source=player.map.getSource(pixelId);
      if (!source) return;
      surface(info,data,mode,minArea,streams,focus,domain,source.getCanvas());
      source.play();
      source.pause();
    });
    return ()=>cancelAnimationFrame(frame);
  },[domain,player,values,mode,info,data,minArea,streams,focus]);
  useEffect(()=>{
    if (player && !player.closed && player.map.getLayer(pixelId)) player.map.setPaintProperty(pixelId,"raster-opacity",opacity/100);
  },[opacity,player]);
  useEffect(()=>{
    if (!data) return;
    return attach(player,(_, add)=>{
      const features=visible.map(h=>point(h.point,{i:h.i,score:h.score}));
      add(faceId,points(features),{type:"circle",paint:{
        "circle-radius":["interpolate",["linear"],["zoom"],12,2,16,4,18,6],
        "circle-color":["step",["get","score"],"#ffde91",80,"#ff935f",90,"#ff627e"],
        "circle-stroke-width":1.4,"circle-stroke-color":"#331e29",
      }});
    },fail);
  },[player,data,visible,fail]);
  useEffect(()=>{
    if (!focus) return;
    return attach(player,(_,add)=>{
      const paths=[];
      if (focus.path.length>1) paths.push(line(focus.path.map(j=>coordinates(info,j))));
      if (samples.length>1) paths.push(line(samples.map(p=>coordinates(info,p.i))));
      add(routeId,points(paths),{type:"line",paint:{"line-width":2.4,"line-color":"#fff7dd","line-opacity":.94}});
      const marks=[point(coordinates(info,focus.i))];
      if (hover!=null) marks.push(point(coordinates(info,hover),{hover:true}));
      add(focusId,points(marks),{type:"circle",paint:{"circle-radius":["case",["has","hover"],4,9],
        "circle-color":["case",["has","hover"],"#c4fff9","#ff637b"],"circle-opacity":.75,
        "circle-stroke-color":"#ffffff","circle-stroke-width":2}});
    },fail);
  },[player,info,focus,samples,hover,fail]);
  useEffect(()=>{
    if (!data || !player) return;
    click.current=lnglat=>{
      const here=lnglat.toArray();
      const p=cell(info,here);
      if (tool==="candidates" && player.map.getLayer(faceId)) {
        const match=player.map.queryRenderedFeatures(player.map.project(here),{layers:[faceId]})[0];
        if (match) {select(Number(match.properties.i));setMessage("");return true;}
      }
      const i=nearestChannel(info,data,p,minArea,tool==="drainage"?6:0);
      if (i<0) {
        setMessage("Choose a surveyed cell inside the saved polygon.");
        return true;
      }
      setMessage(p===i ? "" : "Snapped "+number(distance(p,i,info.width),1)+" m to a flow line.");
      select(i);
      return true;
    };
    return ()=>{click.current=null;};
  },[click,player,info,data,minArea,tool,select]);
  useEffect(()=>{ if (target==null) setMessage(""); },[target]);
  return {focus,samples,message};
}

export function Profile({info, samples, focus, data, mode, profileMode, setProfile, setHover, clear}) {
  const [index,setIndex]=useState(null);
  const zs=samples.map(p=>p.z).filter(Number.isFinite);
  const low=Math.min(...zs), high=Math.max(...zs);
  const a=samples[0].d, b=samples.at(-1).d;
  const x=p=>38+348*(p.d-a)/(b-a||1), y=p=>14+75*(high-p.z)/(high-low||1);
  const path=samples.map((p,j)=>Number.isFinite(p.z) ?
    (j && Number.isFinite(samples[j-1].z)?"L":"M")+x(p)+" "+y(p) : "").join(" ");
  const sample=samples[index] || samples.find(p=>p.d===0);
  const area=focus.cells*.25;
  return <div className="lidar-profile">
    <div className="lidar-row"><strong>{reading("height",data.height[focus.i])}</strong>
      {mode!=="height" && <span>{reading(mode,data[mode]?.[focus.i])}</span>}
      <button onClick={clear}>Clear trace</button></div>
    <p>At this cell · <b>{area>=10000?number(area/10000,2)+" ha":number(area,2)+" m²"}</b> upstream {focus.cut?"· incomplete at survey edge":"· contained in grid"}<br/>
      <span className="lidar-cyan">Blue catchment</span> · White route to grid outlet</p>
    {focus.volume>0 && <p>Purple depression · {number(focus.volume,2)} m³ to spill · {number(focus.pondCells*.25,1)} m².
      {focus.pondEdge?" Edge estimate.":""} Geometric void only. Actual storage depends on leakage and overflow.</p>}
    <div className="lidar-row">
      <select aria-label="Profile direction" value={profileMode} onChange={e=>{setHover(null);setIndex(null);setProfile(e.target.value);}}>
        <option value="along">Along flow</option><option value="cross">Across channel</option>
      </select>
      <span>{number(sample.d,1)} m · {reading("height",sample.z)}</span>
    </div>
    <svg viewBox="0 0 400 112" role="img" aria-label="Unfilled terrain elevation profile in metres"
      onPointerLeave={()=>{setIndex(null);setHover(null);}}
      onPointerMove={e=>{
        const box=e.currentTarget.getBoundingClientRect(), px=(e.clientX-box.left)*400/box.width;
        const j=samples.reduce((best,p,i)=>Math.abs(x(p)-px)<Math.abs(x(samples[best])-px)?i:best,0);
        setIndex(j);setHover(samples[j].i);
      }}>
      <path d="M38 14H386 M38 89H386" stroke="#41605c" strokeDasharray="3,4" />
      <path d={path} fill="none" stroke="#7ee9cc" strokeWidth="2.2"/>
      <path d={"M"+x({d:0})+" 10V93"} stroke="#ff966f" strokeDasharray="4,2"/>
      {Number.isFinite(sample.z) && <circle cx={x(sample)} cy={y(sample)} r="3.5" fill="#fff"/>}
      <text x="0" y="16">{number(high,1)}</text><text x="0" y="90">{number(low,1)}</text>
      <text x="38" y="106">{number(a,1)} m</text><text x="386" y="106" textAnchor="end">+{number(b,1)} m</text>
      <text x="210" y="106" textAnchor="middle">{profileMode==="cross"?"Left to right looking downstream":"Upstream → downstream"}</text>
    </svg>
    <small>Original elevations · orange line at selected cell · heights exaggerated to fit.</small>
  </div>;
}
