import React, { useEffect, useState } from "react";
import { api, size } from "./eco.js";
import { coveragePercent } from "./timeline.js";

const notes = {
  terrain:"Reuse the saved IGN heights. Derive the four 20 m layers before clipping to municipal boundaries. This leaves 3D terrain and analysis filters unchanged.",
  soils:"Combine the Granada and Almería soil surveys. Unmapped land remains blank.",
  land:"Use the six REDIAM surveys from 1956 to 2007. Also rebuild orchard context from the 2007 survey.",
  rivers:"Clip the hydrography network to the approved area. A mapped channel can run dry.",
  historic:"Reuse saved 1956–57 pixels and request the remaining mainland from IGN. Survey gaps stay transparent. For a single site, use Photos in Probes & Regions.",
  aerial:"Reuse the saved 10 m mosaic and fill missing areas from IGN. For a single site, use Photos in Probes & Regions.",
  pti:"Read the shared daily rainfall archive and prepare daily high and low temperatures on the original climate grid.",
  era5:"Prepare daily rainfall and temperature extremes on the coarser ERA5-Land grid.",
};

export function MainlandProducts({manifest, token, loadMaps, preparation}) {
  const products = manifest.regional.baseProducts;
  const [picked, setPicked] = useState(preparation?.product || "");
  const [state, setState] = useState(null);
  const [pending, setPending] = useState(false);
  const [error,setError] = useState("");
  const [startError,setStartError] = useState("");
  useEffect(() => {
    if (pending) return;
    let timer;
    const controller = new AbortController();
    function poll() {
      api("base-status",null,null,controller.signal).then(status => {
        if (controller.signal.aborted) return;
        setState(status);
        setError("");
        timer = setTimeout(poll, status.busy ? 2000 : 15000);
      }).catch(e => {
        if (controller.signal.aborted) return;
        setError(e.message);
        timer = setTimeout(poll, 3500);
      });
    }
    poll();
    return () => {clearTimeout(timer); controller.abort();};
  }, [pending]);
  const id = picked || state?.product || "terrain";
  const selected = products[id];
  const running = state?.busy || pending;
  const saved = state?.published?.[id];
  const current = manifest.layers.filter(l => l.regionalBase === id);
  const newer = saved && !current.some(l => l.regionalRevision === saved.revision);
  const missing = Object.keys(products).filter(key=>!state?.published?.[key]);
  const queue = state?.queue;
  async function start(product) {
    setPending(true);
    setError("");
    setStartError("");
    try {
      setState(await api("base-start",{product},token));
    } catch (e) {
      setStartError(e.message);
    } finally {setPending(false);}
  }
  return <section className="eco-preparation">
    <div>
      <label>Shared maps<select aria-label="Mainland product" value={id} onChange={e=>{setPicked(e.target.value); setStartError("");}}>
        {Object.entries(products).map(([key,row])=><option key={key} value={key}>{row.title}</option>)}
      </select></label>
      <p>{notes[id]}</p>
      <p>Prepare once for the 72 approved mainland municipalities. Your selection controls the display. Data exports include the full mainland.</p>
      <button type="button" className="eco-primary" onClick={()=>start(id)} disabled={!state || running || !token}>
        {state?.product === id && ["failed","paused"].includes(state.state) ? "Resume preparation" : saved ? "Check and update" : "Prepare mainland maps"}</button>
      {newer && <button onClick={()=>loadMaps(selected.layers)}>Load mainland maps</button>}
      {state && missing.length > 1 && !running && <details>
        <summary>Prepare all missing products</summary>
        <p>{missing.map(key=>products[key].title).join(" · ")}</p>
        <p>Allow {missing.reduce((total,k)=>total+products[k].workingGB,0)} GB for all listed products. Keep the viewer server open. Completed products are skipped.</p>
        <button type="button" onClick={()=>start("missing")} disabled={!token}>Start {missing.length} missing products</button>
      </details>}
    </div>
    <div aria-live="polite">
      <strong>{state?.product ? products[state.product]?.title : "Shared map preparation"}</strong>
      {error && <p role="alert">{error}</p>}
      {startError && <p className="eco-caution" role="alert">{startError}</p>}
      {state?.message && <p className={state.state === "failed" ? "eco-caution" : ""}>{state.message}</p>}
      {queue?.jobs?.length > 1 && <small>{queue.done.length} of {queue.jobs.length} products saved</small>}
      {Object.entries(queue?.errors || {}).filter(([key])=>key!==state.product).map(([key,message])=>
        <p className="eco-caution" key={key}>{products[key]?.title} · {message}</p>)}
      {running && <><progress aria-label="Mainland preparation" value={state?.total ? state.done : undefined} max={state?.total || 1}/>
        {state?.total > 0 && <small>{state.done} of {state.total} · current step</small>}</>}
      <p>One shared map product runs at a time. Monthly greenness and moisture imports can keep running.</p>
      <small>Allow about {selected.workingGB} GB of working space{state?.free && " · " + size(state.free) + " free"}. Keep 50 GB free.</small>
    </div>
    <div><strong>In this viewer</strong>
      {selected.layers.map(key => {
        const layer = manifest.layers.find(l=>l.id===key);
        return <p key={key}>{layer?.title || key} · {layer?.regionalBase ?
          layer.weatherDays ? layer.weatherDays.first + " – " + layer.weatherDays.last :
          layer.frames.length > 1 ? layer.frames.length+" surveys" :
          Number.isFinite(layer.frames[0].coverage) ? coveragePercent(layer.frames[0].coverage)+" mapped" : "Mainland" :
          layer?.frames?.length ? "Original area only" : "Awaiting preparation"}</p>;
      })}
      <small>{newer ? "New maps are ready to load." : "Check the layer details for survey gaps. A blank pixel stays unknown."}</small>
    </div>
  </section>;
}
