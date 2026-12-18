import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { api, number } from "./eco.js";
import { profileSite } from "./atmosphere-profile-utils.js";
import { ProfileLocation } from "./analysis-location.jsx";
import { ChartNavigation, useChartView, usePlotDrag } from "./chart-navigation.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { fogBars } from "./fog-timeline.js";
import "./fog-timeline.css";

const groups = {month:"Months", day:"Days", hour:"Hours", season:"Seasons", clock:"Hour of day"};
const seasons = {all:"All seasons", winter:"Winter · Dec–Feb", spring:"Spring · Mar–May",
  summer:"Summer · Jun–Aug", autumn:"Autumn · Sep–Nov"};
const measures = {
  frequency:["Frequency (%)","For a point, the percentage of usable hours with favourable conditions. For an area, each model cell with data contributes one reading per hour. This weights a widespread event more than a patch of fog."],
  hours:["Favourable hours","At a probe each favourable hour counts once. In an area, an hour with half of the usable cells favourable contributes half an hour. Gaps contribute nothing. Compare periods of similar length and coverage."],
  widespread:["Widespread (%)","Percentage of fully observed hours when at least 25% of the terrain cells favour fog. This matches the rule used in Site comparison for regions. At a probe it equals frequency."],
};
const mark = i => i ? "B" : "A";
const format = (v, metric) => Number.isFinite(v)
  ? (v > 0 && v < .01 ? "<0.01" : number(v,2)) + (metric === "hours" ? " h" : "%") : "No data";
const monthName = new Intl.DateTimeFormat("en-GB",{month:"short",year:"numeric",timeZone:"UTC"});

