import React, { useEffect, useRef, useState } from "react";
import { freshness, localHour, visitWindows } from "./fog-outlook.js";
import { publishedFogRange } from "./fog.js";
import "./fog-explorer.css";

const mb = 1024 ** 2;
const size = n => !Number.isFinite(n) ? "—" : n >= mb * 1024 ?
  (n / mb / 1024).toFixed(1) + " GiB" : Math.ceil(n / mb).toLocaleString() + " MiB";
const percent = n => Number.isFinite(n) ? +n.toFixed(1) + "%" : "—";
const models = {icon:"ICON Europe", ukmo:"UK Met Office"};
const cds = "https://cds.climate.copernicus.eu/";
function onlyModel(forecast) {
  const available = Object.keys(models).filter(key => forecast.models?.[key]?.available);
  return available.length === 1 ? available[0] : null;
}

function Storage({estimate, overview}) {
  if (!estimate) return null;
  const {cells, contextCells, retainedBytes, workingBytes, freeBytes, blocked} = estimate;
  return <>
    <dl className="fx-estimate">
      {Number.isFinite(cells) && <div><dt>{overview ? "Overview" : "In region"}</dt><dd>{cells.toLocaleString()} cells</dd></div>}
      {contextCells > 0 && <div><dt>Surroundings</dt><dd>{contextCells.toLocaleString()} cells</dd></div>}
      <div><dt>To keep ≈</dt><dd>{size(retainedBytes)}</dd></div>
      <div><dt>Working space ≈</dt><dd>{size(workingBytes)}</dd></div>
      <div><dt>Free space</dt><dd>{size(freeBytes)}</dd></div>
    </dl>
    {blocked && <p role="alert">{typeof blocked === "string" ? blocked : "Preparation is blocked. Check free space and try a smaller mainland region."}</p>}
  </>;
}

function WeatherProgress({progress, running}) {
  if (!progress) return null;
  const {fields, period, pilot} = progress;
  const saved = fields.filter(f=>f.state === "saved").length;
  return <section className="fx-weather" aria-label="CERRA download steps">
    <strong>{pilot ? "Regional test" : period} · {saved} of {fields.length} parts saved</strong>
    <ul>{fields.map(({kind, state})=><li key={kind} data-state={state}>
      <span>{kind}</span>
      <span>{state === "saved" ? "✓ Saved" : state === "requested" ? "Requested" : "Pending"}</span>
    </li>)}</ul>
    <small>{pilot ? "The regional test comes before the first full month." : "A month counts when all four parts pass validation."}
      {running && fields.some(f=>f.state === "requested") && " Copernicus can take several minutes to process a request."}</small>
  </section>;
}

