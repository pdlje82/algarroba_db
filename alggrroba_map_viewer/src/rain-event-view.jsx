import React, { useEffect, useMemo, useRef, useState } from "react";
import { number } from "./eco.js";
import { analysisRequest, AnalysisProgress } from "./analysis-progress.jsx";
import { shortDate } from "./history-view.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { cycles, monthLabel, monthNames, orderedMonths } from "./rain-choices.js";
import { Years } from "./rain-selector.jsx";
import { EventCharts } from "./rain-event-charts.jsx";
import { ReadingGuide } from "./reading-guide.jsx";
import { alignEventGroups, compareEvents, defaultPair, defaultRules, eventCsv, eventPresets,
  groupSummary, measureHints, measures, track } from "./rain-event-stats.js";
import "./rain-event-view.css";

const same = (a,b) => a.join() === b.join();
const cycleFor = months => Object.keys(cycles).find(id => same(months,cycles[id][1])) || "custom";
const signed = (v, digits) => Math.abs(v) < .5 * 10 ** -digits ? "0" : (v > 0 ? "+" : "") + number(v,digits);
const empty = [];
const slopeLabels = {north:"A · North-facing",south:"B · South-facing"};
const eventViews = {
  charts: {
    label: "Paired charts",
    hint: "Compare two measures for the same years. Choose them below the charts and hover over a year to read both. A wet spell is a stretch of rainy days grouped by your event rules. Solid lines show moving averages and dashed lines show trends. When comparing groups, A and B have their own colours.",
  },
  frequency: {
    label: "Heatmap · frequency",
    hint: "How often did wet spells of each size occur? Each column covers the selected months of one year. Imagine a summer with four 5 mm spells and one 30 mm spell. The 5–<10 mm row shows 4 and the 20–<50 mm row shows 1. Counts across an area are local averages, so they can include fractions.",
  },
  volume: {
    label: "Heatmap · rain share",
    hint: "How much of the rain came from wet spells of each size? Each column covers the selected months of one year. Imagine a summer with four 5 mm spells and one 30 mm spell. The 20–<50 mm row shows 60% because that one spell supplied 30 of the summer’s 50 mm. Brighter cells mean a larger share.",
  },
};

function useEvents(location, rules, token, revision) {
  const [record, setRecord] = useState(null);
  const request = useRef(null);
  const [attempt, retry] = useState(0);
  const query = location && JSON.stringify({ ...JSON.parse(location), settings:rules });
  const key = JSON.stringify([revision,query,attempt]);
  useEffect(() => {
    if (!token || !query) return;
    const controller = new AbortController();
    request.current = controller;
    const timer = setTimeout(async () => {
      if (controller.signal.aborted) return;
      try {
        const body = JSON.parse(query);
        const data = await analysisRequest(body.groups ? "terrain-analysis" : "rain-events",
          body.groups ? {...body,kind:"events"} : body, token, controller.signal, progress=>{
            if (!controller.signal.aborted) setRecord({key,progress});
          });
        if (!controller.signal.aborted) setRecord({key,data});
      } catch (e) {
        if (!controller.signal.aborted) setRecord({key,error:e.message === "Unknown import endpoint."
          ? "Run the viewer launcher again to load the updated rainfall tools. Keep the current window open during downloads."
          : e.message});
      }
    },180);
    return () => { clearTimeout(timer); controller.abort(); };
  },[key,query,token]);
  function cancel() {
    request.current?.abort();
    setRecord({key,error:"Rainfall calculation cancelled."});
  }
  return { ...(record?.key === key ? record : {}), retry:() => retry(n=>n+1), cancel };
}

