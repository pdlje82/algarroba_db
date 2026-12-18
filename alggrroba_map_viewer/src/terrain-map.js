import maplibregl from "maplibre-gl";
import { projectBoundary, paintBoundaryMask } from "./terrain-mask.js";
import { mainlandBounds, mainlandGeometry } from "./mainland.js";
import mediterranean from "./mediterranean.json";
import { firstOsmLayer, setOsm } from "./terrain-osm.js";
import { ORIGINAL_FOCAL_LENGTH, verticalFieldOfView } from "./camera-lens.js";
import { elevationSource } from "./terrain-elevation-source.js";

// Context is drawn over the outside-study mask, never over the scientific layer.
// Sample the very same local Terrarium tiles as the mesh, at most at z13 (~15 m).
const contexts = new Map();
const sea = projectBoundary(mediterranean.geometry);

function reliefPixels(data, spacing) {
  const heights = new Float32Array(256 * 256);
  for (let i = 0; i < heights.length; i++) {
    heights[i] = data[4*i] * 256 + data[4*i+1] + data[4*i+2] / 256 - 32768;
  }
  for (let y = 0; y < 256; y++) {
    for (let x = 0; x < 256; x++) {
      const i = y * 256 + x;
      const east = (heights[i + (x < 255 ? 1 : 0)] - heights[i - (x ? 1 : 0)]) /
        (spacing * (x && x < 255 ? 2 : 1));
      const south = (heights[i + (y < 255 ? 256 : 0)] - heights[i - (y ? 256 : 0)]) /
        (spacing * (y && y < 255 ? 2 : 1));
      const light = (east + south + 1) / Math.sqrt(3 * (1 + east*east + south*south));
      const level = 62 + 63 * light;
      data[4*i] = level * .82;
      data[4*i+1] = level;
      data[4*i+2] = level * .92;
    }
  }
}

maplibregl.addProtocol("terrainrelief", async ({ url }, { signal }) => {
  const [revision, z, x, y] = new URL(url).pathname.slice(1).split("/");
  const context = contexts.get(revision);
  if (!context) throw new DOMException("Terrain closed", "AbortError");
  const response = await fetch(context.template.replace("{z}/{x}/{y}", [z, x, y].join("/")), { signal });
  if (!response.ok) throw new Error("Missing local relief tile.");
  const image = await createImageBitmap(await response.blob());
  const canvas = new OffscreenCanvas(256, 256);
  const draw = canvas.getContext("2d", { willReadFrequently: true });
  try {
    signal.throwIfAborted();
    draw.drawImage(image, 0, 0);
  } finally { image.close(); }
  const pixels = draw.getImageData(0, 0, 256, 256);
  const spacing = 40075016.686 / (256 * 2 ** z * Math.cosh(Math.PI * (1 - 2 * (+y + .5) / 2 ** z)));
  reliefPixels(pixels.data, spacing);
  draw.putImageData(pixels, 0, 0);
  // Sea colour belongs to the surrounding relief only. Apply both masks
  // afterwards so no water can cover selected land or extend past the map.
  draw.fillStyle = "#185b84";
  paintBoundaryMask(draw, sea, +z, +x, +y);
  draw.globalCompositeOperation = "destination-out";
  // Clip only this transparent overlay. A background fill outside an older
  // DEM would hide observations in newly selected municipalities.
  paintBoundaryMask(draw, context.extent, +z, +x, +y, true);
  paintBoundaryMask(draw, context.study, +z, +x, +y);
  return { data: canvas.transferToImageBitmap() };
});

function visibility(map, id, show) {
  const value = show ? "visible" : "none";
  if (map.getLayoutProperty(id, "visibility") !== value) map.setLayoutProperty(id, "visibility", value);
}

function bindContext(meta, boundary, selection) {
  const key = meta.revision + "-" + (selection?.key || "archive");
  const previous = contexts.get(key);
  if (previous) previous.users++;
  else contexts.set(key, { template: meta.tiles[0], users: 1,
    extent: projectBoundary(mainlandGeometry(meta.context)), study: projectBoundary(boundary) });
  return key;
}

export class TerrainView {
  constructor(map, boundary, selection) {
    this.map = map;
    this.boundary = boundary;
    this.selection = selection;
    this.look = { pitch: 45, bearing: 0 };
    this.enabled = false;
    this.interactions(false);
  }

  interactions(enabled) {
    const map = this.map;
    const toggle = enabled ? "enable" : "disable";
    map.dragRotate[toggle]();
    map.touchPitch[toggle]();
    map.touchZoomRotate[enabled ? "enableRotation" : "disableRotation"]();
    map.keyboard[enabled ? "enableRotation" : "disableRotation"]();
    map.getContainer().classList.toggle("map-terrain", enabled);
  }

