import { intersection, union } from "polyclip-ts";
import { cycles } from "./rain-choices.js";
import { scopeDynamicsLayer } from "./regional-dynamics.js";
import { observationJobs, observationScope } from "./regional-ndvi.js";
import { mainlandGeometry } from "./mainland.js";

const iso = day => day.toISOString().slice(0, 10);
const monthName = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
const dailyName = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const rainTitles = {
  daily: "Daily rainfall", monthly: "Monthly rainfall", annual: "Annual rainfall", hydro: "Hydrological year",
  custom: "Custom rainfall total", anomaly: "Rainfall anomaly", trend: "Rainfall trend",
  difference: "Rainfall change", confidence: "Trend confidence",
};

export function rainfallLayers(region, layers) {
  const rain = region.rainfall;
  if (!rain?.ready || !rain.periods) return layers;
  const byId = new Map(layers.map(l => [l.id, l]));
  const source = byId.get("eco-rain");
  for (const [step, spec] of Object.entries(rain.periods)) {
    const id = "eco-rain" + (step === "monthly" ? "" : "-" + step);
    const summary = ["trend", "difference", "confidence"].includes(step);
    const title = byId.get(id)?.title || rainTitles[step] || (cycles[step]?.[0] || step) + " rainfall";
    const months = summary || step === "custom" ? rain.difference.months : (cycles[step] || cycles.annual)[1];
    const frames = Array.from({ length: spec.count }, (_, index) => {
      const day = new Date(spec.first);
      if (step === "daily") day.setUTCDate(day.getUTCDate() + index);
      else if (["monthly","anomaly"].includes(step)) day.setUTCMonth(day.getUTCMonth() + index);
      else day.setUTCFullYear(day.getUTCFullYear() + index);
      const start = iso(day);
      const asset = "rg-" + region.key + "-rain" + step + "-" + start;
      const frame = { asset, minZoom: 5, maxZoom: 10, captured: start };
      if (step === "daily") return { ...frame, interval: "day", label: dailyName.format(day) };
      if (["monthly","anomaly"].includes(step)) return { ...frame, interval: "month", label: monthName.format(day),
        periodStart: start, periodEnd: iso(new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth()+1, 0))) };
      const year = day.getUTCFullYear();
      const last = months.at(-1);
      const { periodA, periodB, trendYears } = rain.difference || {};
      const firstYear = summary ? (step === "difference" ? periodA : trendYears)?.[0] ?? year : year;
      const periodStart = iso(new Date(Date.UTC(firstYear - Number(months[0] > last), months[0] - 1, 1)));
      const periodEnd = iso(new Date(Date.UTC(year, last, 0)));
      const label = step === "difference" ? periodB.join("–") + " − " + periodA.join("–") :
        summary ? firstYear + "–" + year :
        (cycles[step]?.[0] || "Selected months") + " · " + (months[0] > last ? (year - 1) + "/" : "") + year;
      return { ...frame, months, year, periodStart, periodEnd, captured: periodEnd, interval: "year", label,
        ...(step === "difference" ? { periodA, periodB } : summary ? { trendYears } : {}) };
    });
    byId.set(id, { id, title, kind: summary ? "static" : "event", regional: true,
      group: source?.group || "Water, moisture and climate", frames, source: rain.source,
      sourceUrl: rain.sourceUrl, resolution: "~2.5 km", legend: spec.palette.map(([v, color]) => ({
        text: step === "confidence" ? (["Drier","Unresolved","Wetter"][v+1] || String(v)) : String(v), color })),
      note: "PTI-grid rainfall for selected municipalities. Values use the original climate grid. Coastal gaps stay blank. " +
        (step === "trend" ? "Median of pairwise slopes in mm per decade for the selected months." :
          step === "confidence" ? "Direction of the 95% trend interval. Unresolved intervals include zero." :
          step === "anomaly" ? "Difference from the monthly mean in mm." :
          step === "difference" ? "Mean rainfall for selected months in " + rain.difference.periodB.join("–") +
            " minus " + rain.difference.periodA.join("–") + ", in mm." : "Totals in mm.") });
  }
  return [...byId.values()];
}

export function selectedNotes(collection, boundary) {
  const inside = ([x, y], ring) => {
    let hit = false;
    for (let i = 1; i < ring.length; i++) {
      const [x0, y0] = ring[i-1], [x1, y1] = ring[i];
      if ((y0 > y) !== (y1 > y) && x < (x1-x0)*(y-y0)/(y1-y0)+x0) hit = !hit;
    }
    return hit;
  };
  return { ...collection, features: collection.features.flatMap(note => {
    if (note.properties.draft) return [note];
    const { type, coordinates } = note.geometry;
    if (type === "Point") return boundary.coordinates.some(([outer, ...holes]) =>
      inside(coordinates, outer) && !holes.some(ring => inside(coordinates, ring))) ? [note] : [];
    if (type !== "Polygon") return [note];
    const clipped = intersection(boundary.coordinates, coordinates);
    return clipped.length ? [{...note, geometry:{type:"MultiPolygon", coordinates:clipped}}] : [];
  }) };
}

// Older Andarax servers can still advertise the coarse map alongside MTN25.
// Remove it before building either the visible catalogue or the raster sources.
function andaraxReferences(manifest) {
  const retired = id => id === "topography" || id === "topography-wide";
  const keep = layer => !retired(layer.id);
  const layers = manifest.layers.filter(keep);
  const detailed = layers.find(layer => layer.id === "mtn25" && layer.frames?.length);
  return {
    ...manifest, layers,
    layerCatalog: manifest.layerCatalog?.filter(keep),
    base: detailed?.id ?? (retired(manifest.base) ? null : manifest.base),
    defaultLayer: retired(manifest.defaultLayer) ? detailed?.id : manifest.defaultLayer,
  };
}

