import React, { useEffect, useMemo, useState } from "react";
import { api, number, size } from "./eco.js";
import { CnigAccount, useCnig } from "./cnig-account.jsx";
import { LocationLink } from "./analysis-location.jsx";
import { cell, coordinates, distance, nearestChannel, products, rank, reading, terms } from "./lidar.js";
import { observedRange, scaleSpec } from "./result-scale.js";
import { ScaleControl } from "./result-scale.jsx";
import { LocalResultGuide } from "./result-guide.jsx";
import { Profile, useTerrainOverlay } from "./lidar-map.jsx";
import { surveyGrid } from "./terrain-elevation.js";
import "./lidar.css";

const call = (action,body,token,signal)=>api("lidar-"+action,body,token,signal);
const base = key=>"/api/eco/lidar/"+key+"/";
const percent = (covered,cells)=>covered < cells && covered/cells >= .9995 ? ">99.9%" : number(100*covered/cells,1)+"%";
const coverage = p=>percent(p.covered,p.cells);
const errorText=e=>/Unknown import endpoint|Unknown analysis/.test(e.message)
  ? "Reopen the viewer from its launcher once to enable the new terrain tools." : e.message;

function TerrainWarning({message,children}) {
  const [title,...lines]=message.split("\n");
  return <div className="lidar-warning" role="alert">
    <strong>{title}</strong>
    {lines.map((line,i)=>{
      const parts=line.split(" · ");
      return parts.length===2
        ? <div className="lidar-check" key={i}><span>{parts[0]}</span><b>{parts[1]}</b></div>
        : <div key={i}>{line}</div>;
    })}
    {children}
  </div>;
}

function TerrainFailure({job,plan}) {
  const {label, error} = job;
  const previous = /^(Downloading|Retrying) CNIG (\d+)\/(\d+) · (.+)$/.exec(label);
  const transfer = job.transfer || (previous && {
    number:previous[2], total:previous[3], attempt:previous[1]==="Retrying" ? 2 : 1, sheet:previous[4],
  });
  if (!transfer && !error?.includes("CNIG")) {
    return <TerrainWarning message={error || "Terrain preparation stopped."}/>;
  }
  // Existing viewers and older jobs may only have a message, without a
  // recorded cause or filename. Distinguish the next sheet from a failed one.
  const legacy = error === "Could not complete the CNIG request. Check the portal and retry.";
  const reason = legacy ? "This earlier attempt did not record the cause.\nOnce the catalogue opens, select Download & analyse to retry." : error;
  return <TerrainWarning message={"CNIG download stopped\n" + (reason || label)}>
    <div className="lidar-transfer">
      {transfer ? <>
        <b>Sheet {transfer.number} of {transfer.total} · {transfer.attempt===2 ? "Retried once" : "First attempt"}</b>
        <code>{transfer.sheet}</code>
        {transfer.previousError && transfer.previousError!==error && <details>
          <summary>First attempt</summary>
          <p>{transfer.previousError}</p>
        </details>}
      </> : plan.missing?.[0] &&
        <span>Next missing sheet <code>{plan.missing[0]}</code></span>}
      {plan.catalogue && <a target="_blank" rel="noreferrer" href={plan.catalogue}>Open CNIG catalogue ↗</a>}
    </div>
  </TerrainWarning>;
}

async function get(url,signal) {
  const r=await fetch(url,{signal});
  if (!r.ok) throw new Error("Cannot read the local terrain result. Check the archive and retry.");
  return r;
}

