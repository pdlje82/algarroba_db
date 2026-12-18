import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, readPreferences, storePreferences } from "./eco.js";
import { products } from "./lidar.js";
import { ScaleControl, ColourRamp } from "./result-scale.jsx";
import { LocalResultGuide } from "./result-guide.jsx";
import { scaleSpec } from "./result-scale.js";
import { fogTypes } from "./fog.js";
import { kinds, resultNames, preferences, groupRuns, visibleRuns, focusRun, fitResults, fogModes, resultKey } from "./result-layers.js";

export function useResults(ecology, panel, player, split) {
  const [inventory, setInventory] = useState(null);
  const [state, set] = useState(() => preferences(ecology ? readPreferences(resultKey) : {}));
  const [look, setLook] = useState("blend");
  const [errors, setErrors] = useState({});
  const [ranges, setRanges] = useState({});
  const reportRange = useCallback((kind,key,mode,values) => {
    setRanges(prev=>({...prev,[kind]:{key,mode,values}}));
  },[]);
  const setScale = (kind,mode,setting) => set(prev => {
    const layer=prev[kind];
    return {...prev,[kind]:{...layer,scales:{...layer.scales,[mode]:setting}}};
  });
  const select = kind=>set(prev=>({...prev,active:kind}));
  const [revision, refresh] = React.useReducer(n => n+1, 0);
  const [opening, setOpening] = useState(null);
  const [launch, setLaunch] = useState(null);
  const notify = useCallback((key,text) => setErrors(e => e[key] === text ? e : {...e,[key]:text}),[]);
  useEffect(() => {
    if (ecology) notify("settings",storePreferences(state,resultKey) ? "" : "Display settings last for this session only.");
  },[ecology,state]);
  useEffect(() => {
    if (!ecology) return;
    const c = new AbortController();
    let timer;
    async function update() {
      try {
        const response = await api("analysis-results",null,null,c.signal);
        if (c.signal.aborted) return;
        setInventory(response);
        notify("index","");
      } catch(e) { if (!c.signal.aborted) notify("index",e.message); }
      if (!c.signal.aborted) timer = setTimeout(update,panel === "results" || opening ? 6000 : 30000);
    }
    update();
    return () => { c.abort(); clearTimeout(timer); };
  },[panel,ecology,revision,opening]);
  const rows = inventory?.runs || [];
  const groups = {}, visible = {};
  for (const kind of kinds) {
    groups[kind] = groupRuns(rows,kind,state[kind]);
    visible[kind] = visibleRuns(groups[kind],state[kind].focus);
  }
  const enabled = kinds.filter(kind => state[kind].enabled && visible[kind].length);
  const any = !!enabled.length;
  useEffect(() => {
    if (panel !== "results" || !any || split && look === "swipe") setLook("blend");
  },[panel,any,split,look]);
  useEffect(() => {
    if (panel !== "lidar" && panel !== "fogLocal") setLaunch(null);
    if (panel !== "results") setOpening(null);
  },[panel]);
  const modify = (kind, patch) => set(prev => ({...prev,[kind]:{...prev[kind],...patch}}));
  function focus(kind, row, patch={}) {
    const group = groups[kind].find(g => g.id === row.region);
    const options = focusRun(state[kind],row,group?.runs[0]);
    set({...state,active:kind,[kind]:{...options,...patch}});
    setLook("blend");
  }
  useEffect(() => {
    if (!opening || !inventory || !player || panel !== "results") return;
    const found = rows.find(row => row.key === opening.key);
    if (found) {
      focus(found.kind,found,opening.patch);
      fitResults(player,[found]);
      setOpening(null);
    }
  },[opening,inventory,player,panel]);

  function activate(kind, toggle=false) {
    if (!groups[kind].length) {
      set({...state,active:kind});
      return;
    }
    const own = state[kind], other = kind === "terrain" ? "fog" : "terrain";
    const turnOn = !(toggle && own.enabled && visible[kind].length);
    const next = {...state,active:turnOn || !state[other].enabled ? kind : other,
      [kind]:{...own,enabled:turnOn,hidden:turnOn && !visible[kind].length ? [] : own.hidden}};
    if (!toggle && !own.enabled) next[other] = {...state[other],enabled:false};
    set(next);
    if (turnOn && !any) fitResults(player,(visible[kind].length ? visible[kind] : groups[kind].map(g => g.selected)));
    setLook("blend");
  }
  return {state, groups, visible, modify, activate, focus, errors, notify, enabled, any, look, setLook,
    ranges, reportRange, setScale, select,
    runs:inventory?.runs, skipped:inventory?.skipped, refresh, loading:!inventory, launch, setLaunch, opening, setOpening};
}

