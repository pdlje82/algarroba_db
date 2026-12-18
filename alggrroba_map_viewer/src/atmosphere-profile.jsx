import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { api, number } from "./eco.js";
import { ProfileLocation } from "./analysis-location.jsx";
import { atmosphereFields } from "./atmosphere.js";
import { ChartNavigation, useChartView, usePlotDrag } from "./chart-navigation.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { terms } from "./terms.jsx";
import {
  aspects, chartDomain, chartRows, checkDates, connected, dateWindow, defaultTerrain, ecologyFields,
  ecologySupport, frameIndex, hasTerrain, heights, hourlyWindow, periodLabels, profileRequest, profileSite,
} from "./atmosphere-profile-utils.js";
import "./atmosphere-profile.css";

const mark = i => i ? "B" : "A";
const directions = ["North","Northeast","East","Southeast","South","Southwest","West","Northwest"];
const statistics = {
  mean:["Mean","Average over available locations and hours. In area summaries every valid cell for one hour contributes a reading."],
  min:["Minimum","Lowest individual value in the selected area and time window. A brief extreme can determine this value."],
  max:["Maximum","Highest individual value in the selected area and time window. It can come from a different place and hour than the minimum."],
  exceedance:["Frequency","Percentage of valid cell-hours strictly above or below the threshold. For a point this is the share of usable hours. Missing data stay out of the denominator."],
};
const fmt = (n,unit) => !Number.isFinite(n) ? "—" : number(n,["g/kg","NDVI","NDMI"].includes(unit) ? 3 : 2)
  + (["%","°"].includes(unit) ? "" : " ") + unit;

function useProfile(request, {token, layer}, selection) {
  const [response,setResponse] = useState({});
  const [attempt,setAttempt] = useState(0);
  const body = request?.body && JSON.stringify(request.body);
  const key = body && JSON.stringify([body, selection.geometry, layer.atmosphere.status?.revision, attempt]);
  useEffect(() => {
    if (!key || !token) return;
    const controller = new AbortController();
    const update = result => { if (!controller.signal.aborted) setResponse({key,...result}); };
    const timer = setTimeout(() => {
      api("atmosphere-profile", JSON.parse(body), token, controller.signal)
        .then(data => update({data})).catch(error => update({error:error.message}));
    }, 180);
    return () => {clearTimeout(timer); controller.abort();};
  }, [body, key, token]);
  if (!key) return {error:request?.error};
  if (!token || response.key !== key) return {loading:true};
  return {...response, retry:() => setAttempt(n => n+1)};
}

