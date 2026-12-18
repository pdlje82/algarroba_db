import React, { useMemo, useState } from "react";
import { useObservations } from "./use-observations.js";
import { ReadingGuide } from "./reading-guide.jsx";
import { number } from "./eco.js";
import { cycles, monthLabel } from "./rain-choices.js";
import { sides, sideColors, profilePeriods, summariseBands, elevationGradient, csvText, downloadCsv } from "./comparison.js";

const bandName=b=>number(b.min,0)+"–"+number(b.max,0)+" m";
const byYear=(a,b)=>a-b;
function YearRange({years,from,to,onChange}) {
  if (!years.length) return null;
  return <div className="history-years">
    {["start","end"].map((key,i)=><React.Fragment key={key}>
      {i>0 && "–"}
      <select aria-label={"Profile "+key+" year"} value={i?to:from}
        onChange={event=>onChange(i?[from,+event.target.value]:[+event.target.value,to])}>
        {years.map(y=><option key={y} disabled={i?y<from:y>to}>{y}</option>)}
      </select>
    </React.Fragment>)}
    <button type="button" onClick={()=>onChange([years[0],years.at(-1)])}>All years</button>
    {years.includes(1991) && years.includes(2020) &&
      <button type="button" onClick={()=>onChange([1991,2020])}>1991–2020</button>}
  </div>;
}

function BandPlot({bands,selected,select,unit,paired}) {
  const values=bands.flatMap(b=>b.means).filter(Number.isFinite);
  const low=Math.min(0,...values),high=Math.max(0,...values);
  const scale=100/(high-low || 1);
  const digits=unit==="NDVI"?3:1;
  return <table className="cmp-profile" aria-label="Mean by elevation">
    <thead><tr><th>Elevation</th><th>{paired?"Group A":"Mean"} · {unit}</th>
      {paired && <><th>Group B · {unit}</th><th>B − A</th></>}<th>Years</th></tr></thead>
    <tbody>{bands.map(b=><tr key={b.min} className={selected===b?"chosen":""} onClick={()=>select(b.min)}>
      <th scope="row"><button type="button" onFocus={()=>select(b.min)} aria-pressed={selected===b}>{bandName(b)}</button></th>
      {b.means.map((value,i)=><td key={i}>
        {value!=null && <i aria-hidden="true" style={{background:sideColors[i],
          left:(Math.min(0,value)-low)*scale+"%",width:Math.abs(value)*scale+"%"}}/>}
        <span>{number(value,digits)}</span>
      </td>)}
      {paired && <td>{b.diff>0?"+":""}{number(b.diff,digits)}</td>}
      <td>{b.years.length}</td>
    </tr>)}</tbody>
  </table>;
}