  install(dem, surveys, warn) {
    const map = this.map;
    const { tiles, tileSize, encoding, minZoom: minzoom, maxZoom: maxzoom } = dem;
    const bounds = mainlandBounds(dem.bounds);
    const source = { type: "raster-dem", tiles, bounds, tileSize, encoding, minzoom, maxzoom };
    if (surveys.length) {
      this.local=elevationSource(dem,surveys,warn);
      source.tiles=this.local.tiles;
      source.maxzoom=this.local.maxzoom;
    }
    this.contextKey = bindContext(dem, this.boundary, this.selection);
    this.revision = dem.revision;
    map.addSource("terrain-dem", source);
    // MapLibre requires a separate DEM source for hillshade and terrain.
    map.addSource("terrain-light", source);
    map.addLayer({ id: "terrain-light", type: "hillshade", source: "terrain-light",
      layout: { visibility: "none" }, paint: { "hillshade-illumination-anchor": "map" } }, "outside-study");
    // The overlay can already be on when the first terrain tiles are installed.
    const before = map.getLayer("site-aerial") ? "site-aerial" : firstOsmLayer(map) || "study-outline";
    map.addSource("terrain-relief", { type: "raster", tileSize, bounds, minzoom, maxzoom: Math.min(13, maxzoom),
      tiles: [`terrainrelief://local/${this.contextKey}/{z}/{x}/{y}`] });
    map.addLayer({ id: "terrain-relief", type: "raster", source: "terrain-relief",
      layout: { visibility: "none" }, paint: { "raster-fade-duration": 0 } }, before);
  }

  release() {
    this.local?.close();
    this.local=null;
    const context = contexts.get(this.contextKey);
    if (context && !--context.users) contexts.delete(this.contextKey);
    this.contextKey = null;
    this.revision = null;
  }

  setLens(mm) {
    const fov = verticalFieldOfView(mm);
    if (Math.abs(this.map.getVerticalFieldOfView() - fov) < 1e-6) return;
    // Finish any ongoing flight before it can restore its original field of view.
    this.map.stop();
    this.map.setVerticalFieldOfView(fov, { lensOnly: true });
  }

  update({ dem, osm, overlay, settings, showContext, reduced, imageryEnabled, surveys=[], warn }) {
    const map = this.map;
    const enabled = Boolean(settings.enabled && dem);
    const shade = enabled ? settings.shading : settings.shading2D;
    const intensity = enabled ? settings.intensity : settings.intensity2D;
    const grids=enabled && settings.ground!=="regional" ? surveys : [];
    const studyKey=grids.map(row=>row.key).join(".");
    const entering=enabled && !this.enabled;
    if (this.revision && (this.revision !== dem?.revision || studyKey!==this.studyKey)) {
      if (map.getTerrain()) map.setTerrain(null);
      for (const id of ["terrain-light", "terrain-relief", "terrain-dem"]) {
        if (map.getLayer(id)) map.removeLayer(id);
        map.removeSource(id);
      }
      this.release();
    }
    if (!this.revision && dem && (enabled || showContext || shade)) {
      this.install(dem,grids,warn);
      this.studyKey=studyKey;
      this.reduced=undefined;
    }
    if (enabled !== this.enabled) {
      if (!enabled) this.look = { pitch: map.getPitch(), bearing: map.getBearing() };
      this.interactions(enabled);
      this.enabled = enabled;
      if (!enabled) {
        map.jumpTo({ pitch: 0, bearing: 0 });
        map.setTerrain(null);
      }
    }
    this.setLens(enabled ? settings.focalLength : ORIGINAL_FOCAL_LENGTH);
    if (enabled && map.getTerrain()?.exaggeration !== settings.exaggeration) {
      // Changing only the scale must keep the current DEM attached. Clearing
      // it first makes MapLibre reload the same tiles on every slider tick.
      map.setTerrain({ source: "terrain-dem", exaggeration: settings.exaggeration });
      if (entering) map.jumpTo(this.look);
    }
    if (this.revision) {
      visibility(map, "terrain-light", shade);
      if (shade && map.getPaintProperty("terrain-light", "hillshade-exaggeration") !== intensity) {
        map.setPaintProperty("terrain-light", "hillshade-exaggeration", intensity);
      }
      visibility(map, "terrain-relief", showContext);
      visibility(map, "outside-study", true);
    } else {
      // Unlike local tiles, the online imagery covers a rectangle beyond the study outline.
      visibility(map, "outside-study", imageryEnabled || !!map.getSource("municipalities") || !showContext);
    }
    setOsm(map, osm, Boolean((dem || osm?.municipal) && showContext), overlay, "study-outline", this.selection);
    if (Boolean(reduced) !== this.reduced) {
      this.reduced = Boolean(reduced);
      // Use fewer distant elevation tiles at high pitch, retaining the native
      // source around the camera. Restore MapLibre 5's defaults on pause.
      if (this.revision) map.setSourceTileLodParams(9.314, reduced ? 1 : 3, "terrain-dem");
      map.setPixelRatio(reduced ? Math.min(1, devicePixelRatio * .8) : devicePixelRatio);
    }
  }

  navigate({ pan, zoomBy, reset, ...look }) {
    const map = this.map;
    if (pan) map.panBy(pan, { duration: 180 });
    else if (zoomBy) map.zoomTo(map.getZoom() + zoomBy, { duration: 220 });
    else if (reset) map.easeTo({ pitch: 45, bearing: 0, duration: 280 });
    else map.jumpTo(look);
  }
}
