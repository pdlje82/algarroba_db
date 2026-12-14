import React, { useEffect, useState } from "react";
import { api, size } from "./eco.js";

const choices = {
  monthly: "Monthly NDVI · since 2008",
  rain: "Daily and monthly rainfall",
  catalogue: "Wildfire catalogue · 2008 onwards",
  terrain: "Elevation · 3D and slopes",
  osm: "OpenStreetMap · overlay and surroundings",
  structure: "Height and canopy · one study",
  hls: "Three-day NDVI · NASA HLS",
  "sentinel-2": "Sentinel-2 observations · 10 m",
};

function sameArea(ids, selected) {
  return ids.length === selected.length && ids.every(id => selected.includes(id));
}

function monthlyScope(region, status) {
  if (status?.job !== "monthly" || !status.ids?.length) return null;
  if (sameArea(status.ids, region.ids)) return "active";
  if (!status.ids.every(id => region.ids.includes(id))) return null;
  if (sameArea(status.ids, region.pilot)) return "pilot";
  return status.ids.length === 1 ? status.ids[0] : null;
}

function PendingBatches({ status, resume, restore }) {
  const { pendingCount: count, pending = [] } = status;
  return <div className="regional-pending">
    <strong role="status">Monthly NDVI · {count} {count === 1 ? "batch" : "batches"} pending</strong>
    <p>{status.state === "running"
      ? "Preparation continues. The viewer retries missing images automatically at the end."
      : resume ? "Resume to retry missing images. Completed batches stay saved."
      : "Choose Monthly NDVI and the same area to retry missing images. Completed batches stay saved."}</p>
    <p>Affected maps remain provisional until all source checks pass.</p>
    {restore && <button type="button" onClick={restore}>Select previous area</button>}
    {pending.length > 0 && <details>
      <summary>View dates and errors{count > pending.length && ` · ${pending.length} of ${count}`}</summary>
      <ul>{pending.map(({ municipality, block, first, last, reason, scenes }) =>
        <li key={[municipality, block, first, last].join("/")}>
          <strong>{municipality} · {block}</strong>
          <time dateTime={first}>{first}</time> – <time dateTime={last}>{last}</time>
          <p>{reason}</p>
          {scenes?.map(scene => <code key={scene}>{scene}</code>)}
        </li>)}</ul>
    </details>}
  </div>;
}

