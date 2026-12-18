import React, { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, number, size } from "./eco.js";
import { fogTypes } from "./fog.js";
import { LocationLink } from "./analysis-location.jsx";
import { FogBars } from "./fog-timeline.jsx";
import { ScaleControl } from "./result-scale.jsx";
import { LocalResultGuide } from "./result-guide.jsx";
import { drawFog, readFog, scaleSpec } from "./result-scale.js";
import { ChartNavigation, useChartView } from "./chart-navigation.jsx";
import "./fog-local.css";

const hour = 3600000;
const dayHours = Array.from({length:24}, (_,i) => String(i).padStart(2,"0"));
const utc = stamp => Date.parse(stamp + ":00Z");
const iso = ms => new Date(ms).toISOString().slice(0,13);
const clock = new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Madrid",day:"numeric",month:"short",
  year:"numeric",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const local = stamp => Number.isFinite(utc(stamp)) ? clock.format(utc(stamp))+" Madrid" : "—";
const label = stamp => stamp?.replace("T"," ") + ":00";
const percent = n => !Number.isFinite(n) ? "—" : n>0 && n<.01 ? "<0.01%" : number(n,2)+"%";
const dateRange = item => label(item.first)+(item.hours>1 ? " – "+label(item.last) : "")+" UTC";
const call = (action,body,token,signal) => api("fog-local-"+action,body,token,signal);

function initialHour(frame, available) {
  // A local day can begin during the previous UTC day. The historical hour
  // code stores that signed offset plus 27, including the repeated autumn hour.
  const day = frame?.periodStart;
  const code = Number(frame?.asset?.split("-").at(-3));
  const exact = frame && !frame.composite && frame.hour<24 && code>=25 && code<=50;
  const stamp = day ? iso(Date.parse(day)+(exact ? code-27 : 6)*hour) : null;
  return stamp && stamp>=available.first && stamp<=available.last ? stamp : available.first;
}

function CloudIcon() {
  return <svg viewBox="0 0 42 42" width="38" height="38" aria-hidden="true" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
    <path d="M7 19a6 6 0 0 1 4-10 9 9 0 0 1 17 2 6 6 0 0 1 7 9M6 22h19m4 0h8M3 27h9m4 0h16"/>
    <path d="M4 36l7-7 5 5 8-8 12 10" stroke="#73ebc9"/>
  </svg>;
}

