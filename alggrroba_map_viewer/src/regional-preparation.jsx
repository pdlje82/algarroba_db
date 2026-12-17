import React, { useEffect, useRef, useState } from "react";
import { api, number, size } from "./eco.js";
import { detailInterval, isDetailedJob } from "./regional-ndvi.js";
import { municipalityLocation } from "./location-labels.js";

const choices = {
  monthly: "Monthly NDVI · since 2008",
  rain: "Daily and monthly rainfall",
  catalogue: "Wildfire catalogue · 2008 onwards",
  terrain: "Elevation · 3D and slopes",
  osm: "OpenStreetMap · overlay and surroundings",
  structure: "Height and canopy · one study",
  hls: "Three-day NDVI · NASA HLS",
  "sentinel-2": "Sentinel-2 greenness · NDVI · 10 m",
  ndmi: "Sentinel-2 vegetation moisture · NDMI · 20 m",
};

function sameArea(ids, selected) {
  return ids.length === selected.length && ids.every(id => selected.includes(id));
}

function savedScope(region, status) {
  if (!status?.ids?.length) return null;
  if (sameArea(status.ids, region.ids)) return "active";
  if (!status.ids.every(id => region.ids.includes(id))) return null;
  if (sameArea(status.ids, region.pilot)) return "pilot";
  return status.ids.length === 1 ? status.ids[0] : null;
}

function taskPending(task) {
  return task?.state === "running" || task?.state === "busy";
}

// These jobs use the analysis worker and leave the regional import running.
function IndependentUpdate({ job, task, token, refresh, disabled }) {
  const osm = job === "regionalOsm";
  const [plan, setPlan] = useState(null);
  const [request, setRequest] = useState("");
  const [error, setError] = useState("");
  const pending = taskPending(task);
  useEffect(() => {
    if (pending) { setPlan(null); setError(""); }
  }, [pending]);

  async function prepare(action) {
    setRequest(action);
    setError("");
    try {
      const result = await api(action, { jobs: [job] }, token);
      setPlan(action === "preview" ? result : null);
    } catch (e) {
      setPlan(null);
      setError(e.message);
    } finally {
      setRequest("");
      if (action === "start") refresh();
    }
  }
  const confirm = plan && !plan.blocked && !plan.awaitingValidation;
  const title = osm ? "OpenStreetMap update" : "Landsat recovery";
  const action = osm ? (confirm ? "Confirm OpenStreetMap update" : "Check OpenStreetMap update")
    : (confirm ? "Recover Landsat files" : "Check missing Landsat files");
  return <div>
    {!plan && task.state !== "idle" && <div className="eco-progress" role="status" data-state={task.state}>
      <strong>{task.stage || (task.state === "busy" ? "Analysis busy" : title + " · " + task.state)}</strong>
      {task.detail && <p>{task.detail}</p>}
      {task.state === "running" && <progress aria-label={osm ? title : "Landsat file recovery"}
        max={task.total || 1} value={task.total ? task.done || 0 : undefined} />}
      {!osm && task.total > 0 && <small>{number(task.done || 0)} of {number(task.total)} files checked</small>}
      {osm && task.state === "running" && task.total > 0 && <small>{number(100 * (task.done || 0) / task.total, 1)}% of this step</small>}
      {task.issues?.length > 0 && <details>
        <summary>Recovery issues · {number(task.issues.length)}</summary>
        {task.issues.map((issue, index) => <p key={index}>{issue}</p>)}
      </details>}
    </div>}
    {plan && <>
      {plan.steps?.map(step => <p key={step}>{step}</p>)}
      {plan.awaitingValidation ? <strong role="status">Landsat files saved · Awaiting monthly validation</strong> :
        <p>Estimated download {size(plan.downloadBytes)} · Keep {size(plan.retainedBytes)}
          {osm && Number.isFinite(plan.workingBytes) && " · Working space " + size(plan.workingBytes)}</p>
      }
      {plan.blocked && <p className="eco-caution">{plan.blocked}</p>}
    </>}
    {error && <p className="eco-caution" role="alert">{error}</p>}
    {!pending && !plan?.awaitingValidation && <button type="button" className={confirm ? "eco-primary" : undefined}
      disabled={(disabled && (osm || !!confirm)) || !!request || !token} onClick={() => prepare(confirm ? "start" : "preview")}>
      {request === "preview" ? "Checking files…" : request === "start" ? (osm ? "Starting update…" : "Starting recovery…") : action}
    </button>}
    {plan && <button type="button" disabled={!!request} onClick={() => setPlan(null)}>{plan.awaitingValidation ? "Close" : "Cancel"}</button>}
    {!osm && !plan && <p>Check which files are already saved before downloading. The monthly import validates them during its final retry or when you resume it.</p>}
  </div>;
}

