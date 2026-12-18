import React, { useMemo, useState } from "react";
import { AnalysisProgress } from "./analysis-progress.jsx";
import { useObservations } from "./use-observations.js";
import { DRY, HistoryControls, TrendSummary, useHistoryView } from "./history-view.jsx";
import { EVENTS } from "./rain-event-stats.js";
import { RainEventView } from "./rain-event-view.jsx";
import { GroupSummary } from "./comparison-editor.jsx";
import { ElevationProfile } from "./elevation-profile.jsx";
import { presets, sides, sideColors, pairedMonths, csvText, downloadCsv } from "./comparison.js";
import { monthlyId, number } from "./eco.js";
import { dryCsv } from "./dry-spells.js";

function Evidence({data,resolved,subtitle}) {
  if (!data) return null;
  return <aside className="cmp-evidence" aria-label="Group coverage">
    <strong>{subtitle || "Terrain and coverage"}</strong>
    {Object.entries(data.comparison).map(([key,g],i)=><div key={key}>
      <b style={{color:sideColors[i]}}>{resolved.labels[key]}</b>
      {g.cells ? <>
        <span>{number(g.terrain.elevation,0)} m mean elevation · {number(g.terrain.slope,1)}° mean slope</span>
        <span>{number(g.cells,0)} terrain {g.cells===1 ? "cell" : "cells"}{resolved.request.matchElevation &&
          " equivalent · "+number(g.matchedShare,1)+"% retained"}</span>
        {g.rainCells!=null ? <span>{number(g.rainCells,0)} rain {g.rainCells===1 ? "cell" : "cells"} · {resolved.locations[key].kind==="Probe"
          ? (g.rainCells ? "Value at probe" : "No rainfall coverage")
          : "Area average · "+number(g.rainCoverage,1)+"% area covered"}</span>
          : <span>{number(g.series.filter(s=>s.ndvi!=null).length,0)} months with observations</span>}
      </> : <span>{g.rawCells ? "No shared elevation" : "No selected terrain"}</span>}
    </div>)}
    {Number.isFinite(data.overlap) && <p className={data.overlap>=75?"eco-caution":""}>
      <b>{number(data.overlap,1)}% rainfall weight overlap</b><br/>
      Terrain uses 30 m cells. Rainfall uses roughly 2.5 km cells. At 100% overlap both groups use the same rain estimates with the same weights.
    </p>}
    {!Number.isFinite(data.overlap) && data.comparison.north.rainCells!=null &&
      <small>Each rainfall cell can cover many 30 m terrain cells. The elevation profile describes the gridded estimates.</small>}
    {data.comparison.north.rainCells==null && <p>Monthly NDVI uses calibrated observations. The observed area can change each month. Include estimates to check how gap filling affects the result.</p>}
  </aside>;
}

function Status({state}) {
  if (state.error) return <p role="alert" className="eco-caution">{state.error} <button type="button" onClick={state.retry}>Retry</button></p>;
  return <AnalysisProgress label="Preparing terrain comparison" progress={state.progress} cancel={state.cancel}/>;
}

function PairedHistory({Chart,metric,setMetric,resolved,token,manifest,kind,estimated,header,jump,currentDate}) {
  const dry=kind==="dry";
  const request = resolved.request;
  const state=useObservations("terrain-analysis",dry ? null : JSON.stringify({...request,kind}),token,manifest);
  const field=kind==="ndvi" && estimated ? "includingEstimates" : kind;
  const months=useMemo(()=>pairedMonths(state.data?.comparison,field),[state.data,field]);
  const view=useHistoryView(metric,months,sides,JSON.stringify(request),token,manifest);
  const data=dry ? view.daily : state.data;
  function download() {
    const labels=sides.map(k=>csvText(resolved.descriptions[k]));
    const lines=dry ? dryCsv(view.rows,view.limit,view.cycle==="hydro")
      .replace(/^(north|south),/gm,(_,k)=>labels[sides.indexOf(k)]+",")
      : [["date",...labels,"B_minus_A"].join(","),...view.rows.map(r=>
        [r.date,r.north,r.south,Number.isFinite(r.north)&&Number.isFinite(r.south)?r.south-r.north:null].join(","))].join("\r\n");
    downloadCsv("comparison-"+field+"-"+view.cycle+(request.matchElevation?"-matched":""),lines);
  }
  return <section className="eco-inspector cmp-pane">
    <div>{header(view.rows.length>0 && download)}
      {!data ? <Status state={dry ? view : state}/> : <>
        <HistoryControls view={view} select={setMetric} events/>
        <Chart key={metric+view.cycle} metric={metric} view={view} day={currentDate} jump={jump}
          comparing={kind==="ndvi"?"ndvi":"rain"} groupLabels={resolved.labels}/>
        <small>{dry ? "Longest run of days with average rainfall below the threshold. Select a bar for its starting month. Trends exclude partial years."
          : "Only months available in both groups are compared. Select a period to see it on the map."}</small>
      </>}
    </div>
    {data && <div>
      <Evidence data={data} resolved={resolved}/>
      <TrendSummary view={view} groupLabels={resolved.labels}/>
    </div>}
  </section>;
}

export function ComparisonPane(props) {
  const {config,resolved,metric,setMetric,edit,finish,manifest,token,currentDate,chooseLayer}=props;
  const [estimated,setEstimated]=useState(false);
  const tools=<GroupSummary {...{config,resolved,edit,finish}}/>;
  if (resolved.error) return <div>{tools}<p role="alert">{resolved.error}</p></div>;
  const kind=metric===DRY?"dry":metric==="Greenness"?"ndvi":"rain";
  function jump(date) {
    const layer=kind==="ndvi" ? monthlyId : "eco-rain";
    if (date && manifest.layers.some(l=>l.id===layer)) chooseLayer(layer,date.slice(0,7)+(layer===monthlyId?"-15":"-01"));
  }
  const selectors=<>
    <strong>{config.profile?"Elevation profile":presets[config.mode]}</strong>
    <select aria-label="Chart metric" value={metric} onChange={event=>setMetric(event.target.value)}>
      <option>Rainfall</option><option>Greenness</option><option>{DRY}</option>
      {!config.profile && <option>{EVENTS}</option>}
    </select>
    {kind==="ndvi" && <label className="cmp-check"><input type="checkbox" checked={estimated}
      onChange={e=>setEstimated(e.target.checked)}/>Include estimates</label>}
  </>;
  function header(download) {
    return <><div className="eco-line">{selectors}
      <button type="button" aria-label="Download comparison as CSV" disabled={!download}
        onClick={download || undefined}>CSV ↓</button></div>{tools}</>;
  }
  if (config.profile) return <ElevationProfile {...{kind,estimated,resolved,token,manifest,header,Status,Evidence}}/>;
  if (metric===EVENTS) return <RainEventView {...{selectors,token,jump,currentDate}} selection="groups"
    location={JSON.stringify(resolved.request)} groupLabels={resolved.labels} groupDescriptions={resolved.descriptions} comparisonTools={tools}
    revision={manifest.regional.rainfall?.revision}/>;
  return <PairedHistory {...props} {...{kind,estimated,header,jump}}/>;
}