function Rules({metres}) {
  return <div className="lf-rules">
    <p><b>Weather inputs.</b> Copernicus European Regional Reanalysis (CERRA) combines model simulations with observations.
      The archive uses a 0.05° grid derived from the 5.5 km model. Three-hourly analyses and short forecasts supply hourly inputs.
      Solar energy comes from forecast intervals. Winds at 10 m are blended as east and north components.</p>
    <p><b>Terrain.</b> {metres===5 ? "Native 5 m IGN MDT05 bare-earth heights. Slope and aspect are fitted across a 25 m square to reduce noise."
      : "IGN MDT05 heights averaged to 30 m. Slope and aspect use a centred gradient over 60 m."} In eight directions the model samples
      shelter from 30 m to 2 km. A rise of 35 m per 100 m fully blocks a direction. The cold-air index reaches 1 in a hollow
      150 m below the mean terrain sampled at 0.5, 1, 1.5 and 2 km. Missing terrain at the margins can weaken these estimates.</p>
    <p><b>Height adjustment.</b> Up to four nearby weather points contribute by distance. Paired inputs use matching neighbours.
      Profiles at 2, 15, 50, 100, 200, 300 and 500 m above model ground estimate temperature and dew point 2 m above each terrain cell.
      Extrapolation beyond the profile is capped at 1 km. Temperature gradients are bounded between −9.8 and +10 °C/km,
      dew-point gradients between −10 and +10 °C/km. Fallback gradients are −6.5 and −2 °C/km respectively.</p>
    <p><b>Three overlapping tests.</b> The dew-point gap is air temperature minus dew point. A smaller gap means less cooling is needed for saturation.</p>
    <ul>
      <li><b>Radiation.</b> Solar flux ≤10 W/m², total cloud ≤50%, wind ≤3 m/s. Gap ≤1 °C plus up to 1.5 °C for cold-air pooling.</li>
      <li><b>Advection.</b> Wind 2–10 m/s, low cloud ≥30%, cooler than the previous hour. Gap ≤1 °C plus up to 1 °C for open terrain.</li>
      <li><b>Orographic.</b> Low cloud ≥20%, upslope wind × sine of slope ≥0.2 m/s. Gap ≤1.5 °C plus 1 °C per kilometre of elevation, capped at 3 °C.</li>
    </ul>
    <p><b>Counting.</b> The combined view counts overlapping hits once. A positive test suffices. A negative requires all three tests
      to have usable inputs. A cell-hour means one terrain cell in one hour. Frequency divides favourable cell-hours by those with enough data.
      Coverage shows the fraction of all cell-hours that could be evaluated. Extrapolated shows the share of those evaluations outside the vertical profile. Terrain detail cannot resolve
      metre-scale weather, trees, water intercepted or actual visibility. The rules have no local field calibration.</p>
    <p><a href="https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-single-levels" target="_blank" rel="noreferrer">CERRA surface ↗</a>
      {" · "}<a href="https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-height-levels" target="_blank" rel="noreferrer">Height profiles ↗</a>
      {" · "}<a href="https://centrodedescargas.cnig.es/CentroDescargas/" target="_blank" rel="noreferrer">IGN / CNIG terrain ↗</a></p>
  </div>;
}

function Workflow({metres, estimate, result}) {
  const count = estimate?.cells ?? result?.cells;
  const hours = estimate?.hours ?? result?.hours;
  return <div className="lf-flow">
    <div><i>1</i><div><b>Weather · 5.5 km</b><p>Reuse hourly CERRA temperature, moisture, wind, cloud and sunlight. Nearby atmospheric profiles describe how air changes with height.</p></div></div>
    <div><i>2</i><div><b>Terrain · {metres} m</b><p>{metres===5 ? "Use native 5 m elevations from the Spanish IGN survey. A 25 m neighbourhood gives the local slope."
      : "Average the Spanish IGN elevation survey to 30 m. Look up to 2 km away for shelter and hollows."}</p></div></div>
    <div><i>3</i><div><b>Local conditions · 2 m above ground</b><p>Adjust temperature and dew point to each elevation. Test night cooling, moving air and upslope flow separately.</p></div></div>
    <div><i>4</i><div><b>{hours===1 ? "One hour · favourable area" : "Hourly tests · fog frequency"}</b>
      <p>{hours===1 ? "The map marks cells where any test passes. Compare the three mechanisms."
        : "Each cell shows the share of usable hours with favourable conditions. The chart follows the area affected."}</p>
      {count>0 && hours>0 && <strong>{estimate ? "≈ " : ""}{number(count,0)} cells × {number(hours,0)} h</strong>}</div></div>
  </div>;
}

function DateHour({name,value,onChange,min,max}) {
  const date = value.slice(0,10);
  return <div className="lf-time">
    <span>{name} · UTC</span>
    <div>
      <input type="date" aria-label={name+" date UTC"} value={date} min={min.slice(0,10)} max={max.slice(0,10)}
        onChange={event=>{if (event.target.value && event.target.validity.valid) {
          const stamp = event.target.value+"T"+value.slice(11);
          onChange(stamp<min ? min : stamp>max ? max : stamp);
        }}}/>
      <select aria-label={name+" hour UTC"} value={value.slice(11)} onChange={event=>onChange(date+"T"+event.target.value)}>
        {dayHours.map(h=><option key={h} value={h} disabled={date+"T"+h<min || date+"T"+h>max}>{h}:00</option>)}
      </select>
    </div>
    <small>{local(value)}</small>
  </div>;
}