function History({cerra, history, region, job, atmosphere}) {
  return <>
    <p>Copernicus European Regional Reanalysis (CERRA) reconstructs past weather on a 5.5 km grid. {atmosphere
      ? "Weather, microclimate and fog share this archive. Preparing a region adds 30 m terrain detail to the local estimates. The weather grid stays the same."
      : "The viewer blends nearby estimates and adjusts for local elevation. A 30 m map adds terrain detail. Ground observations are still needed to confirm fog."}</p>
    <div className="fx-source">
      <strong>1 · Shared weather archive</strong>
      <span>{cerra.ready ? "Saved" : cerra.total ? (cerra.done || 0) + " / " + cerra.total + " months" : "Not ready"}</span>
      {!cerra.ready && Number.isFinite(cerra.estimatedBytes) && <span>≈ {size(cerra.estimatedBytes)} download</span>}
    </div>
    {!cerra.ready && <p>{cerra.credentialsFound ? "CDS key found. " : ""}{cerra.cropReady ? "Regional crop verified. " : ""}{job?.state !== "running" && cerra.detail}</p>}
    {!cerra.ready && <WeatherProgress progress={cerra.progress} running={job?.state === "running"}/>}
    {!cerra.ready && <details open={cerra.configured === false || /licence|permission|authentication/i.test(job?.error || "")}>
      <summary>Copernicus Climate Data Store setup</summary>
      <p>Sign in to the <a target="_blank" rel="noreferrer" href={cds + "how-to-api"}>Climate Data Store ↗</a>. Save the two lines with your URL and key in <code>.cdsapirc</code> in your user home folder. Keep your key private. This service uses separate credentials from NASA and Copernicus Data Space.</p>
      {cerra.dependenciesReady === false && <p role="alert">Install the viewer’s optional packages from requirements-cds.txt before preparing CERRA.</p>}
      <p>Accept the terms on the Download tabs for CERRA <a target="_blank" rel="noreferrer" href={cds + "datasets/reanalysis-cerra-single-levels?tab=download"}>single levels ↗</a> and <a target="_blank" rel="noreferrer" href={cds + "datasets/reanalysis-cerra-height-levels?tab=download"}>height levels ↗</a>. The 48 h forecast works independently.</p>
    </details>}
    <div className="fx-source">
      <strong>2 · {region ? "30 m region" : "490 m overview"} · {atmosphere ? "shared maps" : "all four maps"}</strong>
      <span>{history.partial ? history.months + " / 60 months" : history.ready ? "Ready" : "To calculate"}</span>
    </div>
    {history.partial && <p className="fx-warning">Partial history · {publishedFogRange(history)}. The timeline adds each month once its maps are calculated. {atmosphere ? "Cycles use only the dates already available." : "Use the monthly, daily or hourly view now. Cycles and annual summaries wait for the full record."}</p>}
    {region ? <p>The polygon comes first. The surrounding kilometre adds map context only and stays out of the region totals. {history.ready && (history.contextReady ? "Surroundings ready." : "Surroundings pending.")}</p> :
      <p>Choose a saved region to calculate finer terrain detail from the same archive. To save one, use Probes &amp; Regions → Draw ROI.</p>}
    <details>
      <summary>Why does the first calculation take longer?</summary>
      <p>One weather archive serves the entire study area. CERRA combines analyses every three hours with short forecasts for the intervening hours. The viewer processes up to 43,824 hours per terrain cell and reuses finished months when you resume.</p>
      <p>Includes modified <a href={cds + "datasets/reanalysis-cerra-height-levels"} target="_blank" rel="noreferrer">Copernicus Climate Change Service data ↗</a> · <a target="_blank" rel="noreferrer" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0 ↗</a></p>
    </details>
  </>;
}

function Job({job, cancel, regions}) {
  const running = job.state === "running";
  if (!running && !["cancelled","failed"].includes(job.state)) return null;
  const place = job.region ? regions.find(r=>r.id === job.region)?.properties.name || "Saved region" : "Regional overview";
  return <section className="fx-job">
    <div className="fx-source">
      <strong>{job.kind === "forecast" ? "Forecast" : "History"} · {place}</strong>
      {running && <button type="button" onClick={cancel}>Cancel</button>}
    </div>
    <div role="status">{running ? job.stage || "Preparing" : job.state} {job.detail} {running && job.total > 0 && <b>{job.done || 0} / {job.total}</b>}</div>
    {running && <progress max={job.total || 1} value={job.total ? job.done || 0 : undefined}/>}
    {job.error && <p role="alert">{job.error}</p>}
  </section>;
}