function PendingBatches({ status, resume, restore, token, refresh, disabled }) {
  const { pendingCount: count, pending = [] } = status;
  return <div className="regional-pending">
    <strong role="status">Monthly NDVI · {count} {count === 1 ? "batch" : "batches"} pending</strong>
    <p>{status.state === "running" && status.batchProgress?.retrying
      ? "Retrying missing images. Recovered batches leave this list automatically."
      : status.state === "running"
      ? "Preparation continues. The viewer retries missing images automatically at the end."
      : resume ? "Resume to retry missing images. Completed batches stay saved."
      : "Choose Monthly NDVI and the same area to retry missing images. Completed batches stay saved."}</p>
    <p>Affected maps remain provisional until all source checks pass.</p>
    {restore && <button type="button" onClick={restore}>Select previous area</button>}
    {status.landsatRepair && <IndependentUpdate key={status.ids?.join(",")} job="landsatRepair" task={status.landsatRepair}
      token={token} refresh={refresh} disabled={disabled} />}
    {pending.length > 0 && <details>
      <summary>View dates and errors{count > pending.length && ` · ${pending.length} of ${count}`}</summary>
      <ul>{pending.map(({ municipality, block, first, last, reason, scenes }) =>
        <li key={[municipality, block, first, last].join("/")}>
          <strong>{municipality} · {block}</strong>
          <time dateTime={first}>{first}</time> – <time dateTime={last}>{last}</time>
          <p>{reason}</p>
          {reason?.includes("qa_radsat") && <p>The saturation mask is needed to exclude unreliable Landsat pixels.</p>}
          {scenes?.map(scene => <code key={scene}>{scene}</code>)}
        </li>)}</ul>
    </details>}
  </div>;
}

function DownloadSources({ status }) {
  const { providers, providerAccess: access = {}, state } = status;
  const live = state === "running";
  if (!providers?.length) return null;
  const recovered = providers.reduce((sum, p) => sum + p.fallbacks, 0);
  return <section className="provider-list" aria-label="Download sources">
    <header><strong>Download sources</strong><span>{number(recovered)} alternate reads</span></header>
    {providers.map(p => {
      const active = live && p.active > 0;
      const waiting = Object.entries(live ? p.cooldown : {});
      const catalogueOnly = p.id === "usgs" && !access.usgs && !p.image;
      const badge = active ? "Receiving" : waiting.length ? "Cooling down"
        : catalogueOnly ? "Catalogue only"
        : p.id === "nasa" && !access.nasa ? "Token missing"
        : p.catalogue + p.image ? (live ? "Idle" : "Used") : p.errors ? "Check" : "Standby";
      return <details key={p.id} data-busy={active} data-wait={!!waiting.length}>
        <summary>
          <span className="provider-name">{p.name}</span>
          <span className="provider-badge">{badge}</span>
          <span className="provider-stats">
            <span>{number(p.catalogue)} lookups · {number(p.image)} reads</span>
            <span>{p.bytesReceived ? size(p.bytesReceived) : "0 B"}{live && " · " + (p.bytesPerSecond ? size(p.bytesPerSecond) : "0 B") + "/s"}</span>
            {!!p.errors && <b>{number(p.errors)} {p.errors === 1 ? "error" : "errors"}</b>}
          </span>
        </summary>
        <p>{number(p.fallbacks)} successful reads after switching provider.</p>
        {waiting.map(([op, seconds]) => <p key={op} className="eco-caution">
          Paused {op} requests · {seconds}s remaining
        </p>)}
        {p.lastError && <p className="provider-error">Last {p.lastOperation} error · {p.lastError}</p>}
        {catalogueOnly && <p>Scene searches are public. For direct Landsat downloads, save your USGS username and an{" "}
          <a href="https://www.usgs.gov/media/files/m2m-application-token-documentation" target="_blank" rel="noreferrer">M2M application token</a>{" "}
          as <code>{'{"username":"…","token":"…"}'}</code> in <code>%LOCALAPPDATA%\Algarroba\usgs-m2m.json</code>.
          This is optional. The viewer first tries the public Digital Earth Africa mirror.</p>}
        {p.id === "deafrica" && <p>Backup for Landsat bands that Microsoft cannot supply.
          The <a href="https://docs.digitalearthafrica.org/en/latest/platform_tools/direct_access.html"
            target="_blank" rel="noreferrer">public archive</a> includes satellite scenes extending into southern Spain.
          Only matching USGS files from the same processing date are accepted. No token is needed.</p>}
        {p.id === "nasa" && !access.nasa && <p>Save an Earthdata Login token in <code>%LOCALAPPDATA%\Algarroba\earthdata-token.txt</code> for NASA downloads.</p>}
      </details>;
    })}
    <small>Counts cover this run. Lookups find scenes. Reads fetch imagery and may cover a band, crop or day.
      Speed uses recent image transfers. A provider error can be recovered elsewhere.</small>
  </section>;
}

