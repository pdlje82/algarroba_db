import React, { useContext, useLayoutEffect, useRef } from "react";
import { MapImports } from "./map-imports.jsx";
import { otherBuild, seriesLabels, seriesState, startLabel } from "./ndvi-workflow.js";
import { SeriesWorkflow } from "./ndvi-workflow.jsx";
import { niceDate } from "./timeline.js";

const count = new Intl.NumberFormat();
const decimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const percentage = new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 });
const earthdataTokenFile = "%LOCALAPPDATA%\\Algarroba\\earthdata-token.txt";
const earthdataTokenHelp = "https://urs.earthdata.nasa.gov/documentation/for_users/user_token";
const states = {
  idle: "Idle",
  outdated: "Update needed",
  current: "Up to date",
  starting: "Starting",
  running: "Running",
  busy: "Archive in use",
  paused: "Ready to resume",
  waiting: "HLS in use",
  failed: "Failed",
  blocked: "Blocked",
  complete: "Complete",
  review: "On hold",
};

function ImportNotice({ title, children, tone = "error" }) {
  return <div className="import-notice" data-tone={tone} role={tone === "error" ? "alert" : "status"}>
    <strong>{title}</strong>
    {children && <div className="import-notice-detail">{children}</div>}
  </div>;
}

function ImportCard({ title, state, kind = "download", job, error, children }) {
  const { target } = useContext(MapImports);
  return <section className="import-card" data-kind={kind} data-import-job={job} aria-label={title}
    aria-current={target?.job === job ? "true" : undefined} tabIndex={-1}>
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

function ImportProducts({ groups, chosen, disabled, update, review, running, currentProduct }) {
  return <details className="import-products" open={review || undefined}>
    <summary>Layers to import <span>{chosen.length} selected</span></summary>
    {running && <p className="import-range">Selection applies to the next import.</p>}
    <div className="import-product-list">
      {groups.map((group) => <fieldset disabled={disabled} key={group.label}>
        <legend>{group.label}</legend>
        {group.items.map(({ id, label }) => <label key={id} aria-current={id === currentProduct ? "true" : undefined}>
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

function TransferDetails({ transfer, dateOnly = false }) {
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
      <div><dt>{dateOnly ? "Received for this date" : "Received this window"}</dt><dd>{formatBytes(transfer.bytesReceived)}</dd></div>
      {transfer.bytesPerSecond != null && <div><dt>Recent transfer rate</dt><dd>{formatBytes(transfer.bytesPerSecond)}/s</dd></div>}
    </dl>}
  </div>;
}

function LogEntries({ entries, label }) {
  const recent = [...entries].reverse().filter((entry, index, list) => entry.text !== list[index - 1]?.text);
  return recent.length ? <ol aria-label={label}>
    {recent.map(({ time, text, issue }, index) => <li className={issue ? "import-log-issue" : ""} key={index}>
      {time && <time>{time}</time>}<span>{text}</span>
    </li>)}
  </ol> : <p className="import-range">No import messages yet.</p>;
}

function RecentImportLog({ entries, title = "Recent import log" }) {
  return <details className="import-log">
    <summary>{title}</summary>
    <LogEntries entries={entries} label="Import log entries" />
  </details>;
}

function GapFillControls({ status, loadedRevision, pending, offline, begin, load, error }) {
  if (!status.sourceCaptures) return <ImportCard title="Gap-filled NDVI" job="gapFill" kind="local" state="blocked">
    <p className="import-range">Import Greenness · NDVI first. This build needs saved Sentinel-2 captures.</p>
  </ImportCard>;
  const building = pending || status.state === "running";
  const state = status.state === "idle" && status.captures ? "outdated"
    : status.state === "complete" ? "current" : status.state;
  return <ImportCard title="Gap-filled NDVI" job="gapFill" state={pending ? "starting" : state} kind="local" error={error}>
    <p className="import-range">Rebuilds from saved Sentinel-2 dates. The first map may need extra imagery.</p>
    <p className="import-range">{status.preview ? "Preview from saved maps · " : ""}
      {count.format(status.captures)} maps built · {count.format(status.sourceCaptures)} saved captures</p>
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

const stageDescriptions = {
  "Restoring omitted Sentinel-2 cutouts": "The viewer checks saved maps and same-day Sentinel-2 imagery for clear pixels outside the old outline. The counter advances after each date. If a partial read fails, the viewer downloads the full band.",
  "Checking the Landsat catalogue": "Searching for Landsat scenes over the study area, one year at a time.",
  "Preparing Landsat 5/7 and local crops": "Reading local Landsat crops. The viewer fetches missing Landsat 5 and 7 observations through 2016 to connect the early years to HLS.",
  "Reusing local Sentinel-2 observations": "Reading saved Sentinel-2 observations and earlier repairs. No Sentinel-2 imagery is downloaded in this step.",
  "Checking observed monthly coverage": "Counting clear dates per pixel before gap filling. Previously omitted areas also receive a separate coverage check.",
  "Checking the Sentinel-2 catalogue": "Finding candidate dates for months with sparse coverage.",
  "Checking selected Landsat originals": "Reading selected Landsat crops for gaps or comparison with HLS.",
  "Checking selected Sentinel-2 originals": "Reading selected Sentinel-2 cloud masks and clear pixels for gaps or comparison with HLS. The date counter advances after the bands are checked.",
  "Preparing Landsat observations": "Preparing the usable pixels for each Landsat sensor and date before combining the observations.",
  "Finding HLS acquisitions": "Checking the catalogue year by year for Landsat and Sentinel-2 scenes over the study area.",
  "Preparing HLS observations": "Reusing saved HLS dates first. For missing dates the viewer reads the quality mask and any required red and near-infrared bands. A screened date can have no clear pixels.",
  "Preparing saved Sentinel-2 observations": "Preparing the saved capture dates on the 30 m grid. These counts include supplemental captures.",
  "Checking the sensor transitions": "Comparing observations from overlapping sensors to check for systematic differences in greenness.",
  "Compositing restored observations": "Combining clear observations by calendar month before estimating any missing values.",
  "Validating estimates on withheld months": "Testing gap estimates against observations temporarily excluded from the calculation.",
  "Filling supported gaps": "Estimating missing values where the validation checks support an estimate.",
  "Rendering monthly maps": "Creating the monthly map tiles and analysis files for the viewer.",
};

const reportTime = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short",
  hour: "2-digit", minute: "2-digit", second: "2-digit" });

function reportStamp(value) {
  const date = Date.parse(value);
  return Number.isFinite(date) ? reportTime.format(date) : null;
}

export function SeriesActivity({ job, source, pending = false }) {
  const running = job.state === "running";
  const logs = job.recentLog ?? [];
  if (pending) return <JobProgress job={{}} label={seriesLabels[source].title + " progress"} />;
  if (!running && !logs.length) return null;
  const activity = running && job.activity;
  const description = stageDescriptions[job.stage];
  const started = reportStamp(job.lastAttemptAt);
  const updated = reportStamp(job.updatedAt);
  const progressUnit = job.progressUnit || {
    "Preparing clear observations": source === "saved" ? "saved Sentinel-2 dates prepared" : "HLS acquisition dates prepared",
    "Rendering three-day maps": "three-day maps rendered",
  }[job.stage];
  return <div className="series-activity">
    {running && <JobProgress job={{ ...job, progressUnit, detail: activity ? null : job.detail }}
      label={seriesLabels[source].title + " progress"} />}
    {running && job.stage === "Preparing HLS observations" && Number.isInteger(job.hlsReused) && Number.isInteger(job.hlsPrepared) &&
      <p className="import-range">{count.format(job.hlsReused)} dates reused · {count.format(job.hlsPrepared)} newly checked</p>}
    <details className="import-details series-work">
      <summary>{running ? "Current activity" : "Recent activity"}</summary>
      {running && description && <p>{description}</p>}
      {activity && <div className="series-step">
        <strong>{activity.date ? niceDate(activity.date) : activity.source}{activity.scene && ` · Scene ${activity.scene} of ${activity.scenes}`}</strong>
        <span>{activity.label}</span>
      </div>}
      {running && job.transfer && <TransferDetails transfer={job.transfer} dateOnly />}
      {activity && <div className="series-totals">
        {Number.isInteger(activity.cachedDates) && <span>Saved dates reused <b>{count.format(activity.cachedDates)}</b></span>}
        {Number.isInteger(activity.restoredPixels) && <span>30 m cells restored across dates <b>{count.format(activity.restoredPixels)}</b></span>}
        {activity.retryDates > 0 && <span className="series-retry">Dates pending retry <b>{count.format(activity.retryDates)}</b></span>}
        {activity.lastRetryDate && <span>Latest retry needed <b>{niceDate(activity.lastRetryDate)}</b></span>}
      </div>}
      {(started || updated) && <div className="series-totals">
        {started && <span>Started <time>{started}</time></span>}
        {updated && <span>Last progress report <time>{updated}</time></span>}
      </div>}
      {running && !activity && job.stage === "Restoring omitted Sentinel-2 cutouts" && <p>
        This run reports completed dates. The next run will also show scene and band progress.
        {!job.recentLog && " Reopen the viewer to see this run’s recent events."}
      </p>}
      {logs.length > 0 && <div className="import-log">
        <strong>Recent events</strong>
        <LogEntries entries={logs} label="Recent preparation events" />
      </div>}
    </details>
  </div>;
}

function NdviSeriesControl({ source, job, loaded, pending, offline, begin, load, error }) {
  const { status } = useContext(MapImports);
  const { title, load: loadLabel } = seriesLabels[source];
  const waitFor = otherBuild(source, status?.ndviSeries, pending);
  const jobState = seriesState(source, job);
  const monthly = source === "monthly";
  const hls = source === "hls";
  const building = pending === source || jobState === "running" || jobState === "starting";
  const tokenMissing = monthly && !job.earthdata && !building;
  const failed = !building && jobState === "failed";
  const blocked = !building && jobState === "blocked";
  const hlsProvider = job.earthdata ? "NASA Earthdata (LP DAAC)" : "Microsoft Planetary Computer (public mirror from 2020)";
  const outdated = source === "saved" && job.state === "complete"
    && Number.isInteger(job.acquisitionDates) && job.sourceCaptures > job.acquisitionDates;
  const state = pending === source ? "starting" : tokenMissing && !failed ? "blocked"
    : waitFor && !job.revision && !failed && !blocked ? "waiting" : outdated ? "outdated" : jobState;

  return <ImportCard title={title} job={source} state={state} kind={source === "saved" ? "local" : "download"} error={error}>
    {hls && <p className="import-range">Landsat and Sentinel-2 · HLS v2.0 via {hlsProvider}</p>}
    <SeriesWorkflow source={source} job={job} />
    {source === "saved" && <p className="import-range">Uses locally saved Copernicus Sentinel-2 maps to build three-day greenness maps.</p>}
    {outdated && <p className="import-range">{count.format(job.acquisitionDates)} source dates used · {count.format(job.sourceCaptures)} saved</p>}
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
    <SeriesActivity job={job} source={source} pending={pending === source} />
    <div className="import-actions">
      <button onClick={() => begin(source)} disabled={building || !!pending || offline || !job.available || !!waitFor || tokenMissing}>
        {building ? "Preparing…" : startLabel(source, job)}
      </button>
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

export function ImportPanel({ loadedRevision, loadedGapRevision, loadedSeries, loadedWildfires }) {
  const { area, status, connectionError, pendingJob, startJob, errors, chosen, updateProduct, loadMaps,
    target: importTarget, openStatus, closeStatus } = useContext(MapImports);
  const open = Boolean(importTarget);
  const pending = pendingJob === "selected";
  const pendingGap = pendingJob === "gapFill";
  const pendingWildfires = pendingJob === "wildfires";
  const pendingExtra = pendingJob === "extraNdvi";
  const unavailable = Boolean(connectionError || pendingJob);
  const toggle = useRef(null);
  const panel = useRef(null);
  const focusedTarget = useRef(null);

  useLayoutEffect(() => {
    // Reveal a destination once. Polling must leave the user's scroll and focus alone.
    if (!importTarget?.job || focusedTarget.current === importTarget) return;
    const container = panel.current;
    if (!container) return;
    if (!status && !connectionError) {
      container.focus({ preventScroll: true });
      return;
    }
    const card = container.querySelector('.import-card[aria-current="true"]');
    const disclosure = card?.closest("details");
    if (disclosure) disclosure.open = true;
    if (importTarget.job === "selected") {
      const products = card?.querySelector(".import-products");
      if (products) products.open = true;
    }
    const target = card || container;
    target.focus({ preventScroll: true });
    container.scrollTop = card ? container.scrollTop + card.getBoundingClientRect().top - container.getBoundingClientRect().top - 12 : 0;
    card?.querySelector('.import-product-list label[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
    focusedTarget.current = importTarget;
  }, [importTarget, status, connectionError]);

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
    ...Object.entries(status?.ndviSeries ?? {}).map(([source, job]) => job.state === "running" || source === pendingJob)]
    .filter(Boolean).length;
  const errorFor = (job) => errors[job];
  const showGapFill = status?.gapFill && (status.gapFill.sourceCaptures > 0 || importTarget?.job === "gapFill");
  const savedSeries = status?.ndviSeries?.saved;
  const showLocal = pendingJob === "saved" || pendingGap || ["running", "failed"].includes(savedSeries?.state)
    || ["running", "failed"].includes(status?.gapFill?.state) || errorFor("saved") || errorFor("gapFill");

  function closeOnEscape(event) {
    if (open && event.key === "Escape") {
      closeStatus();
      toggle.current.focus();
    }
  }

  return (
    <div className="import-control" onKeyDown={closeOnEscape}>
      <button ref={toggle} className="import-toggle" aria-expanded={open} aria-controls="satellite-import-panel"
        onClick={() => open ? closeStatus() : openStatus()}>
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
                currentProduct={importTarget.job === "selected" ? importTarget.productId : undefined}
                disabled={busy || starting || !!connectionError} review={review} running={running} />}
              <div className="import-actions">
                <button className="import-start" onClick={() => startJob("selected")} disabled={!chosen.length || unavailable || running || busy || starting || complete || review}>{action}</button>
                <button onClick={() => loadMaps(preferredLayers)} disabled={review || !status.revision || status.revision === loadedRevision}>Load new maps</button>
              </div>
              <RecentImportLog entries={status.recentLog || []} />
            </ImportCard>
            {["hls", "monthly"].map((source) => status.ndviSeries?.[source] && <NdviSeriesControl key={source}
              source={source} job={status.ndviSeries[source]} loaded={loadedSeries?.[source]} pending={pendingJob}
              error={errorFor(source)} offline={unavailable} begin={startJob} load={(id) => loadMaps([id])} />)}
            {status.wildfires && <WildfireImport status={status.wildfires} loaded={loadedWildfires}
              pending={pendingWildfires} error={errorFor("wildfires")} offline={unavailable}
              begin={() => startJob("wildfires")}
              load={() => loadMaps(["ndvi-3day-saved"])} />}
            {status.extraNdvi && <SupplementalNdvi status={status.extraNdvi} busy={pendingExtra}
              error={errorFor("extraNdvi")} offline={unavailable}
              begin={() => startJob("extraNdvi")} load={() => loadMaps(["ndvi"])} />}
            {(savedSeries || showGapFill) && <details className="import-local-builds" open={Boolean(showLocal) || undefined}>
              <summary>Builds from saved maps</summary>
              {savedSeries && <NdviSeriesControl source="saved" job={savedSeries} loaded={loadedSeries?.saved}
                pending={pendingJob} error={errorFor("saved")} offline={unavailable}
                begin={startJob} load={(id) => loadMaps([id])} />}
              {showGapFill && <GapFillControls status={status.gapFill} loadedRevision={loadedGapRevision}
                pending={pendingGap} error={errorFor("gapFill")} offline={unavailable}
                begin={() => startJob("gapFill")} load={() => loadMaps(["ndvi-filled"])} />}
            </details>}
          </div>}
        </section>
      )}
    </div>
  );
}
