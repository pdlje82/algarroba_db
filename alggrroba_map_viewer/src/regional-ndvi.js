// Count municipalities that need extra land, separately from valid pixel percentages.
// A completed search with no clear observation still counts as a checked date.
const jobs = { "ndvi-monthly-fused": "monthly", "ndvi-3day-hls": "hls", ndvi: "sentinel-2" };

export function ndviScope(layer, municipalities) {
  const job = jobs[layer.id];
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
  return { job, total, dates, checked, available, started, provisional, retained, preview,
    complete: checked === dates && !provisional && !retained && !preview };
}

export function ndviBadge(scope) {
  if (scope.retained) return { tone: "warning", label: "Previous maps kept" };
  if (scope.provisional) return { tone: "warning", label: "Provisional" };
  if (scope.complete) return { tone: "ready", label: "All dates checked" };
  return { tone: "muted", label: scope.started ? "Partial area" : "Original area" };
}

export function ndviFrameText(frame) {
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