function SitePicker({slot, options, selection, terrain, change, result}) {
  const {probes=[], regions=[], municipalities=[], setPoints, setActiveSlot, activeSlot} = options;
  const label = mark(slot);
  const choose = event => {
    const value = event.target.value;
    const probe = probes.find(p => "probe-"+p.probeId === value);
    const roi = regions.find(r => "roi-"+r.id === value);
    const town = municipalities.find(t => "town-"+t.id === value);
    const next = probe ? {probeId:probe.probeId} : roi ? {roiId:roi.id,name:roi.properties.name}
      : town ? {municipality:town.id,name:town.name} : value === "all" ? {all:true} : null;
    setPoints(previous => previous.map((point,i) => slot === i ? next : point));
    setActiveSlot(next ? slot : 0);
  };
  const details = result.data;
  return <section className="ap-site" data-slot={slot}>
    <div className="ap-row">
      <button type="button" className="ap-place" aria-pressed={activeSlot === slot}
        title={"Click on the map with the hand to position " + label}
        onClick={() => setActiveSlot(slot)}>Place {label}</button>
      <select aria-label={"Atmosphere location "+label} title={selection?.label}
        value={selection?.value ?? (selection ? "missing" : "")} onChange={choose}>
        {slot === 1 && <option value="">No comparison</option>}
        {selection?.error && <option value="missing" disabled>Unavailable</option>}
        {selection?.value === "point" && <option value="point">{selection.label}</option>}
        <option value="all">{options.region ? "Weather region" : "Study area"}</option>
        {!!probes.length && <optgroup label="Saved probes">{probes.map(p =>
          <option key={p.probeId} value={"probe-"+p.probeId}>Probe · {p.name}</option>)}</optgroup>}
        {!!regions.length && <optgroup label="Regions of interest">{regions.map(r =>
          <option key={r.id} value={"roi-"+r.id}>ROI · {r.properties.name}</option>)}</optgroup>}
        {!!municipalities.length && <optgroup label="Municipalities">{municipalities.map(t =>
          <option key={t.id} value={"town-"+t.id}>Municipality · {t.name}</option>)}</optgroup>}
      </select>
      <ProfileLocation link={options.locationLink} index={slot} label={"atmosphere "+label}/>
      {selection?.area && <select aria-label={"Slope direction "+label} value={terrain.aspect}
        onChange={e => change({...terrain,aspect:e.target.value})}>
        <option value="all">All slopes</option>
        {aspects.map((d,i)=><option key={d} value={d}>{directions[i]}</option>)}
      </select>}
      {details && <small>{number(details.cells)} {details.cells === 1 ? "cell" : "cells"} · {number(details.elevation,0)} m elevation</small>}
    </div>
    {selection?.area && <details>
      <summary>Terrain · {terrain.minElevation}–{terrain.maxElevation} m · {terrain.minSlope}–{terrain.maxSlope}°</summary>
      <div className="ap-row ap-ranges">{["Elevation","Slope"].map(axis => <span key={axis}>{axis}
        {["min","max"].map(edge => <label key={edge}>{edge}
          <input type="number" aria-label={[label,edge,axis.toLowerCase()].join(" ")} min="0"
            max={defaultTerrain["max"+axis]} value={terrain[edge+axis]}
            onChange={e => change({...terrain,[edge+axis]:e.target.value})}/></label>)}
        {axis === "Elevation" ? "m" : "°"}</span>)}
        <button type="button" disabled={!hasTerrain(terrain)} onClick={() => change(defaultTerrain)}>Reset terrain</button>
      </div>
    </details>}
    {result.loading && <small role="status">{label} · Reading atmospheric data…</small>}
    {result.error && <div role="alert" className="eco-caution">{label} · {result.error}{" "}
      {result.retry && <button type="button" onClick={result.retry}>Retry</button>}</div>}
  </section>;
}

function Summary({results, unit, direction, threshold, operator}) {
  const keys = direction ? ["mean"] : Object.keys(statistics);
  return <div className="ap-summary">{keys.map(key => <LayerHint key={key} label={statistics[key][0]}
    hint={direction ? "Directions wrap around north. A circular mean places the midpoint of 359° and 1° at north." : statistics[key][1]}>
    <small>{key === "exceedance" ? (operator === "above" ? "Above " : "Below ")+fmt(+threshold, unit)
      : direction ? "Mean direction" : statistics[key][0]}</small>
    {results.map(({data},i) => data?.summary && <strong key={i} data-slot={i}>
      {mark(i)} · {fmt(data.summary[key],key === "exceedance" ? "%" : unit)}</strong>)}
  </LayerHint>)}</div>;
}

function timeLabel(key,interval) {
  if (interval === "hour") return key.slice(5,16).replace("T"," ");
  return key;
}

