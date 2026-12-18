import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChartNavigation, useChartView, usePlotDrag } from "./chart-navigation.jsx";
import { ReadingGuide } from "./reading-guide.jsx";
import { timeTicks } from "./chart-window.js";
import { restricted } from "./landscape.js";
import { historyCsv, monthlyId, number } from "./eco.js";
import { AnalysisProgress } from "./analysis-progress.jsx";
import { useObservations } from "./use-observations.js";
import { areasFor, presetConfig, resolveComparison } from "./comparison.js";
import { ComparisonEditor } from "./comparison-editor.jsx";
import { LocationLink } from "./analysis-location.jsx";
import { LocationOptions } from "./location-options.jsx";
import { ComparisonPane } from "./comparison-pane.jsx";
import { Icon } from "./eco-sidebar.jsx";
import { dryCsv } from "./dry-spells.js";
import { EVENTS } from "./rain-event-stats.js";
import { RainEventView } from "./rain-event-view.jsx";
import { historyDomain } from "./history-statistics.js";
import { DRY, HistoryControls, shortDate, TrendSummary, useHistoryView } from "./history-view.jsx";

const exposures = ["north", "south"];
const measures = {
  ndvi: ["Greenness", "NDVI", "#90deb0"],
  matchedNDVI: ["Analysis area", "NDVI", "#90deb0"],
  control: ["Unburned", "NDVI", "#82cef8"],
  expected: ["Expected", "NDVI", "#efc689"],
  includingEstimates: ["With estimates", "NDVI", "#ceabf2"],
  coverage: ["Observed", "%", "#8bd5ee"],
  pairedCoverage: ["Paired", "%", "#d9d992"],
  recovery: ["Greenness recovery", "%", "#8de1ba"],
  rain: ["Rainfall", "mm", "#73c7ff"],
  canopy: ["Canopy model", "%", "#b4d977"],
  height: ["Height", "m", "#e7bb83"],
};
const metrics = {
  Greenness: ["ndvi", "control", "expected"],
  Recovery: ["recovery"],
  Canopy: ["canopy"],
  Height: ["height"],
  Rainfall: ["rain"],
  [DRY]: ["rain"],
  Coverage: ["coverage", "pairedCoverage"],
  "Gap sensitivity": ["ndvi", "includingEstimates"],
};
const labels = new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric", timeZone: "UTC" });
const month = day => day && labels.format(new Date(day.slice(0, 7) + "-01"));
const has = (serie, key) => serie.some(row => Number.isFinite(row[key]));

// The storage date anchors a structural survey on the monthly time axis.
function evidencePeriod(key, date) {
  const year = date.slice(0, 4);
  if (key === "canopy") return year + " · annual";
  if (key === "height" && year === "2014") return "Dec 2014 – Jan 2015";
  if (key === "height" && year === "2020") return "Jul–Oct 2020";
  return month(date);
}

// A 1961-onward monthly comparison contains more than 1,500 bars. Keep
// their geometry fixed while the cursor or the playback date is moving.
const HistoryBars = React.memo(function HistoryBars({rows, field, start, step, width, zero, scale, monthly}) {
  return rows.map((row, i) => Number.isFinite(row[field]) &&
    <rect key={i} x={start + i * step} width={width} y={zero - row[field] * scale}
      height={Math.max(1, row[field] * scale)} rx={monthly ? .5 : 2}
      fillOpacity={row.partial ? .25 : .82}
      stroke={row.partial ? "inherit" : "none"} strokeDasharray="3,3" />);
});

