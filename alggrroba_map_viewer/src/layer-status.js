import { otherBuild, seriesDetail, seriesState } from "./ndvi-workflow.js";

const labels = new Intl.NumberFormat("en");

const SENTINEL = { name: "Copernicus Sentinel-2", provider: "Element 84 Earth Search" };
const LANDSAT = { name: "USGS Landsat Collection 2", provider: "Microsoft Planetary Computer" };
const HLS = { name: "NASA HLS v2.0" };
const EARTHDATA = "NASA Earthdata (LP DAAC)";
const MIRROR = "Microsoft Planetary Computer";
const IGN = "Spain IGN / CNIG";
const REDIAM = "Andalusian environmental data network (REDIAM)";
const SERIES = { "ndvi-3day-saved": "saved", "ndvi-3day-hls": "hls", "ndvi-monthly-fused": "monthly" };
const LAYER_SOURCES = {
  topography: { name: "IGN topography", provider: IGN },
  "topography-wide": { name: "IGN topography", provider: IGN },
  mtn25: { name: "IGN topography · 1:25,000", provider: IGN },
  aerial: { name: "IGN aerial photographs", provider: IGN },
  "al20-pnoa-current": { name: "PNOA orthophotos", provider: IGN },
  "al20-ams-series-b": { name: "American Series B", provider: IGN },
  elevation: { name: "IGN terrain model", provider: IGN },
  hillshade: { name: "IGN terrain model", provider: IGN },
  relief: { name: "IGN terrain model", provider: IGN },
  slope: { name: "IGN terrain model", provider: IGN },
  aspect: { name: "IGN terrain model", provider: IGN },
  runoff: { name: "IGN MDT05 elevations", provider: "Alhama field-map archive" },
  soils: { name: "LUCDEME soil survey", provider: "MITECO · LUCDEME" },
  watercourses: { name: "IGN hydrography", provider: IGN },
  "land-cover": { name: "MUCVA25 land cover", provider: REDIAM },
  ragol: { name: "AEMET station 6312E", provider: "Alhama field-map archive" },
};

const mark = (label, tone = "muted", detail = null) => ({ label, tone, detail });
const publicAccess = () => mark("Public catalogue", "ready");
const cacheUnknown = () => mark("Input cache unverified");
const used = () => mark("Used in saved build", "ready");
const noMaps = () => mark("Build pending");
const notImported = () => mark("Not imported");

function hasMaps(item) {
  return Boolean(item?.kind);
}

function hlsProvider(value) {
  if (value === "earthdata" || value === "NASA Earthdata") return EARTHDATA;
  if (value === "public-mirror" || value === "public mirror") return MIRROR;
  if (value === "saved") return "Saved HLS observations";
  return null;
}

function hlsAccess(provider, job) {
  if (provider === MIRROR) return publicAccess();
  if (provider === EARTHDATA) {
    if (job?.earthdata === true) return mark("Token detected", "running", "Credential presence only");
    if (job?.earthdata === false) return mark("Token required", "warning");
    return mark("Earthdata account required");
  }
  return mark("Access not recorded");
}

export function knownSources(item) {
  if (/^pti-(rain|tmin|tmax)$/.test(item.id)) return { name: "CSIC PTI-grid", provider: "CSIC PTI-grid" };
  if (/^era5-land-(rain|tmin|tmax)$/.test(item.id)) {
    const cds = item.sourceUrl?.includes("cds.climate.copernicus.eu");
    return { name: "ERA5-Land", provider: cds ? "Copernicus Climate Data Store" : "CSIC PTI-Clima public catalogue" };
  }
  if (["ndvi", "rgb", "ndmi", "ndvi-filled", "ndvi-3day-saved"].includes(item.id)) return SENTINEL;
  return LAYER_SOURCES[item.id] || { name: item.source || "Source not recorded" };
}

function captureDates(item) {
  return [...new Set((item?.frames || []).map((frame) => frame.captured).filter(Boolean))].sort();
}