function Source({p}) {
  return <details className="lidar-source" open={!p.index}>
    <summary>Survey files · {p.sources.length} local{p.missing?.length?" · "+p.missing.length+" missing":""}</summary>
    {p.sources.map(s=><div key={s.name}>{s.name} {s.year && "· "+s.year}</div>)}
    {p.missing?.map(name=><div key={name} className="eco-caution">{name}</div>)}
    {!p.index && <p>Sheet index unavailable. Only local survey files can be checked.</p>}
    <p>For a manual download, find the exact filename in the <a target="_blank" rel="noreferrer" href={p.catalogue}>CNIG 0.5 m catalogue ↗</a>.
      Save the original GeoTIFF in Downloads or <code>regional/lidar/sources</code>, then recheck files.</p>
    <small>IGN · PNOA · MDT50cm-cob3 · CC BY 4.0 scne.es</small>
  </details>;
}

export function LocalTerrain({regions,targetRegion,onRegionChange,player,click,notes,in3D,enhanced,token,publish,launch,showResult,scales,setScale}) {
  // Undefined follows the toolbar. A saved result or a started job owns its
  // region until the user deliberately changes or relinks this tool.
  const [fixed,setFixed]=useState(launch?.row?.region);
  const linked=fixed===undefined;
  const region=linked ? targetRegion : fixed;
  const [request,setRequest]=useState(0);
  const [status,setStatus]=useState(null);
  const [job,setJob]=useState(null);
  const [error,setError]=useState("");
  const [opened,setOpened]=useState(launch?.row?.key || "");
  const [busy,setBusy]=useState(false);
  const chosen=region===undefined && regions.length===1 ? regions[0] : regions.find(r=>r.id===region);
  const id=chosen?.id;
  const geometry=JSON.stringify(chosen?.geometry);
  const plan=status?.plan, running=job?.state==="running";
  const missing=plan?.missing?.length || 0;
  const partial=plan && (plan.covered<plan.cells || plan.marginCovered<plan.marginCells);
  // A transfer can add sheets before it stops. The study key then changes,
  // while the running job retains the key from the original estimate.
  const current=plan && job && (job.key===plan.key || (job.region===id && (running || !!missing || !status.ready)));
  const failed=current && job.state==="failed";
  const cnig=useCnig((missing && !running || !regions.length && !opened) ? token : null);
  const needsAuth=failed && job.needsAuth && !!missing && !cnig.status?.connected;
  const inspectSurvey=!!(current && (running || failed || job.state==="cancelled") || missing && !launch?.row);
  const recheck=()=>setRequest(v=>v+1);
  useEffect(()=>{
    const saved = !request && launch?.row && launch.row.region === region ? launch.row.key : "";
    setStatus(null);setOpened(saved);setError("");
    if (!id || !token) return;
    const c=new AbortController();
    call("plan",{region:id},token,c.signal).then(result=>{
      if(c.signal.aborted) return;
      setStatus(result);setJob(result.job);
      if (result.ready || result.job?.state==="running") setFixed(id);
      if (!saved && result.ready) setOpened(result.plan.key);
    }).catch(e=>{if (!c.signal.aborted) setError(errorText(e));});
    return ()=>c.abort();
  },[id,geometry,token,request]);
  useEffect(()=>{
    if (!running || !token) return;
    let done=false, timer;
    async function poll() {
      try {
        const next=await call("status",{},token);
        if (done) return;
        setJob(next);
        if (next.state==="running") timer=setTimeout(poll,1200);
        else recheck();
      } catch(e) { if (!done) {setError(errorText(e));setJob(null);} }
    }
    timer=setTimeout(poll,800);
    return ()=>{done=true;clearTimeout(timer);};
  },[running,token]);
  async function run(cancel,download=false) {
    setFixed(id);
    setBusy(true);setError("");
    try {
      const result=await call(cancel?"cancel":"start",cancel?{key:job.key}:
        {region:id,key:plan.key,covered:plan.covered,download},token);
      setJob(result);
      if (result.state!=="running") recheck();
    } catch(e) {setError(errorText(e));}
    finally {setBusy(false);}
  }
  if (!regions.length && !opened) return <div className="lidar-work"><div>
    <p>Use Probes &amp; Regions to draw and save a polygon. Then open Local terrain here.</p>
    <CnigAccount compact account={cnig}/>
  </div></div>;
  const source=<div className="lidar-setup">
    {!id && !opened && <p>Terrain needs an area. Choose a saved polygon to check its survey coverage.</p>}
    {id && !plan && !error && <p role="status">Reading survey coverage…</p>}
    {plan && <>
      <div className="lidar-row"><b>{number(plan.cells/40000,2)} ha · 0.5 m</b>
        <span className={plan.covered<plan.cells?"eco-caution":"lidar-cyan"}>{coverage(plan)} covered</span>
      </div>
      <div className="lidar-row">
        <span>Drainage margin · {plan.margin} m</span>
        {plan.marginCells>0 && <span className={plan.marginCovered<plan.marginCells?"eco-caution":"lidar-cyan"}>
          {percent(plan.marginCovered,plan.marginCells)} covered</span>}
      </div>
      {running ? <><p role="status">{job.label}</p>
        <progress aria-label="Terrain preparation" value={job.step || undefined} max="7"/>
        {current && <button onClick={()=>run(true)} disabled={busy}>Stop calculation</button>}</> : <>
        {current && job.state==="cancelled" && <p role="status">{job.label}</p>}
        {failed && (!job.needsAuth || needsAuth) && <TerrainFailure job={job} plan={plan}/>}
        {!!missing && <>
          <div className="lidar-row"><b>{missing} missing {missing===1?"sheet":"sheets"}</b>
            <span>Est. {size(plan.downloadBytes)}</span></div>
          <CnigAccount compact account={cnig} needsAuth={needsAuth} disabled={busy}/>
        </>}
        {(!status.ready || !!missing) && <small>Allow up to {size(plan.maxBytes)} for maps.
          {partial && " Gaps can cut off upstream drainage."}</small>}
        <div className="lidar-actions">
          {!!missing && <button className="lidar-primary" disabled={busy || !cnig.canDownload || needsAuth}
            onClick={()=>run(false,true)}>Download &amp; analyse</button>}
          {!status.ready && plan.covered>0 && <button className={missing?"":"lidar-primary"} disabled={busy}
            onClick={()=>run(false)}>{partial || missing?"Prepare available area":"Prepare terrain & drainage"}</button>}
        </div>
        {failed && job.needsAuth && cnig.status?.connected && !!missing && <p role="status">Session saved. You can retry the download.</p>}
        {!missing && !plan.covered && <p className="eco-caution">No usable terrain in this region. Check the survey files.</p>}
      </>}
      <Source p={plan}/>
      {!!status.previous?.length && <select aria-label="Saved terrain study" value={opened} onChange={e=>{setFixed(id);setOpened(e.target.value);}}>
        <option value={status.ready?plan.key:""}>{status.ready?"Current survey":"Open earlier study…"}</option>
        {status.previous.map(p=><option key={p.key} value={p.key}>{p.created.slice(0,10)} · {coverage(p)} · earlier boundary or files</option>)}
      </select>}
    </>}
  </div>;
  return <div className="lidar-work">
    <div className="lidar-region">
      <label>Region of interest
        <select aria-label="Local terrain region" value={id || ""} disabled={busy || running}
          onChange={e=>{
            if (linked) onRegionChange(e.target.value);
            else setFixed(e.target.value);
          }}>
          {!id && <option value="">{opened?"Saved study · Original region removed":"Choose a saved region"}</option>}
          {regions.map(r=><option key={r.id} value={r.id}>{r.properties.name}</option>)}
        </select>
      </label>
      <LocationLink label="local terrain" linked={linked} change={next=>setFixed(next ? undefined : id || "")}
        disabled={busy || running} reason={busy || running ? "The current run keeps its original region." : undefined}/>
      <button type="button" onClick={recheck} disabled={!id || busy || running}>Recheck files</button>
      {opened && !linked && targetRegion && targetRegion!==id &&
        <small>Saved result · Link to switch to the selected region.</small>}
    </div>
    {error && <TerrainWarning message={error}/>}
    {!opened ? <>{(!error || plan) && source}<div className="lidar-help"><h3>Where does water collect?</h3>
      <p>Load a bare-earth survey for a saved region. Follow potential runoff, inspect an elevation profile and check steps that might be retaining walls.</p>
      <p>All terrain products use the original 0.5 m spacing. Large regions can be split into smaller saved polygons.</p></div></> :
      <Study key={opened} study={opened} {...{source,player,click,notes,in3D,enhanced,token,publish,launch,showResult,scales,setScale,inspectSurvey,missing}} earlier={opened!==plan?.key}/>}
  </div>;
}

