import React, { useState } from "react";
import { useExplorer } from "./fog-tools.jsx";
import { FogExplorer } from "./fog-explorer.jsx";
import { monthNames, publishedFogRange } from "./fog.js";
import {
  atmosphereFields, atmosphereReading, fixedStatistic, initialAtmosphere, monthEnd,
  statistics, thresholdMode, thresholdValid,
} from "./atmosphere.js";
import "./atmosphere.css";

const history = {hour:"Hourly",day:"Daily",month:"Monthly"};
const cycle = {month:"By month",season:"By season",period:"Whole period"};
const timeViews = {history:"Historical dates",annual:"Annual cycle",daily:"Daily cycle"};

function MetricChoice({name, value, options, change}) {
  return <select aria-label={name} value={value} onChange={event => change(event.target.value)}>
    {Object.entries(options).map(([id,title]) => <option key={id} value={id}>{title}</option>)}
  </select>;
}

function Threshold({value, unit, apply}) {
  const [draft,setDraft] = useState(String(value));
  const valid = draft.trim() !== "" && thresholdValid(Number(draft));
  function commit() {
    if (valid && Number(draft) !== value) apply(Number(draft));
    if (!valid) setDraft(String(value));
  }
  return <label title="Enter a value between −9,999 and 9,999. Press Enter or leave the field to update.">
    <input aria-label="Atmosphere threshold" type="number" step="any" value={draft} aria-invalid={!valid}
      onChange={event=>setDraft(event.target.value)} onBlur={commit}
      onKeyDown={event=>{
        if (event.key === "Enter") event.currentTarget.blur();
        if (event.key === "Escape") setDraft(String(value));
      }} />
    {unit}
  </label>;
}

function TimeControls({s, status, edit}) {
  const start = status.first || initialAtmosphere.first;
  const end = status.last || initialAtmosphere.last;
  const hourly = s.perspective === "history" && s.history === "hour";
  const setDate = field => event => {
    const {value, validity} = event.target;
    if (value && validity.valid) edit({[field]:field === "first" ? value+"-01" : monthEnd(value)});
  };
  return <>
    <MetricChoice name="Atmosphere perspective" value={s.perspective} options={timeViews} change={perspective=>edit({perspective})}/>
    {s.perspective === "daily" ?
      <select aria-label="Daily cycle month" value={s.month} onChange={event=>edit({month:Number(event.target.value)})}>
        <option value="0">All months</option>
        {monthNames.map((name,i)=><option key={name} value={i+1} disabled={!(s.monthMask & (1<<i))}>{name}</option>)}
      </select> :
      <MetricChoice name="Atmosphere time step" value={s[s.perspective]} options={s.perspective==="annual" ? cycle : history}
        change={value=>edit({[s.perspective]:value})}/>}
    {hourly ? <label>Madrid
      <input type="date" aria-label="Atmosphere Madrid day" value={s.day} min={start} max={end}
        onChange={event => {
          if (!event.target.value || !event.target.validity.valid) return;
          const day = event.target.value;
          edit({day, ...(day < s.first && {first:day.slice(0,7)+"-01"}), ...(day > s.last && {last:monthEnd(day)})});
        }}/>
    </label> : <>
      <label>From <input type="month" aria-label="First atmosphere month" min={start.slice(0,7)}
        max={s.last.slice(0,7)} value={s.first.slice(0,7)} onChange={setDate("first")}/></label>
      <label>To <input type="month" aria-label="Last atmosphere month" min={s.first.slice(0,7)}
        max={end.slice(0,7)} value={s.last.slice(0,7)} onChange={setDate("last")}/></label>
      {(s.first !== start || s.last !== end) && <button type="button" onClick={()=>edit({
        first:initialAtmosphere.first,last:initialAtmosphere.last,
      })}>All dates</button>}
    </>}
  </>;
}

