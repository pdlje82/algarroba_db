// Count municipalities that need extra land, separately from valid pixel percentages.
// A completed search with no clear observation still counts as a checked date.
export const observationJobs = {
  "ndvi-monthly-fused": "monthly", "ndvi-3day-hls": "hls", ndvi: "sentinel-2", ndmi: "ndmi",
};

export const isDetailedJob = job => ["hls", "sentinel-2", "ndmi"].includes(job);

export function detailInterval(source) {
  if (!source) return { first: "2020-01-01", through: "2020-01-31" };
  const day = new Date(source.next || source.through);
  day.setUTCDate(1);
  const first = day.toISOString().slice(0, 10);
  day.setUTCMonth(day.getUTCMonth() + 1, 0);
  const end = day.toISOString().slice(0, 10);
  return { first, through: end < source.through ? end : source.through };
}

export function observationScope(layer, municipalities) {
  const job = observationJobs[layer.id];
  const frames = layer.frames;
  const total = municipalities.filter(m => m.proposed !== false && m.area > m.overlap).length;
  // The viewer may still be connected to an older server. Never infer completeness
  // from the existence of a single mosaic or from dates filtered for display.
  if (!job || !total || !frames.length || !frames.every(f => f.regionalCoverage?.total === total)) return null;
  const dates = frames.length;
  const checked = frames.filter(f => f.regionalCoverage.checked === total).length;
  const available = frames.filter(f => f.regionalCoverage.withData > 0).length;
  const started = frames.some(f => f.regionalCoverage.checked || f.regionalCoverage.withData);
  const provisional = frames.some(f => f.regionalCoverage.provisional);
  const retained = frames.some(f => f.regionalCoverage.retained);
  const preview = municipalities.some(m => m.proposed === false);
  // Keep the original moisture dates even when the visible selection has no tiles yet.
  const source = job === "ndmi" ? {
    first: frames[0].captured, through: frames.at(-1).captured,
    next: frames.find(f => f.regionalCoverage.checked < total || f.regionalCoverage.retained > 0)?.captured,
  } : null;
  return { job, total, dates, checked, available, started, provisional, retained, preview, source,
    complete: checked === dates && !provisional && !retained && !preview };
}

export function observationBadge(scope) {
  if (scope.retained) return { tone: "warning", label: "Previous maps kept" };
  if (scope.provisional) return { tone: "warning", label: "Provisional" };
  if (scope.complete) return { tone: "ready", label: "All dates checked" };
  return { tone: "muted", label: scope.started ? "Partial area" : "Original area" };
}

// Preserve the existing greenness API. Moisture has a separate timeline and job.
export const ndviScope = (layer, municipalities) => layer.id === "ndmi" ? null : observationScope(layer, municipalities);
export const ndviBadge = observationBadge;

export function observationFrameText(frame) {
  const info = frame?.regionalCoverage;
  if (!info) return "";
  const { checked, withData, total, provisional, retained } = info;
  return [
    checked + "/" + total + (total === 1 ? " area checked" : " areas checked"),
    withData + " with data",
    provisional > 0 && provisional + " provisional",
    retained > 0 && retained + " kept from earlier maps",
  ].filter(Boolean).join(" · ");
}