function Rules({rules, custom, apply, close}) {
  const [draft,setDraft] = useState(rules);
  const [first,setFirst] = useState(rules.months[0]);
  const [editing,setEditing] = useState(custom || cycleFor(rules.months) === "custom");
  const field = (name,label,values,unit) => <label>{label}
    <select value={draft[name]} aria-label={label} onChange={e=>setDraft({...draft,[name]:+e.target.value})}>
      {values.map(n=><option key={n} value={n}>{n ? n+" "+unit : "All"}</option>)}
    </select>
  </label>;
  return <form className="event-rules" onSubmit={e=>{ e.preventDefault(); if(draft.months.length) apply(draft); }}>
    <div className="event-rule-grid">
      {field("wet","Wet day from",[.1,1,2,5,10],"mm")}
      {field("minimum","Spell total from",[0,1,5,10,20,50,100],"mm")}
      {field("separation","Dry days to split",[1,2,3,4,5,7,10,14],"")}
      {field("heavy","Heavy spell from",[5,10,20,50,100],"mm")}
    </div>
    <p>Group wet days first, then filter by total. Short dry breaks add no rain.
      {draft.minimum >= draft.heavy && " Every included spell will count as heavy."}</p>
    <button type="button" onClick={()=>setEditing(!editing)} aria-expanded={editing}>
      {editing ? "Hide months" : "Choose months"} · {monthLabel(draft.months) || "None"}</button>
    {editing && <>
      <label>Start cycle in
        <select aria-label="First month of cycle" value={first} onChange={e=>{
          setFirst(+e.target.value);
          setDraft({...draft,months:orderedMonths(draft.months,+e.target.value)});
        }}>{monthNames.map((name,i)=><option key={name} value={i+1}>{name}</option>)}</select>
      </label>
      <div className="event-months">
        {orderedMonths(cycles.annual[1],first).map(m=>{
          const on=draft.months.includes(m);
          return <button type="button" key={m} aria-pressed={on}
            onClick={()=>setDraft({...draft,months:on ? draft.months.filter(v=>v!==m) : orderedMonths([...draft.months,m],first)})}>
            {monthNames[m-1]}</button>;
        })}
      </div>
      <small>Spells stop at unselected months. The last selected month names the year.</small>
    </>}
    <div className="event-actions">
      <button type="submit" className="eco-primary" disabled={!draft.months.length}>Apply</button>
      <button type="button" onClick={close}>Cancel</button>
      <button type="button" onClick={()=>{setDraft(defaultRules);setFirst(6);}}>Reset to summer defaults</button>
    </div>
  </form>;
}

function Comparison({rows, years, hints, pair, manual, setManual}) {
  const options = eventPresets(years);
  const custom = manual?.title === "custom" && [...manual.periodA,...manual.periodB].every(y=>years.includes(y));
  const periods = custom ? manual : options.find(option=>option.title===manual?.title) || options[0];
  if (!periods) return <p>Comparisons need two complete periods.</p>;
  const result = compareEvents(rows,periods);
  const {periodA:a,periodB:b} = periods;
  return <section className="event-comparison" aria-label="Event period comparison">
    <div className="event-tools">
      <strong>Compare periods</strong>
      <select aria-label="Compare event periods" value={periods.title}
        onChange={e=>setManual(options.find(p=>p.title===e.target.value) || {...periods,title:"custom"})}>
        {options.map(p=><option key={p.title}>{p.title}</option>)}
        <option value="custom">Custom years</option>
      </select>
    </div>
    {manual && manual.title !== periods.title && <small className="eco-caution">
      The chosen years are unavailable for this season. Showing {periods.title.toLowerCase()}.
    </small>}
    {custom && <>
      <Years title="Earlier" years={years} value={a} change={periodA=>setManual({...manual,periodA})} />
      <Years title="Later" years={years} value={b} change={periodB=>setManual({...manual,periodB})} />
    </>}
    {result.error ? <p className="eco-caution" role="alert">{result.error}</p> : <>
      <table>
        <thead><tr><th>Measure</th><th>{a.join("–")}</th><th>{b.join("–")}</th><th>Change</th></tr></thead>
        <tbody>
          {result.items.map(({key,earlier,later,delta})=>{
            const [label,unit,digits] = measures[key];
            return <tr key={key} data-track={pair.indexOf(key)}>
              <LayerHint as="th" scope="row" className="event-measure" label={label} hint={hints[key]}>
                {label}{unit==="spells" ? "" : " · "+unit}
              </LayerHint>
              <td>{number(earlier,digits)}</td><td>{number(later,digits)}</td>
              <td>{delta === null ? "—" : signed(delta,digits)}</td>
            </tr>;
          })}
        </tbody>
      </table>
      <small>Change is later minus earlier. Shares change in percentage points.
        Hover over a measure to see how it is calculated.</small>
      {result.without !== null && <details>
        <summary>Influence of the wettest year · {result.wettest.year}</summary>
        <p>Without {result.wettest.year}, the later period would average {number(result.without)} mm per spell.
          The comparison above includes that year.</p>
      </details>}
    </>}
  </section>;
}

