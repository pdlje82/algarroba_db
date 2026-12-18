import React, { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { MapImports } from "./map-imports.jsx";
import { CnigAccount, useCnig } from "./cnig-account.jsx";
import { api } from "./eco.js";
import { era5InputAction, era5InputStatus, ndviDates, orderedProducts, orderedSeries, weatherStatus } from "./import-order.js";
import { ImportGuide } from "./import-guide.jsx";
import { knownSources } from "./layer-status.js";
import { otherBuild, seriesDetail, seriesLabels, seriesState, startLabel, wildfireBackgrounds } from "./ndvi-workflow.js";
import { SeriesWorkflow } from "./ndvi-workflow.jsx";
import { niceDate } from "./timeline.js";
import { terms, hintTerms } from "./terms.jsx";

const count = new Intl.NumberFormat();
const decimal = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const percentage = new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 });
const earthdataTokenFile = "%LOCALAPPDATA%\\Algarroba\\earthdata-token.txt";
const earthdataTokenHelp = "https://urs.earthdata.nasa.gov/documentation/for_users/user_token";
const states = {
  idle: "Idle",
  starting: "Starting",
  running: "Running",
  busy: "Archive in use",
  paused: "Ready to resume",
  waiting: "HLS in use",
  failed: "Failed",
  blocked: "Blocked",
  complete: "Complete",
  review: "On hold",
  saved: "Saved",
  missing: "Not imported",
  partial: "Partial",
  shared: "In batch",
};

function ImportNotice({ title, children, tone = "error" }) {
  return <div className="import-notice" data-tone={tone} role={tone === "error" ? "alert" : "status"}>
    <strong>{terms(title)}</strong>
    {children && <div className="import-notice-detail">{terms(children)}</div>}
  </div>;
}

function ImportCard({ title, state, job, error, children, compact = false }) {
  const { target, openStatus } = useContext(MapImports);
  const current = target?.job === job && job !== "selected";
  return <section className={compact ? "import-card compact" : "import-card"} data-import-job={job} aria-label={title}
    aria-current={current ? "true" : undefined} tabIndex={-1}>
    <div className="import-card-heading">
      <h3>{compact ? <button className="import-expand" type="button" aria-expanded={current}
        onClick={() => openStatus(current ? undefined : job)}>{hintTerms(title)}<span aria-hidden="true">{current ? "⌃" : "⌄"}</span>
      </button> : terms(title)}</h3>
      {states[state] && <span className="import-state" data-state={state}><span>{terms(states[state])}</span></span>}
    </div>
    {error && <ImportNotice title="Import action failed">{error}</ImportNotice>}
    {children}
  </section>;
}

function JobProgress({ job, label }) {
  const hasTotal = job.total > 0;
  return <div className="import-job-progress">
    <div className="import-progress-label" role="status">
      <strong>{terms(job.stage || "Starting…")}</strong>
      {hasTotal && <span>{count.format(job.done || 0)} / {count.format(job.total)} {terms(job.progressUnit || "items")}</span>}
    </div>
    <progress aria-label={label} value={hasTotal ? job.done || 0 : undefined} max={hasTotal ? job.total : undefined} />
    {job.detail && <p className="import-range">{terms(job.detail)}</p>}
  </div>;
}

function ImportProducts({ groups, chosen, disabled, update, running, currentProduct }) {
  return <div className="import-products">
    <h3>{running ? "Next batch" : "Layers to import"} <span>{chosen.length} selected</span></h3>
    <div className="import-product-list">
      {groups.map((group) => <fieldset disabled={disabled} key={group.label}>
        <legend>{terms(group.label)}</legend>
        {group.items.map(({ id, label }) => <label key={id} aria-current={id === currentProduct ? "true" : undefined}>
          <input type="checkbox" checked={chosen.includes(id)} onChange={event => update(id, event.target.checked)} /><span>{hintTerms(label)}</span>
        </label>)}
      </fieldset>)}
    </div>
  </div>;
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
      {time && <time>{time}</time>}<span>{terms(text)}</span>
    </li>)}
  </ol> : <p className="import-range">No import messages yet.</p>;
}

function RecentImportLog({ entries, title = "Recent import log" }) {
  return <details className="import-log">
    <summary>{hintTerms(title)}</summary>
    <LogEntries entries={entries} label="Import log entries" />
  </details>;
}