function observationHistory(item, manifest, status) {
  if (item.id === "ndvi") return { sourceDates: captureDates(item) };
  const saved = status?.gapFill?.sourceCaptures ?? status?.layerOutputs?.ndvi?.frames;
  if (item.id === "ndvi-3day-saved") return { sourceCount: saved };
  if (item.id !== "ndvi-filled") return null;

  const sourceDates = captureDates(manifest.layers?.find((layer) => layer.id === "ndvi"));
  const processedDates = captureDates(item);
  const sourceCount = saved ?? sourceDates.length;
  const processedCount = status?.gapFill?.captures ?? processedDates.length;
  // Imports can publish new dates before the user reloads the displayed archive.
  let missingCaptures = Math.max(0, sourceCount - processedCount);
  if (sourceCount === sourceDates.length && processedCount === processedDates.length) {
    const processed = new Set(processedDates);
    missingCaptures = sourceDates.filter((day) => !processed.has(day)).length;
  }
  return { sourceDates, processedDates, sourceCount, missingCaptures };
}

function historyFor(item, job) {
  const metadata = item.archiveStatus || {};
  const frames = item.frames || [];
  const dated = hasMaps(item) && item.kind !== "static" && item.kind !== "station";
  const historicalThrough = item.mixedCadence ? item.historicalThrough : null;
  let first = null;
  let last = null;
  let nextStart = null;
  if (dated) {
    for (const frame of frames) {
      const start = frame.periodStart || frame.start || frame.captured;
      const end = frame.periodEnd || frame.captured;
      if (start && (!first || start < first)) first = start;
      if (end && (!last || end > last)) last = end;
      if (historicalThrough && start > historicalThrough && (!nextStart || start < nextStart)) nextStart = start;
    }
  }
  const from = dated ? item.mixedCadence ? first : metadata.start || first : null;
  const through = dated ? metadata.through || last : null;
  const coverage = Array.isArray(item.coverage) ? [...item.coverage] : [];
  if (from && historicalThrough && from <= historicalThrough) {
    if (!coverage.length && nextStart && through) coverage.push([nextStart, through]);
    if (!coverage.some(([low, high]) => low <= from && high >= historicalThrough)) {
      coverage.unshift([from, historicalThrough]);
    }
  }
  const targetFrom = job?.start || job?.sourceStart || null;
  const targetThrough = job?.through || null;
  return {
    from: from || null,
    through: through || null,
    frameCount: dated ? frames.length : 0,
    buildingDate: metadata.preparedAt || null,
    coverage,
    targetFrom: targetFrom && (!from || targetFrom < from) ? targetFrom : null,
    targetThrough: targetThrough && (!through || targetThrough > through) ? targetThrough : null,
    pilot: job?.pilot || null,
  };
}

function jobFor(item, status) {
  const source = SERIES[item.id];
  if (source) return { id: source, job: status?.ndviSeries?.[source], waitFor: otherBuild(source, status?.ndviSeries) };
  if (item.id === "ndvi-filled") return { id: "gapFill", job: status?.gapFill };
  if (item.id === "wildfires") return { id: "wildfires", job: status?.wildfires };
  const product = (status?.productGroups || []).flatMap((group) => group.items || [])
    .find((entry) => entry.layers?.includes(item.id));
  if (product) {
    const job = status.products?.includes(product.id) ? status : null;
    const output = status.layerOutputs?.[item.id];
    const supplemental = status.extraNdvi;
    const rawRunning = job?.state === "running" || job?.state === "starting";
    if (item.id === "ndvi" && !rawRunning && (supplemental?.state === "running"
        || supplemental?.state === "failed" && job?.state !== "failed")) {
      return { id: "extraNdvi", job: supplemental, output, productId: product.id };
    }
    return { id: "selected", job, output, productId: product.id };
  }
  return { id: null, job: null };
}

function loadedRevision(item, manifest, jobId) {
  if (SERIES[item.id]) return manifest.ndviSeriesRevisions?.[jobId];
  if (jobId === "gapFill") return manifest.gapFillRevision;
  if (jobId === "wildfires") return manifest.wildfires?.revision;
  return manifest.dataRevision ?? manifest.revision;
}