function Study({study,token,source,player,click,notes,in3D,enhanced,earlier,publish,launch,showResult,scales,setScale,inspectSurvey,missing}) {
  const [info,setInfo]=useState(null), [data,setData]=useState(null);
  const [error,fail]=useState(""), [mode,setMode]=useState(launch?.mode || "relief");
  const [weights,setWeights]=useState(null), [reviews,setReviews]=useState({});
  const [minArea,setArea]=useState(launch?.settings?.minArea ?? 2000), [minScore,setScore]=useState(launch?.settings?.minScore ?? 80);
  const [streams,setStreams]=useState(launch?.settings?.streams ?? true), [markers,setMarkers]=useState(launch?.settings?.walls ?? true);
  const [opacity,setOpacity]=useState(launch?.settings?.opacity ?? 100), [probe,setProbe]=useState("");
  const [tool,setTool]=useState(launch?.tool || "candidates"), [section,setSection]=useState("map");
  useEffect(()=>{ if (inspectSurvey) setSection("source"); },[inspectSurvey]);
  const [target,select]=useState(null), [profileMode,setProfile]=useState("along"), [hover,setHover]=useState(null);
  const url=base(study);
  const defaults=entry=>Object.fromEntries(entry.terms.map((k,j)=>[k,entry.weights[j]]));
  useEffect(()=>{
    const c=new AbortController();
    Promise.all([get(url+"report.json",c.signal).then(r=>r.json()),call("reviews",{key:study},token,c.signal)])
      .then(([entry,history])=>{
        if(c.signal.aborted) return;
        setInfo(entry);setReviews(history);setWeights(launch?.settings?.weights || defaults(entry));
      }).catch(e=>{if(!c.signal.aborted) fail(errorText(e));});
    return ()=>c.abort();
  },[url,study,token]);
  useEffect(()=>{
    if (!info || data?.[mode]) return;
    const c=new AbortController();
    const keys=[...new Set(data?[mode]:["height","flow","flags","area","depth",mode])];
    Promise.all(keys.map(async key=>{
      const raw=await (await get(url+key+".bin",c.signal)).arrayBuffer();
      const values=key==="flow" || key==="flags" ? new Uint8Array(raw) : new Float32Array(raw);
      if (values.length!==info.width*info.height) throw new Error("Unexpected terrain dimensions.");
      return [key,values];
    })).then(entries=>{
      if (c.signal.aborted) return;
      setData(prev=>({...prev,...Object.fromEntries(entries)}));
    }).catch(e=>{if(!c.signal.aborted) fail(errorText(e));});
    return ()=>c.abort();
  },[url,info,mode,data]);
  function fit() {
    if (!player || !info) return;
    const a=coordinates(info,info.margin*2*info.width+info.margin*2);
    const b=coordinates(info,(info.height-1-info.margin*2)*info.width+info.width-1-info.margin*2);
    player.locateBounds([[Math.min(a[0],b[0]),Math.min(a[1],b[1])],[Math.max(a[0],b[0]),Math.max(a[1],b[1])]]);
  }
  useEffect(()=>{ if (player && info) fit(); },[info,player]);
  const sites=useMemo(()=>!info?[]:notes.filter(n=>n.geometry.type==="Point")
    .map(n=>({...n,i:cell(info,n.geometry.coordinates)})).filter(n=>n.i>=0),[notes,info]);
  const site=sites.find(p=>p.id===probe);
  const ranked=useMemo(()=>info && weights?rank(info,weights):[],[info,weights]);
  const results=useMemo(()=>{
    const list=ranked.filter(h=>h.score>=minScore);
    if (site) list.sort((a,b)=>distance(site.i,a.i,info.width)-distance(site.i,b.i,info.width));
    return list;
  },[ranked,minScore,site,info]);
  const active=ranked.find(h=>h.i===target);
  const visible=useMemo(()=>markers?results:[],[markers,results]);
  const observed=useMemo(()=>data?.[mode] && observedRange(data[mode],data.flags),[data,mode]);
  const domain=useMemo(()=>info && scaleSpec("terrain",mode,info,observed,scales[mode]).domain,[info,mode,observed,scales]);
  const {focus,samples,message}=useTerrainOverlay({player,click,info,data,mode,domain,minArea,streams,opacity,visible,active,
    target,select,tool,profileMode,hover,fail});
  useEffect(()=>{
    if (!data?.[mode]) return;
    publish({
      survey:surveyGrid(info),
      layer:{title:products[mode][0]}, frame:{label:info.name},
      sampleLocal(note) {
        const i=cell(info,note.geometry.coordinates);
        const inside=data.flags[i]===1 || data.flags[i]===3;
        return {text:inside?reading(mode,data[mode][i]):"Outside survey"};
      },
      open(note) {
        const i=cell(info,note.geometry.coordinates);
        if (i<0) return;
        setProbe(note.id);
        select(data.flags[i]===1 || data.flags[i]===3 ? i : null);
      },
    });
    return ()=>publish(null);
  },[mode,info,data,publish]);
  if (!data) return <>{source}<p role="status">{error || "Preparing the local map and flow directions…"}</p></>;
  const channel=active && nearestChannel(info,data,active.i,minArea);
  const nearby=active && channel>=0 && channel!==active.i && data.area[channel]>=minArea;
  const detailZoom=enhanced ? 19 : 18;
  const jump=i=>{select(i);player?.bookmark(coordinates(info,i),detailZoom);};
  const goProbe=e=>{
    const point=sites.find(p=>p.id===e.target.value);
    setProbe(e.target.value);select(null);
    if (point) {
      player?.bookmark(point.geometry.coordinates,detailZoom);
      if (data.flags[point.i]===1 || data.flags[point.i]===3) select(point.i);
    }
  };
  return <>
    <div className="lidar-col">
      <div className="lidar-row">
        <b>{info.name} · 0.5 m</b>
        <button onClick={fit}>Fit survey</button>
        <button className="lidar-primary" title="Saved in Local terrain · Adds this survey to the result layer"
          onClick={()=>showResult(info,{mode,streams,walls:markers,minScore,minArea,weights,opacity})}>Show on map</button>
      </div>
      <div className="lidar-row">
        <select aria-label="Local terrain map" value={mode} onChange={e=>setMode(e.target.value)}>
          {Object.entries(products).map(([id,[label]])=><option key={id} value={id}>{label}</option>)}
        </select>
        <label>Opacity <input type="range" min="0" max="100" step="5" value={opacity} onChange={e=>setOpacity(+e.target.value)}/></label>
      </div>
      <ScaleControl kind="terrain" mode={mode} run={info} observed={observed} setting={scales[mode]}
        change={setting=>setScale("terrain",mode,setting)}/>
      <small>{products[mode][1]} · {coverage(info)} surveyed{in3D && (enhanced
        ? " · 0.5 m ground in close-up" : " · 5 m regional ground")}</small>
      <LocalResultGuide kind="terrain" mode={mode} run={info} observed={observed} setting={scales[mode]} editing/>
      {earlier && <p className="eco-caution">Earlier study. Its boundary or source files may differ.</p>}
      {error && <p className="eco-caution" role="alert">{error}</p>}
      {!data[mode] && <small role="status">Reading {products[mode][0]}…</small>}
      <div className="lidar-row">
        <label><input type="checkbox" checked={streams} onChange={e=>setStreams(e.target.checked)}/> Flow lines</label>
        <select aria-label="Minimum area for flow lines" value={minArea} onChange={e=>setArea(+e.target.value)}>
          {[50,100,250,500,1000,2000,5000,10000,20000].map(v=><option key={v} value={v}>≥ {v>=10000?v/10000+" ha":number(v,0)+" m²"}</option>)}
        </select>
      </div>
      <small><span className="lidar-cyan">Cyan · potential runoff</span> · <span className="eco-caution">Amber · incomplete upstream area</span></small>
      <div className="lidar-row">
        <select aria-label="Local map click action" value={tool} onChange={e=>setTool(e.target.value)}>
          <option value="candidates">Inspect steps</option><option value="drainage">Explore drainage</option><option value="exact">Exact cell</option>
        </select>
        <select aria-label="Centre on a saved probe" value={probe} onChange={goProbe}>
          <option value="">All locations</option>
          {sites.map(s=><option key={s.id} value={s.id}>{s.properties.name}</option>)}
        </select>
      </div>
      <small>{tool==="drainage"?"Click to trace the nearest shown flow line within 3 m, otherwise the exact cell.":tool==="exact"?"Click any cell to read its value and trace drainage.":"Click a coloured circle to inspect a possible barrier."} Close the tool to return to the underlying layer.</small>
    </div>
    <div className="lidar-col">
      <nav className="lidar-row" aria-label="Local terrain options">
        {Object.entries({map:"Candidates",weights:"Scoring",source:"Survey",help:"Method"}).map(([key,title])=>
          <button key={key} aria-pressed={section===key} onClick={()=>setSection(key)}>{title}</button>)}
      </nav>
      {section==="source"? <>{source}
        <p><a download href={url+mode+".tif"}>Download {products[mode][0]} ↗</a> · <a download href={url+"flags.tif"}>Coverage mask</a> · <a download href={url+"flow.tif"}>D8</a></p>
        <small>EPSG 25830 · includes {info.margin} m margin. Flag 1 is inside, 0 outside. Add 2 where upstream coverage is partial. 255 is missing.</small>
      </> : section==="help"? <Method/> : section==="weights" ?
        <Scoring {...{active,weights,setWeights,info}} reset={()=>setWeights(defaults(info))}/> :
        <>
          <div className="lidar-row">
            <label><input type="checkbox" checked={markers} onChange={e=>setMarkers(e.target.checked)}/> {number(results.length,0)} steps</label>
            <label>Score ≥ {minScore} <input aria-label="Minimum candidate score" type="range" min={0} max={100} step={5} value={minScore} onChange={e=>setScore(+e.target.value)}/></label>
          </div>
          <small>{site?"Nearest to "+site.properties.name:"Highest scores first"} · <span className="lidar-gold">Gold &lt;80</span> · <span className="lidar-orange">Orange 80+</span> · <span className="lidar-pink">Pink 90+</span></small>
          <CandidateList {...{results,site,info,target,reviews,jump}}/>
          <small>Unverified terrain features · <a href={url+"candidates.geojson"} download>All initial scores</a></small>
        </>}
    </div>
    <div className="lidar-col">
      {message && <small className="eco-caution">{message}</small>}
      {active && <div className="lidar-finding">
        <b>Possible barrier · {active.score} / 100</b>
        <p>{number(active.drop)} m drop over 1.5 m · {number(active.span,1)} m face · {number(active.grade,1)}% upstream grade.</p>
        <small>{active.point[1].toFixed(6)}, {active.point[0].toFixed(6)} · {active.cut?"Incomplete drainage":"Terrain only"}</small>
        {nearby && <div className="lidar-row">
          <small>Channel {number(distance(channel,active.i,info.width),1)} m away · {reading("area",data.area[channel])}{data.flags[channel]&2?" · incomplete":""}</small>
          <button onClick={()=>select(channel)}>Trace channel</button>
        </div>}
        <Review key={active.i} {...{active,study,token,url,setReviews}} saved={reviews[active.i]} />
      </div>}
      {focus ? <Profile key={target} {...{info,focus,samples,data,mode,profileMode,setProfile,setHover}} clear={()=>{select(null);setHover(null);}}/> :
        <><h3>Follow the water</h3>
        <p>Choose a step or click the terrain to trace its catchment and read the original elevation profile. Select a probe to sort by distance.</p>
        <p>Reduce the score threshold to include less distinct features. A drop can also be a rock ledge, road or terrace. Check the site before identifying a wall.</p>
        {(info.covered<info.cells || !!missing) && <button onClick={()=>setSection("source")}>Check missing survey files</button>}</>}
    </div>
  </>;
}