function GroupSummary({groups,range,hints,pair,setSpan}) {
  const {items,count} = groupSummary(groups,range);
  const [from,to] = range;
  return <section className="event-comparison event-groups" aria-label="Compare event groups">
    <Years title="Period" years={groups.common} value={range} change={setSpan}/>
    {from > to ? <small role="alert" className="eco-caution">Choose the earlier year first.</small> : <>
      <table>
        <thead><tr><th>Measure</th><th className="event-group-a">A</th><th className="event-group-b">B</th><th>B − A</th></tr></thead>
        <tbody>
          {items.map(({key,first,second,difference})=>{
            const [label,unit,digits] = measures[key];
            return <tr key={key} data-track={pair.indexOf(key)}>
              <LayerHint as="th" scope="row" className="event-measure" label={label} hint={hints[key]}>
                {label}{unit==="spells" ? "" : " · "+unit}
              </LayerHint>
              <td>{number(first,digits)}</td><td>{number(second,digits)}</td>
              <td>{difference === null ? "—" : signed(difference,digits)}</td>
            </tr>;
          })}
        </tbody>
      </table>
      <small>{count} of {to-from+1} years complete in both groups. Shares differ in percentage points.
        Choose a single group to compare periods.</small>
    </>}
  </section>;
}

function TrendDetails({tracks,hints,other}) {
  return <section className="event-trends">
    <strong>Trend per decade · 95% interval</strong>
    {tracks.map(({label,key,fit,unit},i)=><div key={key}>
      <LayerHint as="span" className="event-measure" hint={hints[key]} indicator={false}>{label}</LayerHint>
      {(other ? [fit,other[i].fit] : [fit]).map((line,j)=>
        <div key={j} className={other ? j ? "event-group-b" : "event-group-a" : undefined}>
          {other && (j ? "B · " : "A · ")}
          {!line ? "Needs 10 measured years" :
            <><b>{signed(10*line.slope,2)} {unit==="%" ? "percentage points" : unit}</b> · {line.count} years
              <small>{signed(10*line.lower,2)} to {signed(10*line.upper,2)}
                {line.lower<=0 && line.upper>=0 && " · direction uncertain"}</small></>}
        </div>)}
    </div>)}
    <small>Median pairwise slope of yearly values. The interval assumes independent years. Undefined measurements are omitted.</small>
  </section>;
}

function Method({rules, group, filtered, both}) {
  return <details className="event-method">
    <summary>How the viewer counts rain</summary>
    <p>Each local wet day has at least {rules.wet} mm. A break of {rules.separation} or more dry days separates spells.
      Only wet days contribute to spell depth. The viewer clips spells at period boundaries and skipped months.</p>
    <p>The viewer counts spells in each rainfall cell before averaging by area{filtered ? " using selected 30 m terrain cells" : ""}.
      For example, two spells on half the land and one on the rest give 1.5 spells.
      {!both && group.cells===1 ? " This selection uses one rainfall cell." : " Neighbouring slopes can share the same rainfall cell."}
      The separate Dry spells chart uses the daily area mean.</p>
    <p>Wet days and longest dry run use only the daily threshold. Gaps count days between qualifying spells
      within each continuous period, including any smaller showers. All rainfall includes every day.</p>
    <p>No qualifying spell measures the area without a spell, averaged across years. At a probe it gives the percentage of years
      with none. Rain per spell, time between spells and heavy rain share pool the qualifying events, intervals and amounts.</p>
    <p>No events means zero frequency and undefined depth. Slashes mark unavailable values. Missing days exclude the period.
      Solid lines use the selected number of years ending at each bar. Trends use the individual yearly values.
      A daily grid cannot resolve separate storms within a day, peak intensity or soil moisture.</p>
  </details>;
}

