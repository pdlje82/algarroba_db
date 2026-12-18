import { knownSources } from "./layer-status.js";

// The IDs in the archive also identify dates, downloads, probes and saved
// choices. This index orders them without copying or rewriting the layers.
export const fields = [
  ["refs", "", "Reference maps", [
    ["refs", "Reference maps", ["mtn25", "ign-imagery", "osm"]],
  ]],
  ["land", "01", "Landscape, terrain & soils", [
    ["local-terrain", "Terrain & hydrology", ["result-terrain", "lidar"]],
    ["terrain", "Terrain", ["elevation", "hillshade", "relief", "slope", "aspect"]],
    ["soils", "Soils & land use", ["soils", "land-cover", "eco-orchards"]],
    ["imagery", "Imagery", ["al20-pnoa-current", "al20-ams-series-b", "aerial", "rgb"]],
    ["other", "Other maps", []],
  ]],
  ["water", "02", "Water, moisture & local climate", [
    ["rainfall", "Rainfall", ["eco-rain-daily", "eco-rain", "eco-rain-annual", "eco-rain-hydro",
      "eco-rain-winter", "eco-rain-spring", "eco-rain-summer", "eco-rain-autumn", "eco-rain-custom"]],
    ["rain-change", "Rainfall change", ["eco-rain-anomaly", "eco-rain-trend", "eco-rain-relative",
      "eco-rain-difference", "eco-rain-share", "eco-rain-confidence"]],
    ["atmosphere", "Atmospheric conditions · CERRA", ["cerra-temp", "cerra-humidity", "cerra-dew",
      "cerra-spread", "cerra-speed", "cerra-direction", "cerra-low", "cerra-cloud", "cerra-liquid", "cerra-solar"]],
    ["microclimate", "Local microclimate", ["cerra-localtemp", "cerra-localhumidity", "cerra-inversion",
      "cerra-cold", "cerra-exposure", "cerra-lift", "cerra-vpd"]],
    ["fog", "Fog potential", ["fog-all", "fog-radiation", "fog-advection", "fog-orographic", "result-fog"]],
    ["moisture", "Moisture & drainage", ["ndmi", "watercourses", "runoff"]],
    ["weather", "Weather archives", ["pti-rain", "pti-tmin", "pti-tmax",
      "era5-land-rain", "era5-land-tmin", "era5-land-tmax", "ragol"]],
  ]],
  ["veg", "03", "Vegetation & ecosystem condition", [
    ["greenness", "Greenness", ["ndvi-monthly-fused", "ndvi-3day-hls", "ndvi"]],
    ["dynamics", "Vegetation dynamics", ["eco-annual", "eco-amplitude", "eco-summer", "eco-winter",
      "eco-contrast", "eco-median", "eco-stability", "eco-trend", "eco-sensitivity", "eco-quality"]],
    ["trees", "Tree evidence", ["eco-score", "eco-support", "eco-history-score", "eco-history-support"]],
    ["canopy", "Canopy & height", ["eco-canopy", "eco-height"]],
  ]],
  ["restoration", "04", "Ecological restoration", [
    ["planting", "Planting history", ["gador-plantations", "gador-projects"]],
    ["works", "Post-fire work", ["gador-restoration"]],
  ]],
  ["risk", "05", "Environmental risks", [
    ["wildfires", "Wildfires", ["wildfires", "wildfire-ndvi"]],
    ["recovery", "Fire recovery", ["eco-recovery", "eco-controls", "eco-discrepancy"]],
  ]],
];

function extraGroup({ id, group, product, kind, regionalDynamics }) {
  if (group === "Reference maps") return "refs";
  if (product === "structure" || /^(eco-)?regional-tree-/.test(id)) {
    return /-(score|support)$/.test(id) ? "trees" : "canopy";
  }
  if (id.startsWith("eco-rain-")) return "rainfall";
  if (id.startsWith("ndvi-")) return "greenness";
  if (kind === "station" || group?.startsWith("Water")) return "weather";
  if (regionalDynamics || group?.startsWith("Vegetation")) return "dynamics";
  if (group?.startsWith("Landscape")) return "terrain";
  return "other";
}