function Plot({rows, metric, vertical, interval, nav, selected, pick, direction, season, unit}) {
  const svg = useRef(null), clip = useId();
  const [{width,height},resize] = useState({width:540,height:165});
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect));
    observer.observe(svg.current);
    return () => observer.disconnect();
  },[]);
  const [low,high] = useMemo(() => chartDomain(rows,metric,direction), [rows,metric,direction]);
  const top = 10, bottom = Math.max(50,height-24), left = vertical ? 43 : 56, right = Math.max(90,width-22);
  const yKey = vertical ? "height" : metric;
  const u = nav.x, v = nav.y(yKey);
  const hMax = vertical ? Math.max(1,rows.at(-1)?.key || 500) : null;
  const x = t => left+(right-left)*(t-u.start)/u.span;
  const y = t => bottom-(bottom-top)*(t-v.start)/v.span;
  const slots = Math.max(rows.length,1);
  const fraction = value => (value-low)/(high-low);
  const position = i => vertical ? y(rows[i].key/hMax) : x((i+.5)/slots);
  const inspect = event => {
    const rect = svg.current.getBoundingClientRect();
    const p = vertical ? event.clientY-rect.top : event.clientX-rect.left;
    let closest = 0;
    for (let i=1;i<rows.length;i++) if (Math.abs(position(i)-p) < Math.abs(position(closest)-p)) closest = i;
    pick(closest);
  };
  const drag = usePlotDrag(nav,{left,right,top,bottom,count:vertical ? 40 : slots,yKey,onHover:inspect,onSelect:inspect});
  const move = event => {
    if (event.key === "0") return nav.reset();
    const shift = {ArrowUp:1,ArrowRight:1,ArrowDown:-1,ArrowLeft:-1,Home:-slots,End:slots}[event.key];
    if (!shift) return;
    event.preventDefault();
    const index = Math.max(0,Math.min(rows.length-1,selected+shift));
    pick(index);
    nav.reveal(vertical ? yKey : "x",vertical ? rows[index].key/hMax : (index+.5)/slots);
  };
  const tickCount = Math.max(2,Math.floor((right-left)/86));
  const stride = Math.max(1,Math.ceil(slots*u.span/tickCount));
  const points = [0,1].map(slot => rows.map((row,i) => {
    const value = row.values[slot][metric];
    if (!Number.isFinite(value)) return null;
    return {value,time:row.time,x:vertical ? x(fraction(value)) : position(i),y:vertical ? position(i) : y(fraction(value))};
  }));
  const label = vertical ? heights[metric][0] : ecologyFields[metric]?.[0] || statistics[metric][0];
  const ticks = Array.from({length:5},(_,i) => i/4);
  const marker = position(selected);
  return <svg ref={svg} tabIndex={0} role="img" aria-label={label+" in "+unit+
    (vertical ? " by height above model ground" : " over time")+". Use arrow keys to inspect readings."}
    onKeyDown={move} {...drag}>
    <defs><clipPath id={clip}><rect x={left} y={top} width={right-left} height={bottom-top}/></clipPath></defs>
    {ticks.map(t => {
      const row = bottom-(bottom-top)*t;
      const n = v.start+t*v.span;
      return <g key={t}><path className="ap-grid" d={"M"+left+" "+row+"H"+right}/>
        <text x={left-6} y={row+4} textAnchor="end">
          {vertical ? number(hMax*n,0)+" m" : number(low+n*(high-low),metric === "liquid" || unit === "g/kg" ? 3 : 2)}
        </text></g>;
    })}
    {vertical ? Array.from({length:tickCount+1},(_,i) => <text key={i} textAnchor="middle"
      x={left+(right-left)*i/tickCount} y={bottom+17}>
      {number(low+(u.start+u.span*i/tickCount)*(high-low),metric === "liquid" ? 3 : 2)}</text>)
      : rows.map((row,i) => {
        const pos = position(i);
        if (i%stride || pos < left || pos > right) return null;
        return <text key={row.key} x={pos} y={bottom+17} textAnchor={pos>right-35 ? "end" : "middle"}>
          {timeLabel(row.key,interval)}</text>;
      })}
    <g clipPath={"url(#"+clip+")"}>
      {season && rows.map((row,i) => season.includes(+row.key.slice(5,7)) && <rect key={row.key}
        x={x(i/slots)} y={top} width={(right-left)/(slots*u.span)} height={bottom-top} fill="#35837142"/>)}
      <path d={vertical ? "M"+left+" "+marker+"H"+right : "M"+marker+" "+top+"V"+bottom} className="ap-cursor"/>
      {points.map((values,i) => <g data-slot={i} key={i}>
        <path className="ap-line" d={values.map((p,j) => !p ? "" :
          (connected(values[j-1],p,vertical ? null : interval,direction) ? "L" : "M")+p.x+","+p.y).join("")}/>
        {values.map((p,j) => p && (j === selected || vertical || slots*u.span < 80 ||
          (!connected(values[j-1],p,interval,direction) && !connected(p,values[j+1] || {},interval,direction))) &&
          <circle key={j} cx={p.x} cy={p.y} r={j === selected ? 4 : 2} stroke={j === selected ? "#10231f" : "none"}/>)}
      </g>)}
    </g>
    {!points.some(series => series.some(Boolean)) && <text x={(left+right)/2} y={(top+bottom)/2} textAnchor="middle">
      No usable readings</text>}
  </svg>;
}
const seasons = {"All months":null, Winter:[12,1,2], Spring:[3,4,5], Summer:[6,7,8], Autumn:[9,10,11]};

