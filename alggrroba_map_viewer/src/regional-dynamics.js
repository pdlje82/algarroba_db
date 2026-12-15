// A prepared annual block may still contain blank cells. Track the number of
// municipalities with additional mapped land separately from pixel coverage.
export function scopeDynamicsLayer(layer, region) {
  const municipalities = region.municipalities;
  if (!municipalities.some(m => m.area > m.overlap)) return layer;
  const outside = municipalities.every(m => !m.overlap);
  const additional = municipalities.filter(m => m.area > m.overlap && m.proposed !== false);
  const previewOnly = !additional.length;
  const extended = layer.frames.filter(f => f.regionalTile);
  const visible = outside ? extended : layer.frames;
  const frames = visible.map(frame => frame.asset ? frame : { ...frame, asset: frame.regionalTile });
  const provisional = extended.some(f => f.regionalDynamics?.provisional > 0);
  const complete = extended.length > 0 && !provisional && layer.frames.every(f => f.regionalDynamics?.complete);
  const note = layer.id === "eco-sensitivity"
    ? "New areas appear after monthly gap filling and validation."
    : "Added areas update automatically from saved monthly observations. Provisional values can change after validation.";
  return {
    ...layer, frames, kind: frames.length ? layer.kind || "event" : undefined,
    archiveScope: true, partialArea: !complete, outside, archiveStatus: undefined,
    dynamicsScope: { additional: additional.length, extended: extended.length, provisional, complete, previewOnly },
    coverage: frames.map(f => [f.periodStart || f.captured, f.periodEnd || f.captured]),
    note: [layer.note, note, !outside && "Raster downloads cover the original Andarax area only."].filter(Boolean).join(" "),
  };
}

export function dynamicsBadge(layer) {
  const { complete, extended, provisional, previewOnly } = layer.dynamicsScope;
  if (complete) return { label: "Ready", tone: "ready" };
  if (provisional) return { label: "Provisional", tone: "warning" };
  if (extended) return { label: "Partial area", tone: "muted" };
  if (layer.frames.length) return { label: "Original area", tone: "muted" };
  if (previewOnly) return { label: "Preview only", tone: "muted" };
  return { label: layer.id === "eco-sensitivity" ? "Awaiting validation" : "Pending", tone: "muted" };
}

export function dynamicsFrameText(layer, frame) {
  const info = frame?.regionalDynamics;
  if (!frame?.regionalTile || !info) return layer.outside || !frame ? "No regional map for this date" : "Original area only";
  const count = info.municipalities.length;
  const extension = layer.dynamicsScope.additional;
  const place = layer.outside || frame.regionalOnly ? "municipalities" : "added areas";
  const summary = extension === 1 ? "Regional data available" : count + " of " + extension + " " + place + " with data";
  const span = layer.id === "eco-trend" && info.firstYear && info.lastYear
    ? "Regional inputs " + info.firstYear + "–" + info.lastYear : "";
  return [
    info.complete ? "All areas prepared" : summary,
    info.provisional > 0 && "Provisional",
    span,
  ].filter(Boolean).join(" · ");
}

export function dynamicsRule(id) {
  switch (id) {
    case "eco-median": return "A cell needs three consecutive valid years without a mapped fire.";
    case "eco-trend": return "A slope needs at least eight valid years. Available years can vary across the map.";
    case "eco-sensitivity": return "This map needs validated gap fills. It stays blank where the two annual medians cannot be compared.";
    default: return "Each added area needs a full calendar year of monthly maps. Cells with too few observations stay blank.";
  }
}
