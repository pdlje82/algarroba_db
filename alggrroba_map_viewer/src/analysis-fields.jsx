import React, { useState } from "react";
import { Icon } from "./eco-sidebar.jsx";
import { DRY } from "./history-view.jsx";
import { EVENTS } from "./rain-event-stats.js";
import { canProfile } from "./fog.js";

// Keep the question, data requirement and actual destination together.
const fields = [
  ["land","Landscape","Terrain, runoff & soils",[
    ["Local terrain","Where does water collect? Trace a channel or inspect possible barriers in a saved polygon.",
      ["Terrain · 0.5 m","lidar"],["Runoff paths","flow"],["Potential walls","walls"]],
    ["Terrain comparisons","Compare rainfall at different heights or on slopes facing opposite directions.",
      ["Elevation profile","elevation"],["North vs south","slopes"]],
    ["Land & soils","Check the mapped soil unit and compare the site with earlier photographs.",
      ["Soils","map:soils"],["Historical imagery","map:al20-ams-series-b"]],
  ]],
  ["water","Water & climate","Rainfall, fog & moisture",[
    ["Rainfall","How much fell, how often did it rain and how long did dry periods last?",
      ["Totals","rain"],["Rainfall events","events"],["Dry spells","dry"]],
    ["Fog","Explore seasonal and hourly patterns or calculate fog potential for a saved polygon.",
      ["Fog profile","fog"],["Local fog · 30 or 5 m","fogLocal"]],
    ["Weather & moisture","Compare modelled air conditions at different heights with satellite observations of vegetation.",
      ["Weather profile","atmosphere"],["Vegetation moisture","map:ndmi"]],
  ]],
  ["veg","Vegetation","Greenness & trees",[
    ["Greenness","Track seasonal change at one location or compare two places over the same dates.",
      ["Time series","green"],["Indicators","indicators"],["Compare places","places"]],
    ["Tree evidence","Explore the score, adjust the model and review sample locations.",
      ["Scores","map:eco-score"],["Edit model","model"],["Review samples","review"]],
    ["Land cover","Check a land-cover survey or historical orchard boundaries against aerial photography.",
      ["Land cover","map:land-cover"],["Orchards","map:eco-orchards"],["Orthophoto","map:al20-pnoa-current"]],
  ]],
  ["trees","Restoration","Planting & recovery",[
    ["Sierra de Gádor","Compare historical plantations with documented planting projects.",
      ["Plantations","map:gador-plantations"],["Projects","map:gador-projects"]],
    ["Post-fire work","Check which boundaries come from records and which were reconstructed.",
      ["Restoration records","map:gador-restoration"]],
    ["Recovery after fire","Compare vegetation recovery inside a burn with similar unburned terrain.",
      ["Recovery chart","recovery"],["Reference cells","map:eco-controls"]],
  ]],
  ["fires","Risks","Wildfires & drought",[
    ["Wildfires","Find fires by place or date, then inspect the mapped perimeter.",
      ["Browse fires","fires"],["Perimeters","map:wildfires"]],
    ["Fire impact","Choose a fire to compare before and after images, then follow its recovery.",
      ["Fire study","study"],["Recovery chart","recovery"]],
    ["Drought exposure","Compare the longest rainless periods and the timing of rainfall events.",
      ["Dry spells","dry"],["Rainfall events","events"]],
  ]],
];
const charts = {green:"Greenness",rain:"Rainfall",events:EVENTS,dry:DRY,
  slopes:"Rainfall",elevation:"Rainfall",places:"Greenness"};
const comparisons = {slopes:"slopes",elevation:"profile",places:"places"};

export function initialField(layer) {
  const id = layer?.id || "";
  if (id.startsWith("eco-rain") || layer?.fog || layer?.atmosphere || ["ndmi","runoff","watercourses"].includes(id)) return 1;
  if (id.startsWith("ndvi") || id.startsWith("eco-")) return 2;
  return 0;
}

export function AnalysisFields({index,select,tools,switchTool,available}) {
  const {requestMap,requestMetric,showPanel,openStudy,openProfile,analysisNote,manifest,fire,layers,chooseLayer,selectEvent} = tools;
  const polygon = analysisNote?.geometry.type === "Polygon";
  const [hint,setHint] = useState("");
  const goMap = id => {
    requestMap({id});
    setHint("Layer details show coverage, sources and preparation options.");
  };
  function run(action) {
    setHint("");
    if (action.startsWith("map:")) return goMap(action.slice(4));
    if (charts[action]) {
      requestMetric({metric:charts[action],compare:comparisons[action]});
      showPanel("overview");
      return;
    }
    if (action==="fog" || action==="atmosphere") {
      const fog = action==="fog";
      if (!available(action)) {
        const ready = layers.find(l => fog ? canProfile(l.fog) : l.atmosphere?.status.ready);
        if (!ready) {
          goMap(fog?"fog-all":"cerra-temp");
          setHint("Open a prepared historical weather period in Layer details to read this profile.");
          return;
        }
        chooseLayer(ready.id);
      }
      openProfile(action);
      return;
    }
    if (action==="fogLocal") { openStudy("fog",null); return; }
    if (["flow","walls","lidar"].includes(action)) {
      openStudy("terrain",null,{mode:action==="flow"?"area":"relief",tool:action==="flow"?"drainage":"candidates"});
      return;
    }
    if (action==="model" || action==="review") {
      showPanel(action,action==="model" && layer?.id.startsWith("eco-history") ? "eco-history-score" : "eco-score");
      return;
    }
    if (action==="study" || action==="recovery") {
      const id = fire.selected?.id;
      if (action==="recovery" && id && manifest.eco?.fires?.[id]?.series?.some(row=>Number.isFinite(row.recovery))) selectEvent(id,"Recovery");
      else {
        goMap("wildfires");
        setHint("Choose a fire in Layer details to see its available comparisons and recovery chart.");
      }
      return;
    }
    switchTool(action);
  }
  return <div className="analysis-fields">
    {analysisNote && <div className="af-location">
      <Icon name={polygon?"explore":"locate"}/>
      <span>{polygon?"Region":"Probe"} · <b>{analysisNote.properties.name}</b></span>
      <button type="button" aria-label="Clear analysis location" onClick={()=>tools.setSelection("region")}>Clear</button>
    </div>}
    <nav aria-label="Analysis fields">
      {fields.map(([icon,name,detail],i)=><button type="button" key={icon}
        aria-pressed={i===index} onClick={()=>{select(i);setHint("");}}>
        <Icon name={icon}/><span><b>{name}</b><small>{detail}</small></span><i>0{i+1}</i>
      </button>)}
    </nav>
    <div className="af-tasks">
      {fields[index][3].map(([title,question,...actions])=><section key={title}>
        <h3>{title}</h3><p>{question}</p>
        <div>{actions.map(([label,action])=>{
          const blocked = (["fires","study","recovery","map:wildfires"].includes(action) && !fire.available) ||
            (comparisons[action] && !manifest.regional);
          return <button key={action} type="button" disabled={!!blocked}
            title={blocked ? "Requires a prepared regional archive" : undefined} onClick={()=>run(action)}>{label}</button>;
        })}</div>
      </section>)}
    </div>
    {hint && <div role="status" className="af-hint">{hint}</div>}
    <div className="af-prepare"><b>Data &amp; preparation</b>
      {[["prepare","Analysis inputs"],["regional","Regional data"],["mainland","Shared maps"]].map(([id,label])=>
        available(id) && <button key={id} type="button" onClick={()=>switchTool(id)}>{label}</button>)}
    </div>
  </div>;
}