export function fieldCatalogue(items, eventId) {
  // The prepared record supersedes the earlier catalogue placeholder.
  const remaining = new Map(items.map(item => [item.id, item]));
  remaining.delete("eco-hatch"); // Display option on tree evidence.
  const groups = new Map();
  for (const [, , , rows] of fields) {
    for (const [key, , ids] of rows) {
      const layers = ids.filter(id => remaining.has(id)).map(id => remaining.get(id));
      for (const layer of layers) remaining.delete(layer.id);
      groups.set(key, layers);
    }
  }
  // Promote the selected fire's local surveys without hiding other studies.
  const extras = [...remaining.values()];
  if (eventId) extras.sort((a, b) => Number(b.fire === eventId) - Number(a.fire === eventId));
  for (const item of extras) groups.get(extraGroup(item)).push(item);
  return fields.map(([id, number, title, rows]) => ({
    id, number, title,
    groups: rows.map(([key, name]) => ({ id: key, title: name, items: groups.get(key) }))
      .filter(group => group.items.length),
  }));
}

const favourites = new Set([
  "result-terrain", "result-fog", "lidar",
  "osm", "ign-imagery", "elevation", "aspect", "eco-rain-annual", "eco-rain", "eco-rain-trend", "ndmi", "runoff", "fog-all",
  "cerra-temp", "cerra-humidity", "cerra-vpd",
  "ndvi-monthly-fused", "eco-annual", "eco-summer", "ndvi-3day-hls", "eco-score", "eco-support",
  "eco-history-score", "eco-canopy", "gador-plantations", "wildfires", "eco-recovery", "gador-restoration",
]);

export function migrateLibrary(lists, items) {
  const defaults = new Set(items.map(item => item.id).filter(id => favourites.has(id)));
  const included = new Set(defaults);
  // A positive choice in any task wins over another task's exclusion. Keep
  // explicit stars even if their archive or local survey isn't loaded today.
  const choices = ["explore", "trees", "fires"].flatMap(task => Object.entries(lists?.[task] ?? {}));
  for (const [id, value] of choices) if (value === false) included.delete(id);
  for (const [id, value] of choices) if (value === true) included.add(id);
  return { defaults, included };
}

const aliases = {
  mtn25: "offline topographic map 25000 Mapa Topográfico Nacional",
  "ign-imagery": "IGN CNIG Sentinel-2 PNOA satellite RGB online aerial",
  osm: "OpenStreetMap roads paths settlements villages waterways",
  elevation: "DEM MDT altitude",
  aspect: "slope orientation",
  watercourses: "rivers streams waterways",
  runoff: "Alhama Plantabosques D8 flow accumulation drainage catchment contributing area escorrentía barrancos gullies",
  ndmi: "vegetation moisture normalized difference moisture index near infrared SWIR",
  ndvi: "greenness normalized difference vegetation index",
  "ndvi-3day-hls": "greenness three-day NASA Earthdata LP DAAC Harmonized Landsat Sentinel-2",
  "ndvi-monthly-fused": "greenness monthly USGS Landsat NASA HLS Sentinel-2",
  "eco-stability": "three-year variability",
  "eco-support": "evidence quality",
  "eco-history-support": "historical evidence quality",
  "eco-discrepancy": "greenness canopy gap",
  wildfires: "wildfire perimeters REDIAM EFFIS",
};

function normalize(text) {
  return text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "")
    .replace(/(\d)(km|m)\b/g, "$1 $2").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function descriptiveText(value) {
  if (!value || typeof value !== "object") return value;
  return Object.values(value).map(descriptiveText).join(" ");
}

export function matchesLayer(item, query, fieldTitle, groupTitle) {
  const search = normalize(query ?? "");
  if (!search) return true;
  // Limit search to descriptive metadata. Daily rainfall can have tens of
  // thousands of frames, none of which need to be traversed on a keystroke.
  const source = knownSources(item);
  const resolution = typeof item.resolution === "number" ? item.resolution + " m" : item.resolution;
  const text = normalize([fieldTitle, groupTitle, item.group, item.id, item.title, item.note, item.description,
    source.name, source.provider, item.source, item.provider, item.sourceUrl, item.ndviSeries?.sourceArchive,
    item.scope?.name, item.fire, item.meta, item.metadata, item.aliases, resolution, item.unit, aliases[item.id],
    item.id.startsWith("gador-") ? "Sierra de Gádor" : "",
    item.sources,
  ].map(descriptiveText).join(" "));
  return search.split(" ").every(term => text.includes(term));
}