function localBuildStatus(item, job, history) {
  if (!job) return mark("Saved", "muted", "Live update status is unavailable.");
  if (item.id === "ndvi-filled") {
    const missing = history.missingCaptures;
    if (missing > 0) {
      return mark("Update needed", "warning", labels.format(missing) + (missing === 1
        ? " saved capture is missing from this build." : " saved captures are missing from this build."));
    }
    // The server also verifies the outline, seed quality and source file fingerprint.
    if (job.state === "idle" || job.preview) {
      return mark("Update needed", "warning", job.preview
        ? "Only a preview has been built." : "Rebuild to verify the current source maps and study area.");
    }
    if (job.state === "complete") return mark("Up to date", "ready", "All saved captures are included.");
  }
  // Three-day output windows are not counts of the original Sentinel-2 dates.
  const inputs = item.ndviSeries?.acquisitionDates;
  if (item.id === "ndvi-3day-saved" && Number.isInteger(inputs) && history.sourceCount > inputs) {
    return mark("Update needed", "warning", "This series used " + labels.format(inputs)
      + " Sentinel-2 dates. " + labels.format(history.sourceCount) + " are now saved.");
  }
  return null;
}

function jobUpdate(item, manifest, { id, job, output, waitFor }, history) {
  const ready = hasMaps(item) || item.id === "wildfires" && Boolean(manifest.wildfires?.available);
  const localJob = id === "saved" || id === "gapFill";
  const previousProvider = hlsProvider(item.ndviSeries?.sourceArchive);
  const nextProvider = id === "hls" && typeof job?.earthdata === "boolean"
    ? job.earthdata ? EARTHDATA : MIRROR : null;
  const currentRevision = loadedRevision(item, manifest, id);
  const rawReady = output?.frames > 0 && (!ready || output.frames > (item.frames?.length || 0)
    || Boolean(output.through && history.through && output.through > history.through)
    || Boolean(output.start && history.from && output.start < history.from));
  const hasNewMaps = id === "selected" || id === "extraNdvi"
    ? rawReady : Boolean(job?.revision && job.revision !== currentRevision);
  let badge;
  const state = seriesState(id, job);
  switch (state) {
    case "starting":
    case "running":
      badge = mark(ready ? "Updating" : localJob ? "Building" : "Importing", "running");
      break;
    case "failed":
      badge = mark(ready ? "Update failed" : "Import failed", "failed");
      break;
    case "blocked":
      badge = mark(ready ? "Update blocked" : "Blocked", "warning");
      break;
    case "review":
      badge = mark("On hold", "warning");
      break;
    case "busy":
      badge = mark("Archive in use");
      break;
    default:
      if (hasNewMaps) badge = mark("Ready to load", "ready");
      else if (job?.failedWindows > 0) badge = mark("Retry needed", "warning");
      else if (waitFor && !ready) badge = mark(waitFor === "hls" ? "Waiting for HLS" : "Waiting for monthly build", "muted",
        "Start this build after the current job finishes. It will reuse the saved daily observations.");
      else if (state === "paused") badge = id === "monthly"
        ? mark("Paused", "muted", "Resume to reuse saved observations and check remaining coverage.") : mark("Can resume");
      else if (ready && localJob) badge = localBuildStatus(item, job, history);
      else if (ready && id === "selected" && job?.state === "complete") badge = mark("Up to date", "ready");
  }
  if (!badge && !job?.lastAttemptAt) return null;
  const loadable = badge?.label === "Ready to load";
  const progress = job?.state === "running" ? job.stage || job.detail
    : SERIES[item.id] && state === "failed" ? seriesDetail(job, waitFor) : job?.detail || job?.stage;
  return {
    hasNewMaps,
    label: badge?.label || "Last import attempt",
    tone: badge?.tone || "muted",
    detail: loadable ? "A prepared version is saved on this computer." : badge
      ? badge.detail || job?.failure || job?.retryDetail || progress || null : null,
    from: (loadable ? output?.start || job?.readyFrom : !badge?.detail && job?.start) || null,
    through: (loadable ? output?.through || job?.readyThrough : !badge?.detail && job?.through) || null,
    checkedDate: job?.lastAttemptAt || null,
    nextProvider: nextProvider !== previousProvider ? nextProvider : null,
    badge: badge || null,
  };
}

function outcome(source, access, onDisk, inMaps) {
  return { ...source, access, onDisk, inMaps };
}