export function AtmosphereTools({layer,settings,change,regions,profile,publish}) {
  const {field, settings:s, status} = layer.atmosphere;
  const spec = atmosphereFields[field];
  const explorer = useExplorer(s,"all",regions,publish);
  const [expanded,setExpanded] = useState(false);
  const edit = changes => change({...settings,...changes,source:"cerra"});
  return <section className="rain-tools atmosphere-tools" aria-label="Atmosphere controls" data-expanded={expanded}>
    <FogExplorer atmosphere settings={s} change={edit} explorer={explorer} regions={regions}>
      <strong className="atm-title">{spec.title}</strong>
      {spec.terrain ? <span className="atm-terrain">Terrain · {s.region ? "30" : "490"} m</span> :
        <div role="group" aria-label="Weather grid" className="fx-mode">
          <button type="button" title="Use the nearest weather point" aria-pressed={s.mode==="grid"}
            onClick={()=>edit({mode:"grid"})}>Source grid</button>
          <button type="button" title="Blend neighbouring weather estimates without adjusting for the terrain"
            aria-pressed={s.mode==="blend"} onClick={()=>edit({mode:"blend"})}>Interpolated</button>
        </div>}
      {spec.levels.length > 1 ? <label>Height
        <select aria-label="Height above model ground" value={s.level} onChange={event=>edit({level:Number(event.target.value)})}>
          {spec.levels.map(height => <option key={height} value={height}>{height} m</option>)}
        </select>
      </label> : s.level > 0 && !spec.terrain && <span>{s.level} m</span>}
      {status.ready && profile && <button type="button" className="atm-profile" onClick={profile}>Profile</button>}
    </FogExplorer>
    {status.ready && field !== "cold" && <>
        <button type="button" className="atm-expand" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
          {expanded ? "Close settings" : timeViews[s.perspective]+" · "+atmosphereReading(s)+" ▾"}
        </button>
        <div className="rain-row">
          {!fixedStatistic(field) ? <>
            <MetricChoice name="Atmosphere statistic" value={s.aggregation} options={statistics} change={aggregation=>edit({aggregation})}/>
            {thresholdMode(s.aggregation) && <Threshold key={field+s.threshold} value={s.threshold} unit={spec.unit}
              apply={threshold=>edit({thresholds:{...settings.thresholds,[field]:threshold}})}/>}
          </> : <strong>{atmosphereReading(s)}</strong>}
          <TimeControls s={s} status={status} edit={edit}/>
        </div>
    </>}
    {!status.ready && <p className="atm-setup">{s.region && !regions.some(region=>region.id===s.region)
      ? "Select an existing region or the regional overview."
      : "Open the data menu above to prepare the shared CERRA history or check progress. Each completed month appears here automatically."}</p>}
  </section>;
}

export function AtmosphereGuide({item}) {
  const {field,settings:s,status} = item.atmosphere;
  const spec = atmosphereFields[field];
  const share = thresholdMode(s.aggregation);
  const fixed = field === "cold";
  return <div className="field-stack fog-guide">
    <section className="field-block">
      <h3>{atmosphereReading(s)} · {item.unit}</h3>
      {item.legend.length>0 && <div className="fog-key">{item.legend.map(({text,color}) =>
        <span key={text}><i style={{background:color}} />{text}</span>)}</div>}
      {share && <p>Each cell shows the percentage of usable hours strictly {s.aggregation} {s.threshold} {spec.unit}.
        For example, 25% means one in four usable hours. The starting threshold is an example you can change.</p>}
      {!fixed && <p>Blank areas have no usable estimate. Times follow Madrid local time. Repeated autumn hours show different UTC times.
        The first local hour of 2021 falls outside the archive.</p>}
      {!fixed && status.partial && <p className="atm-caution">Partial history · {publishedFogRange(status)}.
        Annual and daily cycles pool only the available hours. Different months can represent different numbers of years.</p>}
      {!status.ready && <p>Open the preparation menu above the map. This layer shares its weather and terrain with the fog maps.</p>}
    </section>
    <section className="field-block">
      <h3>Try it on the map</h3>
      <p>{spec.example}</p>
      {!fixed && <p>Historical dates show individual time periods. Annual cycle combines matching months or seasons.
        Daily cycle compares local hours across the dates you choose.</p>}
    </section>
    <section className="field-block">
      <h3>{spec.terrain ? "How terrain enters the map" : "Where the values come from"}</h3>
      {spec.terrain ? <>
        <p>Spain’s IGN terrain model provides the relief. The overview samples roughly 490 m cells. Selecting a prepared region adds 30 m terrain detail.</p>
        {!fixed && <p>{["exposure","lift"].includes(field) ?
          "The calculation combines the regional wind with the direction and steepness of each slope." :
          "Nearby weather profiles are blended and evaluated at the local elevation. Estimates outside the model’s height range need extra caution."}
          {" "}The weather model still operates at about 5.5 km. Check local variations against observations.</p>}
        {["localtemp","localhumidity","vpd"].includes(field) && <p>The fog model stores temperature corrections in 0.2 °C steps
          and local humidity in 0.5 percentage point steps. Small steps on the map can reflect this rounding.</p>}
      </> : <>
        <p>Source grid shows the nearest weather estimate. Interpolated blends neighbours. Both use the same regional weather.
          Straight edges can reflect the original grid. Smoother shading adds no new observations.</p>
        {s.level > 0 && <p>The selected {s.level} m is above model ground. Local hills and valleys can differ from this surface.</p>}
      </>}
      {["humidity","localhumidity","vpd"].includes(field) && <p>Humidity refers to saturation over liquid water even below freezing.</p>}
      {!fixed && <p><a href={item.sourceUrl} target="_blank" rel="noreferrer">Copernicus European Regional Reanalysis (CERRA) ↗</a>
        {" "}reconstructs past weather on a 5.5 km grid. The archive combines three-hourly analyses with short forecasts.
        Includes modified Copernicus Climate Change Service data · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>.</p>}
    </section>
  </div>;
}
