import React, { useEffect, useMemo, useState } from "react";
import { api, number } from "./eco.js";
import { shortDate } from "./history-view.jsx";
import { LayerHint } from "./layer-hint.jsx";
import { cycles, monthLabel, monthNames, orderedMonths } from "./rain-choices.js";
import { Years } from "./rain-selector.jsx";
import { EventCharts } from "./rain-event-charts.jsx";
import { compareEvents, defaultPair, defaultRules, eventCsv, eventPresets, measureHints, measures, track } from "./rain-event-stats.js";
import "./rain-event-view.css";

const same = (a,b) => a.join() === b.join();
const cycleFor = months => Object.keys(cycles).find(id => same(months,cycles[id][1])) || "custom";
const signed = (v, digits) => Math.abs(v) < .5 * 10 ** -digits ? "0" : (v > 0 ? "+" : "") + number(v,digits);
const empty = [];
const eventViews = {
  charts: {
    label: "Paired charts",
    hint: "Compare two measures for the same years. Choose them below the charts and hover over a year to read both. A wet spell is a stretch of rainy days grouped by your event rules. Gold shows the moving average and the dashed line shows the trend when enabled.",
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
  const [attempt, retry] = useState(0);
  const query = location && JSON.stringify({ ...JSON.parse(location), settings:rules });
  const key = JSON.stringify([revision,query,attempt]);
  useEffect(() => {
    if (!token || !query) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const data = await api("rain-events", JSON.parse(query), token, controller.signal);
        if (!controller.signal.aborted) setRecord({key,data});
      } catch (e) {
        if (!controller.signal.aborted) setRecord({key,error:e.message === "Unknown import endpoint."
          ? "This viewer was started before rainfall events were added. Open the viewer launcher again. Keep the current window open during downloads."
          : e.message});
      }
    },180);
    return () => { clearTimeout(timer); controller.abort(); };
  },[key,query,token]);
  return { ...(record?.key === key ? record : {}), retry:() => retry(n=>n+1) };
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

function TrendDetails({tracks,hints}) {
  return <section className="event-trends">
    <strong>Trend per decade · 95% interval</strong>
    {tracks.map(({label,key,fit,unit})=><div key={key}>
      <LayerHint as="span" className="event-measure" hint={hints[key]} indicator={false}>{label}</LayerHint> · {!fit ? "Needs 10 measured years" :
        <><b>{signed(10*fit.slope,2)} {unit==="%" ? "percentage points" : unit}</b> · {fit.count} years
          <small>{signed(10*fit.lower,2)} to {signed(10*fit.upper,2)}
            {fit.lower<=0 && fit.upper>=0 && " · direction uncertain"}</small></>}
    </div>)}
    <small>Median pairwise slope of yearly values. The interval assumes independent years. Undefined measurements are omitted.</small>
  </section>;
}

function Method({rules, group, filtered}) {
  return <details className="event-method">
    <summary>How the viewer counts rain</summary>
    <p>Each local wet day has at least {rules.wet} mm. A break of {rules.separation} or more dry days separates spells.
      Only wet days contribute to spell depth. The viewer clips spells at period boundaries and skipped months.</p>
    <p>The viewer counts spells in each rainfall cell before averaging by area{filtered ? " using selected 30 m terrain cells" : ""}.
      For example, two spells on half the land and one on the rest give 1.5 spells.
      {group.cells===1 ? " This selection uses one rainfall cell." : " Neighbouring slopes can share the same rainfall cell."}
      The separate Dry spells chart uses the daily area mean.</p>
    <p>Wet days and longest dry run use only the daily threshold. Gaps count days between qualifying spells
      within each continuous period, including any smaller showers. All rainfall includes every day.</p>
    <p>No qualifying spell measures the area without a spell, averaged across years. At a marker it gives the percentage of years
      with none. Rain per spell, time between spells and heavy rain share pool the qualifying events, intervals and amounts.</p>
    <p>No events means zero frequency and undefined depth. Slashes mark unavailable values. Missing days exclude the period.
      Gold lines use the selected number of years ending at each bar. Trends use the individual yearly values.
      A daily grid cannot resolve separate storms within a day, peak intensity or soil moisture.</p>
  </details>;
}