function archivedMap(manifest, id, label) {
  return hasMaps(manifest.layers?.find((layer) => layer.id === id)) ? mark(label, "ready") : cacheUnknown();
}

function hlsCrops(item) {
  const cache = item?.archiveStatus?.inputCache;
  if (!cache?.recorded) return null;
  return mark(cache.saved === cache.recorded ? "Dated crops saved" : cache.saved > 0 ? "Some crops saved" : "Crops missing",
    cache.saved === cache.recorded ? "ready" : "warning",
    labels.format(cache.saved) + " of " + labels.format(cache.recorded) + " recorded crop files");
}

function monthlyInputs(item, manifest, job, importStatus) {
  const counts = item.archiveStatus?.inputCounts;
  const haveBuild = hasMaps(item);
  const hlsInputProvider = hlsProvider(item.ndviSeries?.hlsProvider) || EARTHDATA;
  const prepared = (count) => {
    if (!haveBuild) return noMaps();
    if (count > 0) return mark("Build input", "ready", labels.format(count) + " prepared observations");
    return count === 0 ? mark("No prepared inputs") : mark("Use not recorded");
  };
  const countLandsat = counts && Object.entries(counts).reduce(
    (total, [family, count]) => family.startsWith("landsat-") ? total + count : total, 0,
  );
  const historical = manifest.layers?.some((layer) => layer.mixedCadence && hasMaps(layer));
  const savedHls = manifest.layers?.find((layer) => layer.id === "ndvi-3day-hls");
  const savedHlsLabel = hlsProvider(savedHls?.ndviSeries?.sourceArchive) === MIRROR
    ? "Public-mirror maps saved" : "HLS maps saved";
  const sentinelMaps = importStatus?.layerOutputs?.ndvi?.frames > 0
    ? mark("NDVI extracts saved", "ready") : archivedMap(manifest, "ndvi", "NDVI extracts saved");
  const hlsMaps = hasMaps(savedHls) ? mark(savedHlsLabel, "ready")
    : importStatus?.ndviSeries?.hls?.frames > 0 ? mark("HLS maps saved", "ready") : cacheUnknown();
  return [
    outcome({ ...HLS, provider: hlsInputProvider }, hlsAccess(hlsInputProvider, job),
      hlsCrops(savedHls) ?? hlsMaps, prepared(counts && (counts.hls ?? 0))),
    outcome(LANDSAT, publicAccess(), historical ? mark("Historical maps saved", "ready") : cacheUnknown(),
      prepared(countLandsat)),
    outcome(SENTINEL, publicAccess(), sentinelMaps, prepared(counts && (counts["sentinel-2"] ?? 0))),
  ];
}