// Link just the saved runoff survey. The main archive keeps its own map
// boundary, default camera, reference maps and observation dates.
function withRunoff(manifest, alhama) {
  const local = alhama?.layers?.find(layer => layer.id === "runoff");
  const footprint = alhama?.boundary;
  if (!local?.frames?.length || !["Polygon", "MultiPolygon"].includes(footprint?.type) ||
      manifest.layers.some(layer => layer.id === local.id)) return manifest;
  const layer = { ...local, surveyFootprint: footprint, frames: local.frames.map(frame => ({
    ...frame, localArchive: "alhama", regionalRevision: alhama.revision,
  })) };
  return { ...manifest, layers: [...manifest.layers, layer] };
}

export function regionalManifest(manifest, archiveId, alhama) {
  if (archiveId === "andarax") manifest = withRunoff(andaraxReferences(manifest), alhama);
  const region = manifest.regional;
  if (!region?.municipalities?.length) return manifest;
  const municipalities = region.municipalities.map(m => ({ ...m, geometry: mainlandGeometry(m.geometry) }));
  const outline = union(...municipalities.map(m => m.geometry.coordinates));
  const bounds = [180, 90, -180, -90];
  for (const [ring] of outline) for (const [x, y] of ring) {
    bounds[0] = Math.min(bounds[0], x);
    bounds[1] = Math.min(bounds[1], y);
    bounds[2] = Math.max(bounds[2], x);
    bounds[3] = Math.max(bounds[3], y);
  }
  const area = municipalities.reduce((n, m) => n + m.area, 0);
  const added = municipalities.reduce((n, m) => n + m.area - m.overlap, 0);
  const outside = municipalities.every(m => !m.overlap);
  const layers = rainfallLayers(region, manifest.layers).map(l => {
      if (l.surveyFootprint) {
        const coordinates = intersection(outline, l.surveyFootprint.coordinates);
        return coordinates.length ? { ...l, surveyFootprint: { type: "MultiPolygon", coordinates } }
          : { ...l, frames: [], kind: undefined, outside: true };
      }
      if (l.regionalBase) return {...l, partialArea: municipalities.some(m => m.proposed === false),
        coverage:l.weatherDays ? [[l.weatherDays.first,l.weatherDays.last]] : l.coverage};
      // The offline mosaic spans the approved mainland independently of
      // the original Andarax boundary and the selected observation dates.
      if (l.regionalReference) return { ...l, partialArea: municipalities.some(m => m.proposed === false) };
      if (l.regionalTree) {
        const approved = municipalities.some(m => m.proposed !== false);
        const frames = l.frames.filter(f => f.regionalTree ? approved : !outside);
        const partialArea = municipalities.some(m => m.proposed === false) ||
          frames.some(f => !f.regionalTree || f.coverage < 100);
        const note = "Regional maps use the saved inputs at the last tree calculation. " +
          "Coverage and downloads refer to the full approved mainland. " +
          (frames.some(f => !f.regionalTree) ? "Earlier surveys cover the original study only. " : "");
        return { ...l, frames, kind: frames.length ? l.kind : undefined, partialArea,
          note: note + l.note, coverage: frames.map(f => [f.periodStart || f.captured, f.periodEnd || f.captured]) };
      }
      if (l.regionalDynamics) return scopeDynamicsLayer(l, region);
      if (l.regional) return l;
      const mixed = Object.hasOwn(observationJobs, l.id);
      const scope = mixed ? observationScope(l, municipalities) : null;
      const frames = outside && (mixed || l.id.startsWith("eco-")) ? l.frames.filter(f => f.regionalTile) : l.frames;
      return { ...l, frames, kind: frames?.length || !l.frames?.length ? l.kind : undefined,
        ...(outside && mixed && {archiveStatus: undefined, coverage: frames.map(f => [f.periodStart || f.captured, f.periodEnd || f.captured])}),
        outside, archiveScope: true, partialArea: added > .001 && !scope?.complete,
        ...(l.id === "ndmi" ? { regionalMoisture: scope } : { regionalNdvi: scope }),
        note: (mixed ? "Added areas show only the observations available for this date. " : "") +
        "Original archive statistics and raster exports cover the Andarax footprint. " + (l.note || "") };
    });
  const scope = layers.find(l => l.id === "ndvi-monthly-fused")?.regionalNdvi;
  const extra = added > .001 ? " · Monthly NDVI outside the archive · " +
    (scope ? scope.available + (scope.available === 1 ? " date" : " dates") + " with data" : (region.ndviMonths || 0) + " dates prepared") : "";
  const subtitle = municipalities.length + (municipalities.length === 1 ? " municipality" : " municipalities") +
    " · " + area.toLocaleString("en-GB", { maximumFractionDigits: 1 }) + " km²" +
    (region.rainfall?.ready ? " · Rain through " + region.rainfall.end : "") + extra;
  const fallback = outside && !layers.find(l => l.id === manifest.defaultLayer)?.frames?.length;
  return { ...manifest, bounds, subtitle, boundary: { type: "MultiPolygon", coordinates: outline },
    regional: { ...region, municipalities },
    defaultLayer: fallback && region.rainfall?.ready ? "eco-rain" : manifest.defaultLayer, layers };
}