// A response contains counts for each hour. Changing a filter, measure or
// clock grouping only changes the local calculation, never the download.
function useCounts(location, props) {
  const {first,last,region="",revision,token,mechanism,regions=[]} = props;
  const [attempt,retry] = useState(0);
  const [result,set] = useState({});
  const body = location?.site && JSON.stringify({type:mechanism,first,last,region,site:location.site});
  const key = body && JSON.stringify([body,revision,location.geometry,
    regions.find(r=>r.id===region)?.geometry,attempt]);
  useEffect(()=>{
    if (!token || !key) return;
    const controller = new AbortController();
    const update = row => { if (!controller.signal.aborted) set({key,...row}); };
    const timer = setTimeout(()=>api("fog-timeline",JSON.parse(body),token,controller.signal)
      .then(data=>update({data})).catch(e=>update({error:e.message})),160);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[key,token,body]);
  if (!body) return {error:location?.error};
  if (result.key !== key || !token) return {loading:true};
  return {...result, retry:()=>retry(n=>n+1)};
}

function Site({i, location, props}) {
  const {probes=[],regions=[],setPoints,activeSlot,setActiveSlot} = props;
  const choose = event => {
    const key = event.target.value;
    const probe = probes.find(p=>"probe-"+p.probeId===key);
    const roi = regions.find(r=>"roi-"+r.id===key);
    const point = probe ? {probeId:probe.probeId} : roi ? {roiId:roi.id,name:roi.properties.name}
      : key==="all" && i===1 ? {all:true} : null;
    setPoints(sites=>sites.map((p,j)=>j===i ? point : p));
  };
  return <div className="fp-site" data-slot={i}>
    <button type="button" aria-pressed={i===activeSlot} onClick={()=>setActiveSlot(i)}
      title={"Use the next click on the map for location "+mark(i)}>Place {mark(i)}</button>
    <select aria-label={"Fog timeline location "+mark(i)} value={location?.value ?? ""} onChange={choose}>
      {i===1 && <option value="">Compare with…</option>}
      <option value="all">Entire study area</option>
      {location?.value==="point" && <option value="point">{location.label}</option>}
      {location?.error && <option value="" disabled>Unavailable</option>}
      {probes.length>0 && <optgroup label="Saved probes">{probes.map(p=>
        <option key={p.probeId} value={"probe-"+p.probeId}>Probe · {p.name}</option>)}</optgroup>}
      {regions.length>0 && <optgroup label="Saved regions">{regions.map(r=>
        <option key={r.id} value={"roi-"+r.id}>ROI · {r.properties.name}</option>)}</optgroup>}
    </select>
    <ProfileLocation link={props.locationLink} index={i} label={"fog timeline "+mark(i)}/>
  </div>;
}

function choices(first,last,interval,season) {
  const pages = [];
  if (!["day","hour"].includes(interval)) return pages;
  for (let t=Date.parse(first);t<=Date.parse(last);t+=86400000) {
    const date = new Date(t);
    const key = ["winter","spring","summer","autumn"][Math.floor((date.getUTCMonth()+1)%12/3)];
    if (season!=="all" && season!==key) continue;
    const iso = date.toISOString().slice(0,10);
    if (interval==="day" && pages.at(-1)?.first.slice(0,7)===iso.slice(0,7)) pages.at(-1).last = iso;
    else pages.push({first:iso,last:iso,label:interval==="day" ? monthName.format(date) : iso});
  }
  return pages;
}

// Only move the map for an exact time match. A pooled 08:00 bar can span
// many dates, and a repeated 02:00 needs its UTC offset to pick the frame.
function frameMatches(row,frame,interval) {
  if (!frame || frame.composite || !row || interval==="clock" || interval==="season") return false;
  if (frame.periodStart!==row.start || frame.periodEnd!==row.end) return false;
  if (interval!=="hour") return frame.hour===24;
  if (frame.hour===24) return false;
  const utc = Date.parse(row.key.replace(" ","T").replace(" +","+"));
  return Number.isFinite(utc) && frame.label.endsWith(new Date(utc).toISOString().slice(11,16)+" UTC");
}

function peak(rows) {
  let index = -1;
  rows?.forEach(({value},i)=>{
    if (Number.isFinite(value) && value>0 && (index<0 || value>rows[index].value)) index=i;
  });
  return index;
}

function scale(rows) {
  let high = 0;
  for (const list of rows) for (const row of list ?? []) if (row.value>high) high=row.value;
  if (!high) return 1;
  const base = 10**Math.floor(Math.log10(high));
  return base*[1,1.5,2,2.5,3,4,5,6,8,10].find(f=>base*f>=high);
}
export function FogBars({rows,interval,metric,nav,index,select,go,current}) {
  const ref = useRef(null), clip = useId();
  const [{width,height},resize] = useState({width:560,height:170});
  useEffect(()=>{
    const observer = new ResizeObserver(([entry])=>resize(entry.contentRect));
    observer.observe(ref.current);
    return ()=>observer.disconnect();
  },[]);
  const list = rows[0]?.length ? rows[0] : rows[1], count = list.length;
  const pair = !!(rows[0]?.length && rows[1]?.length);
  const max = scale(rows), yKey = "fog";
  const left=54, right=Math.max(left+20,width-12), top=12, bottom=Math.max(top+40,height-25);
  const x=nav.x, y=nav.y(yKey), step=(right-left)/count/x.span;
  const at = i => left+((i+.5)-x.start*count)*step;
  const valueY = n => bottom-(bottom-top)*(n/max-y.start)/y.span;
  const barWidth = Math.min(42, step*(pair ? .38 : .7));
  const stride = Math.max(1,Math.ceil(({clock:38,day:29,hour:38,season:81}[interval] || 62)/step));
  const position = e => Math.max(0,Math.min(count-1,Math.floor(
    (e.clientX-ref.current.getBoundingClientRect().left-left)/step+x.start*count)));
  const drag = usePlotDrag(nav,{left,right,top,bottom,count,yKey,onHover:e=>select(position(e)),
    onSelect:e=>{const i=position(e);select(i);go(list[i]);}});
  const keyboard = e => {
    if (e.key==="0") return nav.reset();
    if (e.key==="Enter") return go(list[index]);
    const shift = {ArrowRight:1,ArrowLeft:-1,Home:-count,End:count}[e.key];
    if (!shift) return;
    e.preventDefault();
    const i = Math.max(0,Math.min(count-1,index+shift));
    select(i);
    nav.reveal("x",(i+.5)/count);
  };
  return <svg ref={ref} tabIndex={0} role="slider" aria-label={"Fog potential · "+groups[interval]}
    aria-valuemin={0} aria-valuemax={count-1} aria-valuenow={index}
    aria-valuetext={[list[index].label,...rows.map((r,i)=>r?.length ? mark(i)+" "+format(r[index].value,metric) : "")].join(" ")}
    onKeyDown={keyboard} {...drag}>
    <defs><clipPath id={clip}><rect x={left} y={top} width={right-left} height={bottom-top+1}/></clipPath></defs>
    {[0,.25,.5,.75,1].map(f=>{
      const pos=bottom-f*(bottom-top), n=max*(y.start+f*y.span);
      return <g key={f}><line x1={left} x2={right} y1={pos} y2={pos} className="ft-grid"/>
        <text x={left-6} y={pos+4} textAnchor="end">{number(n,n>0 && n<.1 ? 4 : 2)}{metric==="hours" ? " h" : "%"}</text></g>;
    })}
    <g clipPath={"url(#"+clip+")"}>
      <rect x={at(index)-step/2} y={top} width={step} height={bottom-top} fill="#bce9ff12"/>
      {rows.map((series,slot)=>series?.length ? <g key={slot} data-slot={slot}>{series.map((row,i)=>{
        const centre = at(i)+(pair ? (slot ? .54 : -.54)*barWidth : 0);
        const start = centre-barWidth/2;
        if (start>right || start+barWidth<left) return null;
        if (row.value===null) return <path key={row.key} className="ft-missing"
          d={"M"+(centre-3)+" "+(bottom-2)+"l6 -6m-6 0l6 6"}/>;
        const high = valueY(row.value);
        return <rect key={row.key} className="ft-bar" x={start} y={Math.min(high,valueY(0)-1.4)}
          width={barWidth} height={Math.max(1.4,valueY(0)-high)} rx={Math.min(3,barWidth/5)}
          opacity={i===index ? 1 : .79}/>;
      })}</g> : null)}
      {current>=0 && <path d={"M"+(at(current)-4)+" "+top+"h8l-4 5z"} fill="#ffe696"/>}
    </g>
    {list.map((row,i)=>{
      const pos=at(i);
      if (i%stride || pos<left || pos>right) return null;
      const label = interval==="day" ? row.start.slice(8) : interval==="hour" ? row.label.slice(0,5) : row.label;
      return <text key={row.key} textAnchor={pos>right-27 ? "end" : "middle"}
        x={pos} y={bottom+17} className={index===i ? "ft-focus" : ""}>{label}</text>;
    })}
  </svg>;
}

function Results({rows,locations,props,metric,interval,season,scope,showClock}) {
  const nav = useChartView(scope);
  const [picked,pick] = useState({});
  const list = rows.find(row=>row?.length);
  const current = list.findIndex(row=>frameMatches(row,props.frame,interval));
  const compare = rows.map(peak);
  const fallback = compare.find(i=>i>=0) ?? 0;
  const selected = picked.scope===scope && list[picked.index] ? picked.index : current>=0 ? current : fallback;
  const go = row => {
    const index = props.frames?.findIndex(({frame})=>frameMatches(row,frame,interval));
    if (index>=0) props.seek?.(index);
  };
  return <div className="ft-body">
    <div className="ft-plot">
      <div className="ft-values">
        <strong>{list[selected].label}</strong>
        {rows.map((series,i)=>{
          const row = series?.[selected];
          if (!row) return null;
          return <span data-slot={i} key={i}>
            <strong>{mark(i)} · {format(row.value,metric)}</strong>{" "}
            <small>{row.validHours}/{row.expectedHours} usable h{row.partial ? " · partial" : ""}</small>
          </span>;
        })}
      </div>
      <FogBars rows={rows} interval={interval} metric={metric} nav={nav} index={selected}
        select={index=>pick({scope,index})} go={go} current={current}/>
      <div className="ft-foot">
        <span>× Missing · short baseline mark = zero{current>=0 && " · ▼ map time · click a bar to seek"}</span>
        <ChartNavigation nav={nav}/>
      </div>
    </div>
    <aside className="fp-guide">
      <strong>{interval==="clock" && metric!=="hours" ? "When is fog most likely?" : measures[metric][0]}</strong>
      {rows.map((series,i)=>{
        if (!series?.length) return null;
        const row = series[selected];
        const high = series[compare[i]];
        const tied = high && series.filter(r=>r.value===high.value).length>1;
        return <div key={i} className="ft-result">
          <strong data-slot={i}>{mark(i)} · {locations[i].label}</strong>
          <div>{high ? (series.length===1 ? "" : tied ? "Joint peak · " : "Peak · ")+high.label+" · "+format(high.value,metric)
            : series.some(r=>r.value===0) ? "No qualifying hours in this period" : "No usable hours"}</div>
          <small>{row.start}{row.end!==row.start && " – "+row.end} · {Number.isFinite(row.coverage)
            ? number(row.coverage,2)+"% coverage" : "No local hour"}</small>
        </div>;
      })}
      <p>{interval==="clock" ? "Each bar pools the same Madrid clock hour across "+
        (season==="all" ? "the selected dates" : "selected "+season+" dates")+". Compare frequency to account for gaps."
        : interval==="season" ? "Winter runs from December to February and takes January’s year. Edge seasons can be incomplete."
        : "Compare dawn, afternoon and night within the selected dates and season."}</p>
      {interval!=="clock" && <button className="ft-clock" type="button" onClick={showClock}>Show frequency by hour of day</button>}
      <small>Modelled conditions favourable to fog. Water collected from fog requires separate measurements.</small>
    </aside>
  </div>;
}
export function FogTimeline(props) {
  const {first,last,frame,view,points,mechanism,revision} = props;
  const [interval,setInterval] = useState(()=>view?.perspective==="daily" ? "clock" :
    view?.perspective==="annual" && view.annual==="season" ? "season" :
    ["hour","day"].includes(view?.history) ? view.history : "month");
  const [season,setSeason] = useState("all");
  const [metric,setMetric] = useState("frequency");
  const [range,changeDates] = useState({});
  const [focus,setFocus] = useState({});
  const start = range.first>=first && range.first<=last ? range.first : first;
  const end = range.last>=start && range.last<=last ? range.last : last;
  const locations = points.map((point,i)=>profileSite(point,i,{...props,region:""}));
  const same = locations[1]?.site && JSON.stringify(locations[1].site)===JSON.stringify(locations[0].site);
  const a = useCounts(locations[0],props);
  const b = useCounts(same ? null : locations[1],props);
  const pages = useMemo(()=>choices(start,end,interval,season),[start,end,interval,season]);
  const key = [start,end,interval,season].join("/");
  const time = focus.key===key ? focus.date : frame?.periodStart;
  const pageIndex = Math.max(0,pages.findIndex(p=>time>=p.first && time<=p.last));
  const page = pages[pageIndex];
  const move = i => setFocus({key,date:pages[i].first});
  const rows = useMemo(()=>[a.data,b.data].map(data=>data && fogBars(data,{
    first:page?.first || start,last:page?.last || end,interval,season,metric,
  })),[a.data,b.data,page,start,end,interval,season,metric]);
  const dates = rows.some(series=>series?.length);
  const scope = JSON.stringify([key,page?.first,metric,mechanism,revision,locations.map(l=>l?.site)]);
  return <section className="ft-history" aria-label="Fog timeline analysis">
    <div className="ft-row">
      {locations.map((location,i)=><Site key={i} {...{i,location,props}}/>)}
      <label>From <input type="date" aria-label="Fog chart start" value={start} min={first} max={end}
        onChange={e=>{ if (e.target.value && e.target.validity.valid) changeDates({...range,first:e.target.value}); }}/></label>
      <label>To <input type="date" aria-label="Fog chart end" value={end} min={start} max={last}
        onChange={e=>{ if (e.target.value && e.target.validity.valid) changeDates({...range,last:e.target.value}); }}/></label>
      {(start!==first || end!==last) && <button type="button" onClick={()=>changeDates({})}>Map dates</button>}
    </div>
    <div className="ft-row">
      <select aria-label="Fog time grouping" value={interval} onChange={e=>setInterval(e.target.value)}>
        {Object.entries(groups).map(([k,label])=><option key={k} value={k}>{label}</option>)}
      </select>
      <select aria-label="Fog season" value={season} onChange={e=>setSeason(e.target.value)}>
        {Object.entries(seasons).map(([k,label])=><option key={k} value={k}>{label}</option>)}
      </select>
      <LayerHint label="Fog measure" hint={measures[metric][1]} className="ft-measure">
        <select aria-label="Fog measure" value={metric} onChange={e=>setMetric(e.target.value)}>
          {Object.entries(measures).map(([k,[label]])=><option key={k} value={k}>{label}</option>)}
        </select>
      </LayerHint>
      {page && <div className="ft-period">
        <button type="button" disabled={!pageIndex} aria-label="Previous fog period" onClick={()=>move(pageIndex-1)}>‹</button>
        <select aria-label="Fog chart period" value={pageIndex} onChange={e=>move(+e.target.value)}>
          {pages.map((p,i)=><option key={p.first} value={i}>{p.label}</option>)}
        </select>
        <button type="button" disabled={pageIndex===pages.length-1} aria-label="Next fog period" onClick={()=>move(pageIndex+1)}>›</button>
      </div>}
      {interval==="clock" && metric==="hours" && <small>Summed hours per clock time</small>}
    </div>
    {same && <small className="eco-caution">Both choices refer to the same location. Select another site for B.</small>}
    {[a,b].map(({loading,data,error,retry},i)=>loading
      ? <small key={i} role="status">{mark(i)} · Reading hourly fog conditions…</small>
      : error ? <small key={i} role="alert" className="eco-caution">{mark(i)} · {error}{" "}
        {retry && <button type="button" onClick={retry}>Retry</button>}</small>
      : data?.note ? <small key={i} data-slot={i}>{mark(i)} · {data.note}</small> : null)}
    {dates ? <Results {...{rows,locations,props,metric,interval,season,scope}}
      showClock={()=>{setInterval("clock");setMetric("frequency");}}/> :
      (a.data || b.data) && <div className="fp-intro">No {season==="all" ? "" : season+" "}dates in this window. Choose another season or expand the dates when more months are ready.</div>}
    <div className="fp-notes">
      {[a,b].map(({data},i)=>data && <small data-slot={i} key={i}>{mark(i)} · {number(data.cells,0)} × {data.resolution} m terrain {data.cells===1 ? "cell" : "cells"}</small>)}
      <span>{measures[metric][1]}</span>
      <span>Partial bars have missing hours, cells or incomplete periods. Place A or B with the hand on the map.</span>
    </div>
  </section>;
}