function sourceRows(item, manifest, job, output, importStatus) {
  const ready = hasMaps(item);
  if (item.id === "ndvi-monthly-fused") {
    return { sourceSummary: "HLS · Landsat · Sentinel-2", inputs: monthlyInputs(item, manifest, job, importStatus) };
  }
  if (item.id === "ndvi-3day-hls") {
    const savedProvider = hlsProvider(item.ndviSeries?.sourceArchive);
    const provider = ready ? savedProvider : job?.earthdata ? EARTHDATA : job?.earthdata === false ? MIRROR : null;
    const acquisitionDates = item.ndviSeries?.acquisitionDates;
    const inMaps = ready ? mark("Used in saved build", "ready",
      acquisitionDates ? labels.format(acquisitionDates) + " acquisition dates prepared" : null) : noMaps();
    const onDisk = hlsCrops(item) ?? cacheUnknown();
    return { sourceSummary: HLS.name, inputs: [
      outcome({ ...HLS, provider }, hlsAccess(provider, job), onDisk, inMaps),
    ] };
  }
  if (item.mixedCadence) {
    return { sourceSummary: "Landsat · Sentinel-2", inputs: [
      outcome(LANDSAT, publicAccess(), mark("Historical maps saved", "ready"), used()),
      outcome(SENTINEL, publicAccess(), archivedMap(manifest, "ndvi", "NDVI extracts saved"), used()),
    ] };
  }
  if (item.id === "wildfires") {
    const sources = (manifest.wildfires?.sources || []).filter(({ name, records }) => name && records > 0);
    if (sources.length) {
      const summary = new Set(sources.map(({ name }) => {
        if (/REDIAM/i.test(name)) return "REDIAM";
        if (/Copernicus/i.test(name)) return "Copernicus";
        if (/GlobFire/i.test(name)) return "JRC GlobFire";
        return name;
      }));
      return {
        sourceSummary: [...summary].join(" · "),
        inputs: sources.map(({ name, records }) => outcome(
          { name }, /REDIAM|Copernicus|GlobFire/i.test(name) ? publicAccess() : mark("Access not recorded"),
          mark("Catalogue records saved", "ready", labels.format(records) + (records === 1 ? " record" : " records")),
          mark("Used in saved catalogue", "ready"),
        )),
      };
    }
    const catalogue = manifest.wildfires?.available;
    const local = catalogue ? mark("Source breakdown unverified") : cacheUnknown();
    const inMaps = catalogue ? mark("Use not recorded") : noMaps();
    return { sourceSummary: "REDIAM · Copernicus EMS / EFFIS", inputs: [
      outcome({ name: "REDIAM fire records", provider: REDIAM }, publicAccess(), local, inMaps),
      outcome({ name: "Copernicus EMS / EFFIS fire records" }, publicAccess(), local, inMaps),
    ] };
  }
  const source = knownSources(item);
  let access = mark("Access not recorded");
  if (source === SENTINEL || source.provider === IGN || source.provider === REDIAM || source.name === "CSIC PTI-grid"
      || source.provider === "CSIC PTI-Clima public catalogue" || source.provider === "MITECO · LUCDEME") {
    access = publicAccess();
  } else if (source.provider === "Copernicus Climate Data Store") {
    access = mark("CDS account required");
  } else if (source.provider === "Alhama field-map archive") {
    access = mark("Local archive");
  }
  const derived = ["ndvi-filled", "ndvi-3day-saved"].includes(item.id);
  const local = derived ? archivedMap(manifest, "ndvi", "NDVI extracts saved")
    : ready || output?.frames > 0 ? mark(item.group === "Reference maps" ? "Tiles cached" : "Maps saved", "ready") : cacheUnknown();
  const inMaps = ready ? used() : output?.frames > 0 ? mark("Prepared maps saved", "ready")
    : derived ? noMaps() : notImported();
  return { sourceSummary: source.name, inputs: [
    outcome(source, access, local, inMaps),
  ] };
}

export function osmStatus(terrain, error) {
  const osm = terrain?.osm;
  const ready = Boolean(osm?.studyOverlay);
  const preparing = ["running", "pausing"].includes(terrain?.state);
  const failed = error || terrain?.state === "failed";
  const badge = ready ? mark("Cached", "ready")
    : failed ? mark("Preparation failed", "failed")
    : preparing || !terrain ? mark(preparing ? "Preparing" : "Checking", "running")
    : mark(terrain.state === "paused" ? "Paused" : "Prepare overlay", "warning");
  return {
    ready, badge, history: {}, sourceSummary: "Geofabrik · Andalucía",
    inputs: [outcome({ name: "OpenStreetMap", provider: "Geofabrik Andalucía" }, publicAccess(),
      osm ? mark(ready ? "Tiles cached" : "Surroundings only", "ready") : noMaps(),
      ready ? mark("Overlay ready", "ready") : noMaps())],
  };
}

export function layerStatus(item, manifest, status) {
  const target = jobFor(item, status);
  const history = { ...historyFor(item, target.job), ...observationHistory(item, manifest, status) };
  const update = jobUpdate(item, manifest, target, history);
  const ready = hasMaps(item) || item.id === "wildfires" && Boolean(manifest.wildfires?.available);
  const badge = update?.badge || (ready
    ? mark(item.group === "Reference maps" ? "Cached" : "Ready", "ready")
    : mark(SERIES[item.id] || item.id === "ndvi-filled" ? "Build pending" : "Not imported"));
  return {
    ready,
    badge,
    loadable: Boolean(update?.hasNewMaps),
    jobId: target.id,
    productId: target.productId,
    history,
    update,
    ...sourceRows(item, manifest, target.job, target.output, status),
  };
}