function SupplementalNdvi({ status, busy, offline, begin, load, error }) {
  const running = busy || status.state === "running";
  const hasLandsat = status.landsatTotal != null;
  const reports = status.reports ?? [];
  return <ImportCard title="Additional NDVI captures" job="extraNdvi" state={busy ? "starting" : status.state} error={error}>
    <p className="import-range">Adds Sentinel-2 dates that fill gaps in the twice-weekly import. Landsat screening produces a coverage report.</p>
    <ImportGuide source="extraNdvi" />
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
      : status.detail && status.phase !== "complete" && <p className="import-range">{terms(status.detail)}</p>}
    {(status.retry > 0 || status.landsatRetry > 0) && <ImportNotice tone="warning" title="Source dates need a retry">
      {[status.retry > 0 && `${count.format(status.retry)} Sentinel-2`, status.landsatRetry > 0 && `${count.format(status.landsatRetry)} Landsat`]
        .filter(Boolean).join(" · ")}
    </ImportNotice>}
    <div className="import-actions">
      <button onClick={begin} disabled={offline || running || status.state === "complete"}>
        {running ? "Screening dates…" : ["paused", "failed"].includes(status.state) ? "Resume screening" : status.state === "complete" ? "Screening complete" : "Find additional captures"}
      </button>
      {status.imported > 0 && <button onClick={load}>{hintTerms("Load NDVI captures")}</button>}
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
    "Preparing clear observations": "HLS acquisition dates prepared",
    "Rendering three-day maps": "three-day maps rendered",
  }[job.stage];
  return <div className="series-activity">
    {running && <JobProgress job={{ ...job, progressUnit, detail: activity ? null : job.detail }}
      label={seriesLabels[source].title + " progress"} />}
    {running && job.stage === "Preparing HLS observations" && Number.isInteger(job.hlsReused) && Number.isInteger(job.hlsPrepared) &&
      <p className="import-range">{count.format(job.hlsReused)} dates reused · {count.format(job.hlsPrepared)} newly checked</p>}
    <details className="import-details series-work">
      <summary>{running ? "Current activity" : "Recent activity"}</summary>
      {running && description && <p>{terms(description)}</p>}
      {activity && <div className="series-step">
        <strong>{terms(activity.date ? niceDate(activity.date) : activity.source)}{activity.scene && ` · Scene ${activity.scene} of ${activity.scenes}`}</strong>
        <span>{terms(activity.label)}</span>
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
  const state = pending === source ? "starting" : tokenMissing && !failed ? "blocked"
    : waitFor && !job.revision && !failed && !blocked ? "waiting" : jobState;

  return <ImportCard title={title} job={source} state={state} error={error}>
    <SeriesWorkflow source={source} job={job} />
    {job.frames > 0 && <p className="import-saved"><strong>Saved maps</strong>
      <span>{count.format(job.frames)} {monthly ? "months" : "three-day windows"} through {niceDate(job.readyThrough)}</span>
    </p>}
    {job.state === "running" && job.start && job.through && <p className="import-range">
      <strong>Current run</strong> {niceDate(job.start)} – {niceDate(job.through)}
    </p>}
    {monthly && job.earthdata && !building && <p className="import-range">{terms("NASA")} Earthdata token found.</p>}
    {hls && !job.earthdata && <details className="import-details">
      <summary>{hintTerms("Use NASA Earthdata for earlier HLS coverage")}</summary>
      <p className="import-range">Save a {terms("NASA")} Earthdata user token on one line in <code>{earthdataTokenFile}</code>.{" "}
        <a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a></p>
    </details>}
    {(failed || blocked || tokenMissing) && <ImportNotice tone={failed ? "error" : "warning"}
      title={failed ? "Last attempt failed" : tokenMissing ? "Earthdata token required" : "Preparation blocked"}>
      {(failed || blocked) && <p>{terms(seriesDetail(job, waitFor))}</p>}
      {tokenMissing && <p>
        Save your {terms("NASA")} Earthdata user token on one line in <code>{earthdataTokenFile}</code>, then start the build.
        {" "}<a href={earthdataTokenHelp} target="_blank" rel="noreferrer">Get an Earthdata token</a>
      </p>}
    </ImportNotice>}
    <SeriesActivity job={job} source={source} pending={pending === source} />
    <div className="import-actions">
      <button onClick={() => begin(source)} disabled={building || !!pending || offline || !job.available || !!waitFor || tokenMissing}>
        {hintTerms(building ? "Preparing…" : startLabel(source, job))}
      </button>
      <button onClick={() => load(job.layer)} disabled={!job.revision || loaded === job.revision}>{hintTerms(loadLabel)}</button>
    </div>
  </ImportCard>;
}