// Keep the selected cell when scoring or sorting changes. Only render the
// current page, even when a large polygon contains thousands of candidates.
function CandidateList({results,site,info,target,reviews,jump}) {
  const list=React.useRef(null);
  const index=results.findIndex(h=>h.i===target);
  const count=results.length, size=100;
  const start=Math.floor(Math.max(index,0)/size)*size;
  useEffect(()=>{
    const box=list.current, row=box?.children[index-start];
    if (!box) return;
    if (!row) { box.scrollTop=0; return; }
    const top=row.getBoundingClientRect().top-box.getBoundingClientRect().top;
    if (top<0) box.scrollTop+=top;
    else if (top+row.offsetHeight>box.clientHeight) box.scrollTop+=top+row.offsetHeight-box.clientHeight;
  },[index,start]);
  if (!count) return <p>Try a lower score threshold. A blank list cannot establish absence.</p>;
  return <>
    <div className="lidar-row lidar-pager">
      <button type="button" aria-label="Previous terrain step" disabled={index<=0}
        onClick={()=>jump(results[index-1].i)}>‹ Previous</button>
      <small role="status">{index<0 ? number(count,0)+" matches" : number(index+1,0)+" of "+number(count,0)}</small>
      <button type="button" aria-label="Next terrain step" disabled={index===count-1}
        onClick={()=>jump(results[index+1].i)}>{index<0?"Start":"Next"} ›</button>
      {count>size && <select aria-label="Jump to candidate range" value={start}
        onChange={e=>jump(results[+e.target.value].i)}>
        {Array.from({length:Math.ceil(count/size)},(_,p)=>
          <option key={p} value={p*size}>{p*size+1}–{Math.min(count,(p+1)*size)}</option>)}
      </select>}
    </div>
    <div className="lidar-list" ref={list}>
      {results.slice(start,start+size).map(h=><button key={h.i} aria-pressed={h.i===target} onClick={()=>jump(h.i)}>
        <b>{h.score.toFixed(1)}</b><span>{site?number(distance(site.i,h.i,info.width),1)+" m away":number(h.span,1)+" m wide"}</span>
        <span>{h.drop.toFixed(2)} m drop</span><span>{reviews[h.i]?.label || "Inspect"}</span>
      </button>)}
    </div>
  </>;
}

