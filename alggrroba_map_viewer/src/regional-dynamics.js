// The archive date identifies the output year. Keep it as the selection and
// probe key even when the observations span several calendar years.
function displayFrame(id, frame) {
  const y = Number(frame.captured.slice(0,4));
  const winter = "Dec " + (y-1) + "–Feb " + y;
  const summer = "Jul–Sep " + y;
  const period = {
    "eco-winter": winter,
    "eco-summer": summer,
    "eco-contrast": winter + " minus " + summer,
    "eco-median": (y-2) + "–" + y,
    "eco-stability": (y-2) + "–" + y,
    "eco-quality": "Jan–Dec " + y,
  }[id];
  if (!period && frame.asset) return frame;
  return { ...frame, asset: frame.asset || frame.regionalTile,
    ...(period && { label:period, vegetationPeriod:period }) };
}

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
  const frames = visible.map(frame => displayFrame(layer.id,frame));
  const provisional = extended.some(f => f.regionalDynamics?.provisional > 0);
  const complete = extended.length > 0 && !provisional && layer.frames.every(f => f.regionalDynamics?.complete);
  const missingYears = layer.frames.filter(f => !f.regionalTile).map(f => Number(f.captured.slice(0,4)));
  const note = layer.id === "eco-sensitivity"
    ? "New areas appear after monthly gap filling and validation."
    : "Added areas update automatically from saved monthly observations." +
      (provisional ? " Provisional values can change after validation." : "");
  return {
    ...layer, frames, kind: frames.length ? layer.kind || "event" : undefined,
    archiveScope: true, partialArea: !complete, outside, archiveStatus: undefined,
    dynamicsScope: { additional: additional.length, extended: extended.length, provisional, complete, previewOnly, missingYears },
    coverage: frames.map(f => [f.periodStart || f.captured, f.periodEnd || f.captured]),
    note: [layer.note, note, !outside && "Raster downloads cover the original Andarax area only."].filter(Boolean).join(" "),
  };
}

export function dynamicsBadge(layer, frame) {
  const { complete, extended, provisional, previewOnly } = layer.dynamicsScope;
  if (frame?.captured && !previewOnly) {
    const info = frame.regionalDynamics;
    const year = layer.id === "eco-trend" ? "" : frame.captured.slice(0,4) + " · ";
    if (!info) return { label:year + "Original area", tone:"muted" };
    if (info.provisional) return { label:year + "Provisional", tone:"warning" };
    return info.complete ? { label:year + "Ready", tone:"ready" } : { label:year + "Partial area", tone:"muted" };
  }
  if (complete) return { label: "Ready", tone: "ready" };
  if (provisional) return { label: "Provisional", tone: "warning" };
  if (extended) return { label: "Partial area", tone: "muted" };
  if (layer.frames.length) return { label: "Original area", tone: "muted" };
  if (previewOnly) return { label: "Preview only", tone: "muted" };
  return { label: layer.id === "eco-sensitivity" ? "Awaiting validation" : "Pending", tone: "muted" };
}

// Restrict ranges to consecutive years. In particular 2008–12 and 2020–25
// must never look like one uninterrupted period.
export function yearRuns(years) {
  const spans = [];
  for (const year of [...new Set(years)].sort((a,b)=>a-b)) {
    const last = spans.at(-1);
    if (last && last[1] + 1 === year) last[1] = year;
    else spans.push([year,year]);
  }
  return spans.map(([a,b])=>a === b ? String(a) : a+"–"+b).join(", ");
}

export function trendEvidence(info) {
  const counts = info?.yearBlockCounts;
  if (!counts || !Object.keys(counts).length) return null;
  const years = Object.keys(counts).map(Number);
  const gaps = [];
  for (let y = Math.min(...years); y <= Math.max(...years); y++) {
    if (!counts[y]) gaps.push(y);
  }
  const range = info.minYears === info.maxYears ? String(info.minYears) : info.minYears+"–"+info.maxYears;
  return { years:yearRuns(years), gaps:yearRuns(gaps), range,
    rows:years.map(y=>({year:y,blocks:counts[y]})) };
}

export function dynamicsInputText(layer) {
  const inputs = layer.dynamicsInputs;
  if (!inputs?.blocks) return "";
  if (inputs.blocks === 1) return (inputs.fullYears ? "The saved block has at least one full year of monthly maps. " :
    "The saved block still needs a full year of monthly maps. ") +
    (inputs.validated ? "Monthly validation passed." : "Monthly validation pending.");
  return inputs.fullYears + " of " + inputs.blocks + " saved blocks with a full year of monthly maps · " +
    inputs.validated + " of " + inputs.blocks + " validated.";
}

export function dynamicsFrameText(layer, frame) {
  const info = frame?.regionalDynamics;
  if (!frame?.regionalTile || !info) return layer.outside || !frame ? "No regional map for this date" : "Original area only";
  const count = info.municipalities.length;
  const extension = layer.dynamicsScope.additional;
  const place = layer.outside || frame.regionalOnly ? "municipalities" : "added areas";
  const summary = extension === 1 ? "Regional data available" : count + " of " + extension + " " + place + " with data";
  const trend = layer.id === "eco-trend" && trendEvidence(info);
  const span = trend ? "Regional inputs " + trend.years : layer.id === "eco-trend" && info.firstYear && info.lastYear
    ? "Regional span " + info.firstYear + "–" + info.lastYear + " · Gaps unknown" : "";
  return [
    info.complete ? "All areas prepared" : summary,
    info.provisional > 0 && "Provisional",
    span,
  ].filter(Boolean).join(" · ");
}

export function dynamicsRule(id) {
  switch (id) {
    case "eco-median":
    case "eco-stability": return "A cell needs three consecutive valid years without a mapped fire. The timeline selects the last year.";
    case "eco-winter": return "Winter runs from the preceding December through February. At least two of these months need observations and the full year must qualify.";
    case "eco-contrast": return "Winter minus summer needs at least two observed months in each season and nine in the calendar year. Positive values mean greener winters.";
    case "eco-quality": return "Each area needs twelve monthly maps. A cell can have zero observed months. Blank areas have no result.";
    case "eco-trend": return "A slope needs at least eight valid years. Available years can vary across the map.";
    case "eco-sensitivity": return "This map needs validated gap fills. It stays blank where the two annual medians cannot be compared.";
    default: return "Each added area needs a full calendar year of monthly maps. Cells with too few observations stay blank.";
  }
}