function HourBars({hours, index, seek, threshold, single}) {
  const selected = hours[index];
  const metrics = single ? [[single,models[single]]] :
    [["both","Both"],["either","At least one"],["icon","ICON"],["ukmo","UK Met"]];
  const describe = h => metrics.map(([key,label]) => label + " " + percent(h[key])).join(" · ") +
    " · Data coverage " + percent(h.coverage);
  function move(event, i) {
    const next = {ArrowLeft:i-1, ArrowRight:i+1, ArrowUp:i-24, ArrowDown:i+24, Home:0, End:hours.length-1}[event.key];
    if (next == null) return;
    event.preventDefault();
    event.stopPropagation();
    if (!hours[next]) return;
    event.currentTarget.parentElement.children[next].focus();
    seek(next);
  }
  return <section className="fx-chart">
    <div className="fx-source"><strong>Favourable area · Madrid time</strong><span>0–100% · One bar per hour</span></div>
    <div className="fx-key">
      <span><i/>{single ? models[single] : "Both models"}</span>
      {!single && <><span><i/>One model only</span><span>— {threshold}% target</span></>}
      <span><i/>No data</span>
    </div>
    <div className="fx-bars" role="group" aria-label="Select a forecast hour. Use arrow keys to step through the forecast."
      style={{"--threshold":threshold + "%"}}>
      {hours.map((h,i) => {
        const high = h[single || "either"], low = h[single || "both"];
        const gap = !(h.coverage > 0) || !Number.isFinite(low);
        const label = localHour(h.time);
        const title = label + " · " + h.time + "\n" + describe(h);
        return <button type="button" key={h.time} title={title} aria-label={title} onKeyDown={event=>move(event,i)}
          aria-pressed={i === index} tabIndex={i === index ? 0 : -1} onClick={()=>seek(i)} data-gap={gap}>
          {!gap && <><i style={{height:percent(high)}}/><i style={{height:percent(low)}}/>{!single && <em/>}</>}
          {i % 6 === 0 && <small>{i % 24 ? label.slice(-5) : label}</small>}
        </button>;
      })}
    </div>
    {selected && <div className="fx-reading"><strong title={selected.time}>{localHour(selected.time)}</strong> · {describe(selected)}</div>}
  </section>;
}

function Visits({hours, threshold, change, seek, now}) {
  const windows = visitWindows(hours, threshold, now);
  return <section className="fx-visits">
    <label>Visit windows
      <input type="range" min="1" max="100" step="1" aria-label="Minimum shared favourable area"
        value={threshold} onChange={event=>change({threshold:+event.target.value})}/>
      <output>{threshold}%</output>
    </label>
    <p>Each hour needs both models to agree on at least {threshold}% of the region. The patch can move between hours. The chance of seeing fog remains unknown.</p>
    {windows.length ? <>
      <p>Longest first, then largest mean shared area. Select a window to see its first hour.</p>
      <div className="fx-windows">{windows.map(({index,start,end,duration,total}) =>
        <button type="button" key={start} onClick={()=>seek(index)}
          title={new Date(start).toISOString() + " – " + new Date(end).toISOString()}>
          <span>{localHour(start)} – {localHour(end)}</span> <b>{duration} h · {percent(total / duration)}</b>
        </button>)}</div>
    </> : <p>No remaining hours meet the target. Missing inputs interrupt a window.</p>}
  </section>;
}

function Outlook({forecast, warning, settings:s, change, seek, position, now}) {
  const {hours = [], retrieved, models:status = {}} = forecast;
  const single = onlyModel(forecast);
  const threshold = s.threshold ?? 25;
  return <>
    <p>Algarroba adjusts <a target="_blank" rel="noreferrer" href="https://open-meteo.com/">Open-Meteo ↗</a> weather to 30 m terrain. Local mist can differ from either forecast. Refresh manually before visiting a site.</p>
    {retrieved && <p>Retrieved <time dateTime={retrieved} title={retrieved}>{localHour(retrieved)}</time> Madrid time. {warning && <strong className="fx-warning">{warning === "Refresh advised" ? "Refresh advised after 12 hours" : warning}.</strong>}</p>}
    {Object.entries(models).map(([key,title]) => <div key={key} className="fx-source">
      <strong><a target="_blank" rel="noreferrer" href={"https://open-meteo.com/en/docs/" + (key === "icon" ? "dwd" : "ukmo") + "-api"}>{title} ↗</a></strong>
      <span>{status[key]?.available ? "Available" : forecast.ready ? "Unavailable" : "No data yet"}</span>
      {status[key]?.error && <span className="fx-warning">{status[key].error}</span>}
    </div>)}
    {single && <p role="alert">Only {models[single]} is available. Agreement and visit windows need both models.</p>}
    {forecast.ready && !!hours.length && <>
      <HourBars hours={hours} index={hours[position] ? position : 0} seek={seek} single={single} threshold={threshold}/>
      <p>Percentages refer to the whole polygon. {single ? "Coverage shows where the model has usable inputs." : "Coverage shows where both models have inputs. The chart compares their estimates for the selected fog type. See Layer details for the agreement map key."} Missing data cannot confirm clear air.</p>
      <p>Use Inspect pixels on the map to see the local dew-point gap, temperature adjustment and reason for each model’s result.</p>
      {!single && warning !== "Expired" && <Visits {...{hours, threshold, change, seek, now}}/>}
    </>}
    {!forecast.ready && <p>Forecasts use current weather models. No historical download or Copernicus account is needed.</p>}
    <details>
      <summary>How to interpret model agreement</summary>
      <p>ICON Europe from Germany’s weather service and the UK Met Office global model use different weather grids. Look for agreement on the same slopes over several hours. Both models can still miss a shallow cloud layer.</p>
      <p>Some hours are interpolated. The time shown is when the weather applies. Retrieval records when the viewer checked for data. Times use Madrid daylight saving. Hover over a bar for UTC.</p>
      <p>Open-Meteo data · <a target="_blank" rel="noreferrer" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0 ↗</a></p>
    </details>
  </>;
}