function Eye({checked}) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
    <path d="M2 12Q12 -3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/>
    {!checked && <path d="M3 3L21 21" strokeWidth="2.5"/>}
  </svg>;
}

const title = k => resultNames[k];
const stamp = t => t.replace("T"," ")+":00";
const period = r => stamp(r.first)+(r.hours > 1 ? " – "+stamp(r.last) : "")+" UTC";
export function subtitle(groups) {
  if (!groups.length) return "No saved regions";
  const sizes = [...new Set(groups.map(g => g.selected.metres))];
  return groups.length+" region"+(groups.length>1 ? "s" : "")+" · "+sizes.join(" / ")+" m";
}

function ResultList({results}) {
  return <div className="res-list">
    {kinds.map(kind => {
      const row = results.state[kind], groups = results.groups[kind];
      const shown = row.enabled && !!results.visible[kind].length;
      return <div key={kind} data-active={results.state.active===kind}>
        <button type="button" className="res-eye" aria-label={"Show "+title(kind)} aria-pressed={shown}
          disabled={!groups.length} onClick={() => results.activate(kind,true)}><Eye checked={shown}/></button>
        <button type="button" className="res-name" onClick={()=>results.activate(kind)}>
          <i data-kind={kind}/><span><b>{title(kind)}</b><small>{subtitle(groups)}</small></span>
        </button>
      </div>;
    })}
  </div>;
}

function RunRow({group, results, player, active}) {
  const {id,selected:r,runs,visible} = group;
  const k = r.kind, options = results.state[k];
  const shown = visible && options.enabled;
  const percent = k === "terrain" ? 100*r.covered/r.cells : r.coverage[options.mode];
  const latest = runs[0].key === r.key;
  return <div className="res-run" data-active={active}>
    <div className="res-line">
      <button type="button" className="res-eye" aria-label={"Show region "+r.name} aria-pressed={shown}
        onClick={()=> shown ? results.modify(k,{hidden:[...options.hidden,id]}) : results.focus(k,r)}><Eye checked={shown}/></button>
      <button type="button" className="res-focus" aria-pressed={active} onClick={()=>results.focus(k,r)}>{r.name}</button>
      <button type="button" onClick={()=>{results.focus(k,r);fitResults(player,[r]);}}>Fit</button>
    </div>
    <div className="res-body">
      <small className={percent < 100 ? "eco-caution" : ""}>{r.metres} m · {percent?.toFixed(1) ?? "—"}% {k==="terrain"?"surveyed":"cell-hours covered"}
        {r.missing>0 && " · "+r.missing+" missing tile"+(r.missing>1?"s":"")}</small>
      {k==="fog" && <small>{period(r)}</small>}
      {k==="terrain" && <a className="res-terrain-link" href={"?area=andarax&terrain="+encodeURIComponent(r.key)}
        target="_blank" rel="noopener noreferrer" aria-label={"Open terrain viewer for "+r.name+" in a new tab"}>
        Open terrain viewer ↗</a>}
      {runs.length>1 ? <select aria-label={"Saved run for "+r.name} value={r.key}
        onChange={e => results.focus(k,runs.find(v=>v.key===e.target.value))}>
        {runs.map((row,i)=><option key={row.key} value={row.key}>
          {i===0?"Latest":"Earlier "+i} · {row.metres} m · {k==="fog"?period(row):stamp(row.created.slice(0,13))+" UTC"}
        </option>)}
      </select> : <small>Saved {r.created.slice(0,10)}</small>}
      {!latest && <small className="eco-caution">Earlier run · The boundary or inputs may differ.</small>}
    </div>
  </div>;
}