function Charts({results, locations, options, view, interval, metric, companion, unit, threshold, operator, season}) {
  const {field, settings} = options.layer.atmosphere;
  const vertical = view === "vertical", ecology = view === "ecology", direction = !vertical && field === "direction";
  const rows = useMemo(() => chartRows(results,view),[results[0].data, results[1].data, view]);
  const scope = [view,field,metric,interval,rows[0]?.key,rows.at(-1)?.key].join("/");
  const nav = useChartView(scope);
  const [focus, pick] = useState(null);
  const match = vertical ? rows.findIndex(row => row.key === (metric === "liquid" && settings.level < 15 ? 15 : settings.level))
    : frameIndex(rows,interval,options.frameDate,options.layer.frames?.find(frame => frame.asset === options.asset));
  const selected = rows[focus] ? focus : match >= 0 ? match : vertical ? 0 : rows.length-1;
  const row = rows[selected];
  if (!row) return <small>No readings available for these locations and dates.</small>;
  const primary = vertical ? heights[metric] : [atmosphereFields[field].title + " · " +
    (direction ? "Mean direction" : metric === "exceedance" ? "Frequency "+operator+" "+fmt(+threshold,unit)
      : statistics[metric][0]),metric === "exceedance" ? "%" : unit];
  const coverage = (values, id) => {
    if (!ecology || id !== companion) return "";
    if (!Object.hasOwn(values,id)) return "Incomplete month";
    if (!Number.isFinite(values[id])) return "No data";
    const percent = values.coverage?.[id];
    return Number.isFinite(percent) ? number(percent,1)+"% area" : "";
  };
  const render = (key,[title,u]) => <section className="ap-plot">
    <div className="ap-row ap-readout">
      <strong>{terms(title)} · {terms(u)}</strong>
      {results.map(({data},i) => {
        if (!data) return null;
        const values = row.values[i], extra = coverage(values,key);
        return <span data-slot={i} key={i} title={locations[i].label}>
          {mark(i)} · {Number.isFinite(values[key]) ? fmt(values[key],u) : extra || "—"}
          {extra && Number.isFinite(values[key]) ? " · "+extra : ""}</span>;
      })}
    </div>
    <Plot {...{rows,metric:key,vertical,interval,nav,selected,pick,direction:direction && key===metric,
      season:ecology && seasons[season],unit:u}}/>
  </section>;
  return <div className="ap-body" data-pair={ecology}>
    <div className="ap-charts">
      <div className="ap-row"><strong>{vertical ? number(row.key)+" m above model ground" : row.key}</strong>
        <ChartNavigation nav={nav}/></div>
      {render(metric,primary)}
      {ecology && render(companion,ecologyFields[companion])}
      {ecology && <div className="ap-row ap-support">
        {results.map(({data},i) => {
          if (!data) return null;
          const {months,paired} = ecologySupport(rows,i,companion,metric);
          return <span key={i} data-slot={i}>{mark(i)} · {paired}/{months} full months with both readings</span>;
        })}
        <button type="button" onClick={()=>results.forEach(r=>r.retry?.())}>Refresh saved data</button>
      </div>}
    </div>
    <aside className="ap-details">
      {vertical ? <>
        <strong>{options.frameLabel || options.frameDate || "Current map frame"}</strong>
        <p>These means use heights above the model ground. {settings.mode === "grid"
          ? "Each location uses the nearest weather column." : "The viewer blends neighbouring weather columns."} Local terrain corrections do not apply.</p>
        <p>{heights[metric][2]} {metric === "liquid" && "Cloud water starts at 15 m. There is no 2 m reading."}</p>
      </> : <>
        <strong>Whole period · {results.find(r=>r.data)?.data.first} – {results.find(r=>r.data)?.data.last}</strong>
        <Summary {...{results,unit,direction,threshold,operator}}/>
        {results.map(({data},i) => Number.isFinite(data?.summary?.validHours) && <small key={i} data-slot={i}>
          {mark(i)} · {number(data.summary.validHours)} usable hours</small>)}
        <p>{direction ? "Wind directions wrap around north. A break avoids drawing an artificial reversal across 0°." : statistics[metric][1]}</p>
        {field === "cold" && <p>Cold-air pooling describes the terrain and stays fixed over time.</p>}
        {ecology && <>
          <p>{terms(ecologyFields[companion][2])}</p>
          {locations.some(p => p?.site?.roiId) && <p>Area is the share of the active region with usable values
            {companion !== "rain" && ", averaged across saved capture dates"}.
            Partial coverage may change which slopes contribute.</p>}
          <p>{seasons[season] && "Shading highlights "+season.toLowerCase()+" months. "}
            Compare the same months across years. Shared timing alone cannot establish cause.</p>
        </>}
      </>}
      {results.map(({data},i) => data?.note && <small data-slot={i} key={i}>{mark(i)} · {data.note}</small>)}
      <small>Hover or use arrow keys to inspect both locations. Gaps indicate missing support.</small>
    </aside>
  </div>;
}