function Setup({regions,region,targetRegion,onRegionChange,frame,available,token,running,start,busy,error,onClose,suggested,savedCount}) {
  const dialog = useRef(null);
  const [fixed,setFixed] = useState(suggested?.region);
  const linked = fixed===undefined;
  const picked = fixed ?? targetRegion ?? (region || (regions.length===1 ? regions[0].id : ""));
  const selected = regions.find(r=>r.id===picked);
  const [metres,setMetres] = useState(suggested?.metres ?? 30);
  const [mode,setMode] = useState(suggested?.mode || "hour");
  const [first,begin] = useState(suggested?.first || initialHour(frame,available));
  const [last,end] = useState(suggested?.last || available.last);
  const [submitted,setSubmitted] = useState("");
  const [preview,setPreview] = useState({});
  const body = selected && available.first && JSON.stringify({region:picked, metres, mode, first, last:mode==="hour" ? first : last});
  const identity = JSON.stringify([body,selected?.geometry,available.last]);
  const [attempt,retry] = useState(0);
  useEffect(()=>{
    const node=dialog.current;
    node.showModal();
    return ()=>node.close();
  },[]);
  useEffect(()=>{
    if (!token || !body) return;
    const abort = new AbortController();
    const update = data => { if (!abort.signal.aborted) setPreview({identity,attempt,...data}); };
    const timer = setTimeout(()=>call("plan", JSON.parse(body),token,abort.signal)
      .then(plan=>update({plan})).catch(e=>update({error:e.message})),180);
    return ()=>{clearTimeout(timer);abort.abort();};
  },[body,identity,token,attempt]);
  const active = preview.identity===identity && preview.attempt===attempt ? preview : {};
  const plan = active.plan, estimate = plan?.estimate;
  const saved = plan?.result?.key===plan?.key && !!plan?.key;
  const reviewing = active.error || (error && submitted===identity);
  const review = ()=>retry(n=>n+1);
  const blocked = !selected ? (regions.length ? "Choose a saved region for local fog." : "Save a polygon in Probes & Regions to choose a site.")
    : !available.first ? "Prepare at least one month of CERRA history in the fog toolbar."
    : active.error || estimate?.blocked;
  return createPortal(<dialog ref={dialog} className="lf-dialog" aria-label="Local fog setup" onCancel={e=>{e.preventDefault();onClose();}}>
    <div className="lf-top"><CloudIcon/><div><small>FOG POTENTIAL · HISTORICAL ANALYSIS</small>
      <h2>Explore local fog</h2></div>
      <button type="button" aria-label="Close local fog setup" onClick={onClose}>×</button></div>
    <div className="lf-scroll">
      <div className="lf-form">
        <fieldset><legend>Study region</legend>
          <select aria-label="Local fog region" value={selected ? picked : ""} disabled={busy}
            onChange={e=>linked ? onRegionChange(e.target.value) : setFixed(e.target.value)}>
            {!selected && <option value="">Choose a saved region</option>}
            {regions.map(r=><option key={r.id} value={r.id}>{r.properties.name}</option>)}
          </select>
          <LocationLink label="local fog" linked={linked} change={next=>setFixed(next ? undefined : picked)} disabled={busy}/>
          <small>{estimate?.areaM2 ? number(estimate.areaM2/10000,2)+" ha · " : ""}Only cells centred inside the active part of the polygon count.</small>
        </fieldset>
        <fieldset><legend>Terrain grid</legend>
          <div className="lf-grid">{[30,5].map(m=>
            <button type="button" aria-label={m+" m"} key={m} aria-pressed={metres===m} onClick={()=>setMetres(m)}>
              <b>{m} m</b><span>{m===5 ? "Experimental" : "Standard"}</span>
            </button>)}</div>
          <small>{metres===5 ? "36 times as many cells per hectare. Compare with 30 m to check how sensitive results are to the terrain grid."
            : "Start here to compare ridges, valleys and slopes quickly."}</small>
        </fieldset>
        <fieldset><legend>Time window</legend>
          <div className="lf-segments">{Object.entries({hour:"One hour",range:"Date range",all:"All available"}).map(([k,v])=>
            <button type="button" key={k} aria-pressed={mode===k} onClick={()=>setMode(k)}>{v}</button>)}</div>
          {available.first && mode!=="all" && <div className="lf-dates">
            <DateHour name={mode==="hour"?"Event":"From"} value={first} min={available.first} max={available.last}
              onChange={v=>{begin(v);if(v>last)end(v);}}/>
            {mode==="range" && <DateHour name="Through" value={last} min={first} max={available.last} onChange={end}/>}
          </div>}
          {available.first && <small>{available.months} of {available.total} months available · {available.first.slice(0,10)} – {available.last.slice(0,10)} UTC.
            {mode==="all" ? " New months require a new run." : mode==="range" ? " Includes both endpoints." : " Madrid follows daylight saving."}</small>}
        </fieldset>
      </div>
      <aside className="lf-steps"><h3>How the estimate works</h3>
        <Workflow metres={metres} estimate={estimate || {hours:mode==="hour"?1:null}}/>
        <div className="lf-note">A finer grid reveals terrain detail. Weather still comes from a 5.5 km model. These maps show favourable conditions. Actual fog needs local confirmation.</div>
      </aside>
      <details className="lf-method"><summary>Inputs, model parameters and limitations</summary><Rules metres={metres}/></details>
    </div>
    <div className="lf-actions">
      <div aria-live="polite">
        {error && submitted===identity && <span role="alert">{error}</span>}
        {blocked ? <span role="alert">{blocked}</span> : saved ? <b>Matching result saved · Ready to open</b>
          : running ? <b>A local run is already in progress.</b> : estimate ?
          <><b>{number(estimate.hours,0)} {estimate.hours===1?"hour":"hours"} · all three mechanisms</b>
            <small>{estimate.estimatedBytes>0 ? "≈ "+size(estimate.estimatedBytes)+" of terrain to download" : "Uses saved terrain and weather"}</small></> : "Checking saved inputs…"}
      </div>
      {reviewing && <button type="button" onClick={()=>{setSubmitted("");review();}}>Refresh estimate</button>}
      {savedCount>0 && <button type="button" onClick={onClose}>Saved results</button>}
      <button type="button" className="lf-primary" disabled={busy || !plan?.key || !!blocked || (running && !saved)}
        onClick={()=>{setSubmitted(identity);start({...JSON.parse(body),key:plan.key},saved);}}>{busy?"Starting…":saved?"Open result":"Run analysis"}</button>
    </div>
  </dialog>,document.body);
}