function displayScale(k,results) {
  const options = results.state[k], {mode}=options;
  const run = results.visible[k].at(-1) || results.groups[k][0]?.selected;
  const reading = results.ranges[k];
  const observed = reading?.key===run?.key && reading?.mode===mode ? reading.values : undefined;
  return {kind:k, mode, run, observed, setting:options.scales[mode]};
}

export function ResultKeys({results,inspect}) {
  if (results.look==="base") return null;
  return results.enabled.map(k=>{
    if (!results.state[k].opacity || results.errors[k]) return null;
    const {mode,run,observed,setting}=displayScale(k,results);
    const {domain}=scaleSpec(k,mode,run,observed,setting);
    const name=k==="fog" ? fogTypes[mode][0] : products[mode][0];
    return <button type="button" className="result-key" key={k} aria-label={"Edit "+title(k)+" colours"}
      title={title(k)+" · "+name+" · Change colour scale and opacity"}
      onPointerDown={e=>e.stopPropagation()} onClick={()=>inspect({id:"result-"+k})}>
      <span>{title(k)} · {name}</span>
      <ColourRamp kind={k} mode={mode} domain={domain} compact/>
    </button>;
  });
}

export function ResultStyle({kind:k,results}) {
  const options=results.state[k], terrain=k==="terrain", scale=displayScale(k,results);
  const change = patch=>results.modify(k,patch);
  return <div className="result-style">
      <label className="res-control">Map
        <select value={options.mode} aria-label={title(k)+" map"} onChange={e=>change({mode:e.target.value})}>
          {terrain ? Object.entries(products).map(([v,[label]])=><option key={v} value={v}>{label}</option>) :
            fogModes.map(v=><option key={v} value={v}>{fogTypes[v][0]}</option>)}
        </select>
      </label>
      {scale.run && <label className="res-control">Opacity<input type="range" min="0" max="100" step="1"
        aria-label={title(k)+" opacity"} value={options.opacity} onChange={e=>change({opacity:+e.target.value})}/>
        <output>{options.opacity}%</output></label>}
      {scale.run && <ScaleControl {...scale} change={setting=>results.setScale(k,scale.mode,setting)}/>}
      {!scale.run && scale.mode==="flow" && <ColourRamp kind={k} mode={scale.mode}/>}
      <LocalResultGuide {...scale}/>
      {terrain && scale.run && <>
        <label><input type="checkbox" checked={options.streams} onChange={e=>change({streams:e.target.checked})}/> Runoff paths · ≥{options.minArea.toLocaleString("en-GB")} m²</label>
        <label><input type="checkbox" checked={options.walls} onChange={e=>change({walls:e.target.checked})}/> Potential walls · score ≥{options.minScore}</label>
        <small>{options.streams && "Cyan paths have mapped catchments. Amber paths may continue beyond coverage. "}
          {options.walls && "Dots mark unverified terrain steps. Open analysis to adjust scores for this layer."}</small>
      </>}
  </div>;
}