export function RainEventView({selectors, selection, location, token, revision, currentDate, jump}) {
  const [rules,setRules] = useState(defaultRules);
  const hints = useMemo(()=>measureHints(rules),[rules]);
  const [editing,setEditing] = useState("");
  const [mode,setMode] = useState("charts");
  const [pair,setPair] = useState(defaultPair);
  const [smooth,setSmooth] = useState(10);
  const [trend,setTrend] = useState(true);
  const [span,setSpan] = useState(null);
  const [manual,setManual] = useState(null);
  const [exposure,setExposure] = useState("north");
  const {data,error,retry} = useEvents(location, rules, token, revision);
  const group = data?.series.selected || data?.series[exposure];
  const rows = group?.rows || empty;
  const years = useMemo(()=>rows.filter(r=>!r.partial).map(r=>r.year),[rows]);
  const range = span?.every(y=>years.includes(y)) ? span : [years[0],years.at(-1)];
  const tracks = useMemo(()=>pair.map(key=>track(rows,key,smooth,trend ? range : null)),
    [pair,rows,smooth,trend,range[0],range[1]]);
  const cycle = cycleFor(rules.months);
  const monthEnd = rules.months.at(-1);
  const currentYear = currentDate ? +currentDate.slice(0,4) + Number(+currentDate.slice(5,7)>=rules.months[0] && rules.months[0]>monthEnd) : null;
  function download() {
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([eventCsv(data,rules)],{type:"text/csv;charset=utf-8"}));
    link.download="rain-events-"+selection.replace(/[^a-z0-9-]+/gi,"-")+"-"+cycle+".csv";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
  return <section className="eco-inspector rain-event-view">
    <div>
      <div className="eco-line">{selectors}
        <button type="button" aria-label="Download rainfall events as CSV" disabled={!data} onClick={download}>CSV ↓</button>
      </div>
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
        {data?.series.north && <select aria-label="Slope for rainfall events" value={exposure} onChange={e=>setExposure(e.target.value)}>
          <option value="north">North-facing</option><option value="south">South-facing</option>
        </select>}
        <button type="button" aria-expanded={!!editing} onClick={()=>setEditing(editing ? "" : "rules")}>Event rules</button>
      </div>
      {editing && <Rules rules={rules} custom={editing==="months"} key={editing} close={()=>setEditing("")}
        apply={next=>{setRules(next);setEditing("");}} />}
      <small className="event-definition">{monthLabel(rules.months)} · Wet ≥ {rules.wet} mm/day · {rules.minimum ? "Spell ≥ "+rules.minimum+" mm" : "All spells"} ·
        Split after {rules.separation} dry {rules.separation===1 ? "day" : "days"}</small>
      {!location ? <p>Choose an area, a saved marker or a wildfire.</p> :
        error ? <p className="eco-caution" role="alert">{error} <button type="button" onClick={retry}>Retry</button></p> :
        !data ? <p role="status">Counting local wet spells from saved daily maps…</p> :
        !rows.length ? <p>No complete periods for this selection. Check the slope and months.</p> : <>
          <EventCharts rows={rows} tracks={tracks} hints={hints} mode={mode} windowYears={smooth} jump={jump} currentYear={currentYear} />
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
        </>}
    </div>
    <div>
      {group && <>
        <small>CSIC PTI-grid · {group.cells} {group.cells===1 ? "cell" : "cells"} · {number(group.coverage,1)}% coverage
          <br/>Daily data from {shortDate(data.start)} to {shortDate(data.end)}</small>
        {years.length>0 && <>
          <Comparison {...{rows,years,pair,hints,manual,setManual}} />
          {trend && mode==="charts" && <>
            {range[1]-range[0]<9 ? <p role="alert" className="eco-caution">Choose at least ten years, starting with the earlier year.</p>
              : <TrendDetails tracks={tracks} hints={hints}/>}
            {years.length>=10 && <div className="event-tools">
              <Years title="Trend" years={years} value={range} change={setSpan}/>
              <button type="button" onClick={()=>setSpan(null)}>All</button>
            </div>}
          </>}
        </>}
        <Method rules={rules} group={group} filtered={!!location && !!JSON.parse(location).terrain}/>
      </>}
    </div>
  </section>;
}