function CustomFog({file,grid,domain,style}) {
  const canvas=useRef(null);
  const [values,setValues]=useState(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    const c=new AbortController();
    readFog(file,grid,c.signal).then(setValues).catch(e=>{if(!c.signal.aborted) setError(e.message);});
    return ()=>c.abort();
  },[file,grid.width,grid.height]);
  useEffect(()=>{
    if(values) drawFog(canvas.current,values,domain);
  },[values,domain]);
  if(error) return <span role="alert">{error}</span>;
  return values ? <canvas ref={canvas} width={grid.width} height={grid.height} style={style}/> : <span>Reading frequencies…</span>;
}

function Raster({file,result,type,setting,change}) {
  const [pose,setPose] = useState({x:0,y:0,zoom:1});
  const [error,setError] = useState(false);
  const drag = useRef();
  const zoom = factor => setPose(p=>{
    const z = Math.max(1,Math.min(p.zoom*factor,16));
    return z===1 ? {x:0,y:0,zoom:1} : {x:p.x*z/p.zoom,y:p.y*z/p.zoom,zoom:z};
  });
  const single=result.hours===1;
  const observed=result.series[type].scale ?? null;
  const {style,domain,local}=scaleSpec("fog",type,result,observed,setting);
  const expanded=style==="local" && !!local;
  const transform={transform:"translate("+pose.x+"px,"+pose.y+"px) scale("+pose.zoom+")"};
  return <section className="lf-raster">
    <div className="lf-image">
      <div className="lf-pan" role="img" aria-label="Local fog map. Drag after zooming to pan."
        onPointerDown={e=>{
          if(pose.zoom===1) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current={x:e.clientX-pose.x,y:e.clientY-pose.y};
        }}
        onPointerMove={e=>{
          if(!drag.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
          const bound=(n,m)=>Math.max(-m,Math.min(n,m));
          const span=(pose.zoom-1)/2;
          setPose({...pose,x:bound(e.clientX-drag.current.x,e.currentTarget.clientWidth*span),
            y:bound(e.clientY-drag.current.y,e.currentTarget.clientHeight*span)});
        }}
        onLostPointerCapture={()=>{drag.current=null;}}>
        {style==="custom" ? <CustomFog file={file} grid={result.terrain} domain={domain} style={transform}/> :
          error ? <span role="alert">Map image unavailable. Reopen this result.</span> :
          <img alt={fogTypes[type][0]+" · "+result.name} src={file+(expanded?"-detail":"")+".png"} draggable="false" onError={()=>setError(true)}
            style={transform}/>}
      </div>
      <span className="lf-north">↑ N</span>
      <div className="lf-zoom">
        <button type="button" aria-label="Zoom in on local fog map" disabled={pose.zoom===16} onClick={()=>zoom(2)}>+</button>
        <button type="button" aria-label="Fit local fog map" onClick={()=>zoom(0)}>{pose.zoom}×</button>
        <button type="button" aria-label="Zoom out of local fog map" disabled={pose.zoom===1} onClick={()=>zoom(.5)}>−</button>
      </div>
    </div>
    {single ? <div className="lf-map-key">Unfavourable<i data-hour="true"/>Favourable</div> :
      <ScaleControl kind="fog" mode={type} run={result} observed={observed} setting={setting} preview
        change={value=>{setError(false);change(type,value);}}/>}
    <small>{result.metres} m terrain · {single?"Conditions at this hour":"Frequency over full run"} · Blank outside coverage</small>
    <LocalResultGuide kind="fog" mode={type} run={result} observed={observed} setting={setting}/>
  </section>;
}

const intervals = {hour:"UTC hours",day:"UTC days",month:"UTC months",clock:"Hour of day · Madrid"};
const madridHour = new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Madrid",hour:"2-digit",hourCycle:"h23"});
// Keep hour buckets UTC so the autumn clock change never overwrites a sample.
// Only the time-of-day view deliberately pools both occurrences.
function buckets(result,stats,interval,day) {
  const rows = new Map(), start = utc(result.first);
  const first = interval==="hour" ? Math.max(0,(Date.parse(day)-start)/hour) : 0;
  const stop = interval==="hour" ? Math.min(result.hours,(Date.parse(day)-start)/hour+24) : result.hours;
  const make = key => ({key,label:key,start:key,hits:0,valid:0,hours:0});
  if (interval==="clock") for (const h of dayHours) rows.set(h,make(h+":00"));
  for (let i=first;i<stop;i++) {
    const ms = start+i*hour, stamp = interval==="clock" ? "" : iso(ms), date=stamp.slice(0,10);
    const k=interval==="hour" ? stamp.slice(11)+":00" : interval==="day" ? date :
      interval==="month" ? date.slice(0,7) : madridHour.format(ms);
    if (!rows.has(k)) rows.set(k,make(k));
    const row=rows.get(k);
    row.hits+=stats.hits[i];
    row.valid+=stats.valid[i];
    row.hours++;
  }
  return [...rows.values()].map(row=>({...row,value:row.valid ? 100*row.hits/row.valid : null}));
}

function LocalChart({result,stats,studyHour}) {
  const [interval,group] = useState(result.hours>24*90 ? "month" : result.hours>24 ? "day" : "hour");
  const [day,date] = useState(result.first.slice(0,10));
  const rows = useMemo(()=>buckets(result,stats,interval,day),[result,stats,interval,day]);
  const scope=interval+day;
  const nav=useChartView(scope);
  const [selected,pick]=useState({});
  const peak=rows.reduce((i,r,j)=>(r.value??-1)>(rows[i].value??-1) ? j : i,0);
  const index=selected.scope===scope && rows[selected.i] ? selected.i : peak;
  const row=rows[index];
  function inspect(b) {
    if(interval==="clock")return;
    if(interval==="hour") studyHour(day+"T"+b.key.slice(0,2));
    else {
      date((interval==="day" ? b.key : b.key+"-01")<result.first.slice(0,10) ?
        result.first.slice(0,10) : interval==="day" ? b.key : b.key+"-01");
      group("hour");
    }
  }
  return <section className="ft-plot">
    <div className="lf-row">
      <select aria-label="Local fog chart interval" value={interval} onChange={e=>group(e.target.value)}>
        {Object.entries(intervals).map(([k,v])=><option key={k} value={k}>{v}</option>)}
      </select>
      {interval==="hour" && <input aria-label="Local fog chart UTC day" type="date" min={result.first.slice(0,10)} max={result.last.slice(0,10)}
        value={day} onChange={e=>{if(e.target.value && e.target.validity.valid) date(e.target.value);}}/>}
      <strong>{row.label} · {row.valid ? percent(row.value) : "No data"}</strong>
      <small>{row.hours ? percent(100*row.valid/(result.cells*row.hours))+" coverage" : "Outside run"}</small>
    </div>
    <FogBars rows={[rows]} interval={interval==="month" || interval==="day" ? "month" : interval} metric="frequency"
      nav={nav} index={index} select={i=>pick({scope,i})} go={inspect} current={-1}/>
    <div className="ft-foot">
      <small>{interval==="hour" ? "Select an hour to map it" : interval==="clock" ? "Repeated Madrid hours count twice" :
        interval==="day" ? "Select a date to see its hours" : "Select a month to inspect its first day"} · × No data</small>
      <ChartNavigation nav={nav}/>
    </div>
  </section>;
}

const fields = {
  elevation:["Elevation","m"], slope:["Slope","°"], cold:["Cold-air pooling",""], exposure:["Openness",""],
  temperature:["Air temperature","°C"], previous:["Previous hour","°C"], adjustment:["Height correction","°C"],
  dewpoint:["Dew point","°C"], spread:["Dew-point gap","°C"], humidity:["Relative humidity","%"],
  east:["Eastward wind","m/s"], north:["Northward wind","m/s"], lift:["Upslope lift","m/s"], liquid:["Cloud liquid water","g/kg"],
  speed:["Wind speed","m/s"], low:["Low cloud","%"], cloud:["Total cloud","%"], solar:["Solar flux","W/m²"],
};
function Methods({result}) {
  return <details className="lf-method">
    <summary>Inspect inputs, model settings and data quality</summary>
    <div className="lf-data">
      <div>
        <h3>Inputs for this run</h3>
        <table><thead><tr><th>Quantity</th><th>Min</th><th>Mean</th><th>Max</th></tr></thead>
          <tbody>{Object.entries(fields).map(([k,[name,unit]])=>
            <tr key={k}><th scope="row">{name} {unit}</th>{["min","mean","max"].map(limit=>
              <td key={limit}>{number(result.inputs?.[k]?.[limit],2)}</td>)}</tr>)}</tbody>
        </table>
        <p>Terrain counts each cell once. Weather summaries use all finite values across cells and hours.
        Cloud water describes the nearest level within 100 m and is only a diagnostic.</p>
        <strong>{result.terrain.source}</strong>
        <p>{result.terrain.width} × {result.terrain.height} raster · {number(result.cells,0)} cells used</p>
        {result.terrain.caveats?.map((t,i)=><p key={i}>{t}</p>)}
      </div>
      <div><h3>From weather to local potential</h3><Workflow metres={result.metres} result={result}/></div>
    </div>
    <Rules metres={result.metres}/>
  </details>;
}

function Result({result,mechanism,configure,showResult,scales,setScale}) {
  const [type,choose] = useState(mechanism);
  useEffect(()=>choose(mechanism),[mechanism]);
  const stats=result.series[type];
  const base="/api/eco/fog-local/"+result.key+"/", file=base+type;
  const single=result.hours===1;
  return <>
    <div className="lf-stats">
      <div><small>{single?"Favourable area":"Favourable cell-hours"}</small><b>{percent(stats.frequency)}</b></div>
      <div title="Share of all requested cells and hours with enough inputs to evaluate this mechanism."><small>Coverage</small><b>{percent(stats.coverage)}</b></div>
      <div title="Terrain outside the available atmospheric profile requires extrapolation. Interpret those values with extra caution.">
        <small>Extrapolated</small><b>{percent(stats.extrapolated)}</b></div>
      <div><small>Terrain</small><b>{result.metres} m {result.metres===5&&"· Experimental"}</b></div>
      <div><small>{number(result.cells)} cells · {number(result.hours)} h</small><b>{single ? local(result.first) : dateRange(result)}</b></div>
    </div>
    <div className="lf-body" data-single={single}>
      <Raster key={file} {...{file,result,type}} setting={scales[type]} change={(mode,choice)=>setScale("fog",mode,choice)}/>
      <section className="lf-breakdown">
        <b>{single ? "Which conditions fit?" : "Favourable frequency"}</b>
        {Object.entries(fogTypes).map(([k,[name,help]])=>
          <button type="button" key={k} aria-pressed={type===k} title={help} onClick={()=>choose(k)}>
            <span>{name}</span><b>{percent(result.series[k].frequency)}</b>
            <i style={{width:(result.series[k].frequency??0)+"%"}}/>
          </button>)}
        <small>{single ? number(stats.hits[0])+" of "+number(stats.valid[0])+" usable cells. " : ""}Overlaps count once in All fog types.</small>
      </section>
      {single ? <aside className="lf-interpret">
        <h3>Reading this hour</h3>
        <p>{fogTypes[type][1]}</p>
        <p>The estimate uses terrain-adjusted weather. Local fog and water deposition remain unverified.</p>
        <button type="button" onClick={()=>configure({...result,mode:"range",last:result.first.slice(0,10)+"T23"})}>Extend to a batch</button>
      </aside> : <LocalChart key={type} result={result} stats={stats} studyHour={stamp=>configure({...result,first:stamp,last:stamp})}/>}
    </div>
    <div className="lf-row lf-exports">
      <button type="button" className="eco-primary" title="Saved in Local fog · Adds this study to the result layer"
        onClick={()=>showResult(result,{mode:type})}>Show on map</button>
      <small>{single ? "UTC event · "+label(result.first) : "Modelled potential · Frequency uses only usable cells and hours."}</small>
      <a href={file+".csv"} download>Hourly CSV ↓</a><a href={file+".tif"} download>GeoTIFF ↓</a>
      <a href={base+"report.json"} download>Full report ↓</a>
    </div>
    <Methods result={result}/>
  </>;
}

export function LocalFog({token,regions,region,targetRegion,onRegionChange,mechanism,frame,setup,setSetup,initialKey,showResult,scales,setScale}) {
  // Toolbar changes affect new setups, never an open result or an active job.
  const [initialRegion] = useState(targetRegion);
  const [suggested,preset] = useState(null);
  const [key,select] = useState(initialKey || "");
  const [info,setInfo] = useState(null);
  const [error,setError] = useState("");
  const [actionError,fail] = useState("");
  const [busy,setBusy] = useState(false);
  const [attempt,retry] = useState(0);
  const [stopping,stop] = useState("");
  useEffect(()=>{
    if (!token || busy) return;
    let timer;
    const control = new AbortController();
    function poll() {
      call("status",{key},token,control.signal).then(data=>{
        if (control.signal.aborted) return;
        setInfo(data);
        setError("");
        const running=data.job.state==="running";
        if (!key) {
          const next = initialRegion === undefined ? (running ? data.job.key : data.results[0]?.key)
            : data.results.find(row=>row.region===initialRegion)?.key;
          if (next) { select(next); return; }
        }
        if (running) timer=setTimeout(poll,1600);
      }).catch(e=>{if(!control.signal.aborted) setError(e.message);});
    }
    poll();
    return ()=>{control.abort();clearTimeout(timer);};
  },[token,key,busy,attempt,initialRegion]);
  const job=info?.job;
  const running=job?.state==="running";
  const result=info?.result?.key===key ? info.result : null;
  const changed=!!(result && info.areaChanged);
  const close=()=>{setSetup(false);preset(null);fail("");};
  const configure=values=>{fail("");preset(values);setSetup(true);};
  async function submit(action,body) {
    setBusy(true);
    fail("");
    try {
      const current=await call(action,body,token);
      if(action==="cancel") stop(body.key);
      else {
        close();
        stop("");
        select(body.key);
      }
      setInfo(current);
    } catch (e) { fail(e.message); }
    finally { setBusy(false); }
  }
  return <div className="lf-panel" aria-label="Local fog analysis">
    <div className="lf-row lf-header">
      <button type="button" className="eco-primary" onClick={()=>configure(null)}>New analysis</button>
      {info?.results.length>0 && <select aria-label="Saved local fog results" value={result ? key : ""} onChange={e=>select(e.target.value)}>
        {!result && <option value="" disabled>Saved results</option>}
        {info.results.map(r=><option key={r.key} value={r.key}>{r.name} · {r.metres} m · {dateRange(r)}</option>)}
      </select>}
      {result && !changed && <button type="button" onClick={()=>configure({...result,mode:result.hours===1?"hour":"range",metres:result.metres===30?5:30})}>
        Try {result.metres===30?"5":"30"} m</button>}
      <small>CERRA · 5.5 km weather{info?.available.first ? " · "+info.available.months+" of "+info.available.total+" months available" : ""}</small>
      <button type="button" onClick={()=>retry(n=>n+1)} disabled={busy}>Refresh</button>
    </div>
    {running && <div className="lf-row lf-running" role="status">
      <b>{job.stage}</b><progress value={job.total ? job.done : undefined} max={job.total || 1}/>
      <span>{number(job.done)} / {number(job.total)}</span>
      {job.key!==key && <button type="button" onClick={()=>select(job.key)}>Follow run</button>}
      <button type="button" disabled={busy || stopping===job.key} onClick={()=>submit("cancel",{key:job.key})}>
        {stopping===job.key?"Stopping…":"Stop run"}</button>
    </div>}
    {(error || actionError) && <div role="alert">{error || actionError}</div>}
    {job && (!key || key===job.key) && (job.state==="failed" || job.state==="cancelled") &&
      <div role="alert">{job.error || job.stage}</div>}
    {!info && !error && <span role="status">Reading available weather and saved studies…</span>}
    {changed && <div role="alert">This result uses an earlier polygon or municipality selection. A new run will use the current boundaries.</div>}
    {result ? <Result key={result.key} {...{result,mechanism,configure,showResult,scales,setScale}}/> : info && !running && !error &&
      <div className="lf-empty"><CloudIcon/><div><b>What changes from the valley floor to the ridge?</b>
        <p>{regions.length ? "Select New analysis to try one hour in a saved polygon. Use the same hours to compare 30 m and 5 m terrain."
          : "Draw and save a polygon under Probes & Regions. Then start a local analysis here."}</p></div></div>}
    {setup && info && <Setup {...{regions,region,targetRegion,onRegionChange,frame,available:info.available,token,running,busy,suggested}}
      error={actionError} savedCount={info.results.length} onClose={close} start={(body,saved)=>submit(saved?"status":"start",saved?{key:body.key}:body)}/>}
  </div>;
}
