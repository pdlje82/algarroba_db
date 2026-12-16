import { mainlandBounds } from "./mainland.js";

// The same offline vector tiles contain separate layers for the study area
// and the surrounding 20 km ring. Each map pane uses a single vector source.
export const osmReference = {
  id: "osm", title: "OpenStreetMap", kind: "vector", group: "Reference maps",
  source: "© OpenStreetMap contributors", sourceUrl: "https://www.openstreetmap.org/copyright",
};

export const osmDetails = [
  ["places", "Village names", "#fff4d8"],
  ["water", "Watercourses", "#46c7ff"],
  ["settlements", "Settlement outlines", "#913c6c"],
  ["roads", "Roads", "#ffae50"],
  ["streets", "Local streets", "#fcf6d9"],
  ["paths", "Paths and tracks", "#68503f"],
];
export const osmDefaults = {
  enabled: false, opacity: 100, places: true, water: true,
  settlements: false, roads: false, streets: false, paths: false,
};
const colors = Object.fromEntries(osmDetails.map(([key, , color]) => [key, color]));

// Canvas-backed symbol icons give MapLibre collision detection and local fonts
// without sending village names, positions or glyph requests to a third party.
const source = "terrain-osm";
const prefix = source + "-label-";
const active = new WeakMap();

function addLabel(map, id) {
  if (!id.startsWith(prefix) || map.hasImage(id)) return;
  const name = id.slice(prefix.length);
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const font = '600 12px "Segoe UI", sans-serif';
  ctx.font = font;
  canvas.width = 2 * Math.min(256, Math.ceil(ctx.measureText(name).width) + 10);
  canvas.height = 44;
  ctx.scale(2, 2);
  ctx.font = font;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineWidth = 3;
  ctx.lineJoin = "round";
  ctx.strokeStyle = "#182823";
  ctx.fillStyle = "#fff4d8";
  ctx.strokeText(name, canvas.width / 4, 11, 246);
  ctx.fillText(name, canvas.width / 4, 11, 246);
  map.addImage(id, ctx.getImageData(0, 0, canvas.width, canvas.height), { pixelRatio: 2 });
}

const width = (overview, detail) => ["interpolate", ["linear"], ["zoom"], 8, overview, 15, detail];
const line = (group, color, size, minzoom, extra = {}) => ({
  type: "line", id: source + "-" + group, source, "source-layer": group, minzoom,
  layout: { "line-join": "round", "line-cap": "round" },
  paint: { "line-color": color, "line-width": size, ...extra },
});

const labels = group => ({
  type: "symbol", id: source + "-" + group, source, "source-layer": group,
  filter: ["<=", ["get", "label_zoom"], ["zoom"]],
  layout: {
    "icon-image": ["concat", prefix, ["get", "name"]],
    "icon-pitch-alignment": "viewport",
    "icon-rotation-alignment": "viewport",
    "symbol-sort-key": ["get", "rank"],
    "icon-padding": 4,
  },
});

const surroundings = [
  line("settlements", "#facb9a", width(0.9, 2), 9),
  line("paths", "#ded5ba", width(0.6, 1.45), 11, { "line-dasharray": [3, 2] }),
  line("streets", "#e7e6d7", width(0.45, 1.6), 12),
  line("roads", "#e4deb7", width(0.65, 2.4), 9),
  line("main", "#ffc889", width(1.05, 3.2), 7),
  labels("places"),
];

const isStudy = layer => layer.id.startsWith(source + "-study-");

export function firstOsmLayer(map) {
  return active.get(map)?.layers.find(layer => !isStudy(layer))?.id;
}

// Dark edges keep the blue channels and gold roads legible over pale soil.
const edge = (group, size, minzoom) => ({
  ...line("study-" + group, "#193949", size, minzoom),
  id: source + "-study-" + group + "-edge",
});
const study = [
  line("study-settlements", colors.settlements, width(0.8, 2), 9),
  line("study-paths", colors.paths, width(0.65, 1.5), 11, { "line-dasharray": [3, 2] }),
  line("study-streets", colors.streets, width(0.5, 1.8), 12),
  edge("roads", width(1.2, 3.2), 9),
  edge("main", width(1.7, 4), 7),
  line("study-roads", colors.roads, width(0.6, 2.1), 9),
  line("study-main", colors.roads, width(1, 2.9), 7),
  edge("water", width(1.15, 3.1), 8),
  line("study-water", colors.water, width(0.65, 2), 8),
  labels("study-places"),
];
function filtered(layer, condition) {
  return { ...layer, filter: layer.filter ? ["all", layer.filter, condition] : condition };
}

// The regional archive splits every line at municipal borders. Only inactive
// municipalities use the muted surroundings style. Study options remain
// independent, including for labels (which render above polygon masks).
function layersFor(meta, selection) {
  if (!selection) return meta.studyOverlay ? [...surroundings, ...study] : surroundings;
  // The legacy ring crosses active municipalities and has no ownership tags.
  if (!meta.municipal) return meta.studyOverlay ? study : [];
  const selected = ["in", ["get", "nationalcode"], ["literal", selection.ids]];
  const exterior = selection.ids.every(id => meta.ids.includes(id)) ? surroundings : [];
  const neighbours = meta.ids.some(id => !selection.ids.includes(id)) ? surroundings.map(layer =>
    filtered({ ...layer, id: layer.id + "-neighbour", "source-layer": "study-" + layer["source-layer"] },
      ["!", selected])) : [];
  return [...exterior, ...neighbours, ...study.map(layer => filtered(layer, selected))];
}

export function setOsm(map, meta, context, overlay, beforeId, selection) {
  const previous = active.get(map);
  if (previous && (previous.revision !== meta?.revision || previous.key !== selection?.key || !map.getSource(source))) {
    for (const { id } of previous.layers) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource(source)) map.removeSource(source);
    map.off("styleimagemissing", previous.label);
    active.delete(map);
  }
  if (!meta) return;
  const enabled = meta.studyOverlay && overlay?.enabled && overlay.opacity > 0;
  let state = active.get(map);
  if (!state) {
    if (!context && !enabled) return;
    const label = ({ id }) => addLabel(map, id);
    map.on("styleimagemissing", label);
    map.addSource(source, {
      type: "vector", tiles: meta.tiles, bounds: mainlandBounds(meta.bounds),
      minzoom: meta.minZoom, maxzoom: meta.maxZoom,
    });
    const layers = layersFor(meta, selection);
    for (const layer of layers) {
      const local = isStudy(layer) && selection;
      map.addLayer({ ...layer, layout: { ...layer.layout, visibility: "none" } }, local ? "outside-study" : beforeId);
    }
    state = { label, revision: meta.revision, layers, key: selection?.key };
    active.set(map, state);
  }
  if (state.context === context && state.overlay === overlay) return;
  for (const layer of state.layers) {
    const group = layer["source-layer"];
    const inside = isStudy(layer);
    const option = group === "study-main" ? "roads" : group.slice(6);
    const show = inside ? enabled && overlay[option] : context;
    const visibility = show ? "visible" : "none";
    if (map.getLayoutProperty(layer.id, "visibility") !== visibility) {
      map.setLayoutProperty(layer.id, "visibility", visibility);
    }
    if (inside && show && (state.overlay?.opacity !== overlay.opacity || !state.overlay?.[option] || !state.overlay?.enabled)) {
      map.setPaintProperty(layer.id, layer.type === "symbol" ? "icon-opacity" : "line-opacity", overlay.opacity / 100);
    }
  }
  state.context = context;
  state.overlay = overlay;
}