const historyHelp = {
  Greenness:["Higher values mean stronger green vegetation signals. Larger periods average the monthly index. The annual greenness map takes the median, so the two can differ.",
    "Compare like seasons and check coverage. For fires, Expected adjusts the pre-fire pattern using unburned neighbours. A return to that line can come from grasses or shrubs."],
  Recovery:["The ratio compares greenness on the burned ground with its expected value. At 100% the two match. The dashed 90% line is a reference level.",
    "Check tree crown cover and height. Fast greening alone cannot establish that the forest returned."],
  Canopy:["The percentage estimates ground under tree crowns. A rise from 20% to 30% is ten percentage points.",
    "Read the survey year. A single annual estimate can combine observations from either side of a fire."],
  Height:["These dated survey readings show vegetation height above the ground in metres.",
    "The intervals between surveys have no measurement. A height change can also reflect a different survey method or coverage."],
  Coverage:["Observed gives the share with direct observations. Paired requires evidence for both sides of the comparison.",
    "A drop in coverage changes which places contribute. Compare periods with similar coverage before interpreting a change."],
  "Gap sensitivity":["The second series adds supported estimates to observed greenness. If it rises above the observed line, the estimates raise the value for that period.",
    "Look at months where the lines separate. Agreement in the area average can hide differences between pixels."],
  Rainfall:["Each bar gives the total rain in millimetres for its labelled period. Taller bars can reflect either more storms or heavier ones.",
    "A probe uses one rainfall cell. A region can include many cells at different elevations. Check the boundary and terrain coverage before comparing a town with its municipality."],
};

function Chart({metric,...props}) {
  const {view,comparing}=props;
  if (!view.rows.length) return <p>No complete periods for this selection.</p>;
  const [values,check]=view.dry ? [
    "Each bar counts the longest run of consecutive days with less than "+view.limit+" mm per day. For an area, the viewer averages daily rain across the selected ground before applying this limit.",
    "A spell can include light rain. A run touching a reporting boundary could be longer. Soil moisture and plant water stress require additional evidence.",
  ] : historyHelp[metric];
  return <>
    <HistoryPlot {...props}/>
    <ReadingGuide title={metric} sections={[
      ["Reading the values",values],
      ["Comparing locations",comparing && "B − A is positive when the second group has a larger value. Use the same dates for both. Overlapping terrain or shared weather grid cells can make two groups look alike."],
      ["Trend",view.enabled && view.trend && "A dashed trend summarises complete periods. A 95% interval spanning zero leaves the direction uncertain."+
        (view.rain && view.monthly ? " On monthly rainfall the line is the fitted annual total divided by 12, so a wet month can stand far above it." : "")],
      ["What to check",check],
    ]}/>
  </>;
}