function Method() {
  return <div className="lidar-method">
    <strong>From terrain to possible barriers</strong>
    <p>1 · IGN PNOA third coverage uses ground returns from airborne laser surveying. A 0.5 m grid is the spacing between elevations. Trees, interpolation and narrow structures can hide detail.</p>
    <p>2 · On a separate copy, raise depressions to their spill level. Route each cell to its steepest lower neighbour out of eight (D8). Flats drain toward the first connected outlet. Each contributing cell adds 0.25 m². An amber line touches the data edge upstream.</p>
    <p>3 · The display threshold changes flow lines only. The detector starts at 50 m², seeks a drop of at least 0.45 m across 1.5 m, at least 0.22 m beyond the surrounding grade, width ≥1.5 m and banks above 0.1 m. It tests five orientations and suppresses duplicates within 2.5 m.</p>
    <p>4 · Inspect the original survey along and across the slope. A step spanning the bed with a shallower approach can warrant a field check. Nearby tributaries may give different contributing areas. Use Explore drainage for the main channel.</p>
    <p>5 · Click a depression to estimate the geometric volume below its spill level. This assumes a closed, watertight basin. Flow lines say nothing about actual discharge, runoff frequency or culverts.</p>
    <small>The score describes terrain shape. It cannot measure construction materials, wall age or sediment history. All measurements use the native grid. Direction codes run clockwise from east (0) to northeast (7), with 8 for outlets.</small>
  </div>;
}