function BlockProgress({ blocks }) {
  if (!blocks) return null;
  const { ready, total, dates, withMaps } = blocks;
  if (!total) return <small>No areas outside the original archive need extending.</small>;
  const checked = ready * dates;
  return <div className="regional-batches">
    <strong>{number(ready)} of {number(total)} mainland blocks checked</strong>
    <progress aria-label="Mainland blocks checked" max={total} value={ready} />
    <small>{number(dates)} {dates === 1 ? "date" : "dates"} per block · Large municipalities can span several blocks.</small>
    {checked > 0 && <small>{number(withMaps)} of {number(checked)} checks have maps, including saved maps.
      {withMaps < checked && " Some dates have no usable observation in a block."}</small>}
  </div>;
}

function BatchProgress({ status }) {
  if (status.mainlandProgress) {
    const { ready, total, blocks } = status.mainlandProgress;
    return <div className="regional-batches">
      <strong>{number(ready)} of {number(total)} mainland source batches saved</strong>
      <progress aria-label="Mainland source batches saved" max={total} value={ready} />
      <small>{number(blocks)} blocks outside the original archive · Alborán excluded.
        Maps stay provisional until the source checks and gap filling finish.</small>
    </div>;
  }
  const batches = status.batchProgress;
  if (!batches) return null;
  const { ready, total, reused } = batches;
  return <div className="regional-batches">
    <strong>{number(ready)}{total ? " of " + number(total) : ""} source batches ready</strong>
    {total > 0 && <progress aria-label="Monthly source batches ready" max={total} value={ready} />}
    <small>{number(reused)} reused · {number(status.recoveredCount || 0)} recovered
      {total ? " · Batches vary in size" : " · Checking the area"}</small>
  </div>;
}