function HistoryPlot({ view, day, ignition, jump, comparing, groupLabels, place }) {
  const { rows, keys, lines, dry, monthly, cycle, rain } = view;
  const labels = comparing ? {
    north: [groupLabels?.north ?? "North-facing", dry ? "days" : measures[comparing][1], "#87ceff"],
    south: [groupLabels?.south ?? "South-facing", dry ? "days" : measures[comparing][1], "#ffc180"],
  } : dry ? {selected:["Longest spell", "days", "#efb568"]} : measures;
  const [hover, setHover] = useState(-1);
  const plot = useRef(null);
  const [size, setSize] = useState({width:800, height:120});
  const clip = useId();
  const nav = useChartView([cycle, keys.join(","), rows[0].date, rows.at(-1).date].join("/"));
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setSize(entry.contentRect));
    observer.observe(plot.current);
    return () => observer.disconnect();
  },[]);
  const position = date => {
    if (!date) return -1;
    if (monthly) return rows.findIndex(row => row.date.slice(0,7) === date.slice(0,7));
    const m = +date.slice(5,7);
    const year = +date.slice(0,4) + Number((cycle === "hydro" && m >= 10) || (cycle === "winter" && m === 12));
    return rows.findIndex(r => r.year === year);
  };

  const target = position(day);
  const index = rows[hover] ? hover : target >= 0 ? target : rows.length - 1;
  const item = rows[index];
  const unit = labels[keys[0]][1];
  const digits = unit === "NDVI" ? 3 : dry ? 0 : 1;
  const bars = rain || dry;
  const last = rows.length - 1;
  const left = 48, top = dry && ignition ? 29 : 16;
  const right = Math.max(80, size.width - (monthly ? 23 : 18)), base = Math.max(48, size.height-22);
  const slots = Math.max(1, bars ? rows.length : last);
  const offset = bars || !last ? .5 : 0;
  const width = (right-left) / (slots * nav.x.span);
  const x = i => left + width * (i + offset - slots * nav.x.start);
  // One extra point on both sides preserves lines intersecting the edge.
  const first = Math.max(0, Math.floor(slots * nav.x.start - offset));
  const end = Math.min(last+1, Math.ceil(slots * (nav.x.start+nav.x.span) - offset) + 1);
  const visible = useMemo(() => rows.slice(first,end), [rows,first,end]);
  const pointerX = event => event.clientX - event.currentTarget.getBoundingClientRect().left;
  const hoveredIndex = event => Math.max(0, Math.min(last, Math.round((pointerX(event) - x(0)) / width)));
  const select = (i, event) => {
    const row = rows[i];
    if (!dry) return jump(row.date);
    const spell = comparing && event ? row.spells[pointerX(event) < x(i) ? "north" : "south"]
      : keys.map(k => row.spells[k]).find(s => s?.days);
    if (spell) jump(spell.start);
  };
  const period = !monthly ? String(item.year) : keys.some(k => Number.isFinite(item[k]))
    ? evidencePeriod(comparing || keys[0],item.date) : month(item.date);
  const drag = usePlotDrag(nav, {
    left, right, top, bottom:base, count:rows.length, yKey:"values",
    onHover:event => setHover(hoveredIndex(event)),
    onSelect:event => select(hoveredIndex(event),event),
  });
  const [minimum, range] = useMemo(() => {
    const values = rows.flatMap(row => keys.map(k => row[k])).filter(Number.isFinite);
    for (const {fitted} of lines) if (fitted) values.push(...fitted.filter(Number.isFinite));
    const minimum = Math.min(0,...values);
    return [minimum, Math.max(unit === "%" ? 100 : dry ? 1 : .1, ...values) - minimum];
  }, [rows, keys, lines, unit, dry]);
  const vertical = nav.y("values");
  const low = minimum + vertical.start * range;
  const span = range * vertical.span;
  const scale = (base - top) / span;
  const y = v => base - (v - low) * scale;
  const path = series => series.map((value,i) => !Number.isFinite(value) ? "" :
    (Number.isFinite(series[i-1]) ? "L" : "M") + x(first+i) + "," + y(value)).join("");
  const fire = monthly || view.period[1].includes(+ignition?.slice(5,7)) ? position(ignition) : -1;
  const ticks = timeTicks(rows, monthly, x, width, left, right);
  const divisions = base-top > 165 ? 4 : 2;
  const precision = Math.min(4, Math.max(unit === "NDVI" ? 2 : 0, 1-Math.floor(Math.log10(span/divisions))));
  const baseline = comparing === "recovery" || keys.includes("recovery");
  const current = keys.map(key => labels[key][0]+" "+number(item[key],digits)+" "+unit);
  return <div className={"eco-chart"+(view.enabled ? " history-plot" : "")}>
    <div className="eco-line history-readout">
      {place?.kind && <span className="history-location" title={place.label}>{place.short}</span>}
      <strong>{period}</strong>
      {item.partial && <span className="history-partial">Partial through {shortDate(item.through)}</span>}
      {keys.map((key,i) => {
        const spell = item.spells?.[key], mean = lines.find(line => line.key === key)?.mean;
        return <span key={key} style={{ color:labels[key][2] }}>
          {current[i]}
          {mean && <span style={{color:comparing ? labels[key][2] : "#ffda99"}}> · Mean {number(mean[index],digits)}</span>}
          {dry && !spell && " · Incomplete data"}
          {spell?.days > 0 && <span> · {shortDate(spell.start)} – {shortDate(spell.end)}
            {spell.boundary && " (at boundary)"} · {number(spell.amount,1)} mm during spell</span>}
        </span>;
      })}
      {comparing && Number.isFinite(item.north) && Number.isFinite(item.south) &&
        <span>B − A {number(item.south-item.north,digits)} {unit}</span>}
      <ChartNavigation nav={nav}/>
    </div>
    <svg ref={plot} tabIndex={0} role="slider" {...drag}
      aria-label={monthly ? "History. Select a month to view its landscape" : "History by year"}
      aria-valuenow={index} aria-valuetext={period+" · "+current.join(", ")}
      aria-valuemin={0} aria-valuemax={last}
      onPointerLeave={() => setHover(-1)}
      onKeyDown={event => {
        if (event.key === "Escape" || event.key === "0") return nav.reset();
        if (event.key === "Enter") return select(index);
        if (!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === "Home" ? 0 : event.key === "End" ? last :
          Math.max(0, Math.min(last, index + (event.key === "ArrowRight" ? 1 : -1)));
        nav.reveal("x",(next+offset)/slots);
        setHover(next);
      }}>
      <defs><clipPath id={clip}>
        <rect x={left} y={top} width={right-left} height={base-top+1}/>
      </clipPath></defs>
      {Array.from({length:divisions+1}, (_,i) => {
        const v = low + span*i/divisions;
        return <g key={i}>
          <line x1={left} x2={right} y1={y(v)} y2={y(v)} stroke="#38514c" strokeDasharray="3,4"/>
          <text x={left-6} y={y(v)+4} textAnchor="end">{number(v,precision)}</text>
        </g>;
      })}
      <g className="history-dates">
        {ticks.map(({pos,label}) => <text key={label} x={pos} y={base+16} textAnchor="middle">{label}</text>)}
      </g>
      {fire >= 0 && x(fire) >= left && x(fire) <= right && <g>
        <line x1={x(fire)} x2={x(fire)} y1="13" y2={base+2} stroke="#fb938a" strokeDasharray="4,2" />
        <text x={Math.min(right-88, x(fire)+5)} y="11" style={{fill:"#fdb0a8"}}>Fire · {month(ignition)}</text>
      </g>}
      <g clipPath={"url(#"+clip+")"}>
      {baseline && <line x1={left} x2={right} y1={y(90)} y2={y(90)} stroke="#e1d592" strokeDasharray="5,4" />}
      {keys.map((key,i) => {
        const color = labels[key][2];
        const w = Math.min(40, width * .8 / keys.length);
        return <g key={key} fill={color}>
          {bars ? <g stroke={color}><HistoryBars rows={visible} field={key}
            start={x(first) + (i - keys.length/2)*w} step={width} width={w*.94}
            zero={y(0)} scale={scale} monthly={monthly} /></g>
            : <path d={path(visible.map(r => r[key]))} fill="none" stroke={color} strokeWidth="1.7" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />}
          {!bars && visible.map((row,n) => Number.isFinite(row[key]) && !Number.isFinite(rows[first+n-1]?.[key]) &&
            !Number.isFinite(rows[first+n+1]?.[key]) && <circle key={n} cx={x(first+n)} cy={y(row[key])} r="3" />)}
          {Number.isFinite(item[key]) && <circle cx={x(index)+(bars ? (i + .5 - keys.length/2)*w : 0)}
            cy={y(item[key])} r="4" stroke="#102020" />}
        </g>;
      })}
      {lines.map(({key,mean,fitted}) => <g key={key} fill="none" strokeLinejoin="round">
        {mean && <path className="moving-average" d={path(mean.slice(first,end))} stroke={comparing ? labels[key][2] : "#ffd088"}
          strokeWidth="2.2" vectorEffect="non-scaling-stroke" />}
        {fitted && <path className="trend-line" d={path(fitted.slice(first,end))} stroke={comparing ? labels[key][2] : "#edf7ff"}
          strokeDasharray="7,5" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
      </g>)}
      <line x1={x(index)} x2={x(index)} y1="12" y2={base+2} stroke="#dbeae7" opacity=".8"/>
      </g>
      {dry && !comparing && width >= 24 && visible.map((row,i) =>
        x(first+i) >= left && x(first+i) <= right && y(row.selected ?? 0) >= top && y(row.selected ?? 0) <= base &&
        <text key={row.year} className="spell-length" x={x(first+i)} y={y(row.selected ?? 0)-5} textAnchor="middle">
          {row.selected ?? "–"}</text>)}
    </svg>
  </div>;
}

function Summary({ study, rows, day, isFire, rainOnly }) {
  const results = (rainOnly ? ["rain"] : ["ndvi", "rain", "canopy", "height"]).map(key => {
    const latest = rows.findLast(row => row.date.slice(0, 7) <= day.slice(0, 7) && Number.isFinite(row[key]));
    return <div className="eco-metric" key={key}>
      <small>{measures[key][0]}</small>
      <strong>{number(latest?.[key])} {latest && measures[key][1] !== "NDVI" ? measures[key][1] : ""}</strong>
      <small>{latest ? evidencePeriod(key, latest.date) : "Unavailable"}</small>
    </div>;
  });
  return <div className="eco-summary">
    <strong>Latest evidence through {month(day)}</strong>
    {study.totalCells != null && <p>{number(study.cells,0)} of {number(study.totalCells,0)} cells included
      {study.terrain && " · " + number(study.terrain.elevation,0) + " m · " + number(study.terrain.slope,1) + "° mean slope"}</p>}
    <div className="eco-metric-grid">{results}</div>
    {isFire && <>
      <p>{number(study.matchedCells, 0)} of {number(study.cells, 0)} burned cells matched · {number(study.controlCells, 0)} reference cells</p>
      {study.pilot && <p>Two successive years at ≥90% of expected greenness · <b>{study.recoveredYear ?? "Unconfirmed"}</b></p>}
      <p>Greenness compares the analysis area with its baseline. The cards and Gap sensitivity use the full mapped area. Check paired coverage before interpreting recovery.</p>
      <p>Greenness alone cannot confirm tree recovery. Use dated height and crown cover for structure.</p>
    </>}
    {study.notes?.map((message, index) => <p className="eco-caution" key={index}>{message}</p>)}
  </div>;
}

function TerrainSummary({comparison, field, day}) {
  const title = measures[field]?.[0];
  return <div>
    <div className="terrain-summary">{["north","south"].map(side => {
      const area = comparison[side];
      const row = area.series.findLast(r => r.date.slice(0,7) <= day.slice(0,7) && Number.isFinite(r[field]));
      return <div key={side}>
        <strong>{side==="north"?"North":"South"}-facing</strong>
        <small>{number(area.cells,0)} cells · {number(area.cells * .09,1)} ha</small>
        {area.terrain && <small>{number(area.terrain.elevation,0)} m · {number(area.terrain.slope,1)}° mean slope</small>}
        <b>{row ? number(row[field],3)+" "+measures[field][1] : "No data"}</b>
        <small>{row && evidencePeriod(field,row.date)} · {title}</small>
        {area.pilot && <small>Recovery · {area.recoveredYear ?? "Unconfirmed"}</small>}
      </div>;
    })}</div>
    <p>NW, N, NE versus SW, S, SE. East, west and flat ground are excluded. Compare elevation and coverage as well as aspect.</p>
    {field === "rain" && <p className="eco-caution">Nearby slopes can share one rainfall cell. The native grid is about 2.5 km across.</p>}
  </div>;
}

export function Inspector(props) {
  const {panel,manifest,fire,notes,analysisNote,selectNote,terrainFilter,terrainCompare,layerId,metricRequest}=props;
  const [linked, setLinked] = useState(!metricRequest?.fireId && !terrainCompare);
  const follow = linked && !terrainCompare;
  const active = analysisNote && "note:"+analysisNote.id;
  // Use the previous chart scope until the first linked selection. Clearing
  // a site should leave an empty chart instead of requesting the whole region.
  const [fallback,setFallback] = useState(!active && !props.selection.startsWith("note:") ? props.selection : "");
  const selection = follow ? active || fallback : props.selection;
  useEffect(()=>{ if (follow && active) setFallback(""); },[follow,active]);
  function changeLink(next) {
    if (!next) props.setSelection(selection);
    if (next && !active) setFallback(selection);
    setLinked(next);
  }
  function setSelection(id) {
    if (follow && id.startsWith("note:")) selectNote(id.slice(5));
    else setLinked(false);
    if (id.startsWith("fire:")) props.selectEvent(id.slice(5), [EVENTS,DRY,"Rainfall"].includes(metric) ? metric : undefined);
    else props.setSelection(id);
  }
  const [metric,setMetric]=useState(metricRequest?.metric ?? (layerId?.startsWith("eco-rain") ? "Rainfall" : "Greenness"));
  const [config,setConfig]=useState(null);
  const [editing,setEditing]=useState(null);
  const region=manifest.regional;
  const areas=useMemo(()=>areasFor(region,notes,fire.features),[region,notes,fire.features]);
  const enabled=!!region && panel==="overview";
  const resolved=useMemo(()=>enabled && resolveComparison(config,areas),[enabled,config,areas]);
  useEffect(()=>{ if (metricRequest) setMetric(metricRequest.metric); },[metricRequest]);
  // Comparisons have their own location IDs. The toolbar never edits their groups.
  useEffect(()=>{ setConfig(null); setEditing(null); },[terrainCompare,terrainFilter,metricRequest]);
  const start = mode=>setEditing(presetConfig(mode,selection,terrainFilter,areas));
  useEffect(()=>{
    if (enabled && metricRequest?.compare) start(metricRequest.compare);
  },[metricRequest]);
  const tools=enabled && <>
    <button className="cmp-open" type="button" onClick={()=>start("slopes")}>Compare groups</button>
    <button className="cmp-open" type="button" onClick={()=>start("profile")}>Elevation profile</button>
  </>;
  function save(next) {
    if (!["Rainfall","Greenness",DRY,EVENTS].includes(metric) || (next.profile && metric===EVENTS))
      setMetric("Rainfall");
    setConfig(next);
    setEditing(null);
  }
  return <>
    {editing && <ComparisonEditor initial={editing} areas={areas} selection={selection} filter={terrainFilter} note={analysisNote}
      save={save} close={()=>setEditing(null)}/>}
    {resolved ? <ComparisonPane {...props} Chart={Chart} metric={metric} setMetric={setMetric}
      config={config} resolved={resolved} edit={()=>setEditing(config)} finish={()=>setConfig(null)}/>
      : <HistoryInspector {...props} {...{selection,setSelection,areas,metric,setMetric,tools}}
          link={!terrainCompare && <LocationLink label="chart" linked={follow} change={changeLink}/>}/>}
  </>;
}

function HistoryInspector({ panel, notes, areas, fire, selection, setSelection, link, player,
  manifest, currentDate, chooseLayer, token, prepare, terrainFilter, terrainCompare, metric, setMetric, tools }) {
  const isFire = selection.startsWith("fire:");
  const eventId = isFire ? selection.slice(5) : null;
  const feature = isFire ? fire.features.find(item => item.id === eventId)
    : notes.find(item => "note:" + item.id === selection);
  const geometry = feature?.geometry;
  const study = isFire ? manifest.eco?.fires?.[eventId] : null;
  const filtered = restricted(terrainFilter);
  const region = manifest.regional;
  const usePrepared = !!study && !filtered && !terrainCompare;
  const municipal = selection.startsWith("municipality:");
  const regional = region && !study && selection !== "legacy" && (municipal || selection === "region" || geometry);
  const input = regional ? { municipalities: municipal ? [selection.slice("municipality:".length)] : region.ids, geometry } :
    isFire ? study && {fireId:eventId} : ["region","legacy"].includes(selection) ? {whole:true} : geometry && {geometry};
  const location = input && JSON.stringify({
    ...input, ...(filtered && {terrain:terrainFilter}), ...(terrainCompare && {compare:true}),
  });
  const canCount = panel === "overview" && !!region?.rainfall?.ready;
  const events = canCount && metric === EVENTS;
  const directDaily = canCount && metric===DRY;
  const rainOnly = regional && panel==="overview" && metric==="Rainfall";
  const query = !events && !directDaily && !usePrepared && location
    ? rainOnly ? JSON.stringify({...JSON.parse(location),rainOnly:true}) : location : null;
  const {data:result,error,retry,cancel,progress}=useObservations(regional?"regional-history":"inspect",query,token,manifest);
  const data = directDaily ? {series:[]} : usePrepared ? study : result;
  const rows = data?.series ?? [];
  const comparison = data?.comparison;
  const year = (currentDate || manifest.end).slice(0, 4);
  const annual = a => a?.years?.find(item => String(item.year) === year)?.values;
  const yearData = annual(data);
  const options = useMemo(() => Object.keys(metrics).filter(name => name === "Gap sensitivity"
    ? !comparison && has(rows, "includingEstimates")
    : metrics[name].some(key => has(rows, key))), [comparison, rows]);
  const active = events || directDaily || rainOnly || options.includes(metric) ||
    (regional && metric==="Greenness" && canCount) ? metric : options[0];
  // The regional vegetation history can take a while. Daily rain has its own query.
  const menu = canCount ? [...new Set(["Greenness","Rainfall",DRY,...options])] : options;
  const choice = active || (menu.includes(metric) ? metric : "");
  const availableKeys = useMemo(() => metrics[active]?.filter(key => has(rows, key)).map(key =>
    key === "ndvi" && active === "Greenness" && isFire && has(rows, "matchedNDVI") ? "matchedNDVI" : key),
    [active, rows, isFire]);
  const field = active === "Gap sensitivity" ? "includingEstimates" : availableKeys?.[0];
  const chartRows = useMemo(() => {
    const domain = availableKeys ? historyDomain(rows, availableKeys) : [];
    if (!comparison) return domain;
    const series = side => new Map(comparison[side].series.map(r => [r.date, r[field]]));
    const n=series("north"), s=series("south");
    return domain.map(({date}) => ({date,north:n.get(date),south:s.get(date)}));
  }, [rows,comparison,field,availableKeys]);
  const view = useHistoryView(active,chartRows,comparison ? exposures : availableKeys,
    panel === "overview" ? location : null,token,manifest);
  const exportSpells = panel === "overview" && view.dry;
  function downloadHistory() {
    const subsets = comparison ? Object.entries(comparison) : [["Selected", data]];
    const contents = exportSpells ? dryCsv(view.rows,view.limit,view.cycle === "hydro")
      : subsets.flatMap(([label, subset], i) => historyCsv(subset.series).trim().split("\r\n")
        .map((row, j) => j === 0 ? (i === 0 ? "terrain_group,"+row : null) : label+","+row))
        .filter(Boolean).join("\r\n")+"\r\n";
    const file = new Blob([contents], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    const scope = comparison ? "north-south" : filtered ? "filtered" : "all";
    link.download = "andarax-" + selection.replace(/[^a-z0-9-]+/gi, "-") + "-"+scope+
      (exportSpells ? "-dry-spells.csv" : "-history.csv");
    link.href = URL.createObjectURL(file);
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }
  const pane = useRef(null);

  function jump(date) {
    const target = events || active === "Rainfall" || active === DRY ? "eco-rain" : monthlyId;
    if (date && manifest.layers.some(l => l.id === target)) chooseLayer(target, date.slice(0, 7) + (target === monthlyId ? "-15" : "-01"));
  }

  const place = areas.find(a=>a.id===selection);
  const selectors = <>
        <select aria-label="Analyze location" title={place?.label} value={selection} onChange={event=>setSelection(event.target.value)}>
          <option value="">Choose a saved location or area…</option>
          <option value="region">Entire study area</option>
          {region && <option value="legacy">Original analysis footprint</option>}
          <LocationOptions areas={areas}/>
          <optgroup label="Wildfire perimeters">{fire.features.slice().reverse().map(({ id, properties }) =>
            <option key={id} value={"fire:" + id}>{properties.start || properties.visibleFrom} · {properties.name}</option>)}</optgroup>
        </select>
        {link}
        {geometry && <button aria-label="Locate analysis area" title="Locate analysis area"
          onClick={() => player?.locateFeature({ geometry })}><Icon name="locate" /></button>}
        {(active || canCount) && <select aria-label="Chart metric" value={choice} onChange={event => setMetric(event.target.value)}>
          {!choice && <option value="" disabled>Choose analysis…</option>}
          {menu.map(name => <option key={name}>{name}</option>)}
          {canCount && <option>{EVENTS}</option>}
        </select>}
  </>;
  if (events) return <RainEventView {...{selectors, selection, location, token, jump, currentDate, place}} comparisonTools={tools}
    revision={region.rainfall.revision} />;

  return <section className="eco-inspector" ref={pane}>
    <div>
      <div className="eco-line">
        {selectors}
        {tools}
        {(rows.length > 0 || exportSpells) && <button onClick={downloadHistory} disabled={exportSpells && !view.rows.length}
          aria-label={exportSpells ? "Download dry spells as CSV" : "Download history as CSV"}
          title={exportSpells ? "Save the annual dry spells, dates, threshold and coverage." :
            "Save the full monthly history. Missing measurements remain blank."}>CSV ↓</button>}
      </div>
      {error ? <p className="eco-caution" role="alert">{error} <button onClick={retry}>Retry</button></p>
        : !selection || (!input && !isFire) ? <p className="eco-empty">Choose the entire study area, a saved probe, a region or a fire. Use Inspect on the map for a temporary reading.</p>
        : isFire && !study && !regional ? <p>Fire history is unavailable. <button onClick={() => prepare("dynamics")}>Prepare histories</button></p>
        : !data ? <div className="history-tools">
          <AnalysisProgress progress={progress} label={rainOnly ? "Reading regional rainfall" : "Reading observations"} cancel={cancel}/>
          {canCount && <button className="event-shortcut" type="button" onClick={()=>setMetric(EVENTS)}>Rainfall events</button>}
        </div>
        : data.cells === 0 ? <p>No cells match these terrain filters. Widen the ranges or reset the filters.</p>
        : panel === "indicators" ? <>
          {isFire && !yearData ? <p>Choose Overview for fire history. Area indicators are available for saved probes and regions.</p>
            : yearData ? <div className="eco-values">{Object.entries(yearData).map(([id, value]) => {
              const item = manifest.layers.find(l => l.id === id);
              return <button key={id} disabled={!item} onClick={() => chooseLayer(id, year + "-12-31")}>
                <span>{item?.title || id}</span><b>{comparison ?
                  "N "+number(annual(comparison.north)?.[id],3)+" · S "+number(annual(comparison.south)?.[id],3) : number(value, 3)}</b></button>;
            })}</div> : <p>No annual observations in {year}. Try a completed year with broader coverage.</p>}
          {yearData && <ReadingGuide title="annual indicators" sections={[
            ["Compare like values","Each tile summarises one indicator for the selected location and year. N and S separate north-facing and south-facing terrain. A dash means insufficient evidence."],
            ["What to check","High fluctuation means a large swing within the year. Low fluctuation can mean either green or bare year-round. Check the annual level and summer value together. Select a tile for its own map key and explanation."],
          ]}/>}
        </> : directDaily || availableKeys?.length ? <>
          <HistoryControls view={view} select={setMetric} events={canCount} />
          {view.error ? <p role="alert" className="eco-caution">{view.error} <button onClick={view.retry}>Retry</button></p>
            : view.loading ? <AnalysisProgress progress={view.progress} label="Reading saved daily rainfall" cancel={view.cancel}/> : <>
              <Chart key={active + view.cycle} metric={active} view={view} comparing={directDaily && terrainCompare ? "rain" : comparison && field}
                day={currentDate} ignition={study?.start} jump={jump} place={place} />
              <small>{active === "Recovery" ? "Dashed line at 90%. The fire month is excluded. " : ""}
                {view.dry ? "Daily area mean · Select a bar for the start month. Dashed bars are partial and excluded from trends."
                  : !view.monthly ? "Only complete periods are included. Select a year to open its final month."
                  : "Select a month or use the arrow keys and Enter. Gaps indicate missing evidence."}</small>
            </>}
        </> : <p>No supported {active==="Greenness"?"greenness ":""}observations for this selection.
          {active==="Greenness" && canCount && <> Choose a covered location or <button type="button" onClick={()=>setMetric("Rainfall")}>Show rainfall</button></>}
        </p>}
    </div>
    {data && <div>
      {regional && !directDaily && <>
        <strong>{place?.label ?? "Selected area"} · {number(data.rainCoverage, 1)}% rainfall coverage</strong>
        {(filtered || terrainCompare) && <p>Nearby slopes can share the same 2.5 km rainfall estimate.</p>}
        {!!data.rainMissing?.length && <p className="eco-caution">Rainfall missing for {data.rainMissing.length} municipalities.</p>}
        {!!data.missing?.length && <p className="eco-caution">Combined NDVI pending · {data.missing.length} municipalities still need maps.</p>}
        {!rainOnly && !data.missing?.length && <p>Combined NDVI uses months prepared across the whole selection. Coverage counts calibrated observations.</p>}
        {selection === "region" && <details>
          <summary>Compare municipalities · {month(currentDate || manifest.end)}</summary>
          <div className="regional-list">{region.municipalities.map(m => {
            const row = data.municipalities?.[m.id]?.find(r => r.date.slice(0,7) === (currentDate || manifest.end).slice(0,7));
            return <button key={m.id} onClick={() => setSelection("municipality:" + m.id)}>
              <span>{m.name}</span><span>{number(row?.rain, 1)} mm{!rainOnly && " · "+number(row?.ndvi, 3)+" NDVI"}</span>
            </button>;
          })}</div>
        </details>}
      </>}
      {panel === "overview" && <TrendSummary view={view} />}
      {directDaily ? <small>Daily rainfall is averaged over each selection before measuring dry spells.</small>
        : comparison ? <TerrainSummary comparison={comparison} field={field} day={currentDate || manifest.end} />
        : <Summary study={data} day={currentDate || manifest.end} rows={rows} isFire={!!study} rainOnly={rainOnly} />}
    </div>}
  </section>;
}
