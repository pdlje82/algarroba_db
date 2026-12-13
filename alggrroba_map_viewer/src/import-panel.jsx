import React, { useEffect, useRef, useState } from "react";
import { niceDate } from "./timeline.js";

const count = new Intl.NumberFormat();
const decimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const percentage = new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 });
const earthdataTokenFile = "%LOCALAPPDATA%\\Algarroba\\earthdata-token.txt";
const earthdataTokenHelp = "https://urs.earthdata.nasa.gov/documentation/for_users/user_token";
const states = {
  idle: "Ready to start",
  starting: "Starting",
  running: "Running",
  busy: "Archive in use",
  paused: "Ready to resume",
  failed: "Needs attention",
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

function GapFillControls({ status, loadedRevision, pending, offline, begin, load }) {
  const building = pending || status.state === "running";
  return <section className="import-gap" aria-label="Gap-filled NDVI">
    <h3>Gap-filled NDVI</h3>
    <p className="import-range">Locally saved Copernicus Sentinel-2 observations from Element 84 Earth Search.</p>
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
  </section>;
}

function SupplementalNdvi({ status, busy, offline, begin, load }) {
  const running = busy || status.state === "running";
  const hasLandsat = status.landsatTotal != null;
  const reports = status.reports ?? [];
  return <section className="import-gap" aria-label="Additional NDVI captures">
    <h3>Additional NDVI captures</h3>
    <p className="import-range">Checks Copernicus Sentinel-2 from Element 84 Earth Search and screens Landsat coverage through Microsoft Planetary Computer.</p>
    {status.total != null && <>
      <div className="import-progress-label">
        <span>{count.format(status.examined)} of {count.format(status.total)} Sentinel-2 dates checked</span>
      </div>
      <progress aria-label="Additional Sentinel-2 dates checked" value={status.examined} max={status.total || 1} />
      <p className="import-range">{count.format(status.imported)} captures added</p>
    </>}
    {hasLandsat && <>
      <div className="import-progress-label">
        <span>{count.format(status.landsatChecked)} of {count.format(status.landsatTotal)} Landsat dates checked</span>
      </div>
      <progress aria-label="Landsat dates checked" value={status.landsatChecked} max={status.landsatTotal || 1} />
      <p className="import-range">{count.format(status.landsatOpportunities ?? 0)} dates with clear pixels in Sentinel-2 gaps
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
  </section>;
}

function NdviSeriesControls({ series, loaded, pending, offline, begin, load, monthly = false }) {
  const title = monthly ? "Monthly NDVI since 2008" : "Three-day NDVI";
  return <section className="import-gap" aria-label={title}>
    <h3>{title}</h3>
    {Object.entries(series).filter(([source]) => monthly === (source === "monthly")).map(([source, job]) => {
      const building = pending === source || job.state === "running";
      const satellite = source === "hls";
      const tokenMissing = monthly && !job.earthdata && !building;
      const failed = !building && job.state === "failed";
      const blocked = !building && job.state === "blocked";
      return <div key={source} className="ndvi-import-source">
        <strong>{monthly ? "USGS Landsat, Copernicus Sentinel-2 and NASA HLS" : satellite ? "NASA Harmonized Landsat and Sentinel-2 (HLS) v2.0" : "Saved Copernicus Sentinel-2 observations"}</strong>
        <p className="import-range">
          {job.frames ? `${count.format(job.frames)} ${monthly ? "months" : "windows"} through ${niceDate(job.readyThrough)}` : `Source starts ${niceDate(job.sourceStart)}`}
        </p>
        {monthly && <>
          <p className="import-range">Landsat Collection 2 comes from Microsoft Planetary Computer, Sentinel-2 from Element 84 Earth Search, and historical HLS from NASA Earthdata (LP DAAC). The build reuses saved observations.</p>
          <p className="import-range">Restores omitted crop areas from clear original imagery before estimating gaps.</p>
        </>}
        {satellite && <p className="import-range">{job.earthdata
          ? "New HLS downloads use NASA Earthdata (LP DAAC)."
          : "New HLS downloads use the Microsoft Planetary Computer public mirror from 2020."}</p>}
        {!monthly && !satellite && <p className="import-range">Uses locally saved Level-2A observations from Element 84 Earth Search.</p>}
        {(monthly || satellite) && job.earthdata && <p className="import-range">NASA Earthdata token found.</p>}
        {satellite && !job.earthdata && <p className="import-range">
          <a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a> for earlier HLS coverage.
          {" "}Save it on one line in <code>{earthdataTokenFile}</code>.
        </p>}
        {(failed || blocked || tokenMissing) && <ImportNotice tone={failed ? "error" : "warning"}
          title={failed ? "Preparation failed" : tokenMissing ? "Earthdata token required" : "Preparation blocked"}>
          {(failed || blocked) && <p>{job.detail || job.stage || "Retry the build after checking the import log."}</p>}
          {tokenMissing && <p>
            Save your NASA Earthdata user token on one line in <code>{earthdataTokenFile}</code>, then start the build.
            {" "}<a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a>
          </p>}
        </ImportNotice>}
        {building && <p className="import-range" role="status">
          {job.state === "running" ? job.stage || "Preparing maps…" : "Starting…"}
          {job.state === "running" && job.total > 0 && ` · ${count.format(job.done)} of ${count.format(job.total)}`}
          {job.state === "running" && job.detail && ` · ${job.detail}`}
        </p>}
        {building && job.total > 0 && <progress aria-label={`${title} ${source} progress`} value={job.done} max={job.total} />}
        <div className="import-actions">
          <button onClick={() => begin(source)} disabled={building || !!pending || offline || !job.available}>
            {building ? "Preparing…" : monthly ? "Backfill and build monthly NDVI" : satellite ? "Import and build HLS" : "Build from saved maps"}
          </button>
          <button onClick={() => load(job.layer)} disabled={!job.revision || loaded?.[source] === job.revision}>{monthly ? "Load monthly NDVI" : "Load three-day NDVI"}</button>
        </div>
      </div>;
    })}
  </section>;
}

function WildfireImport({ status, loaded, pending, offline, begin, load }) {
  const running = pending || status.state === "running";
  const progress = Number(status.total) || 0;
  const failed = !running && (status.failure || status.state === "failed");
  return <section className="import-gap" aria-label="Wildfire history import">
    <h3>Wildfires and historical Landsat NDVI</h3>
    <p className="import-range">Fire records come from REDIAM and Copernicus EMS and EFFIS. Historical NDVI uses USGS Landsat Collection 2 Level-2.</p>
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
  </section>;
}

export function ImportPanel({ area, loadedRevision, loadedGapRevision, loadedSeries, loadedWildfires, loadMaps }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState(null);
  const [pending, setPending] = useState(false);
  const [pendingGap, setPendingGap] = useState(false);
  const [pendingExtra, setPendingExtra] = useState(false);
  const [pendingSeries, setPendingSeries] = useState(null);
  const [pendingWildfires, setPendingWildfires] = useState(false);
  const [connectionError, setConnectionError] = useState("");
  const [actionError, setActionError] = useState("");
  const [selection, setSelection] = useState(null);
  const saves = useRef(Promise.resolve());
  const toggle = useRef(null);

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
    setActionError("");
    saves.current = saves.current.then(() => requestImport(area, selectionRequest(updated), "/selection"))
      .catch((error) => setActionError(error.message));
  }

  async function begin() {
    setPending(true);
    setActionError("");
    try {
      await saves.current;
      setStatus(await requestImport(area, selectionRequest(chosen)));
    } catch (error) {
      setActionError(error.message);
    } finally {
      setPending(false);
    }
  }

  async function beginAnalysis(suffix, field, setPendingAction) {
    setPendingAction(true);
    setActionError("");
    try {
      const result = await requestImport(area, {
        method: "POST", headers: { "X-Map-Import-Token": status.token },
      }, suffix);
      setStatus((previous) => ({ ...previous, [field]: result[field] }));
    } catch (error) {
      setActionError(error.message);
    } finally {
      setPendingAction(false);
    }
  }

  async function beginSeries(source) {
    setPendingSeries(source);
    setActionError("");
    try {
      const result = await requestImport(area, {
        method: "POST", headers: { "X-Map-Import-Token": status.token },
      }, "/ndvi-series/" + source);
      setStatus((previous) => ({ ...previous, ndviSeries: { ...previous.ndviSeries, [source]: result.ndviSeries } }));
    } catch (error) {
      setActionError(error.message);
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
  const preferredLayers = (status?.productGroups ?? []).flatMap((group) => group.items)
    .filter((item) => chosen.includes(item.id)).flatMap((item) => item.layers);

  function closeOnEscape(event) {
    if (open && event.key === "Escape") {
      setOpen(false);
      toggle.current.focus();
    }
  }

  return (
    <div className="import-control" onKeyDown={closeOnEscape}>
      <button ref={toggle} className="import-toggle" aria-expanded={open} aria-controls="satellite-import-panel" onClick={() => setOpen(!open)}>
        Map import{running && <span className="import-badge" aria-hidden="true">{progress}</span>}
        {status?.wildfires?.state === "running" && <span className="import-badge" aria-hidden="true">Wildfires</span>}
      </button>
      {open && (
        <section className="import-panel" id="satellite-import-panel" aria-labelledby="satellite-import-heading">
          <div className="import-heading">
            <h2 id="satellite-import-heading">Map import</h2>
            {status && <span className="import-state" data-state={review ? "review" : status.state}>{states[review ? "review" : status.state]}</span>}
          </div>
          {connectionError && <ImportNotice title="Import status unavailable">{connectionError}</ImportNotice>}
          {actionError && actionError !== connectionError && <ImportNotice title="Import action failed">{actionError}</ImportNotice>}
          {!review && (failed || status?.failure) && <ImportNotice title="Map import failed">
            {status.failure || "Resume the import to retry unfinished downloads."}
          </ImportNotice>}
          {status && <>
            <div className="import-progress-label">
              <span>{count.format(done)} of {count.format(total)} {windowProgress ? "windows checked" : "map products ready"}</span>
              <strong>{progress}</strong>
            </div>
            <progress aria-label={windowProgress ? "Twice-weekly import progress" : "Map import progress"} value={done} max={total || 1} />
            {windowProgress && <p className="import-range">{niceDate(status.start)} – {niceDate(status.through)}</p>}
            {activity && <div className="import-activity">
              <strong>{activity.label}</strong>
              {activity.from && <span>{niceDate(activity.from)} – {niceDate(activity.through)}</span>}
              {activity.capture && <span>Selected capture {niceDate(activity.capture)}</span>}
            </div>}
            {status.transfer && <TransferDetails transfer={status.transfer} />}
            {windowProgress && <dl className="import-metrics">
              <div><dt>Available captures</dt><dd>{count.format(status.captures)}</dd></div>
              <div><dt>Latest capture</dt><dd>{status.latestCapture ? niceDate(status.latestCapture) : "None yet"}</dd></div>
              {area === "andarax" && <div><dt>Captures using saved data</dt><dd>{count.format(status.reusedCaptures)}</dd></div>}
            </dl>}
            {status.failedWindows > 0 && <ImportNotice tone="warning" title="Incomplete downloads">
              <p>{count.format(status.failedWindows)} {status.failedWindows === 1 ? "window needs" : "windows need"} a retry.</p>
              {status.retryDetail && status.retryDetail !== status.failure && <p>{status.retryDetail}</p>}
            </ImportNotice>}
          </>}
          {!status && !connectionError && <p className="import-range">Reading import status…</p>}
          {status?.productGroups && <ImportProducts groups={status.productGroups} chosen={chosen} update={updateProduct}
            disabled={busy || starting || !!connectionError} review={review} running={running} />}
          <div className="import-actions">
            <button className="import-start" onClick={begin} disabled={!chosen.length || !status || !!connectionError || running || busy || starting || complete || review}>{action}</button>
            <button onClick={() => loadMaps(preferredLayers)} disabled={review || !status?.revision || status.revision === loadedRevision}>Load new maps</button>
          </div>
          {status && <RecentImportLog entries={status.recentLog || []} />}
          {status?.wildfires && <WildfireImport status={status.wildfires} loaded={loadedWildfires}
            pending={pendingWildfires} offline={!!connectionError}
            begin={() => beginAnalysis("/wildfires", "wildfires", setPendingWildfires)}
            load={() => loadMaps(["ndvi-3day-saved"])} />}
          {status?.ndviSeries && <NdviSeriesControls series={status.ndviSeries} loaded={loadedSeries}
            pending={pendingSeries} offline={!!connectionError} begin={beginSeries} load={(id) => loadMaps([id])} />}
          {status?.ndviSeries?.monthly && <NdviSeriesControls monthly series={status.ndviSeries} loaded={loadedSeries}
            pending={pendingSeries} offline={!!connectionError} begin={beginSeries} load={(id) => loadMaps([id])} />}
          {status?.extraNdvi && <SupplementalNdvi status={status.extraNdvi} busy={pendingExtra} offline={!!connectionError}
            begin={() => beginAnalysis("/extra-ndvi", "extraNdvi", setPendingExtra)}
            load={() => loadMaps(["ndvi"])} />}
          {status?.gapFill?.sourceCaptures > 0 && <GapFillControls status={status.gapFill} loadedRevision={loadedGapRevision}
            pending={pendingGap} offline={!!connectionError} begin={() => beginAnalysis("/gap-fill", "gapFill", setPendingGap)}
            load={() => loadMaps(["ndvi-filled"])} />}
        </section>
      )}
    </div>
  );
}