export function RegionalPreparation({ manifest, preparation, loadMaps, token, fire }) {
  const region = manifest.regional;
  const event = fire.allFeatures.find(item => item.id === preparation?.fire);
  const [job, setJob] = useState(preparation?.regionalJob || (event ? "comparison" : "monthly"));
  const pilot = region.pilot.every(id => region.ids.includes(id));
  const [scope, setScope] = useState(null);
  const [first, setFirst] = useState("2020-01-01");
  const [through, setThrough] = useState("2020-01-31");
  const [result, setResult] = useState(null);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  const [busy, setBusy] = useState(false);
  const running = status?.state === "running";
  const detail = job === "hls" || job === "sentinel-2";
  const one = job === "structure" && !event;
  const local = detail || job === "monthly" || one;
  const previous = monthlyScope(region, status);
  const selected = scope ?? (job === "monthly" ? previous : null) ?? (pilot ? "pilot" : "active");
  const area = one && ["active","pilot"].includes(selected) ? region.ids[0] : selected;
  const ids = !local || area === "active" ? region.ids : area === "pilot" ? region.pilot : [area];
  const resume = job === "monthly" && previous && sameArea(status.ids, ids) &&
    ["partial", "paused", "failed"].includes(status.state);
  const key = JSON.stringify({ ids, jobs: [job], ...(event && ["comparison","structure"].includes(job) && {fire:event.id}),
    ...(detail && {first, through}) });
  const plan = result?.key === key ? result.plan : null;
  useEffect(() => {
    if (!token || busy) return;
    const controller = new AbortController();
    let timer;
    function poll() {
      api("regional-status", null, token, controller.signal).then(next => {
        if (controller.signal.aborted) return;
        setStatus(next);
        if (next.state === "running") timer = setTimeout(poll, 1800);
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [token, attempt, busy]);
  useEffect(() => {
    if (!token || running || busy) return;
    setError("");
    setResult(null);
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api("regional-plan", JSON.parse(key), token, controller.signal).then(plan => {
        if (!controller.signal.aborted) setResult({ plan, key });
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 140);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key, token, running, attempt]);
  async function start() {
    setBusy(true);
    setError("");
    try {
      setStatus(await api("regional-start", { ...JSON.parse(key), confirmed: plan.jobs }, token));
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="eco-preparation">
    <fieldset disabled={busy || running}>
      <legend>Prepare missing data</legend>
      <label>Product<select aria-label="Regional product" value={job} onChange={e => setJob(e.target.value)}>
        {event && <option value="comparison">Before and after · {event.properties.name}</option>}
        {Object.entries(choices).map(([id,title]) => <option key={id} value={id}>{title}</option>)}
      </select></label>
      {local ? <label>Area<select aria-label="Preparation municipalities" value={area} onChange={e => setScope(e.target.value)}>
        {!one && pilot && <option value="pilot">Pilot · Almería + Tabernas</option>}
        {!one && <option value="active">All active · {region.ids.length}</option>}
        {region.municipalities.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select></label> : <p>{event && ["comparison","structure"].includes(job) ? event.properties.start + " · " + event.properties.name :
        "One shared product for all approved municipalities, including inactive ones."}</p>}
      {detail && <>{[["From", first, setFirst], ["Through", through, setThrough]].map(([label, day, update]) =>
        <label key={label}>{label}<input type="date" min="2017-01-01" value={day} onChange={e => update(e.target.value)} /></label>)}
        <small>Up to 366 days. Reuses the dates in the original archive.</small></>}
      {job === "monthly" && <p>Reuses the original archive. Landsat and public HLS batches run first. Earlier HLS requires NASA Earthdata access. Until all inputs are ready, only observations are shown.</p>}
      {["terrain", "osm"].includes(job) && <p>Includes a 20 km margin beyond the approved area. Changing the active municipalities reuses the saved maps.</p>}
    </fieldset>
    <div>
      {error && <p className="eco-caution" role="alert">{error} <button onClick={() => retry(attempt+1)}>Retry</button></p>}
      {status && status.state !== "idle" && <div className="eco-progress" role="status" data-state={status.state}>
        <strong>{status.stage || status.state}</strong>
        <p>{status.detail}</p>
        {running && <><progress aria-label="Regional progress" max={status.total || 1} value={status.total ? status.done : undefined} />
          <small>{status.total ? (status.done || 0) + " of " + status.total + " · " : ""}{Math.floor((status.seconds || 0)/60)} min elapsed</small></>}
        {!running && <button onClick={() => loadMaps([])}>Load saved maps</button>}
      </div>}
      {!running && plan && <>
        {plan.steps.map(step => <p key={step}>{step}</p>)}
        {plan.blocked && <p className="eco-caution">{plan.blocked}</p>}
        <button className="eco-primary" onClick={start} disabled={!status || busy || !!plan.blocked || !!error}>
          {resume ? "Confirm and resume" : "Confirm and prepare"}</button>
      </>}
      {!plan && !running && !error && <p>Checking saved maps and disk space…</p>}
    </div>
    <div>
      {status?.pendingCount > 0 && <PendingBatches status={status} resume={resume}
        restore={!running && !resume && previous && (() => { setJob("monthly"); setScope(previous); })} />}
      {plan && !running && <><strong>Estimated additional storage</strong>
        <p>Estimated download {size(plan.transfer)} · Keep {size(plan.retained)} · Working space {size(plan.working)}</p>
        <p>Regional files use {size(plan.used)} of {size(plan.limit)}. The drive has {size(plan.free)} free. At least {size(plan.reserve)} must remain free.</p></>}
      {!status?.pendingCount && <small>Downloads reuse saved files. Changing your selection keeps existing results. If interrupted, choose the same product and area to resume.</small>}
    </div>
  </section>;
}