export function FogExplorer({settings:s, change, explorer, regions = [], position, seek, atmosphere=false, children}) {
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(Date.now);
  const trigger = useRef(null);
  const historySource = useRef(s.source === "legacy" ? "legacy" : "cerra");
  const outlook = s.source === "forecast", legacy = s.source === "legacy";
  useEffect(() => {
    if (!outlook) return;
    setNow(Date.now());
    const timer = setInterval(()=>setNow(Date.now()), 60000);
    return () => clearInterval(timer);
  }, [outlook]);
  if (!explorer) return null;
  const {info, prepare, cancel, busy, error} = explorer;
  const {job = {}, forecast = {}, history = {}, cerra = {}, estimate} = info || {};
  const region = regions.find(feature => feature.id === s.region);
  const invalid = !region && (outlook || !!s.region);
  const kind = outlook ? "forecast" : "history";
  const ready = !invalid && (outlook ? forecast.ready : history.ready);
  const warning = outlook && ready ? freshness(forecast, now) : "";
  const single = outlook && ready && onlyModel(forecast);
  const currentJob = !legacy && job.kind === kind && job.scope === info?.scope;
  const running = job.state === "running", failed = currentJob && job.state === "failed";
  const setup = !outlook && !cerra.ready && cerra.configured === false;
  const blocked = running || busy || invalid || !info || estimate?.blocked || setup;
  const partial = !outlook && !legacy && history.partial;
  const resume = partial || currentJob && (failed || job.state === "cancelled");
  const action = outlook ? ready ? "Refresh 48 h forecast" : "Get 48 h forecast" :
    !cerra.ready ? (resume || cerra.done ? "Resume" : "Download") + " CERRA & calculate" :
    (resume || ready && region && !history.contextReady ? "Resume" : "Calculate") + (region ? " 30 m history" : " overview");
  const alarm = error || failed || warning || single || partial || (!legacy && !ready && !running);
  const summary = running && currentJob ? (!outlook && !cerra.ready ? "CERRA · " + cerra.done + "/" + cerra.total + " months" : job.stage || "Preparing") : error || failed ? "Check status" :
    legacy ? "Data sources" : invalid ? "Choose region" : partial ? "Resume CERRA" : warning || (single ? "One model only" : !ready ? outlook ? "Prepare forecast" : "Prepare CERRA" : outlook ? "Visit windows" : "Data & storage");
  const close = () => { setOpen(false); trigger.current?.focus(); };
  function source(value) {
    if ((s.source || "cerra") === value) return;
    if (value !== "forecast") historySource.current = value;
    change({source:value, ...(value === "legacy" ? {region:""} : {})});
    setOpen(value !== "legacy");
  }

  return <div className="fog-explorer" onKeyDown={event=>{
    if (event.key === "Escape" && open) { event.stopPropagation(); close(); }
  }}>
    <div className="fx-line">
      {atmosphere ? children : <div className="fx-mode" role="group" aria-label="Fog mode">
        <button type="button" aria-pressed={!outlook} onClick={()=>outlook && source(historySource.current)}>History</button>
        <button type="button" aria-pressed={outlook} onClick={()=>source("forecast")}>48 h forecast</button>
      </div>}
      {!atmosphere && !outlook && <select aria-label="Historical weather source" value={s.source || "cerra"} onChange={event=>source(event.target.value)}>
        <option value="cerra">CERRA · terrain</option>
        <option value="legacy">ERA5 · reference</option>
      </select>}
      {!legacy && <select aria-label={atmosphere ? "Atmosphere study region" : "Fog study region"} value={s.region || ""}
        onChange={event=>{ change({region:event.target.value}); setOpen(true); }}>
        <option value="">{outlook ? "Choose a saved region" : "Regional overview"}</option>
        {!!s.region && !region && <option value={s.region} disabled>Region unavailable</option>}
        {regions.map(feature=><option key={feature.id} value={feature.id}>{atmosphere ? "30 m terrain" : "30 m"} · {feature.properties.name}</option>)}
      </select>}
      {outlook && ready && <select aria-label="Forecast map model" value={single || s.model || "agreement"}
        onChange={event=>change({model:event.target.value})}>
        <option value="agreement" disabled={!!single}>Agreement</option>
        {Object.entries(models).map(([key,label])=><option key={key} value={key} disabled={!forecast.models?.[key]?.available}>{label}</option>)}
      </select>}
      {partial && <span className="fx-warning">Partial · {publishedFogRange(history)}</span>}
      <button type="button" ref={trigger} className="fx-summary" aria-expanded={open} data-warning={!!alarm}
        title={summary} onClick={()=>setOpen(!open)}>{summary} {open ? "▴" : "▾"}</button>
    </div>
    {open && <section className="fx-panel" aria-label={atmosphere ? "Atmosphere data and preparation" : "Fog data and preparation"}>
      <div className="fx-heading">
        <strong>{outlook ? "48 h outlook" : "History · " + publishedFogRange(history)}{region && !legacy ? " · " + region.properties.name : ""}</strong>
        <button type="button" aria-label={atmosphere ? "Close atmosphere data" : "Close fog data"} onClick={close}>×</button>
      </div>
      {error && <p role="alert">{error} <button type="button" onClick={explorer.refresh} disabled={busy}>Retry status</button></p>}
      {(running || currentJob) && <Job job={job} cancel={cancel} regions={regions}/>}
      {legacy ? <p>ERA5 is the original regional reference. Choose CERRA for finer historical weather and 30 m terrain in a saved region. The forecast runs independently of both archives.</p> :
        invalid ? <p>Choose a saved region for 30 m detail. To create one, open Probes &amp; Regions → Draw ROI, outline the area and save it.</p> :
        !info ? !error && <p role="status">Checking local data and disk space…</p> :
        <>
          {!outlook && <History {...{cerra, history, region, atmosphere, job:currentJob ? job : null}}/>}
          {!outlook && !cerra.ready && !running && <p>{!cerra.cropReady && "Preparation stops if Copernicus would require a Europe-wide download. "}<button type="button" disabled={busy} onClick={explorer.refresh}>Recheck setup</button></p>}
          <Storage estimate={estimate} overview={!region}/>
          {(!ready || outlook || partial || region && !history.contextReady) && <div className="fx-action">
            <button type="button" disabled={!!blocked} onClick={()=>prepare(kind)}>{running && currentJob ? "Preparing…" : action}</button>
            {setup && <span className="fx-warning">Set up Copernicus access first.</span>}
          </div>}
          {outlook && <Outlook {...{forecast, warning, settings:s, change, seek, position, now}}/>}
        </>}
    </section>}
  </div>;
}