export function ElevationProfile({kind,estimated,resolved,token,manifest,header,Status,Evidence}) {
  const [season,setSeason]=useState("annual");
  const [limit,setLimit]=useState(1);
  const [range,setRange]=useState([]);
  const [focus,setFocus]=useState(null);
  const {request,pair}=resolved;
  const dry=kind==="dry";
  const cycle=dry && season!=="hydro" ? "annual" : season;
  const unit=dry?"days":kind==="rain"?"mm":"NDVI";
  const query=JSON.stringify({...request,kind,...(dry && {limit,hydro:cycle==="hydro"})});
  const state=useObservations("terrain-analysis",query,token,manifest);
  const bands=useMemo(()=>profilePeriods(state.data?.profile || [],kind,cycle,estimated)
    .filter(b=>Object.values(b.comparison).some(g=>g.rawCells)),[state.data,kind,cycle,estimated]);
  const years=useMemo(()=>[...new Set(bands.flatMap(b=>[...b.values.north.keys()].filter(y=>
    !pair || b.values.south.has(y))))].sort(byYear),[bands,pair]);
  const [from,to]=range.length && range.every(y=>years.includes(y)) ? range
    : years.includes(1991) && years.includes(2020) ? [1991,2020] : [years[0],years.at(-1)];
  const rows=useMemo(()=>summariseBands(bands,from,to,pair),[bands,from,to,pair]);
  const gradient=useMemo(()=>kind==="rain" && elevationGradient(rows,pair),[rows,kind,pair]);
  const chosen=rows.find(b=>b.min===focus) || rows.find(b=>b.years.length) || rows[0];
  const explain=dry?"Mean of each year’s longest run below the daily rainfall threshold."
    : kind==="rain"?"Mean rainfall total per complete period.":"Mean of the monthly NDVI values in complete periods.";
  function download() {
    const keys=pair?sides:["north"];
    const labels=keys.map(k=>csvText(resolved.descriptions[k]));
    const lines=[["min_m","max_m","year_ending","cycle","unit","dry_below_mm","matched_elevation",
      "include_estimates",...labels,...(pair?["B_minus_A","rain_overlap_pct"]:[])].join(",")];
    for (const b of rows) {
      for (const y of b.years) {
        const values=keys.map(k=>b.values[k].get(y));
        lines.push([b.min,b.max,y,cycle,unit,dry?limit:null,request.matchElevation,kind==="ndvi"?estimated:null,
          ...values,...(pair?[values[1]-values[0],b.overlap]:[])].join(","));
      }
    }
    downloadCsv("elevation-"+kind+"-"+cycle+"-"+from+"-"+to,lines.join("\r\n"));
  }
  return <section className="eco-inspector cmp-pane">
    <div>{header(years.length>0 && download)}
      <div className="history-tools">
        <select value={cycle} aria-label="Profile period" onChange={e=>setSeason(e.target.value)}>
          {Object.entries(cycles).map(([id,[label,months]])=>(!dry || months.length===12) &&
            <option value={id} key={id}>{label} · {monthLabel(months)}</option>)}
        </select>
        {dry && <label>Dry below <select value={limit} aria-label="Dry day threshold" onChange={e=>setLimit(+e.target.value)}>
          {[.1,1,2,5,10].map(v=><option value={v} key={v}>{v} mm/day</option>)}</select></label>}
        <YearRange {...{years,from,to}} onChange={setRange}/>
      </div>
      {!state.data ? <Status state={state}/> : <>
        <BandPlot bands={rows} selected={chosen} select={setFocus} unit={unit} paired={pair}/>
        <small>{explain} {pair && "Both groups use the same complete years within each band. "}
          Select a band for coverage. A dash means insufficient evidence.</small>
        <ReadingGuide title="the elevation profile" sections={[
          ["Compare bands", "Each row groups ground by elevation. Check which years and how much terrain contribute to each row. Two neighbouring bands can share the same rainfall estimates."],
          ["What to check",kind==="rain" ? "A fitted change of +15 mm per 100 m means that the fitted rainfall total rises by 15 mm for each 100 m higher across these bands. Check the actual rows for a reversal near the summit." :
            dry ? "A higher value means longer dry runs on average. A single wet day can split a long run without adding much rain." :
            "A greener band may contain more irrigated fields or different vegetation. Compare similar slopes within the same period."],
        ]}/>
        {!years.length && <p className="eco-caution">No complete periods in the selected terrain. Change the groups or period.</p>}
      </>}
    </div>
    {chosen && <div>
      <Evidence data={chosen} resolved={resolved} subtitle={bandName(chosen)+" · "+chosen.years.length+" complete years"}/>
      {gradient && <div className="cmp-gradient">
        <strong>Rainfall per 100 m of elevation</strong>
        {gradient.slopes.map((value,i)=><div key={i} style={{color:sideColors[i]}}>
          {resolved.labels[sides[i]]} · {value>0?"+":""}{number(value,1)} mm per 100 m
        </div>)}
        <small>Linear fit across {gradient.count} equally weighted bands using their mean elevations and {gradient.years.length} shared years.
          This describes the mapped pattern. Distance from the coast and exposure can also influence it.</small>
      </div>}
      <p>These are elevation intervals. Local climate and vegetation boundaries can vary within a band.</p>
    </div>}
  </section>;
}
