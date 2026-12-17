import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { FogExplorer } from "./fog-explorer.jsx";
import maplibregl from "maplibre-gl";
import { MapImports } from "./map-imports.jsx";
import { api } from "./eco.js";
import { fogTypes, quantities, monthNames, staticFog, hourly, initialFog, fogRange, fogScopeKey,
  changePartialFog, publishedFogRange } from "./fog.js";
import "./fog-tools.css";

export function useFog(manifest, regions) {
  const {status} = useContext(MapImports);
  const [data, set] = useState(manifest.fog);
  const [settings, update] = useState(initialFog);
  useEffect(() => {
    if (!data?.busy) return;
    let cancelled = false;
    const timer = setTimeout(() => api("fog-status").then(value => {
      if (!cancelled) set(value);
    }).catch(error => { if (!cancelled) set({...data, busy:false, error:error.message}); }), 1800);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [data]);
  async function prepare() {
    set({...data, busy:true, error:"", message:"Checking the saved weather"});
    try { set(await api("fog-start", {}, status?.token)); }
    catch (error) { set({...data, busy:false, error:error.message}); }
  }
  const [snapshot, setSnapshot] = useState(null);
  const key = useMemo(() => fogScopeKey(settings, regions), [settings.source, settings.region, regions]);
  const publish = useCallback(info => setSnapshot(old => {
    if (!info) return null;
    // Keep playback stable while the background worker reports progress.
    const identity = i => [i?.scope, i?.history?.revision, i?.history?.last, i?.forecast?.revision, i?.job?.state, i?.job?.error].join("/");
    return old?.key === key && identity(old.info) === identity(info) ? old : {key, info};
  }), [key]);
  const explorer = snapshot?.key === key ? snapshot.info : null;
  const view = useMemo(() => data && {...data, canExplore:true, explorer}, [data, explorer]);
  function change(next) {
    if (next.region !== settings.region || next.source !== settings.source) setSnapshot(null);
    update(next);
  }
  return {data:view, settings, update:change, prepare, publish};
}

// The toolbar only reads cached state on mount. Both network jobs need an
// explicit action. Discard out-of-order results when the active region changes.
export function useExplorer(s, type, regions, publish) {
  const {status} = useContext(MapImports);
  const token = status?.token;
  const [result, setResult] = useState({});
  const [busy, setBusy] = useState(false);
  const serial = useRef(0);
  const kind = s.source === "forecast" ? "forecast" : "history";
  const key = useMemo(() => fogScopeKey(s, regions) + type, [s.source, s.region, regions, type]);
  const active = result.key === key ? result : {};
  const request = useCallback(async (action, scope) => {
    if (!token) return;
    const current = ++serial.current;
    setBusy(true);
    try {
      const info = await api(action, {kind, type, region:s.region, scope}, token);
      if (current !== serial.current) return;
      setResult({info, key});
      publish(info);
    } catch (error) {
      if (current === serial.current) setResult(prev => ({...(prev.key===key ? prev : {}), error:error.message, key}));
    } finally {
      if (current === serial.current) setBusy(false);
    }
  }, [key, token, publish, kind, type, s.region]);
  useEffect(() => {
    if (s.source !== "legacy") {
      if (s.region && !regions.some(item => item.id === s.region)) publish(null);
      request("fog-plan");
    }
    else setBusy(false);
    return () => { serial.current++; };
  }, [request, s.source, publish]);
  useEffect(() => {
    if (busy || (active.info?.job?.state !== "running" && (!active.error || !active.info))) return;
    const timer = setTimeout(()=>request("fog-plan"),active.error ? 8000 : 2100);
    return ()=>clearTimeout(timer);
  }, [request, active.info, active.error, busy]);
  return {...active, busy, refresh:()=>request("fog-plan"), prepare:()=>request("fog-build",active.info?.scope),
    cancel:()=>request("fog-cancel")};
}

export function FogLocations({player, points}) {
  useEffect(() => {
    if (!player) return;
    const markers = points.map((point,i) => {
      if (!point || point.roiId || point.all) return null;
      const element = document.createElement("span");
      element.className = "fog-location";
      element.textContent = i ? "B" : "A";
      element.dataset.slot = i;
      return new maplibregl.Marker({element, anchor:"bottom"}).setLngLat([point.lon,point.lat]).addTo(player.map);
    });
    return () => markers.forEach(marker => marker?.remove());
  }, [player, points]);
  return null;
}

export function FogGuide({item, prepare}) {
  const {status, type, quantity, source, region} = item.fog;
  const legacy = source === "legacy", outlook = source === "forecast";
  return <div className="field-stack fog-guide">
    {!legacy && <section className="field-block">
      <h3>{outlook ? "Next 48 hours" : "CERRA history · " + publishedFogRange(status)}</h3>
      {status.partial && <p>Partial history · {status.months} of 60 months mapped. Monthly, daily and hourly views use the published dates. Annual comparisons unlock after all 60 months are ready.</p>}
      <p>{region ? "30 m terrain in the saved region and its surroundings. Only cells inside the polygon enter the statistics." : "Regional terrain averaged over about 490 m. Choose a saved polygon for 30 m terrain."}</p>
      <p>Use <b>Local analysis</b> for one historical hour or a batch in a saved polygon. Compare 30 m terrain with experimental 5 m terrain using the same CERRA weather.</p>
      <p>{outlook ? "Select Agreement to compare both models at the same place and hour. Choose an individual model for its air, wind and terrain maps. Refresh manually before a visit." : status.ready ? "Open Fog profile for a timeline of the study area, saved regions or probes. Select Hour of day and a season to find the most favourable time. Site comparison adds wind and ecology charts." : "Open the preparation menu above the map to check progress or calculate all four fog maps together. The map stays blank until this area has a verified CERRA history."}</p>
      {!outlook && !status.ready && status.referenceReady && <p>To see the older, coarser estimates while you wait, choose ERA5 · reference in Historical weather source.</p>}
    </section>}
    {!status.ready && legacy && <section className="field-block">
      <h3>Optional ERA5 reference</h3>
      <p>This separate download reproduces the older estimates. CERRA history and the 48 h forecast work independently.</p>
      {status.busy ? <><p role="status">{status.message}</p><progress value={status.total ? status.done : undefined} max={status.total || 1}/></> :
        <button type="button" onClick={prepare}>{status.error ? "Retry ERA5 reference" : "Prepare ERA5 reference"}</button>}
      {status.error && <p role="alert">{status.error}</p>}
    </section>}
    <section className="field-block">
      <h3>How to read this map</h3>
      <p>{quantities[quantity][1]}</p>
      {!["duration","frequency","agreement"].includes(quantity) && <p>This map is shared by all three mechanisms. The type you choose controls the {outlook ? "visit windows" : "location profile"}.</p>}
      {item.legend.length > 0 && <div className="fog-key">{item.legend.map(({text,color}) =>
        <span key={text}><i style={{background:color}}/>{text}{item.unit}{["frequency","duration","speed","spread"].includes(quantity) && text === item.legend.at(-1).text && "+"}</span>)}</div>}
      <p>These are experimental indicators of favourable weather. Only observations can confirm that fog formed or how much water vegetation received.</p>
    </section>
    {!outlook && <section className="field-block">
      <h3>Try it on the map</h3>
      <p>{{
        all:"Play the annual cycle. Find a bright area, then switch between the three types to see what drives it.",
        radiation:"Select Daily cycle and compare dawn with midday. Switch to Cold-air pooling to look for sheltered hollows.",
        advection:"Find a coastal patch. Compare the wind direction and dew-point gap at the same hour.",
        orographic:"Choose a ridge. Compare its two slopes with Fog profile, then lower the simulated cloud base to see which trees could reach cloud."
      }[type]}</p>
      <p>Use the hand to click a site or select a saved probe. Place a second point to compare both histories.</p>
    </section>}
    <details className="field-block"><summary>How the model works</summary>
      <p>The dew point is the temperature where cooling air reaches saturation. These screening rules are starting assumptions for exploration. They have not been calibrated against local visibility.</p>
      <p><b>Night cooling.</b> Solar radiation ≤10 W/m², total cloud ≤50%, wind ≤3 m/s. The allowed dew-point gap rises from 1 to 2.5 °C in terrain that collects cold air.</p>
      <p><b>Moving air.</b> Wind 2–10 m/s, low cloud ≥30%, cooling since the previous hour and a dew-point gap up to 1–2 °C depending on openness. This approximates air crossing a colder surface.</p>
      <p><b>Rising air.</b> Low cloud ≥20%, upslope wind times the sine of the slope ≥0.2 m/s. The allowed gap starts at 1.5 °C, rises by 1 °C per kilometre of elevation and stops at 3 °C.</p>
      <p>Nearby higher ground reduces openness. The model looks out about 2 km in eight directions. A rise of 35 m in 100 m fully shelters that direction. Terrain beyond the study edge is unavailable.</p>
      <p><a target="_blank" rel="noreferrer" href="https://www.weather.gov/media/zhu/ZHU_Training_Page/fog_stuff/fog_guide/fog.pdf">National Weather Service guide to fog formation ↗</a></p>
    </details>
    <details className="field-block"><summary>Sources &amp; limits</summary>
      {!legacy ? <>
        <p>Nearby weather points are blended by distance before testing for fog. Wind components are averaged separately. Air temperature and dew point follow the blended height profile down to the local terrain. Warmer air above cooler air can reverse the usual cooling with height.</p>
        <p>Outside the profile the model extends its end gradient for up to 1 km. Atmospheric support shows where to be cautious. The fine detail comes from terrain. Local weather may differ.</p>
        <p>One positive rule is enough for the combined map. If no rule passes and any test lacks data, the cell stays unknown. Madrid time follows daylight saving changes.</p>
        <p><a target="_blank" rel="noreferrer" href={item.sourceUrl}>{outlook ? "ICON Europe & UK Met Office via Open-Meteo" : "Copernicus European Regional Reanalysis (CERRA)"} ↗</a> · IGN MDT05 terrain.</p>
      </> : <><p>2021–2025 · UTC. ERA5 reconstructs hourly weather from observations and a weather model. Each location uses the nearest of 18 grid points, about 22–28 km apart. Air and cloud maps can have straight edges where the weather point changes.</p>
      <p>IGN MDT05 elevations averaged into roughly 490 m cells add local relief. Narrow ravines can disappear. The model cannot resolve individual trees or measure water deposition.</p>
      <p>Hourly sunlight is the preceding hour’s mean shortwave radiation. Relative humidity is estimated from temperature and dew point. Tied wind directions stay blank.</p>
      <p>Weather data by <a target="_blank" rel="noreferrer" href={item.sourceUrl}>Open-Meteo ↗</a> · <a target="_blank" rel="noreferrer" href="https://doi.org/10.24381/cds.adbb2d47">Copernicus ERA5 ↗</a> · <a target="_blank" rel="noreferrer" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Algarroba calculates the displayed indicators.</p>
      </>}
    </details>
  </div>;
}

const perspectives = {annual:"Annual cycle",daily:"Daily cycle",history:"Historical dates"};
const aggregation = {annual:{month:"Monthly",season:"Seasonal",year:"Annual",custom:"Custom period"},
  history:{hour:"Hourly",day:"Daily",month:"Monthly",year:"Annual"}};
const groups = [["Fog characteristics",["frequency","duration","dominant"]],["Atmosphere",["humidity","spread","speed","direction","cloud"]],["Terrain",["cold","exposure","lift","immersion"]]];
export function FogTools({layer, settings, update, chooseLayer, profile, local, publish, regions, seek, position, locate}) {
  const {type,quantity:q,model,view:s,status} = layer.fog;
  const partial = s.source === "cerra" && status.partial;
  const explorer = useExplorer(s, type, regions, publish);
  const outlook = s.source === "forecast";
  const choices = s.source === "legacy" ? groups : [...groups, ["Vertical profile",["support","adjustment","inversion",...(outlook ? [] : ["liquid"])]]];
  const [learn, setLearn] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const localButton = <button type="button" className="fog-local-link" title="Calculate historical fog for a saved region at 30 m or 5 m" onClick={local}>Local analysis</button>;
  const fixed = staticFog(s);
  function change(values) {
    const next = {...s,...values};
    if ((values.source && values.source !== s.source) || values.model === "agreement") next.quantity = "frequency";
    if (next.source === "forecast" && ["duration","immersion","liquid"].includes(next.quantity)) next.quantity = "frequency";
    if (hourly(next) && next.quantity === "duration") next.quantity = "frequency";
    if (s.annual === "custom" && s.perspective === "annual" && (next.annual !== "custom" || next.perspective !== "annual")) {
      next.first = s.first.slice(0,4)+"-01-01";
      next.last = s.last.slice(0,4)+"-12-31";
    }
    update(partial ? changePartialFog(settings, values, next.quantity) : next);
  }
  const custom = s.perspective === "annual" && s.annual === "custom";
  const single = s.perspective === "history" && s.history === "hour";
  const help = fixed ? "" : outlook ? "Play one forecast hour per frame. Choose a model for supporting weather." : s.source === "cerra" && s.perspective !== "annual" ? "Madrid local hours follow daylight saving. The historical clock also shows UTC. The first local hour of 2021 is outside the archive." : {
    annual:"Compare months or seasons pooled across the selected years. Winter groups December, January and February. Custom period combines all hours between two dates.",
    daily:"Press Play to go through 24 hours, averaged across matching days. Times are UTC. Add one hour in mainland Spain in winter, two in summer.",
    history:"Reconstruct individual dates. Hourly steps cover the chosen UTC day. Daily, monthly and yearly steps cover your selected years.",
  }[s.perspective];
  const setDate = k => event => {
    const v = event.target.value;
    if (v && event.target.validity.valid) change({[k]:v});
  };
  return <section className="rain-tools fog-tools" data-expanded={expanded} aria-label="Fog potential" onKeyDown={e => { if(e.key==="Escape") { setLearn(false); setExpanded(false); } }}>
    <div className="fog-short">
      <button aria-expanded={expanded} type="button" onClick={()=>setExpanded(!expanded)}>
        {expanded ? "Close settings" : quantities[q][0] + (outlook ? " · 48 h" : fixed ? "" : " · " + perspectives[s.perspective]) + " ▾"}</button>
      {!outlook && layer.fog.status.ready && <button type="button" onClick={profile}>Fog profile</button>}
      {localButton}
    </div>
    <FogExplorer settings={s} {...{change, explorer, regions, position, seek}}/>
    <div className="rain-row">
      <select aria-label="Fog mechanism" value={type} onChange={e => chooseLayer("fog-"+e.target.value)}>
        {Object.entries(fogTypes).map(([v,[text]]) => <option value={v} key={v}>{text}</option>)}
      </select>
      {model !== "agreement" && <select aria-label="Fog quantity" title={quantities[q][1]} value={q} onChange={e=>change({quantity:e.target.value})}>
        {choices.map(([group,keys]) => <optgroup label={group} key={group}>{keys.map(v =>
          <option value={v} key={v} disabled={outlook ? ["duration","immersion"].includes(v) : v === "duration" && hourly(s)}>{quantities[v][0]}</option>)}</optgroup>)}
      </select>}
      {s.region && regions.some(f => f.id === s.region) && <button type="button" onClick={()=>locate(regions.find(f=>f.id===s.region))}>Fit region</button>}
      {!fixed && !outlook && <>
        <select aria-label="Fog perspective" title={partial ? "Annual and daily cycles need the complete history." : help}
          value={s.perspective} onChange={e => change({perspective:e.target.value})}>
          {Object.entries(perspectives).map(([v,text]) => <option value={v} key={v} disabled={partial && v !== "history"}>{text}</option>)}
        </select>
        {s.perspective === "daily" ? <select aria-label="Daily cycle month" value={s.month} onChange={e=>change({month:+e.target.value})}>
          <option value="0">All months</option>{monthNames.map((name,i)=><option value={i+1} key={name}>{name}</option>)}
        </select> : <select aria-label="Fog time step" value={s[s.perspective]} onChange={e=>change({[s.perspective]:e.target.value})}>
          {Object.entries(aggregation[s.perspective]).map(([v,text])=><option key={v} value={v} disabled={partial && v === "year"}>{text}</option>)}
        </select>}
        {single ? <input aria-label={s.source === "cerra" ? "Historical Madrid day" : "Historical UTC day"} type="date" min={s.first} max={s.last} value={[s.first,s.day,s.last].sort()[1]} onChange={setDate("day")}/> :
          <span className="fog-years">{["first","last"].map((key,i) => <React.Fragment key={key}>{!!i && "–"}
            {custom ? <input type="date" aria-label={i ? "End date" : "Start date"} value={s[key]} min={i?s.first:initialFog.first}
              max={i?initialFog.last:s.last} onChange={setDate(key)}/> :
              <select aria-label={i?"Last fog year":"First fog year"} value={s[key].slice(0,4)} onChange={e=>change({[key]:e.target.value+(i?"-12-31":"-01-01")})}>
                {[2021,2022,2023,2024,2025].map(y=><option key={y} disabled={
                  (partial && (y < +status.first.slice(0,4) || y > +status.last.slice(0,4))) ||
                  (i ? y < +s.first.slice(0,4) : y > +s.last.slice(0,4))}>{y}</option>)}
              </select>}
          </React.Fragment>)}</span>}
      </>}
      {q === "immersion" && ["base","top"].map((key,i)=><label key={key}>{i?"Top":"Base"} {s[key]} m
        <input aria-label={"Cloud "+key} type="range" min={i?s.base+50:0} max={i?5000:s.top-50} step="50"
          value={s[key]} onChange={e=>change({[key]:+e.target.value})}/></label>)}
      <button type="button" aria-expanded={learn} onClick={()=>setLearn(!learn)}>Guide</button>
      {!outlook && layer.fog.status.ready && <button type="button" className="fog-profile-link" onClick={profile}>Fog profile</button>}
      {localButton}
    </div>
    {learn && <div className="fog-tips">
      <button aria-label="Close fog guide" onClick={()=>setLearn(false)}>×</button>
      <b>{fogTypes[type][0]} · {outlook?"48 h forecast":fixed?"Terrain scenario":partial?publishedFogRange(status):fogRange(s)}</b>
      <p>{fogTypes[type][1]}</p><p>{quantities[q][1]}</p>{help && <p>{help}</p>}
      <p>Frequency, duration and the profile follow the selected mechanism. The remaining maps explain conditions shared by all three types.</p>
      <p>{outlook ? "The chart counts only the saved polygon. View both models before planning a visit." : "Use the hand to click a site or compare regions in Fog profile."} A favourable hour is a model estimate and needs field observations to confirm fog.</p>
    </div>}
  </section>;
}