function WildfireImport({ status, loaded, pending, offline, begin, load, error }) {
  const running = pending || status.state === "running";
  const progress = Number(status.total) || 0;
  const failed = !running && (status.failure || status.state === "failed");
  return <ImportCard title="Wildfires and historical Landsat NDVI" job="wildfires" state={pending ? "starting" : status.state} error={error}>
    <p className="import-range">Maps fire perimeters and compares clear Landsat or Sentinel-2 observations before and after each event. Use monthly {terms("NDVI")} for longer-term recovery.</p>
    <ImportGuide source="wildfires" />
    <p className="import-range">{count.format(status.events)} wildfire records · {count.format(status.months)} / 108 Landsat months ready · {count.format(status.comparisons)} paired comparisons</p>
    {status.months > 0 && <p className="import-range">
      <a href="/api/archives/andarax/validation/ndvi-history" download="landsat-sentinel-overlap.json">Download Landsat overlap check</a>
      {" · "}2017 Landsat and Sentinel-2 pairs
    </p>}
    {!failed && status.stage && status.state !== "complete" && <p className="import-range">{terms(status.stage)}{status.detail && terms(" · " + status.detail)}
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

// The server reports one run for the requested products. Its window count
// measures Sentinel-2 checks, not dates saved for an individual layer.
function RunProgress({ productId }) {
  const { status, area } = useContext(MapImports);
  const review = status.state === "review";
  const failed = status.state === "failed";
  const activity = status.activity;
  const windowProgress = Boolean(status.totalWindows);
  const weatherPending = !windowProgress && status.productGroups?.some(group =>
    group.items.some(item => status.products.includes(item.id) && weatherStatus(status, item)?.needsCheck));
  const total = (windowProgress ? status.totalWindows : status.totalReferences) ?? 0;
  const done = (windowProgress ? status.checkedWindows : status.readyReferences) ?? 0;
  const ratio = total ? done / total : 0;
  const progress = percentage.format(ratio);
  return <>
    {windowProgress && !productId && <p className="import-range">Twice-weekly Copernicus Sentinel-2 via Element 84 Earth Search</p>}
    <div className="import-progress-label">
      <span>{count.format(done)} of {count.format(total)} {windowProgress ? "Sentinel-2 windows checked" : "map products saved"}</span>
      {!weatherPending && <strong>{progress}</strong>}
    </div>
    {weatherPending ? <p className="import-range">{status.state === "running" ? "Checking for newer weather data…" :
      "Saved weather data is available. The latest provider check is pending."}</p> :
      <progress aria-label={windowProgress ? "Twice-weekly import progress" : "Selected layers progress"} value={done} max={total || 1} />}
    {windowProgress && <p className="import-range">{niceDate(status.start)} – {niceDate(status.through)}</p>}
    {!review && (failed || status.failure) && <ImportNotice title="Import failed">
      {status.failure || "Resume the import to retry unfinished downloads."}
    </ImportNotice>}
    {status.failedWindows > 0 && <ImportNotice tone="warning" title="Incomplete downloads">
      <p>{count.format(status.failedWindows)} {status.failedWindows === 1 ? "window needs" : "windows need"} a retry.</p>
      {status.retryDetail && status.retryDetail !== status.failure && <p>{terms(status.retryDetail)}</p>}
    </ImportNotice>}
    {windowProgress && productId !== "ndvi" && <p className="import-saved">
      <strong>{status.products.filter((key) => ["ndvi", "rgb", "ndmi"].includes(key)).length > 1 ? "Dates in common" : "Regular captures"}</strong>
      <span>{count.format(status.captures)}{status.latestCapture && " · Latest " + niceDate(status.latestCapture)}</span>
    </p>}
    {activity && <p className="import-range">{terms(activity.label)}</p>}
    {activity && !windowProgress && total > 1 && <p className="import-range">
      The count shows published products. New reference maps appear together when this batch finishes.
    </p>}
    {(activity?.from || activity?.capture || status.transfer || windowProgress && area === "andarax" && status.products.includes("ndvi")) &&
      <details className="import-details import-transfer-details">
        <summary>Transfer details</summary>
        {activity?.from && <p className="import-range">{niceDate(activity.from)} – {niceDate(activity.through)}</p>}
        {activity?.capture && <p className="import-range">Selected capture {niceDate(activity.capture)}</p>}
        {status.transfer && <TransferDetails transfer={status.transfer} />}
        {windowProgress && area === "andarax" && status.products.includes("ndvi") && <p className="import-range">
          {count.format(status.reusedCaptures)} {terms("NDVI")} captures using saved data
        </p>}
      </details>}
    <RecentImportLog entries={status.recentLog || []} />
  </>;
}

function BatchImport({ groups, loadedRevision }) {
  const { status, pendingJob, connectionError, errors, chosen, selectionState, updateProduct, loadMaps, startJob, target } = useContext(MapImports);
  const products = groups.flatMap((group) => group.items);
  const pending = pendingJob === "selected";
  const running = status.state === "running";
  const starting = pending || status.state === "starting";
  const review = status.state === "review";
  const busy = status.state === "busy";
  const same = chosen.length === status.products.length && chosen.every((id) => status.products.includes(id));
  const complete = status.state === "complete" && same;
  const label = review ? "On hold" : starting ? "Starting…" : running ? "Import running" : complete ? "Up to date"
    : busy ? "Archive in use" : same && ["paused", "failed"].includes(status.state) ? "Resume import" : "Start import";
  const next = products.filter(({ id }) => chosen.includes(id));
  const active = products.filter(({ id }) => status.products.includes(id));
  return <>
    <ImportCard title="Batch selection" job="selected" error={errors.selected}>
      {running ? <p className="import-range"><strong>Downloading now</strong> · {terms(active.map(item => item.label).join(", "))}.
        {" "}Changing your next batch leaves this download running.</p>
        : <p className="import-range">Choose products to import together. Single-layer imports leave this selection unchanged.</p>}
      <ImportProducts groups={groups} chosen={chosen} update={updateProduct} running={running}
        disabled={busy || starting || !!connectionError} currentProduct={target.productId} />
      <p role="status" className="import-range"><strong>{selectionState === "saving" ? "Saving…" :
        selectionState === "unsaved" ? "Unsaved" : "Saved selection"}</strong> · {terms(next.map(item => item.label).join(", ") || "No layers selected")}</p>
      <div className="import-actions">
        <button className="import-start" onClick={() => startJob("selected")}
          disabled={!chosen.length || !!connectionError || !!pendingJob || running || busy || starting || complete || review}>{label}</button>
        <button onClick={() => loadMaps(next.flatMap((item) => item.layers))}
          disabled={!chosen.length || review || !status.revision || status.revision === loadedRevision}>Load new maps</button>
      </div>
      <ImportGuide source="selected" />
    </ImportCard>
    <ImportCard title={running || starting ? "Current import" : "Import status"} job="run" state={pending ? "starting" : status.state}>
      <p className="import-range">{terms(active.map(({ label }) => label).join(", "))}</p>
      {!same && <p className="import-range">Progress here applies to the products listed above. Your next selection differs.</p>}
      <RunProgress />
    </ImportCard>
  </>;
}

function Era5Inputs({ through, publishAction, onBusy }) {
  const { status, connectionError } = useContext(MapImports);
  const [eco, setEco] = useState(null);
  const [plan, setPlan] = useState(null);
  const [request, setRequest] = useState("");
  const [error, setError] = useState("");
  const [offline, setOffline] = useState("");
  const { saved, ready, running, otherJob, failed, job } = era5InputStatus(status, through, eco);

  // Only read local job state on expansion. A source check always needs a click.
  useEffect(() => {
    if (request) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    async function poll() {
      try {
        const next = await api("status", null, null, signal);
        if (signal.aborted) return;
        setEco(next);
        setOffline("");
      } catch (e) {
        if (signal.aborted) return;
        setOffline(e.message);
      }
      timer = setTimeout(poll, running ? 1800 : 5000);
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [request, running]);

  useEffect(() => {
    onBusy(running || request === "start");
    if (running || otherJob) setPlan(null);
    return () => onBusy(false);
  }, [running, otherJob, request, onBusy]);

  const action = era5InputAction(plan, failed || error);
  async function prepare() {
    setRequest(action.path);
    setError("");
    try {
      const result = await api(action.path, { jobs: ["era5Inputs"] }, status.token);
      if (action.path === "start") setEco(result);
      setPlan(action.path === "preview" ? result : null);
    } catch (e) {
      setPlan(null);
      setError(e.message);
    } finally {
      setRequest("");
    }
  }

  return <div>
    <p className="import-range"><strong>Original Andarax only.</strong> {terms("The viewer rebuilds every day from 2017 using hourly ERA5-Land data from EODC Orbit. It keeps older CSIC files separately for cross-checks. Hours after the final date may be provisional.")}</p>
    {saved && <p className="import-range" role="status">Inputs saved through <strong>{niceDate(saved.through)}</strong>
      {" · Final through " + niceDate(saved.consolidated) + " · Checked " + niceDate(saved.checked)}</p>}
    {running ? <JobProgress job={{ ...job, progressUnit: "steps" }} label="ERA5-Land input download" /> : <>
      {otherJob && <p className="import-range" role="status">Another analysis is running. You can download weather inputs when it finishes.</p>}
      {!plan && !error && failed && <ImportNotice title="Weather input download incomplete">{job.detail || job.stage}</ImportNotice>}
      {!plan && !failed && job?.state === "complete" && !saved && <p className="import-range" role="status">{terms(job.detail)}</p>}
      {plan && <>
        {plan.steps?.map(step => <p key={step} className="import-range">{terms(step)}</p>)}
        <p className="import-range">Estimated download {formatBytes(plan.downloadBytes)} · Keep {formatBytes(plan.retainedBytes)}</p>
        {plan.blocked && <ImportNotice title="Weather download blocked" tone="warning">{plan.blocked}</ImportNotice>}
      </>}
      {error && <ImportNotice title="Weather request failed">{error}</ImportNotice>}
      {!plan && ready && <p className="import-range" role="status">
        {saved.through === through ? "Revised inputs are ready for the same dates. " : "New inputs are ready. "}
        {["starting", "running", "busy"].includes(status.state) ? "After the current import, use " : "Use "}
        <strong>{publishAction}</strong> below to publish the maps.
      </p>}
      {!plan && !ready && !failed && !error && <p className="import-range" role="status">
        {saved && saved.checked === status.through && through === saved.through
          ? "The maps include the latest saved inputs."
          : "You can save daily inputs while a satellite import runs. This leaves the displayed maps unchanged."}
      </p>}
      <div className="import-actions">
        <button type="button" onClick={prepare} disabled={!eco || otherJob || !!request || !!offline || !!connectionError || !status.token}>
          {request === "preview" ? "Checking storage…" : request === "start" ? "Starting download…" : action.label}
        </button>
        {plan && <button type="button" disabled={!!request} onClick={() => setPlan(null)}>Cancel</button>}
      </div>
    </>}
    {offline && <ImportNotice title="Weather status unavailable · retrying">{offline}</ImportNotice>}
  </div>;
}

function ProductCard({ product, layer, loadedRevision }) {
  const { area, status, pendingJob, requestedProducts, errors, startJob, openStatus, target, loadMaps, connectionError } = useContext(MapImports);
  const { id, label, layers } = product;
  const ndvi = id === "ndvi";
  const expanded = ndvi || target.job === id;
  const era5 = area === "andarax" && id === "era5-land-weather";
  const orbit = era5 && status.era5Reader === true;
  const [weatherBusy, setWeatherBusy] = useState(false);
  const { name, provider } = knownSources(layer ?? { id: layers[0] });
  const outputs = layers.map((key) => status.layerOutputs?.[key]).filter(Boolean);
  const output = outputs[0];
  const saved = outputs.length === layers.length;
  const inRun = status.products.includes(id);
  const shared = inRun && status.products.length > 1;
  const active = ["starting", "running"].includes(status.state);
  const held = ["busy", "review"].includes(status.state);
  const requested = requestedProducts.includes(id);
  const weather = weatherStatus(status, product);
  const starting = pendingJob === "selected" && requested;
  const done = inRun && status.state === "complete" && !weather?.needsCheck;
  const state = starting ? "starting" : held ? status.state : shared && active ? "shared"
    : weather?.needsCheck && ["paused", "complete"].includes(status.state) ? "saved"
    : inRun && !shared ? status.state : saved ? "saved" : output ? "partial" : "missing";
  const dates = ndvi && ndviDates(status);
  const action = starting ? "Starting…" : inRun && active ? "Import running" : done ? "Up to date"
    : inRun && status.state === "failed" ? "Retry import" : weather?.needsCheck ? "Check for updates"
    : inRun && status.state === "paused" ? "Resume import"
    : saved ? "Check for updates" : ndvi ? "Import NDVI" : "Import layer";

  return <ImportCard title={label} job={id} state={state} compact={!ndvi} error={requested && errors.selected}>
    <p className="import-range">{orbit ? terms("Original Andarax area · Copernicus ERA5-Land via EODC Orbit · 2017 onward")
      : <>{terms(name)}{ndvi && terms(" Level-2A")}{provider && provider !== name && terms(" · " + provider)}</>}</p>
    {layer?.weatherDays && <p className="import-range">
      This import updates the original area only. For the mainland record from {layer.weatherDays.first.slice(0,4)}, use Open analysis → Shared maps.
    </p>}
    {area === "andarax" && id === "ndmi" && <p className="import-range">
      Original Andarax area · 20 m. Load these moisture maps first, then use Regional data to extend their dates to other municipalities.
    </p>}
    {ndvi && <>
      <div className="import-date-count">
        <strong>{count.format(dates.total)}</strong>
        <div>Saved {terms("NDVI")} dates
          {dates.regular != null && <span>{count.format(dates.regular)} regular + {count.format(dates.extra)} extra</span>}
        </div>
        {output?.start && output.through && <div className="import-date-range">{niceDate(output.start)}<br />{niceDate(output.through)}</div>}
      </div>
      <p className="import-range">Original 10 m observations. The regular import checks two windows per week. A window can have no usable capture.</p>
      <ImportGuide source="ndvi" />
      {["running", "failed", "starting"].includes(status.extraNdvi?.state) &&
        <p className="import-range">Extra dates · {states[status.extraNdvi.state]}</p>}
    </>}
    {expanded && <>
      {!ndvi && layers.length > 1 && <>
        <p className="import-range">One package for rainfall, minimum and maximum temperature. {outputs.length} of {layers.length} layers saved.</p>
        {weather?.through && <p className="import-range">Data through <strong>{niceDate(weather.through)}</strong>
          {weather.checked && <> · Last checked {niceDate(weather.checked)}</>}</p>}
      </>}
      {!ndvi && layers.length === 1 && output && <p className="import-range">{count.format(output.frames)} maps saved{output.through && " through " + niceDate(output.through)}</p>}
      {inRun && !shared && <RunProgress productId={id} />}
      {shared && <p className="import-range">Shared import · {states[status.state]}. Batch import shows progress for all {status.products.length} products.</p>}
      {!inRun && active && !orbit && <p className="import-range">Another import is running. You can start this one when it finishes.</p>}
      {orbit && !(inRun && active) && <Era5Inputs through={weather.through} publishAction={action} onBusy={setWeatherBusy} />}
      {era5 && !orbit && <p className="import-range">{terms("The CSIC public ERA5-Land series ends in 2021. To rebuild from hourly data starting in 2017, update the viewer and install the optional EODC weather reader.")}</p>}
      <div className="import-actions">
        <button onClick={() => startJob("selected", [id])} disabled={held || active || done || weatherBusy || !!pendingJob || !!connectionError || !status.token}>{hintTerms(action)}</button>
        <button onClick={() => loadMaps(layers)} disabled={!output || !status.revision || loadedRevision === status.revision}>Load maps</button>
        <button className="import-batch-link" onClick={() => openStatus("selected", id)}>View in batch</button>
      </div>
    </>}
  </ImportCard>;
}

export function ImportPanel({ layerGroups, loadedRevision, loadedSeries, loadedWildfires }) {
  const { status, connectionError, pendingJob, startJob, errors, loadMaps,
    target: importTarget, openStatus, closeStatus } = useContext(MapImports);
  const open = Boolean(importTarget);
  const batch = importTarget?.job === "selected";
  const providers = importTarget?.job === "providers";
  const cnig = useCnig(providers ? status?.token : null);
  const pending = pendingJob === "selected";
  const pendingWildfires = pendingJob === "wildfires";
  const pendingExtra = pendingJob === "extraNdvi";
  const unavailable = Boolean(connectionError || pendingJob);
  const toggle = useRef(null);
  const panel = useRef(null);
  const focusedTarget = useRef(null);

  useLayoutEffect(() => {
    // Reveal a destination once. Polling must leave the user's scroll and focus alone.
    if (!importTarget || focusedTarget.current === importTarget) return;
    const container = panel.current;
    if (!container) return;
    if (!status && !connectionError) {
      container.focus({ preventScroll: true });
      return;
    }
    const card = container.querySelector('.import-card[aria-current="true"]');
    if (card) {
      card.focus({ preventScroll: true });
      container.scrollTop += card.getBoundingClientRect().top - container.getBoundingClientRect().top - 12;
    } else if (importTarget.productId) {
      const row = container.querySelector('label[aria-current="true"]');
      row?.scrollIntoView({ block: "nearest" });
      row?.querySelector("input")?.focus({ preventScroll: true });
    }
    focusedTarget.current = importTarget;
  }, [importTarget, status, connectionError]);

  const running = status?.state === "running";
  const starting = pending || status?.state === "starting";
  const groups = orderedProducts(status?.productGroups, layerGroups);
  const ndvi = groups.flatMap(({ items }) => items).find(({ id }) => id === "ndvi");
  const layers = layerGroups.flatMap(([, items]) => items);
  const activeJobs = [running || starting, status?.wildfires?.state === "running" || pendingWildfires,
    status?.extraNdvi?.state === "running" || pendingExtra,
    ...Object.entries(status?.ndviSeries ?? {}).map(([source, job]) => job.state === "running" || source === pendingJob)]
    .filter(Boolean).length;
  const errorFor = (job) => errors[job];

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
        <section className="import-panel" id="satellite-import-panel" aria-labelledby="satellite-import-heading">
          <div className="import-heading">
            <h2 id="satellite-import-heading">Map import</h2>
            <div className="import-views" role="group" aria-label="Import view">
              <button aria-pressed={!batch && !providers} onClick={() => openStatus(importTarget.productId)}>By layer</button>
              <button aria-pressed={batch} onClick={() => openStatus("selected")}>Batch import</button>
              <button aria-pressed={providers} onClick={() => openStatus("providers")}>Data providers</button>
            </div>
          </div>
          <div className="import-body" key={providers ? "providers" : batch ? "batch" : "layers"} ref={panel} tabIndex={-1}>
            {connectionError && <ImportNotice title="Import status unavailable">{connectionError}</ImportNotice>}
            {!status && !connectionError && <p className="import-range">Reading import status…</p>}
            {status && <div className="import-cards">
              {providers ? <section className="import-card" aria-label="CNIG">
                <CnigAccount account={cnig} />
              </section> : batch ? <BatchImport groups={groups} loadedRevision={loadedRevision} /> : <>
                {status.wildfires && <WildfireImport status={status.wildfires} loaded={loadedWildfires}
                  pending={pendingWildfires} error={errorFor("wildfires")} offline={unavailable}
                  begin={() => startJob("wildfires")}
                  load={() => loadMaps(wildfireBackgrounds)} />}
                <h3 className="import-group-heading">Greenness · Sentinel-2</h3>
                {ndvi && <ProductCard product={ndvi} loadedRevision={loadedRevision} />}
                {status.extraNdvi && <SupplementalNdvi status={status.extraNdvi} busy={pendingExtra}
                  error={errorFor("extraNdvi")} offline={unavailable}
                  begin={() => startJob("extraNdvi")} load={() => loadMaps(["ndvi"])} />}
                {status.ndviSeries && <h3 className="import-group-heading"><span>Regular {terms("NDVI")} timelines</span></h3>}
                {orderedSeries(status.ndviSeries, layerGroups).map((source) => <NdviSeriesControl key={source}
                  source={source} job={status.ndviSeries[source]} loaded={loadedSeries?.[source]} pending={pendingJob}
                  error={errorFor(source)} offline={unavailable} begin={startJob} load={(id) => loadMaps([id])} />)}
                {groups.map(({ label, items }) => {
                  const others = items.filter(({ id }) => id !== "ndvi");
                  if (!others.length) return null;
                  return <React.Fragment key={label}>
                    <h3 className="import-group-heading">{terms(label)}</h3>
                    {others.map((product) => <ProductCard key={product.id} product={product} loadedRevision={loadedRevision}
                      layer={layers.find((item) => product.layers.includes(item.id))} />)}
                  </React.Fragment>;
                })}
              </>}
            </div>}
          </div>
        </section>
      )}
    </div>
  );
}
