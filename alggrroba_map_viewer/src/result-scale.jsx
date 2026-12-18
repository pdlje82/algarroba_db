import React, { useEffect, useState } from "react";
import { products, reading } from "./lidar.js";
import { fogColours, scaleSpec } from "./result-scale.js";
import "./result-scale.css";

// Keep incomplete decimal input editable. Only publish a valid interval.
function Endpoint({name,value,min,max,edit}) {
  const [draft,setDraft] = useState(null);
  const number = Number(draft);
  const invalid = draft!==null && (draft==="" || !Number.isFinite(number) || number<min || number>max);
  return <input type="number" step="any" aria-label={name} aria-invalid={invalid}
    min={Number.isFinite(min)?min:undefined} max={Number.isFinite(max)?max:undefined}
    value={draft ?? value} onBlur={()=>setDraft(null)}
    onKeyDown={e=>{ if (e.key==="Enter") e.currentTarget.blur(); }}
    onChange={e=>{
      const v=e.currentTarget.valueAsNumber;
      setDraft(e.currentTarget.value);
      if (Number.isFinite(v) && v>=min && v<=max) edit(v);
    }}/>;
}

function Dial({spec,change,label}) {
  const {domain:[low,high],bounds,log}=spec;
  const from = log ? Math.log10 : n=>n;
  const to = log ? n=>10**n : n=>n;
  // Give even a fraction of a percent enough room to drag. Keep this
  // window stable while dragging. Typing a wider range expands it.
  const [track,setTrack]=useState(()=>{
    const pad=(from(high)-from(low))*.5;
    return [Math.max(bounds[0],to(from(low)-pad)),Math.min(bounds[1],to(from(high)+pad))];
  });
  useEffect(()=>{
    if (low<track[0] || high>track[1]) setTrack([Math.min(low,track[0]),Math.max(high,track[1])]);
  },[low,high,track]);
  const start=from(track[0]), span=from(track[1])-start;
  const position=v=>Math.max(0,Math.min(10000,Math.round((from(v)-start)*10000/span)));
  const edit=(index,v)=>{
    const custom=index===0?[v,high]:[low,v];
    if (custom[0]<custom[1]) change({style:"custom",custom});
  };
  return <div className="scale-dial">
    <div className="scale-track" style={{"--lo":position(low)/10000,"--hi":position(high)/10000}}>
      {[low,high].map((v,index)=><input type="range" min="0" max="10000" step="1" key={index}
        aria-label={label+(index?" upper limit":" lower limit")} value={position(v)} aria-valuetext={String(v)}
        onChange={e=>{
          const pos=+e.target.value;
          const val=pos===0?track[0]:pos===10000?track[1]:Number(to(start+span*pos/10000).toPrecision(6));
          edit(index,val);
        }}/>)}
    </div>
    <div className="scale-values">
      <Endpoint name={label+" minimum"} value={low} min={bounds[0]} max={high-(Math.abs(high)||1)*Number.EPSILON} edit={v=>edit(0,v)}/>
      <span>to</span>
      <Endpoint name={label+" maximum"} value={high} min={low+(Math.abs(low)||1)*Number.EPSILON} max={bounds[1]} edit={v=>edit(1,v)}/>
    </div>
    <small>Type to widen the range. Values outside it use the end colours.</small>
  </div>;
}

const precision = r => Math.min(12,Math.max(2,2-Math.floor(Math.log10(r[1]-r[0]))));
const rounded = r => r.map(v=>Number(v.toFixed(precision(r))));

export function ColourRamp({kind,mode,domain,preview,compact=false}) {
  const fog=kind==="fog";
  const colours=fog?fogColours:products[mode][4];
  if (mode==="flow") return <span className={"flow-compass"+(compact?" flow-compact":"")} aria-label="Flow direction key">
    {(compact ? [6,7,0,1,2,3,4,5,8] : [5,6,7,4,8,0,3,2,1]).map(code=>
      <span key={code}><i style={{background:colours[code]}}/>{reading(mode,code)}</span>)}
  </span>;
  const format=v=>fog?v+"%":reading(mode,v,precision(domain));
  const [lo,hi]=rounded(domain);
  return <span className={"res-ramp"+(preview?" lf-map-key":"")}>
    {format(lo)}<i style={{background:"linear-gradient(90deg,"+colours.join(",")+")"}}/>{format(hi)}
  </span>;
}

export function ScaleControl({kind,mode,run,observed,setting,change,preview=false}) {
  const spec = scaleSpec(kind,mode,run,observed,setting);
  const {style,domain,local,custom}=spec;
  const fog=kind==="fog", categorical=mode==="flow";
  const label=preview?"Preview scale":fog?"Fog scale":"Terrain scale";
  const choices=[["full",fog?"0–100%":"Standard"],["local","Local scale"],["custom","Custom"]];
  return <div className="result-scale">
    {!categorical && <div role="group" aria-label={label} className="scale-options">
      {choices.map(([id,text])=><button type="button" key={id} aria-pressed={style===id}
        title={id==="local"?"Use the lowest and highest values in the focused region":id==="custom"?"Drag the two limits or type exact values":"Restore the standard colour scale"}
        onClick={()=>change({style:id,custom:id==="custom" ? custom || rounded(local || domain) : custom})}>{text}</button>)}
    </div>}
    <ColourRamp {...{kind,mode,domain,preview}}/>
    {style==="custom" && <Dial key={mode+run.key} spec={spec} change={change} label={label}/>}
    {style==="local" && <small>{local ? (preview?"Show on map keeps this range":"Range from "+run.name) :
      observed===undefined ? "Show this layer to read the local range." : "No local variation. Using the standard range."}</small>}
  </div>;
}