function Scoring({info,active,weights,setWeights,reset}) {
  const total=Object.values(weights).reduce((a,b)=>a+b,0);
  return <div className="lidar-weights">
    {info.terms.map((k,j)=><label key={k} title={terms[k][1]}>
      {terms[k][0]}
      <input type="range" min={0} max={100} step={5} value={weights[k]} onChange={e=>{
        if (+e.target.value || total>weights[k]) setWeights({...weights,[k]:+e.target.value});
      }}/>
      <span>{number(100*weights[k]/total,0)}%</span>
      <b>{active?number(100*weights[k]*active.terms[j]/total,1):"—"}</b>
    </label>)}
    <p>Adjust weights to rerank the detected faces. Zero excludes a term. The final column shows points for the selected step. Scores are screening aids, never probabilities.</p>
    <button onClick={reset}>Reset weights</button>
    <details><summary>How each term works</summary>{info.terms.map(k=><p key={k}><b>{terms[k][0]}</b> · {terms[k][1]}</p>)}</details>
  </div>;
}

async function photoData(file) {
  if (!file) return null;
  const image=await createImageBitmap(file);
  const factor=Math.min(1,1100/Math.max(image.width,image.height));
  const canvas=document.createElement("canvas");
  canvas.width=Math.round(image.width*factor);
  canvas.height=Math.round(image.height*factor);
  canvas.getContext("2d").drawImage(image,0,0,canvas.width,canvas.height);
  image.close();
  const data=canvas.toDataURL("image/jpeg",.76).split(",")[1];
  if (!data || data.length>930000) throw new Error("Please choose a smaller photo.");
  return data;
}

