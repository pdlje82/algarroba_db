import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";

const backgroundColor = "#1c2623";

function outsideBoundary(boundary) {
  const world = [[-180, -85.05], [180, -85.05], [180, 85.05], [-180, 85.05], [-180, -85.05]];
  const polygons = boundary.type === "Polygon" ? [boundary.coordinates] : boundary.coordinates;
  return {
    type: "Feature",
    properties: {},
    geometry: {
      type: "MultiPolygon",
      coordinates: [
        [world, ...polygons.map(([outside]) => outside)],
        ...polygons.flatMap(([, ...holes]) => holes.map((ring) => [ring])),
      ],
    },
  };
}

function tileSource(archiveId, revision, frame) {
  return {
    type: "raster",
    tiles: [location.origin + "/api/archives/" + archiveId + "/tiles/" + revision + "/" + frame.asset + "/{z}/{x}/{y}"],
    minzoom: frame.minZoom,
    maxzoom: frame.maxZoom,
    tileSize: 256,
  };
}

function raster(id, source, opacity) {
  return {
    id, source, type: "raster",
    paint: { "raster-opacity": opacity, "raster-fade-duration": 0, "raster-resampling": "nearest" },
  };
}

export class MapPlayer {
  constructor(node, archiveId, manifest, { camera, onMove, onPoint, onError }) {
    this.archiveId = archiveId;
    this.manifest = manifest;
    this.opacity = 0.96;
    this.serial = 0;
    this.current = null;
    this.observations = new Map();
    this.viewport = 0;
    this.closed = false;
    const base = manifest.layers.find((layer) => layer.id === manifest.base).frames[0];
    const preview = manifest.boundaryPreview;
    const southSlope = preview?.southSlope;
    const clipped = manifest.contextMap;
    this.baseAsset = base.asset;
    const map = new maplibregl.Map({
      container: node,
      bounds: manifest.bounds,
      fitBoundsOptions: { padding: 62, duration: 0 },
      minZoom: 7,
      maxZoom: 18,
      ...(camera || {}),
      dragRotate: false,
      pitchWithRotate: false,
      attributionControl: false,
      renderWorldCopies: false,
      fadeDuration: 0,
      maxTileCacheSize: 96,
      style: {
        version: 8,
        transition: { duration: 0, delay: 0 },
        sources: {
          base: tileSource(archiveId, manifest.revision, base),
          study: { type: "geojson", data: { type: "Feature", properties: {}, geometry: manifest.boundary }, attribution: "IGN / CNIG" },
          ...(clipped && { outside: { type: "geojson", data: outsideBoundary(manifest.boundary) } }),
          ...(preview && { previous: { type: "geojson", data: { type: "Feature", properties: {}, geometry: preview.previous } } }),
          ...(southSlope && { slopes: { type: "geojson", data: { type: "Feature", properties: {}, geometry: southSlope } } }),
        },
        layers: [
          { id: "background", type: "background", paint: { "background-color": backgroundColor } },
          raster("reference", "base", 1),
          ...(preview ? [
            { id: "draft-area", type: "fill", source: "study", paint: { "fill-color": "#dfad4b", "fill-opacity": 0.16 } },
            ...(southSlope ? [{ id: "draft-slopes", type: "fill", source: "slopes",
              paint: { "fill-color": "#d86527", "fill-opacity": 0.34 } }] : []),
            { id: "previous-outline", type: "line", source: "previous",
              paint: { "line-color": "#555574", "line-width": 2.2, "line-dasharray": [4, 3], "line-opacity": 0.92 } },
            { id: "draft-outline-halo", type: "line", source: "study", paint: { "line-color": "#fff3d4", "line-width": 4.8 } },
          ] : []),
          ...(clipped ? [{ id: "outside-study", type: "fill", source: "outside",
            paint: { "fill-color": backgroundColor, "fill-antialias": false } }] : []),
          {
            id: "study-outline", type: "line", source: "study",
            paint: preview ? { "line-color": "#985013", "line-width": 2.9 } :
              { "line-color": "#f8e4ae", "line-width": 1.6, "line-opacity": 0.87, ...(!clipped && { "line-dasharray": [3, 2] }) },
          },
        ],
      },
    });
    this.map = map;
    this.ready = new Promise((resolve) => map.once("load", resolve));
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 105, unit: "metric" }), "bottom-left");
    map.on("move", () => {
      this.viewport += 1;
      if (!this.syncing) onMove(this.camera());
    });
    map.on("resize", () => { this.viewport += 1; });
    map.on("click", (event) => onPoint(event.lngLat));
    map.on("error", (event) => {
      const source = event.sourceId ?? event.source?.id;
      const error = event.error || new Error("A map tile failed to load.");
      const observation = [...this.observations.values()].find((item) => item.id === source);
      if (observation) observation.error = error;
      if (!source?.startsWith("observation-") || (observation && observation === this.current)) onError(error.message);
    });
  }

  camera() {
    return { center: this.map.getCenter(), zoom: this.map.getZoom() };
  }

  sync(camera) {
    this.syncing = true;
    try {
      this.map.jumpTo(camera);
    } finally {
      this.syncing = false;
    }
  }

  fit() {
    this.map.fitBounds(this.manifest.bounds, { padding: 62, duration: 250 });
  }

  bookmark(position, zoom) {
    this.map.easeTo({ center: position, zoom, duration: 350 });
  }

  setOpacity(opacity) {
    this.opacity = opacity;
    if (this.current) this.map.setPaintProperty(this.current.id, "raster-opacity", opacity);
  }

  setShowContext(show) {
    if (!this.manifest.contextMap) return;
    this.ready.then(() => {
      if (!this.closed) this.map.setLayoutProperty("outside-study", "visibility", show ? "none" : "visible");
    });
  }

  retire({ id, asset }) {
    this.observations.delete(asset);
    if (this.map.getLayer(id)) this.map.removeLayer(id);
    if (this.map.getSource(id)) this.map.removeSource(id);
  }

  prepare(frame) {
    if (!frame || frame.asset === this.baseAsset) return null;
    const saved = this.observations.get(frame.asset);
    if (saved && (!saved.error || saved === this.current)) return saved;
    if (saved) this.retire(saved);
    const id = "observation-" + ++this.serial;
    const observation = { id, asset: frame.asset, viewport: null, error: null };
    this.observations.set(frame.asset, observation);
    try {
      this.map.addSource(id, tileSource(this.archiveId, this.manifest.revision, frame));
      // Keep the layer in the style so its tiles load while its pixels are hidden.
      this.map.addLayer(raster(id, id, 0), this.manifest.contextMap ? "outside-study" : "study-outline");
    } catch (error) {
      this.retire(observation);
      throw error;
    }
    return observation;
  }

  waitForTiles(observation, signal) {
    signal.throwIfAborted();
    if (observation.error) return Promise.reject(observation.error);
    const map = this.map;
    if (observation.viewport === this.viewport && map.isSourceLoaded(observation.id)) return Promise.resolve();
    return new Promise((resolve, reject) => {
      const finish = (error) => {
        clearTimeout(timer);
        signal.removeEventListener("abort", cancel);
        map.off("render", check);
        if (error) reject(error);
        else resolve();
      };
      const cancel = () => finish(signal.reason);
      const check = () => {
        if (observation.error) {
          finish(observation.error);
        } else if (map.isSourceLoaded(observation.id)) {
          observation.viewport = this.viewport;
          finish();
        }
      };
      const timer = setTimeout(() => finish(new Error("Map tiles took too long to load. Retry this date.")), 12_000);
      signal.addEventListener("abort", cancel, { once: true });
      map.on("render", check);
      map.triggerRepaint();
    });
  }

  async stage(frame, signal, upcoming = []) {
    await this.ready;
    signal.throwIfAborted();
    if (this.closed) throw new DOMException("Map closed", "AbortError");
    const keep = new Set([this.current?.asset, frame?.asset, ...upcoming.map((item) => item.asset)]);
    for (const observation of this.observations.values()) {
      if (!keep.has(observation.asset)) this.retire(observation);
    }

    const next = this.prepare(frame);
    if (next && next !== this.current) await this.waitForTiles(next, signal);
    signal.throwIfAborted();
    for (const item of upcoming) this.prepare(item);

    return async () => {
      signal.throwIfAborted();
      if (next === this.current) return;
      // A pan or zoom between staging and the display deadline can change the required tiles.
      if (next) await this.waitForTiles(next, signal);
      signal.throwIfAborted();
      if (this.closed) return;
      const rendered = this.afterRender(signal);
      if (next) this.map.setPaintProperty(next.id, "raster-opacity", this.opacity);
      if (this.current) this.map.setPaintProperty(this.current.id, "raster-opacity", 0);
      this.current = next;
      return rendered;
    };
  }

  afterRender(signal) {
    return new Promise((resolve) => {
      const finish = () => {
        signal.removeEventListener("abort", finish);
        this.map.off("render", finish);
        resolve();
      };
      this.map.once("render", finish);
      signal.addEventListener("abort", finish, { once: true });
      this.map.triggerRepaint();
    });
  }

  close() {
    this.closed = true;
    this.map.remove();
  }
}