export function RainEventView({selectors, selection, location, token, revision, currentDate, jump,
  groupLabels, groupDescriptions, comparisonTools, place}) {
  const [rules,setRules] = useState(defaultRules);
  const hints = useMemo(()=>measureHints(rules),[rules]);
  const [editing,setEditing] = useState("");
  const [mode,setMode] = useState("charts");
  const [pair,setPair] = useState(defaultPair);
  const [smooth,setSmooth] = useState(10);
  const [trend,setTrend] = useState(true);
  const [span,setSpan] = useState(null);
  const [manual,setManual] = useState(null);
  const [exposure,setExposure] = useState("both");
  const {data,error,retry,progress,cancel} = useEvents(location, rules, token, revision);
  const labels = groupLabels || slopeLabels;
  const both = !!data?.series.north && exposure==="both";
  const paired = useMemo(()=>both ? alignEventGroups(data.series.north.rows,data.series.south.rows) : null,[data,both]);
  const group = data?.series.selected || data?.series[both ? "north" : exposure];
  const rows = paired?.left ?? group?.rows ?? empty;
  const years = useMemo(()=>paired?.common ?? rows.filter(r=>!r.partial).map(r=>r.year),[rows,paired]);
  const range = span?.every(y=>years.includes(y)) ? span : [years[0],years.at(-1)];
  const tracks = useMemo(()=>pair.map(key=>track(rows,key,smooth,trend ? range : null)),
    [pair,rows,smooth,trend,range[0],range[1]]);
  const other = useMemo(()=>paired && pair.map(key=>track(paired.right,key,smooth,trend ? range : null)),
    [pair,paired,smooth,trend,range[0],range[1]]);
  const cycle = cycleFor(rules.months);
  const monthEnd = rules.months.at(-1);
  const currentYear = currentDate ? +currentDate.slice(0,4) + Number(+currentDate.slice(5,7)>=rules.months[0] && rules.months[0]>monthEnd) : null;
  function download() {
    const link=document.createElement("a");
    const csv=eventCsv(data,rules,groupLabels,groupDescriptions,location && JSON.parse(location).matchElevation);
    link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
    link.download="rain-events-"+selection.replace(/[^a-z0-9-]+/gi,"-")+"-"+cycle+".csv";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
  return <section className="eco-inspector rain-event-view">
    <div>
      <div className="eco-line">{selectors}
        <button type="button" aria-label="Download rainfall events as CSV" disabled={!data} onClick={download}>CSV ↓</button>
      </div>
      {comparisonTools}
      <div className="event-tools">
        <select aria-label="Event season" value={editing==="months" ? "custom" : cycle} onChange={e=>{
          if(e.target.value==="custom") return setEditing("months");
          setEditing(""); setRules({...rules,months:cycles[e.target.value][1]});
        }}>
          {Object.entries(cycles).map(([id,[label,months]])=><option key={id} value={id}>{label} · {monthLabel(months)}</option>)}
          <option value="custom">Custom months</option>
        </select>
        <LayerHint as="span" className="event-view-choice" {...eventViews[mode]}>
          <select aria-label="Event view" aria-description={eventViews[mode].hint} value={mode} onChange={e=>setMode(e.target.value)}>
            {Object.entries(eventViews).map(([id,view])=><option key={id} value={id}>{view.label}</option>)}
          </select>
        </LayerHint>
        {mode==="charts" && <>
          <select aria-label="Event moving average" value={smooth} onChange={e=>setSmooth(+e.target.value)}>
            <option value={0}>No smoothing</option>
            {[5,10,30].map(n=><option key={n} value={n}>{n}-year mean</option>)}
          </select>
          <label><input type="checkbox" checked={trend} onChange={e=>setTrend(e.target.checked)}/> Trend</label>
        </>}
        {data?.series.north && <select aria-label={groupLabels ? "Group for rainfall events" : "Slope for rainfall events"}
          title={labels[exposure]}
          value={exposure} onChange={e=>setExposure(e.target.value)} className="event-exposure">
          <option value="both">Both groups</option>
          <option value="north">{labels.north}</option><option value="south">{labels.south}</option>
        </select>}
        <button type="button" aria-expanded={!!editing} onClick={()=>setEditing(editing ? "" : "rules")}>Event rules</button>
      </div>
      {editing && <Rules rules={rules} custom={editing==="months"} key={editing} close={()=>setEditing("")}
        apply={next=>{setRules(next);setEditing("");}} />}
      <small className="event-definition">{monthLabel(rules.months)} · Wet ≥ {rules.wet} mm/day · {rules.minimum ? "Spell ≥ "+rules.minimum+" mm" : "All spells"} ·
        Split after {rules.separation} dry {rules.separation===1 ? "day" : "days"}</small>
      {!location ? <p>Choose an area, a saved probe or a wildfire.</p> :
        error ? <p className="eco-caution" role="alert">{error} <button type="button" onClick={retry}>Retry</button></p> :
        !data ? <AnalysisProgress progress={progress} label="Counting local wet spells from saved daily maps" cancel={cancel}/> :
        !rows.length ? <p>No complete periods for this selection. Check the slope and months.</p> : <>
          {(place?.kind || both || groupLabels) && <div className="event-group-key">
            {place?.kind && <b title={place.label}>{place.short}</b>}
            {data.series.north && (both || exposure==="north") && <span className="event-group-a">{labels.north}</span>}
            {data.series.south && (both || exposure==="south") && <span className="event-group-b">{labels.south}</span>}
            {both && mode==="charts" && !!smooth && <small>Solid · {smooth}-year mean</small>}
            {both && mode==="charts" && trend && <small>Dashed · trend</small>}
          </div>}
          <EventCharts rows={rows} tracks={tracks} hints={hints} mode={mode} windowYears={smooth} jump={jump} currentYear={currentYear}
            second={paired?.right} other={other} labels={labels}/>
          {mode==="charts" ? <div className="event-tools">
            {["Upper","Lower"].map((position,i)=><LayerHint as="label" key={position} hint={hints[pair[i]]} indicator={false}>{position}
              <select aria-label={position+" event metric"} aria-description={hints[pair[i]]} value={pair[i]} onChange={e=>{
                const next=e.target.value;
                setPair(pair[1-i] === next ? [...pair].reverse() : pair.map((m,j)=>j===i ? next : m));
              }}>
                {Object.entries(measures).map(([key,[label]])=><option key={key} value={key}>{label}</option>)}
              </select>
            </LayerHint>)}
          </div> : <small>{mode==="volume" ? "Each share uses all rain in the selected months. Rain excluded by the event rules can leave a column below 100%." : "Brighter cells mean more wet spells in that size range."} </small>}
          <small>Select a year to open the final month on the rainfall map.</small>
          <ReadingGuide title={eventViews[mode].label} sections={[
            ["Reading the chart",eventViews[mode].hint],
            ...(mode==="charts" ? pair.map(key=>[measures[key][0],hints[key]]) :
              [["Compare the two heatmaps","One large spell can supply most of the rain while small spells occur more often. Compare the same row and year in both views. Slashes mark unavailable values."]]),
          ]}/>
        </>}
    </div>
    <div>
      {group && <>
        {both && <div className="event-group-data">
          {["north","south"].map(side=>{
            const area=data.series[side];
            return <div key={side} className={side==="north" ? "event-group-a" : "event-group-b"}>
              {labels[side]} · {area.cells} {area.cells===1 ? "cell" : "cells"} · {number(area.coverage,1)}% coverage
            </div>;
          })}
          {Number.isFinite(data.overlap) && <LayerHint as="span" label="Rainfall overlap"
            hint="The overlap compares each rainfall cell’s weight in the two groups. Identical weights yield identical rainfall series. Nearby terrain cells can share one rainfall estimate.">
            {number(data.overlap,1)}% rainfall weight overlap
          </LayerHint>}
          {!years.length && <p className="eco-caution">No years are complete for both groups. Check each group’s coverage or widen its filters.</p>}
        </div>}
        <small>CSIC PTI-grid{!both && <> · {group.cells} {group.cells===1 ? "cell" : "cells"} · {number(group.coverage,1)}% coverage</>}
          <br/>Daily data from {shortDate(data.start)} to {shortDate(data.end)}</small>
        {years.length>0 && <>
          {both ? <GroupSummary groups={paired} {...{range,hints,pair,setSpan}}/> :
            <Comparison {...{rows,years,pair,hints,manual,setManual}} />}
          {trend && mode==="charts" && (!both || range[0]<=range[1]) && <>
            {range[1]-range[0]<9 ? <p role="alert" className="eco-caution">Choose at least ten years, starting with the earlier year.</p>
              : <TrendDetails tracks={tracks} hints={hints} other={other}/>}
            {!both && years.length>=10 && <div className="event-tools">
              <Years title="Trend" years={years} value={range} change={setSpan}/>
              <button type="button" onClick={()=>setSpan(null)}>All</button>
            </div>}
          </>}
        </>}
        <Method rules={rules} group={group} both={both} filtered={!!data.series.north || !!location && !!JSON.parse(location).terrain}/>
      </>}
    </div>
  </section>;
}
