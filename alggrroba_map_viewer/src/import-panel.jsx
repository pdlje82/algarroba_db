import React, { useEffect, useRef, useState } from "react";
import { niceDate } from "./timeline.js";

const count = new Intl.NumberFormat();
const decimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const percentage = new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 });
const earthdataTokenFile = "%LOCALAPPDATA%\\Algarroba\\earthdata-token.txt";
const earthdataTokenHelp = "https://urs.earthdata.nasa.gov/documentation/for_users/user_token";
const states = {
  idle: "Ready",
  starting: "Starting",
  running: "Running",
  busy: "Archive in use",
  paused: "Ready to resume",
  failed: "Failed",
  blocked: "Blocked",
  complete: "Complete",
  review: "On hold",
};

async function requestImport(area, options, suffix = "") {
  const response = await fetch("/api/import/" + area + suffix, options).catch((error) => {
    if (error.name === "AbortError") throw error;
    throw new Error("Check that the map viewer's command window is open. The panel will reconnect automatically.");
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) throw new Error(payload?.error || "The map viewer could not return the import status.");
  return payload;
}

function ImportNotice({ title, children, tone = "error" }) {
  return <div className="import-notice" data-tone={tone} role={tone === "error" ? "alert" : "status"}>
    <strong>{title}</strong>
    {children && <div className="import-notice-detail">{children}</div>}
  </div>;
}

function ImportCard({ title, state, kind = "download", job, error, children }) {
  return <section className="import-card" data-kind={kind} data-import-job={job} aria-label={title} tabIndex={-1}>
    <div className="import-card-heading">
      <h3>{title}</h3>
      {states[state] && <span className="import-state" data-state={state}>{states[state]}</span>}
    </div>
    {error && <ImportNotice title="Import action failed">{error}</ImportNotice>}
    {children}
  </section>;
}

function JobProgress({ job, label }) {
  const hasTotal = job.total > 0;
  return <div className="import-job-progress">
    <div className="import-progress-label" role="status">
      <strong>{job.stage || "Starting…"}</strong>
      {hasTotal && <span>{count.format(job.done || 0)} / {count.format(job.total)} {job.progressUnit || "items"}</span>}
    </div>
    <progress aria-label={label} value={hasTotal ? job.done || 0 : undefined} max={hasTotal ? job.total : undefined} />
    {job.detail && <p className="import-range">{job.detail}</p>}
  </div>;
}

function ImportProducts({ groups, chosen, disabled, update, review, running }) {
  return <details className="import-products" open={review || undefined}>
    <summary>Layers to import <span>{chosen.length} selected</span></summary>
    {running && <p className="import-range">Selection applies to the next import.</p>}
    <div className="import-product-list">
      {groups.map((group) => <fieldset disabled={disabled} key={group.label}>
        <legend>{group.label}</legend>
        {group.items.map(({ id, label }) => <label key={id}>
          <input type="checkbox" checked={chosen.includes(id)} onChange={() => update(id)} />{label}
        </label>)}
      </fieldset>)}
    </div>
  </details>;
}

function formatBytes(bytes) {
  if (bytes >= 1024 ** 3) return `${decimal.format(bytes / 1024 ** 3)} GiB`;
  if (bytes >= 1024 ** 2) return `${decimal.format(bytes / 1024 ** 2)} MiB`;
  if (bytes >= 1024) return `${decimal.format(bytes / 1024)} KiB`;
  return `${count.format(bytes)} B`;
}

function TransferDetails({ transfer }) {
  const bands = (transfer.bandsTotal || 0) - (transfer.bandsSkipped || 0);
  return <div className="import-transfer">
    {bands > 0 && <>
      <div className="import-progress-label"><span>Source bands read</span>
        <strong>{count.format(transfer.bandsRead)} / {count.format(bands)}</strong>
      </div>
      <progress aria-label="Source bands read" value={transfer.bandsRead} max={bands} />
    </>}
    {transfer.bandsSkipped > 0 && <p className="import-range">{count.format(transfer.bandsSkipped)} bands skipped.</p>}
    {transfer.from && transfer.bytesReceived != null && <dl className="import-metrics import-transfer-metrics">
      <div><dt>Received this window</dt><dd>{formatBytes(transfer.bytesReceived)}</dd></div>
      {transfer.bytesPerSecond != null && <div><dt>Recent transfer rate</dt><dd>{formatBytes(transfer.bytesPerSecond)}/s</dd></div>}
    </dl>}
  </div>;
}

function RecentImportLog({ entries, title = "Recent import log" }) {
  const recent = [...entries].reverse().filter((entry, index, list) => entry.text !== list[index - 1]?.text);
  return <details className="import-log">
    <summary>{title}</summary>
    {recent.length ? <ol aria-label="Import log entries">
      {recent.map(({ time, text, issue }, index) => <li className={issue ? "import-log-issue" : ""} key={index}>
        {time && <time>{time}</time>}<span>{text}</span>
      </li>)}
    </ol> : <p className="import-range">No import messages yet.</p>}
  </details>;
}

function GapFillControls({ status, loadedRevision, pending, offline, begin, load, error }) {
  const building = pending || status.state === "running";
  return <ImportCard title="Gap-filled NDVI" job="gapFill" state={pending ? "starting" : status.state} kind="local" error={error}>
    <p className="import-range">Fills gaps in the saved Sentinel-2 maps already on disk.</p>
    <p className="import-range">{status.preview ? "Preview from saved maps · " : ""}
      {count.format(status.captures)} of {count.format(status.sourceCaptures)} saved captures ready</p>
    {status.state === "failed" && !building
      ? <ImportNotice title="Gap-filled maps could not be built">{status.detail || "Start the build again to retry."}</ImportNotice>
      : status.detail && <p className="import-range">{status.detail}</p>}
    <div className="import-actions">
      <button onClick={begin} disabled={building || offline || status.state === "complete"}>
        {building ? "Building gap-filled maps…" : status.captures ? "Update gap-filled maps" : "Build gap-filled maps"}
      </button>
      <button onClick={load} disabled={!status.revision || status.revision === loadedRevision}>Load gap-filled maps</button>
    </div>
  </ImportCard>;
}

function SupplementalNdvi({ status, busy, offline, begin, load, error }) {
  const running = busy || status.state === "running";
  const hasLandsat = status.landsatTotal != null;
  const reports = status.reports ?? [];
  return <ImportCard title="Additional NDVI captures" job="extraNdvi" state={busy ? "starting" : status.state} error={error}>
    <p className="import-range">Downloads extra clear Sentinel-2 observations from Element 84 Earth Search. Screens Landsat coverage through Microsoft Planetary Computer.</p>
    {status.total != null && <>
      {running && <JobProgress job={{ stage: "Screening Sentinel-2", done: status.examined, total: status.total, progressUnit: "dates checked" }}
        label="Additional Sentinel-2 dates checked" />}
      <p className="import-range">{count.format(status.imported)} captures added · {count.format(status.examined)} Sentinel-2 dates checked</p>
    </>}
    {hasLandsat && <>
      {running && <JobProgress job={{ stage: "Screening Landsat", done: status.landsatChecked, total: status.landsatTotal, progressUnit: "dates checked" }}
        label="Landsat dates checked" />}
      <p className="import-range">{count.format(status.landsatOpportunities ?? 0)} Landsat dates with clear pixels in Sentinel-2 gaps
        {status.landsatPending > 0 && ` · ${count.format(status.landsatPending)} awaiting Sentinel-2`}</p>
    </>}
    {status.state === "failed" && !running
      ? <ImportNotice title="Additional captures could not be screened">{status.detail || "Resume screening to retry."}</ImportNotice>
      : status.detail && <p className="import-range">{status.detail}</p>}
    {(status.retry > 0 || status.landsatRetry > 0) && <ImportNotice tone="warning" title="Source dates need a retry">
      {[status.retry > 0 && `${count.format(status.retry)} Sentinel-2`, status.landsatRetry > 0 && `${count.format(status.landsatRetry)} Landsat`]
        .filter(Boolean).join(" · ")}
    </ImportNotice>}
    <div className="import-actions">
      <button onClick={begin} disabled={offline || running || status.state === "complete"}>
        {running ? "Screening dates…" : ["paused", "failed"].includes(status.state) ? "Resume screening" : status.state === "complete" ? "Screening complete" : "Find additional captures"}
      </button>
      {status.imported > 0 && <button onClick={load}>Load NDVI captures</button>}
    </div>
    {reports.length > 0 && <div className="import-actions import-report">
      {reports.map((name) => <a href={`/api/archives/andarax/${name}`} key={name}>
        {name.endsWith(".csv") ? "Landsat dates (CSV)" : "Landsat gap map (GeoTIFF)"}
      </a>)}
      {status.phase !== "complete" && <span className="import-range">Partial assessment</span>}
    </div>}
  </ImportCard>;
}

const seriesLabels = {
  hls: { title: "NASA HLS · three-day NDVI", start: "Import and build HLS", load: "Load HLS maps" },
  monthly: { title: "Monthly NDVI since 2008", start: "Backfill and build monthly NDVI", load: "Load monthly NDVI" },
  saved: { title: "Three-day NDVI from saved Sentinel-2", start: "Build from saved maps", load: "Load saved three-day NDVI" },
};

function NdviSeriesControl({ source, job, loaded, pending, offline, begin, load, error }) {
  const { title, start, load: loadLabel } = seriesLabels[source];
  const monthly = source === "monthly";
  const hls = source === "hls";
  const building = pending === source || job.state === "running";
  const tokenMissing = monthly && !job.earthdata && !building;
  const failed = !building && job.state === "failed";
  const blocked = !building && job.state === "blocked";
  const hlsProvider = job.earthdata ? "NASA Earthdata (LP DAAC)" : "Microsoft Planetary Computer (public mirror from 2020)";
  const progressUnit = job.progressUnit || {
    "Preparing clear observations": source === "saved" ? "saved Sentinel-2 dates prepared" : "HLS acquisition dates prepared",
    "Rendering three-day maps": "three-day maps rendered",
  }[job.stage];
  const state = pending === source ? "starting" : tokenMissing && !failed ? "blocked" : job.state;

  return <ImportCard title={title} job={source} state={state} kind={source === "saved" ? "local" : "download"} error={error}>
    {hls && <p className="import-range">Reads HLS v2.0 quality flags and red and near-infrared Landsat and Sentinel-2 bands via {hlsProvider}. Builds three-day greenness maps.</p>}
    {monthly && <p className="import-range">Reuses saved imagery. Downloads missing USGS Landsat, Copernicus Sentinel-2 and NASA HLS observations, then builds one map per month.</p>}
    {source === "saved" && <p className="import-range">Uses locally saved Copernicus Sentinel-2 maps to build three-day greenness maps.</p>}
    {monthly && <details className="import-details">
      <summary>Source providers and processing</summary>
      <p className="import-range">Landsat Collection 2 comes from Microsoft Planetary Computer, Sentinel-2 from Element 84 Earth Search, and historical HLS from NASA Earthdata (LP DAAC). The build restores omitted crop areas from original imagery before estimating gaps.</p>
    </details>}
    {job.frames > 0 && <p className="import-saved"><strong>Saved maps</strong>
      <span>{count.format(job.frames)} {monthly ? "months" : "three-day windows"} through {niceDate(job.readyThrough)}</span>
    </p>}
    {job.state === "running" && job.start && job.through && <p className="import-range">
      <strong>Current run</strong> {niceDate(job.start)} – {niceDate(job.through)}
    </p>}
    {monthly && job.earthdata && !building && <p className="import-range">NASA Earthdata token found.</p>}
    {hls && !job.earthdata && <details className="import-details">
      <summary>Use NASA Earthdata for earlier HLS coverage</summary>
      <p className="import-range">Save a NASA Earthdata user token on one line in <code>{earthdataTokenFile}</code>.{" "}
        <a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a></p>
    </details>}
    {(failed || blocked || tokenMissing) && <ImportNotice tone={failed ? "error" : "warning"}
      title={failed ? "Preparation failed" : tokenMissing ? "Earthdata token required" : "Preparation blocked"}>
      {(failed || blocked) && <p>{job.detail || job.stage || "Start the build again to retry."}</p>}
      {tokenMissing && <p>
        Save your NASA Earthdata user token on one line in <code>{earthdataTokenFile}</code>, then start the build.
        {" "}<a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a>
      </p>}
    </ImportNotice>}
    {building && <JobProgress job={job.state === "running" ? { ...job, progressUnit } : {}} label={title + " progress"} />}
    <div className="import-actions">
      <button onClick={() => begin(source)} disabled={building || !!pending || offline || !job.available}>{building ? "Preparing…" : start}</button>
      <button onClick={() => load(job.layer)} disabled={!job.revision || loaded === job.revision}>{loadLabel}</button>
    </div>
  </ImportCard>;
}

function WildfireImport({ status, loaded, pending, offline, begin, load, error }) {
  const running = pending || status.state === "running";
  const progress = Number(status.total) || 0;
  const failed = !running && (status.failure || status.state === "failed");
  return <ImportCard title="Wildfires and historical Landsat NDVI" job="wildfires" state={pending ? "starting" : status.state} error={error}>
    <p className="import-range">Downloads fire records from REDIAM, Copernicus EMS and EFFIS, plus USGS Landsat imagery for historical NDVI and fire comparisons.</p>
    <p className="import-range">{count.format(status.events)} wildfire records · {count.format(status.months)} / 108 Landsat months ready · {count.format(status.comparisons)} paired comparisons</p>
    {!failed && status.stage && <p className="import-range">{status.stage}{status.detail && " · " + status.detail}
      {running && progress > 0 && " · " + count.format(status.done) + " / " + count.format(progress)}</p>}
    {running && <progress aria-label="Wildfire preparation progress" value={progress ? status.done : undefined} max={progress || 1} />}
    {failed && <ImportNotice title="Wildfire import failed">
      {status.failure || status.detail || "Resume the wildfire import to retry."}
    </ImportNotice>}
    <div className="import-actions">
      <button onClick={begin} disabled={!status.available || running || offline}>
        {running ? "Preparing wildfire history…" : status.state === "paused" || status.state === "failed" ? "Resume wildfire import"
          : status.revision ? "Update wildfire history" : "Start wildfire import"}
      </button>
      <button onClick={load} disabled={!status.revision || status.revision === loaded}>Load wildfire maps</button>
    </div>
    {status.recentLog?.length > 0 && <RecentImportLog entries={status.recentLog} title="Wildfire preparation log" />}
  </ImportCard>;
}

export function ImportPanel({ area, loadedRevision, loadedGapRevision, loadedSeries, loadedWildfires, loadMaps,
  onStatusChange, importTarget }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState(null);
  const [pending, setPending] = useState(false);
  const [pendingGap, setPendingGap] = useState(false);
  const [pendingExtra, setPendingExtra] = useState(false);
  const [pendingSeries, setPendingSeries] = useState(null);
  const [pendingWildfires, setPendingWildfires] = useState(false);
  const [connectionError, setConnectionError] = useState("");
  const [actionError, setActionError] = useState(null);
  const [selection, setSelection] = useState(null);
  const saves = useRef(Promise.resolve());
  const toggle = useRef(null);
  const panel = useRef(null);
  const focusedTarget = useRef(null);

  useEffect(() => {
    onStatusChange?.({ area, status: connectionError ? null : status });
  }, [area, status, connectionError, onStatusChange]);

  useEffect(() => {
    if (!importTarget || focusedTarget.current === importTarget) return;
    if (!open) {
      setOpen(true);
      return;
    }
    const container = panel.current;
    if (!container) return;
    if (!status && !connectionError) {
      container.focus({ preventScroll: true });
      return;
    }
    const card = container.querySelector(`[data-import-job="${importTarget.job}"]`);
    const disclosure = card?.closest("details");
    if (disclosure) disclosure.open = true;
    if (importTarget.job === "selected") {
      const products = card?.querySelector(".import-products");
      if (products) products.open = true;
    }
    const target = card || container;
    target.focus({ preventScroll: true });
    container.scrollTop = card ? container.scrollTop + card.getBoundingClientRect().top - container.getBoundingClientRect().top - 12 : 0;
    focusedTarget.current = importTarget;
  }, [importTarget, open, status, connectionError]);

  useEffect(() => {
    if (pending) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const next = await requestImport(area, { signal: controller.signal });
        if (!controller.signal.aborted) {
          setStatus(next);
          setConnectionError("");
        }
      } catch (error) {
        if (!controller.signal.aborted) setConnectionError(error.message);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 3500);
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [area, pending]);

  const chosen = selection ?? status?.preferredProducts ?? [];

  function selectionRequest(products) {
    return { method: "POST", headers: { "X-Map-Import-Token": status.token, "Content-Type": "application/json" },
      body: JSON.stringify({ products }) };
  }

  function updateProduct(id) {
    const updated = chosen.includes(id) ? chosen.filter((key) => key !== id) : [...chosen, id];
    setSelection(updated);
    setActionError(null);
    saves.current = saves.current.then(() => requestImport(area, selectionRequest(updated), "/selection"))
      .catch((error) => setActionError({ job: "selected", message: error.message }));
  }

  async function begin() {
    setPending(true);
    setActionError(null);
    try {
      await saves.current;
      setStatus(await requestImport(area, selectionRequest(chosen)));
    } catch (error) {
      setActionError({ job: "selected", message: error.message });
    } finally {
      setPending(false);
    }
  }

  async function beginAnalysis(suffix, field, setPendingAction) {
    setPendingAction(true);
    setActionError(null);
    try {
      const result = await requestImport(area, {
        method: "POST", headers: { "X-Map-Import-Token": status.token },
      }, suffix);
      setStatus((previous) => ({ ...previous, [field]: result[field] }));
    } catch (error) {
      setActionError({ job: field, message: error.message });
    } finally {
      setPendingAction(false);
    }
  }

  async function beginSeries(source) {
    setPendingSeries(source);
    setActionError(null);
    try {
      const result = await requestImport(area, {
        method: "POST", headers: { "X-Map-Import-Token": status.token },
      }, "/ndvi-series/" + source);
      setStatus((previous) => ({ ...previous, ndviSeries: { ...previous.ndviSeries, [source]: result.ndviSeries } }));
    } catch (error) {
      setActionError({ job: source, message: error.message });
    } finally {
      setPendingSeries(null);
    }
  }

  const running = status?.state === "running";
  const starting = pending || status?.state === "starting";
  const lastProducts = status?.products ?? [];
  const complete = status?.state === "complete" && chosen.length === lastProducts.length
    && chosen.every((key) => lastProducts.includes(key));
  const busy = status?.state === "busy";
  const review = status?.state === "review";
  const windowProgress = Boolean(status?.totalWindows);
  const total = (windowProgress ? status?.totalWindows : status?.totalReferences) ?? 0;
  const done = (windowProgress ? status?.checkedWindows : status?.readyReferences) ?? 0;
  const ratio = total ? done / total : 0;
  const progress = percentage.format(ratio);
  const action = review ? "On hold" : starting ? "Starting import…" : running ? "Import running" : complete ? "Up to date"
    : busy ? "Archive in use" : status?.state === "idle" ? "Start import" : "Resume import";
  const activity = status?.activity;
  const failed = status?.state === "failed";
  const products = (status?.productGroups ?? []).flatMap((group) => group.items);
  const preferredLayers = products.filter((item) => chosen.includes(item.id)).flatMap((item) => item.layers);
  const activeProducts = products.filter((item) => lastProducts.includes(item.id));
  const nextProducts = products.filter((item) => chosen.includes(item.id));
  const selectionChanged = lastProducts.length !== chosen.length || chosen.some((id) => !lastProducts.includes(id));
  const names = (items) => items.map(({ label }) => label).join(", ");
  const activeJobs = [running || starting, status?.wildfires?.state === "running" || pendingWildfires,
    status?.extraNdvi?.state === "running" || pendingExtra, status?.gapFill?.state === "running" || pendingGap,
    ...Object.entries(status?.ndviSeries ?? {}).map(([source, job]) => job.state === "running" || source === pendingSeries)]
    .filter(Boolean).length;
  const errorFor = (job) => actionError?.job === job ? actionError.message : null;
  const hasGapFill = status?.gapFill?.sourceCaptures > 0;
  const savedSeries = status?.ndviSeries?.saved;
  const showLocal = pendingSeries === "saved" || pendingGap || ["running", "failed"].includes(savedSeries?.state)
    || ["running", "failed"].includes(status?.gapFill?.state) || errorFor("saved") || errorFor("gapFill");

  function closeOnEscape(event) {
    if (open && event.key === "Escape") {
      setOpen(false);
      toggle.current.focus();
    }
  }

  return (
    <div className="import-control" onKeyDown={closeOnEscape}>
      <button ref={toggle} className="import-toggle" aria-expanded={open} aria-controls="satellite-import-panel" onClick={() => setOpen(!open)}>
        Map import{activeJobs > 0 && <span className="import-badge" aria-hidden="true">{activeJobs} active</span>}
      </button>
      {open && (
        <section ref={panel} className="import-panel" id="satellite-import-panel" aria-labelledby="satellite-import-heading" tabIndex={-1}>
          <div className="import-heading">
            <h2 id="satellite-import-heading">Map import</h2>
          </div>
          {connectionError && <ImportNotice title="Import status unavailable">{connectionError}</ImportNotice>}
          {!status && !connectionError && <p className="import-range">Reading import status…</p>}
          {status && <div className="import-cards">
            <ImportCard title="Selected map layers" job="selected" state={pending ? "starting" : status.state} error={errorFor("selected")}>
              {activeProducts.length > 0 && <p className="import-range">
                <strong>{running ? "This run" : "Progress for"}</strong> {names(activeProducts)}
              </p>}
              {selectionChanged && <p className="import-range"><strong>Next run</strong> {names(nextProducts) || "Choose layers to import"}</p>}
              {windowProgress && <p className="import-range">Twice-weekly Copernicus Sentinel-2 via Element 84 Earth Search</p>}
              <div className="import-progress-label">
                <span>{count.format(done)} of {count.format(total)} {windowProgress ? "Sentinel-2 windows checked" : "map products ready"}</span>
                <strong>{progress}</strong>
              </div>
              <progress aria-label={windowProgress ? "Twice-weekly import progress" : "Selected layers progress"} value={done} max={total || 1} />
              {windowProgress && <p className="import-range">{niceDate(status.start)} – {niceDate(status.through)}</p>}
              {!review && (failed || status.failure) && <ImportNotice title="Selected layers import failed">
                {status.failure || "Resume the import to retry unfinished downloads."}
              </ImportNotice>}
              {status.failedWindows > 0 && <ImportNotice tone="warning" title="Incomplete downloads">
                <p>{count.format(status.failedWindows)} {status.failedWindows === 1 ? "window needs" : "windows need"} a retry.</p>
                {status.retryDetail && status.retryDetail !== status.failure && <p>{status.retryDetail}</p>}
              </ImportNotice>}
              {windowProgress && <p className="import-saved">
                <strong>Saved captures</strong>
                <span>{count.format(status.captures)}{status.latestCapture && " · Latest " + niceDate(status.latestCapture)}</span>
              </p>}
              {activity && <p className="import-range">{activity.label}</p>}
              {(activity?.from || activity?.capture || status.transfer || windowProgress && area === "andarax") &&
                <details className="import-details import-transfer-details">
                  <summary>Transfer details</summary>
                  {activity?.from && <p className="import-range">{niceDate(activity.from)} – {niceDate(activity.through)}</p>}
                  {activity?.capture && <p className="import-range">Selected capture {niceDate(activity.capture)}</p>}
                  {status.transfer && <TransferDetails transfer={status.transfer} />}
                  {windowProgress && area === "andarax" && <p className="import-range">
                    {count.format(status.reusedCaptures)} captures using saved data
                  </p>}
                </details>}
              {status.productGroups && <ImportProducts groups={status.productGroups} chosen={chosen} update={updateProduct}
                disabled={busy || starting || !!connectionError} review={review} running={running} />}
              <div className="import-actions">
                <button className="import-start" onClick={begin} disabled={!chosen.length || !!connectionError || running || busy || starting || complete || review}>{action}</button>
                <button onClick={() => loadMaps(preferredLayers)} disabled={review || !status.revision || status.revision === loadedRevision}>Load new maps</button>
              </div>
              <RecentImportLog entries={status.recentLog || []} />
            </ImportCard>
            {["hls", "monthly"].map((source) => status.ndviSeries?.[source] && <NdviSeriesControl key={source}
              source={source} job={status.ndviSeries[source]} loaded={loadedSeries?.[source]} pending={pendingSeries}
              error={errorFor(source)} offline={!!connectionError} begin={beginSeries} load={(id) => loadMaps([id])} />)}
            {status.wildfires && <WildfireImport status={status.wildfires} loaded={loadedWildfires}
              pending={pendingWildfires} error={errorFor("wildfires")} offline={!!connectionError}
              begin={() => beginAnalysis("/wildfires", "wildfires", setPendingWildfires)}
              load={() => loadMaps(["ndvi-3day-saved"])} />}
            {status.extraNdvi && <SupplementalNdvi status={status.extraNdvi} busy={pendingExtra}
              error={errorFor("extraNdvi")} offline={!!connectionError}
              begin={() => beginAnalysis("/extra-ndvi", "extraNdvi", setPendingExtra)} load={() => loadMaps(["ndvi"])} />}
            {(savedSeries || hasGapFill) && <details className="import-local-builds" open={Boolean(showLocal) || undefined}>
              <summary>Builds from saved maps</summary>
              {savedSeries && <NdviSeriesControl source="saved" job={savedSeries} loaded={loadedSeries?.saved}
                pending={pendingSeries} error={errorFor("saved")} offline={!!connectionError}
                begin={beginSeries} load={(id) => loadMaps([id])} />}
              {hasGapFill && <GapFillControls status={status.gapFill} loadedRevision={loadedGapRevision}
                pending={pendingGap} error={errorFor("gapFill")} offline={!!connectionError}
                begin={() => beginAnalysis("/gap-fill", "gapFill", setPendingGap)} load={() => loadMaps(["ndvi-filled"])} />}
            </details>}
          </div>}
        </section>
      )}
    </div>
  );
}