function Review({active,study,token,url,saved,setReviews}) {
  const [label,setLabel]=useState(saved?.label || "Unverified");
  const [note,setNote]=useState(saved?.note || "");
  const [photo,setPhoto]=useState(null);
  const [message,setMessage]=useState("");
  const [stamp,setStamp]=useState(0);
  async function save() {
    try {
      setMessage("Saving…");
      const records=await call("review",{key:study,i:active.i,label,note,photo:await photoData(photo)},token);
      setReviews(records);
      setMessage("Saved locally");
      setStamp(Date.now());
    } catch (e) {setMessage(errorText(e));}
  }
  return <details>
    <summary>Field review · {saved?.label || "Unverified"}</summary>
    <select value={label} aria-label="Field classification" onChange={e=>setLabel(e.target.value)}>
      {["Unverified","Wall","Natural step","Other structure","Unclear"].map(v=><option key={v}>{v}</option>)}
    </select>
    <textarea placeholder="Field observations, date and evidence" maxLength={500} aria-label="Field notes"
      value={note} onChange={e=>setNote(e.target.value)}/>
    {saved?.photo && <a target="_blank" rel="noreferrer" href={url+"photo-"+active.i+".jpg?v="+stamp}>View field photo</a>}
    <label>{saved?.photo?"Replace":"Add"} photo · compact copy on this PC<input type="file" accept="image/*" onChange={e=>setPhoto(e.target.files[0])}/></label>
    <button onClick={save} disabled={message==="Saving…"}>Save review</button> <small role="status">{message}</small>
  </details>;
}
