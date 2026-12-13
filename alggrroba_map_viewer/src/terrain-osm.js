// OSM features are already clipped to the 20 km ring by the offline builder.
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

const layers = [
  line("water", "#78cde6", width(0.55, 1.8), 9),
  line("settlements", "#facb9a", width(0.9, 2), 9),
  line("paths", "#ded5ba", width(0.6, 1.45), 11, { "line-dasharray": [3, 2] }),
  line("streets", "#e7e6d7", width(0.45, 1.6), 12),
  line("roads", "#e4deb7", width(0.65, 2.4), 9),
  line("main", "#ffc889", width(1.05, 3.2), 7),
  {
    type: "symbol", id: source + "-villages", source, "source-layer": "places",
    filter: ["<=", ["get", "label_zoom"], ["zoom"]],
    layout: {
      "icon-image": ["concat", prefix, ["get", "name"]],
      "icon-pitch-alignment": "viewport",
      "icon-rotation-alignment": "viewport",
      "symbol-sort-key": ["get", "rank"],
      "icon-padding": 4,
    },
  },
];

export function setOsm(map, meta, visible, beforeId) {
  const previous = active.get(map);
  if (previous && (!meta || previous.revision !== meta.revision || !map.getSource(source))) {
    for (const { id } of layers) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource(source)) map.removeSource(source);
    map.off("styleimagemissing", previous.label);
    active.delete(map);
  }
  if (!meta) return;
  if (active.has(map)) {
    if (previous.visible === visible) return;
    for (const { id } of layers) map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
    previous.visible = visible;
    return;
  }
  if (!visible) return;

  const label = ({ id }) => addLabel(map, id);
  map.on("styleimagemissing", label);
  map.addSource(source, {
    type: "vector", tiles: meta.tiles, bounds: meta.bounds,
    minzoom: meta.minZoom, maxzoom: meta.maxZoom,
  });
  for (const layer of layers) map.addLayer(layer, beforeId);
  active.set(map, { label, revision: meta.revision, visible });
}