export function RegionalPreparation({ manifest, preparation, loadMaps, token, fire }) {
  const region = manifest.regional;
  const event = fire.allFeatures.find(item => item.id === preparation?.fire);
  const [job, setJob] = useState(preparation?.regionalJob || (event ? "comparison" : "monthly"));
  const pilot = region.pilot.every(id => region.ids.includes(id));
  // Switching between the two progress views must not overwrite an unconfirmed
  // municipality, interval or storage allowance with the other job's settings.
  const [drafts, setDrafts] = useState({});
  const moisture = manifest.layers.find(layer => layer.id === "ndmi")?.regionalMoisture;
  const defaults = detailInterval(job === "ndmi" ? moisture?.source : null);
  const { scope, first = defaults.first, through = defaults.through, limitGB } = drafts[job] || {};
  function edit(changes, product = job) {
    setDrafts(all => ({ ...all, [product]: { ...all[product], ...changes } }));
  }
  const [result, setResult] = useState(null);
  const [primary, setPrimary] = useState(null);
  const separate = Boolean(primary?.moisture);
  const monthlyRunning = primary?.job === "monthly" && primary.state === "running";
  const canSwitch = separate && (monthlyRunning || !taskPending(primary));
  const viewingMoisture = canSwitch && job === "ndmi";
  const status = viewingMoisture ? primary.moisture : primary;
  const other = viewingMoisture ? primary : primary?.moisture;
  const moistureRunning = taskPending(primary?.moisture);
  const [pollError, setPollError] = useState("");
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  const [busy, setBusy] = useState(false);
  const running = taskPending(status);
  const waiting = !viewingMoisture && moistureRunning && !running;
  const locked = !status || running || waiting;
  const osmControl = useRef(null);
  const showOsm = Boolean(status?.osmRefresh);
  const updatingOsm = job === "osm" && status?.osmRefresh?.state === "running";
  const detail = isDetailedJob(job);
  const one = job === "structure" && !event;
  const local = detail || job === "monthly" || one;
  const previous = status?.job === "monthly" ? savedScope(region, status) : null;
  const selected = scope ?? (job === "monthly" ? previous : null) ?? (pilot ? "pilot" : "active");
  const area = one && ["active","pilot"].includes(selected) ? region.ids[0] : selected;
  const ids = !local || area === "active" ? region.ids : area === "pilot" ? region.pilot : [area];
  const lastDetail = isDetailedJob(status?.job) && savedScope(region, status);
  const resume = status?.job === job && (previous || lastDetail && first === status.first && through === status.through)
    && sameArea(status.ids, ids) && ["partial", "paused", "failed"].includes(status.state);
  const key = JSON.stringify({ ids, jobs: [job], ...(event && ["comparison","structure"].includes(job) && {fire:event.id}),
    ...(limitGB != null && {limitGB}),
    ...(detail && {first, through}) });
  const plan = result?.key === key ? result.plan : null;
  const changesLimit = plan?.limitsGB && limitGB != null && limitGB !== plan.storedLimitGB;
  function restoreDetail(last) {
    edit({ scope: savedScope(region, last), first: last.first, through: last.through }, last.job);
  }
  function showProgress(next) {
    setPrimary(next);
    if (next.state === "running" && next.job === "monthly") {
      // The moisture shortcut stays selected even as the monthly job advances.
      setJob(current => next.moisture && current === "ndmi" ? current : "monthly");
      edit({ scope: savedScope(region, next) }, "monthly");
    } else if (next.state === "running" && Object.hasOwn(choices, next.job)) {
      setJob(next.job);
      if (isDetailedJob(next.job)) restoreDetail(next);
    }
    if (next.moisture?.state === "running") restoreDetail(next.moisture);
  }
  useEffect(() => {
    if (showOsm && preparation?.regionalJob === "osm") {
      osmControl.current?.scrollIntoView({ block: "nearest" });
    }
  }, [showOsm, preparation?.regionalJob]);
  useEffect(() => {
    if (!token || busy) return;
    const controller = new AbortController();
    let timer;
    function poll() {
      api("regional-status", null, token, controller.signal).then(next => {
        if (controller.signal.aborted) return;
        setPollError("");
        showProgress(next);
        if (taskPending(next) || taskPending(next.moisture) ||
            taskPending(next.landsatRepair) || taskPending(next.osmRefresh)) timer = setTimeout(poll, 1800);
      }).catch(() => {
        if (controller.signal.aborted) return;
        setPollError("Progress unavailable. Retrying in 3 seconds. Downloads may still be running.");
        timer = setTimeout(poll, 3000);
      });
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [token, attempt, busy, region]);
  useEffect(() => {
    setError("");
    setResult(null);
    if (!token || locked || busy || updatingOsm) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api("regional-plan", JSON.parse(key), token, controller.signal).then(plan => {
        if (!controller.signal.aborted) setResult({ plan, key });
      }).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    }, 140);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key, token, locked, monthlyRunning, updatingOsm, attempt]);
  async function start() {
    setBusy(true);
    setError("");
    try {
      showProgress(await api("regional-start", { ...JSON.parse(key), confirmed: plan.jobs,
        ...(changesLimit && {confirmLimitGB: limitGB}) }, token));
      edit({ limitGB: null });
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="eco-preparation">
    <div>
      <fieldset disabled={busy || (!canSwitch && running)} style={{ minWidth: 0 }}>
        <legend>Prepare missing data</legend>
        <label>Product<select aria-label="Regional product" value={job} onChange={e => setJob(e.target.value)}>
          {event && <option value="comparison" disabled={monthlyRunning || moistureRunning}>Before and after · {event.properties.name}</option>}
          {Object.entries(choices).map(([id,title]) => <option key={id} value={id}
            disabled={(monthlyRunning || moistureRunning) && id !== "ndmi" && !(id === "monthly" && monthlyRunning)}>{title}</option>)}
        </select></label>
        {local ? <label>Area<select aria-label="Preparation municipalities" disabled={locked} value={area} onChange={e => edit({scope:e.target.value})}>
          {!one && pilot && <option value="pilot">Pilot · Almería + Tabernas</option>}
          {!one && <option value="active">All active · {region.ids.length}</option>}
          {region.municipalities.map(m => <option key={m.id} value={m.id}>{municipalityLocation(m).label}</option>)}
        </select></label> : <p>{event && ["comparison","structure"].includes(job) ? event.properties.start + " · " + event.properties.name :
          "One shared product for all approved municipalities, including inactive ones."}</p>}
        {detail && <>{[["From", first, "first"], ["Through", through, "through"]].map(([label, day, field]) =>
          <label key={field}>{label}<input type="date" min="2017-01-01" value={day} disabled={locked} onChange={e => edit({[field]:e.target.value})} /></label>)}
          <small>Up to 366 days. Reuses the dates in the original archive.</small>
          {job === "ndmi" && <p>{moisture && <>Original moisture archive · {moisture.dates} dates from {moisture.source.first} to {moisture.source.through}. </>}
            This extends the 20 m moisture maps outside Andarax. To add new dates, import Vegetation moisture in Map import and load the maps first.</p>}
        </>}
        {job === "monthly" && <p>Saved maps are checked first. When a provider fails, the viewer tries matching imagery elsewhere.
          HLS before 2020 requires NASA Earthdata. Incomplete maps show observations only.</p>}
        {job === "monthly" && region.dynamics && <p>All ten vegetation dynamics layers update automatically from saved monthly maps.
          Annual maps need a full calendar year. Three-year greenness and variability need three consecutive years and the fire catalogue.
          Gap sensitivity waits for gap filling and validation.</p>}
        {["terrain", "osm"].includes(job) && <p>Includes a 20 km margin beyond the approved area. Changing the active municipalities reuses the saved maps.</p>}
      </fieldset>
      {monthlyRunning && separate && !viewingMoisture && !moistureRunning && <p>
        <button type="button" disabled={busy} onClick={() => setJob("ndmi")}>Review moisture import</button>{" "}
        <small>Runs separately where municipal boundaries are already prepared.</small>
      </p>}
      {taskPending(other) && <p className="eco-progress" role="status">
        {viewingMoisture ? "Monthly NDVI" : "Vegetation moisture"} · {other.stage || other.state}
        {other.blockProgress?.total > 0 ? " · " + number(other.blockProgress.ready) + "/" + number(other.blockProgress.total) + " blocks"
          : other.total > 0 && " · " + number(other.done || 0) + "/" + number(other.total) + (other.job === "ndmi" ? " in this block" : "")}{" "}
        <button type="button" disabled={busy} onClick={() => setJob(viewingMoisture ? "monthly" : "ndmi")}>
          {viewingMoisture ? "View monthly NDVI" : "View moisture"}
        </button>
      </p>}
      {waiting && <small>Wait for the moisture import to finish before starting another regional job.</small>}
      {showOsm && <fieldset ref={osmControl} style={{ minWidth: 0, marginTop: 8 }}>
        <legend>OpenStreetMap</legend>
        <IndependentUpdate job="regionalOsm" task={status.osmRefresh} token={token}
          refresh={() => retry(i => i + 1)} disabled={busy || moistureRunning || !!pollError} />
        <small>Updates separately during satellite imports. Existing tiles stay visible until the new map is ready.</small>
      </fieldset>}
    </div>
    <div>
      {pollError && <p className="eco-caution" role="alert">{pollError}</p>}
      {error && <p className="eco-caution" role="alert">{error} <button onClick={() => retry(attempt+1)}>Retry</button></p>}
      {status && status.state !== "idle" && <div className="eco-progress" role="status" data-state={status.state}>
        {status.job === "ndmi" && <small>{choices.ndmi} · {status.first} – {status.through}</small>}
        <BatchProgress status={status} />
        <BlockProgress blocks={status.blockProgress} />
        <strong>{status.stage || status.state}</strong>
        <p>{status.detail}</p>
        {running && <><progress aria-label="Regional progress" max={status.total || 1} value={status.total ? status.done : undefined} />
          <small>{status.total ? (status.done || 0) + " of " + status.total + " " + (status.progressUnit || "in this step") +
            (status.job === "ndmi" ? " in this block" : "") + " · " : ""}
            {Math.floor((status.seconds || 0)/3600)} h {Math.floor((status.seconds || 0)/60)%60} min elapsed</small></>}
        {!running && <button onClick={() => loadMaps([])}>Load saved maps</button>}
      </div>}
      {(status?.job === "monthly" || lastDetail) && <DownloadSources status={status} />}
      {lastDetail && !locked && <p>Last interval · {choices[status.job]} · {status.first} – {status.through}
        {" "}<button type="button" onClick={() => { setJob(status.job); restoreDetail(status); }}>Use this interval and area</button></p>}
      {running && status?.job === "monthly" && !status.providers && <p>This run started before provider switching was available.
        The next run will reuse completed downloads.</p>}
      {!locked && !updatingOsm && plan && <>
        {plan.steps.map(step => <p key={step}>{step}</p>)}
        {plan.blocked && <p className="eco-caution">{plan.blocked}</p>}
        {changesLimit && <p className="eco-caution">Confirming also saves a {limitGB} GB allowance for all regional maps.
          Existing files stay on disk.</p>}
        <button className="eco-primary" onClick={start} disabled={!status || busy || !!plan.blocked || !!error || !!pollError}>
          {changesLimit ? "Save allowance and prepare" : resume ? "Confirm and resume" : "Confirm and prepare"}</button>
      </>}
      {!plan && !locked && !updatingOsm && !error && <p>Checking saved maps and disk space…</p>}
    </div>
    <div>
      {status?.pendingCount > 0 && <PendingBatches status={status} resume={resume}
        token={token} refresh={() => retry(i => i + 1)} disabled={busy || moistureRunning || !!pollError}
        restore={!locked && !resume && previous && (() => { setJob("monthly"); edit({scope:previous}, "monthly"); })} />}
      {plan && !locked && !updatingOsm && <><strong>Estimated additional storage</strong>
        <p>Estimated download {size(plan.transfer)} · Keep {size(plan.retained)} · Working space {size(plan.working)}</p>
        {plan.monthlyReserve > 0 && <p>Also reserved for the running monthly NDVI import · {size(plan.monthlyReserve)}</p>}
        {detail && <small>Transfer includes source bands before reuse. Disk estimates use the number of dates,
          grid size and saved maps. Check a short interval first. Actual sizes vary with cloud cover and compression.</small>}
        {plan.limitsGB && <label>Regional storage allowance
          <select value={limitGB ?? plan.storedLimitGB} disabled={busy}
            onChange={event => edit({limitGB:Number(event.target.value)})}>
            {plan.limitsGB.map(value => <option key={value} value={value}>{value} GB{value === plan.storedLimitGB ? " · current" : ""}</option>)}
          </select></label>}
        <p>Regional files use {size(plan.used)} of {size(plan.limit)}. The drive has {size(plan.free)} free. At least {size(plan.reserve)} must remain free.</p></>}
      {!status?.pendingCount && <small>Downloads reuse saved files. Changing your selection keeps existing results. If interrupted, choose the same product and area to resume.</small>}
    </div>
  </section>;
}