export function ResultControls({results,player,base,chooseBase,underlays,split,openStudy,still}) {
  const {state,visible,groups,errors,look,setLook,any} = results;
  const k = state.active, terrain = k==="terrain", options = state[k], selected = visible[k];
  const run = selected.at(-1) || groups[k][0]?.selected;
  const partial = terrain && selected.some(r=>r.covered<r.cells);
  const mixed = !terrain && new Set(selected.map(r=>r.first+r.last)).size>1;
  return <div className="result-controls">
    <section>
      <div className="res-line"><b>Analysis layers</b><button type="button" onClick={results.refresh}>Refresh</button></div>
      <ResultList results={results}/>
      <small>Use the eye to combine layers. Select a name to bring it to the front.</small>
      {Object.values(errors).filter(Boolean).map((text,i)=><p key={i} role="status" className="eco-caution">{text}</p>)}
      {results.loading && !errors.index && <p role="status">Reading saved studies…</p>}
      {results.opening && <p role="status" className="eco-caution">Looking for the completed study in the archive…</p>}
      {!!results.skipped && <p className="eco-caution">{results.skipped} incomplete or unreadable studies skipped.</p>}
    </section>
    <section>
      <div className="res-line"><b>{title(k)}</b><button type="button" className="eco-primary" onClick={()=>openStudy(k,run)}>
        {run?"Open analysis":"New analysis"}</button></div>
      <ResultStyle kind={k} results={results}/>
    </section>
    <section>
      <div className="res-line"><b>Saved regions</b><button type="button" disabled={!selected.length}
        onClick={()=>fitResults(player,selected)}>Fit visible</button></div>
      {groups[k].map(group=><RunRow key={group.id} group={group} results={results} player={player}
        active={group.visible && options.enabled && group.id===run.region}/>)}
      {!groups[k].length && <p>Save a polygon in Probes &amp; Regions, then run {title(k)}. Each completed study appears here automatically.</p>}
      {groups[k].length>1 && <small>In overlaps the focused region supplies each available value once. Gaps reveal other surveyed cells or the reference.</small>}
    </section>
    <section>
      <div className="res-line"><b>Reference map</b></div>
      <select aria-label="Reference below results" value={base} onChange={e=>chooseBase(e.target.value)}>
        {underlays.map(l=><option value={l.id} key={l.id}>{l.id==="al20-pnoa-current"?"PNOA orthophoto · saved":l.title}</option>)}
      </select>
      <div className="res-actions">
        {[["blend","Blend"],["swipe","Swipe"],["base","Base only"],["solo","Results only"]].map(([id,label])=>
          <button key={id} type="button" aria-pressed={look===id} disabled={!any || still || (id==="swipe" && split)}
            onClick={()=>setLook(id)}>{label}</button>)}
      </div>
      <small>Probes and the timeline follow the underlying map. Saved studies keep their own dates.</small>
      {split && <p>Close the side-by-side comparison to swipe.</p>}
      {still && <p className="eco-caution">Local overlays require the interactive map.</p>}
      {look==="solo" && <p>Background images hidden. Map labels, outlines and notes have their own switches.</p>}
      {look==="base" ? <p>Results temporarily hidden. Choose Blend to restore them.</p> :
        run && (!options.enabled || !selected.length || !options.opacity) && <p className="eco-caution">
          {!options.opacity?"Increase opacity to see this layer.":"Use the eye to show this layer or one of its regions."}</p>}
      {partial && <p className="eco-caution">Partial survey · Missing cells are transparent. A blank area gives no evidence about runoff or walls.</p>}
      {mixed && <p className="eco-caution">Different study periods. Compare frequencies only for matching dates.</p>}
    </section>
  </div>;
}

export function SwipeHandle({position, change}) {
  const ref = useRef(null);
  function drag(e) {
    const bounds = ref.current.parentElement.getBoundingClientRect();
    change(Math.round(Math.min(98,Math.max(2,100*(e.clientX-bounds.left)/bounds.width))));
  }
  return <div ref={ref} className="res-divider" style={{left:position+"%"}}>
    <button type="button" role="slider" aria-label="Swipe between reference and results" aria-valuenow={position}
      aria-valuemin={2} aria-valuemax={98} onKeyDown={e=>{
        if (e.key==="ArrowLeft" || e.key==="ArrowRight") {
          e.preventDefault(); change(Math.max(2,Math.min(98,position+(e.key==="ArrowLeft"?-2:2))));
        }
      }} onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);drag(e);}}
      onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId)) drag(e);}}>‹ ›</button>
  </div>;
}
