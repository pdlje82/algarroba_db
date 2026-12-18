import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { bearings, allTerrain, north, south } from "./landscape.js";
import { presetConfig, resolveComparison, presets, sideColors, directionLabel } from "./comparison.js";
import { LocationBadge, LocationOptions } from "./location-options.jsx";
import { UseSelection } from "./analysis-location.jsx";
import "./comparison.css";

function AreaChoice({areas,value,change,label,note}) {
  const selected = areas.find(a=>a.id===value);
  const fires = areas.filter(a=>a.group==="Wildfires");
  return <div className="location-choice-row"><label><span className="location-choice">{label}<LocationBadge place={selected}/></span>
    <select aria-label={label} value={value} title={selected?.label} onChange={e=>change(e.target.value)}>
    <option value="region">Active study area</option>
    <LocationOptions areas={areas}/>
    {fires.length>0 && <optgroup label="Wildfires">
      {fires.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
    </optgroup>}
  </select></label>
    <UseSelection note={note} label={label} apply={()=>change("note:"+note.id)}/>
  </div>;
}

function Group({id,group,areas,edit,individual,mode,note}) {
  const {terrain:t}=group;
  const dirs=t.directions;
  const change=directions=>edit({directions});
  return <section className="cmp-group" style={{"--tint":sideColors[id==="B"?1:0]}}>
    <h3>{mode==="profile" ? "Selected terrain" : "Group "+id}<span>{directionLabel(dirs)}</span></h3>
    {individual && <AreaChoice label={"Location "+id} areas={areas} value={group.area} change={area=>edit({area})} note={note}/>}
    {mode!=="slopes" && <div className="cmp-direction">
      <div>{[allTerrain.directions,north,south].map(d=><button type="button" key={d.join()} onClick={()=>change(d)}
        aria-pressed={directionLabel(d)===directionLabel(dirs)}>{directionLabel(d)}</button>)}</div>
      <div role="group" aria-label={"Orientation "+id}>
        {bearings.map((label,j)=><button type="button" key={j} aria-pressed={dirs.includes(j)}
          onClick={()=>change(dirs.includes(j)?dirs.filter(k=>j!==k):[...dirs,j].sort())}>{label}</button>)}
      </div>
    </div>}
    {["Elevation","Slope"].map(axis=><div key={axis} className="cmp-range">
      <span>{axis} ({axis==="Elevation"?"m":"°"})</span>
      {["min","max"].map(edge=><label key={edge}>{edge==="min"?"Min":"Max"}
        <input aria-label={id+" "+edge+" "+axis.toLowerCase()} type="number" step="1" min="0"
          max={allTerrain["max"+axis]} value={t[edge+axis]}
          onChange={e=>edit({[edge+axis]:e.target.value})}/></label>)}
    </div>)}
  </section>;
}

export function ComparisonEditor({initial,areas,selection,filter,save,close,note}) {
  const dialog=useRef(null);
  const [draft,setDraft]=useState(initial);
  useEffect(()=>{
    const el=dialog.current;
    el.showModal();
    return ()=>el.close();
  },[]);
  const mode=draft.mode;
  const individual=mode==="places" || mode==="custom";
  const single=mode==="profile";
  const result=resolveComparison(draft,areas);
  function preset(next) {
    const nextConfig=presetConfig(next, draft.groups[0].area || selection, filter, areas);
    setDraft({...nextConfig, step:draft.step,boundaries:draft.boundaries});
  }
  function edit(index,patch) {
    const groups=draft.groups.map((g,i)=>{
      if (patch.area) return (i===index || !individual) ? {...g,area:patch.area} : g;
      const key=Object.keys(patch)[0];
      const linked=mode==="slopes" || (mode==="elevation" && !key.endsWith("Elevation")) ||
        (mode==="places" && draft.linked) || (mode==="custom" && draft.linked && key!=="directions");
      return i===index || linked ? {...g,terrain:{...g.terrain,...patch}} : g;
    });
    setDraft({...draft,groups});
  }
  function link(enabled) {
    const [a,b]=draft.groups;
    const terrain={...a.terrain,...(mode==="custom" && {directions:b.terrain.directions})};
    setDraft({...draft, linked:enabled,groups:enabled?[a,{...b,terrain}]:[a,b]});
  }
  return createPortal(<dialog className="cmp-dialog" ref={dialog} aria-labelledby="cmp-title" onCancel={close}>
    <form onSubmit={e=>{e.preventDefault(); if (!result.error) save(draft);}}>
      <header><div><h2 id="cmp-title">Compare terrain and locations</h2>
        <p>Applies to the analysis charts. Your map view stays in place.</p></div>
        <button type="button" aria-label="Close comparison settings" onClick={close}>×</button></header>
      <div className="cmp-body">
        <nav aria-label="Compare by">{Object.entries(presets).map(([key,title])=>
          <button type="button" key={key} aria-pressed={key===mode} onClick={()=>preset(key)}>{title}</button>)}</nav>
        {note && <p className="location-selection">Toolbar selection · {note.geometry.type==="Polygon" ? "Region" : "Probe"} · <b>{note.properties.name}</b></p>}
        {!individual && <AreaChoice label="Study location" areas={areas} value={draft.groups[0].area} change={area=>edit(0,{area})} note={note}/>}
        <div className={"cmp-groups"+(single?" single":"")}>
          {draft.groups.slice(0,single?1:2).map((group,i)=><Group id={i?"B":"A"} key={i} group={group}
            areas={areas} individual={individual} mode={mode} note={note} edit={patch=>edit(i,patch)}/>)}
        </div>
        {mode==="slopes" && <p>NW, N, NE versus SW, S, SE. Both groups use the same elevation and slope limits. Slopes below 5° count as flat.</p>}
        {mode==="elevation" && <p>Elevation limits include both endpoints. Direction and slope stay linked. Use adjacent ranges such as 400–899 and 900–1,299 m.</p>}
        {individual && <label className="cmp-check"><input type="checkbox" checked={draft.linked} onChange={e=>link(e.target.checked)}/>
          {mode==="places"?"Use the same terrain filters for both locations":"Link elevation and slope limits"}</label>}
        {!single && mode!=="elevation" && <div><label className="cmp-check">
          <input type="checkbox" checked={draft.match} onChange={e=>setDraft({...draft,match:e.target.checked})}/>
          Match elevation distributions</label>
          <p>Each shared 100 m band contributes the same weight on each side, limited by the smaller area. Unshared heights drop out.</p></div>}
        {!single && mode!=="elevation" && <label className="cmp-check"><input type="checkbox" checked={draft.profile}
          onChange={e=>setDraft({...draft,profile:e.target.checked})}/>Show both groups as elevation profiles</label>}
        {draft.profile && <div className="cmp-bands">
          <label>Elevation intervals<select aria-label="Elevation intervals" value={draft.step} onChange={e=>setDraft({...draft,step:e.target.value})}>
            <option value="custom">Custom boundaries</option>
            {[100,200,250,500].map(m=><option value={m} key={m}>Every {m} m</option>)}</select></label>
          {draft.step==="custom" && <label>Start of each higher band (m)
            <input value={draft.boundaries} onChange={e=>setDraft({...draft,boundaries:e.target.value})}/></label>}
          <p>These are numerical elevation bands. Local bioclimatic belts can shift with aspect and climate.</p>
        </div>}
        {result.error && <p className="cmp-error" role="alert">{result.error}</p>}
      </div>
      <footer><button type="button" onClick={close}>Cancel</button>
        <button type="submit" className="cmp-primary" disabled={!!result.error}>{draft.profile?"Build profile":"Compare groups"}</button></footer>
    </form>
  </dialog>,document.body);
}

export function GroupSummary({config,resolved,edit,finish}) {
  return <div className="cmp-strip">
    {Object.entries(resolved.locations || {}).map(([key,place],i)=>
      <div className="cmp-location" key={key} title={resolved.descriptions[key]} style={{color:sideColors[i]}}>
        <b>{resolved.pair?(i?"B · ":"A · "):""}{place.name}</b>
        <LocationBadge place={place}/>
        {resolved.filters[key] && <span>{resolved.filters[key]}</span>}
      </div>)}
    {config.match && <strong>Matched · 100 m</strong>}
    <button type="button" onClick={edit}>Edit groups</button>
    <button type="button" onClick={finish}>End comparison</button>
  </div>;
}