export function AtmosphereProfile({options}) {
  const {layer, points, activeSlot, frameDate} = options;
  const {field, settings, status} = layer.atmosphere;
  const spec = atmosphereFields[field];
  const unit = spec.unit, direction = field === "direction";
  const [view,setView] = useState("vertical");
  const [column,setColumn] = useState({});
  const height = column.field === field ? column.metric : heights[field] ? field : field === "localhumidity" ? "humidity" : "temp";
  const [companion,setCompanion] = useState("ndvi");
  const [season,setSeason] = useState("All months");
  const [terrain,setTerrain] = useState([defaultTerrain, defaultTerrain]);
  const [custom,setCustom] = useState({});
  const [dates,setDates] = useState({});
  const vertical = view === "vertical", ecology = view === "ecology";
  const defaults = dateWindow(settings,status);
  const rangeKey = [defaults.first,defaults.last].join("/");
  const range = dates.key === rangeKey ? dates : {...defaults,key:rangeKey,interval:"month"};
  const interval = ecology ? "month" : range.interval;
  const dateError = !vertical && checkDates({...range,interval}, defaults);
  const changeInterval = value => setDates({...range,interval:value,
    ...(value === "hour" ? hourlyWindow(dateError ? defaults : range,frameDate) : {})});
  const metricKey = [field,settings.aggregation,settings.threshold].join("/");
  const summary = custom.key === metricKey ? custom : {
    key:metricKey,metric:["above","below"].includes(settings.aggregation) ? "exceedance" : settings.aggregation || "mean",
    threshold:settings.threshold ?? spec.threshold, operator:settings.aggregation === "below" ? "below" : "above",
  };
  const metric = vertical ? height : direction ? "mean" : summary.metric;
  const threshold = vertical ? spec.threshold : summary.threshold;
  const operator = vertical ? "above" : summary.operator;
  // Only the height profile depends on the active frame. Other views request
  // their own date range, so advancing playback must not restart that work.
  const asset = vertical ? options.asset : layer.frames?.[0]?.asset ?? options.asset;
  const controls = {asset,region:options.region,view,interval:vertical ? "month" : interval,
    first:vertical ? defaults.first : range.first,last:vertical ? defaults.last : range.last,threshold,operator};
  const locations = [0,1].map(i => profileSite(points[i],i,options));
  const requests = locations.map((site,i) => dateError ? null : profileRequest(site,terrain[i],controls));
  if (requests[1]?.body && JSON.stringify(requests[0]?.body) === JSON.stringify(requests[1].body))
    requests[1] = {error:"Both selections match. Change the place or terrain to compare."};
  const results = [useProfile(requests[0],options,locations[0]), useProfile(requests[1],options,locations[1])];
  return <div className="atmosphere-profile">
    <div className="ap-row ap-top">
      <div role="group" aria-label="Atmospheric analysis views" className="ap-switch">
        {[["vertical","Heights"],["series","Time series"],["ecology","Ecology"]].map(([key,title]) =>
          <button type="button" key={key} aria-pressed={key === view} onClick={() => setView(key)}>{title}</button>)}
      </div>
      {vertical ? <select aria-label="Vertical profile variable" value={height} onChange={e => setColumn({field,metric:e.target.value})}>
        {Object.entries(heights).map(([id,[label,u]]) => <option key={id} value={id}>{label} · {u}</option>)}
      </select> : <>
        {ecology ? <>
          <select aria-label="Ecological comparison" value={companion} onChange={e => setCompanion(e.target.value)}>
            {Object.entries(ecologyFields).map(([id,[label,u]]) => <option key={id} value={id}>{label} · {u}</option>)}
          </select>
          <label>Highlight <select aria-label="Highlight season" value={season} onChange={e => setSeason(e.target.value)}>
            {Object.keys(seasons).map(s => <option key={s}>{s}</option>)}</select></label>
        </> : <select aria-label="Atmospheric time interval" value={interval} onChange={e => changeInterval(e.target.value)}>
          {Object.entries(periodLabels).map(([k,label]) => <option key={k} value={k}>{label}</option>)}</select>}
        {["first","last"].map((key,i) => <label key={key}>{i ? "To" : "From"}
          <input type="date" aria-label={"Atmospheric "+key+" date"} value={range[key]} min={defaults.min} max={defaults.max}
            onChange={e => setDates({...range,[key]:e.target.value})}/></label>)}
        <button type="button" onClick={() => setDates({...range,...defaults,
          ...(interval === "hour" ? hourlyWindow(defaults,frameDate) : {})})}>
          {interval === "hour" ? "31 days" : "Map dates"}</button>
      </>}
      <small>{vertical ? "Map frame · "+(options.frameLabel || options.frameDate || "Current") :
        (ecology ? "Monthly · " : "")+"All hours in range · Madrid time"}</small>
    </div>
    <div className="ap-sites">{locations.map((selection,i) =>
      <SitePicker key={i} slot={i} {...{options,selection}} result={results[i]} terrain={terrain[i]}
        change={next => setTerrain(terrain.map((t,slot) => slot === i ? next : t))}/>)}</div>
    <div className="ap-row ap-tools">
      {!vertical && !direction && <>
        <select aria-label="Chart statistic" value={metric} onChange={e => setCustom({...summary,metric:e.target.value})}>
          {Object.entries(statistics).map(([id,[title]]) => <option key={id} value={id}>{title}</option>)}
        </select>
        <label>Frequency <select aria-label="Threshold comparison" value={operator}
          onChange={e => setCustom({...summary,operator:e.target.value,metric:"exceedance"})}>
          <option value="above">above</option><option value="below">below</option></select>
          <input type="number" step="any" value={threshold} aria-label="Atmospheric threshold"
            onChange={e => setCustom({...summary,threshold:e.target.value,metric:"exceedance"})}/>{unit}</label>
      </>}
      <small>{ecology ? "Use a probe, map point or unfiltered region. " : ""}Click on the map with the hand to place {mark(activeSlot)}.
        {status?.partial && " Partial history. Only published dates are available."}</small>
    </div>
    {dateError && <span className="eco-caution" role="alert">{dateError}</span>}
    {results.some(r => r.data) && <Charts key={view+interval+field}
      {...{results,locations,options,view,interval,metric,companion,unit,threshold,operator,season}}/>}
  </div>;
}
