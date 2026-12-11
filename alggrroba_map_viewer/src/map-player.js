import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";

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
    this.pending = null;
    this.closed = false;
    const base = manifest.layers.find((layer) => layer.id === manifest.base).frames[0];
    const preview = manifest.boundaryPreview;
    const southSlope = preview?.southSlope;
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
        sources: {
          base: tileSource(archiveId, manifest.revision, base),
          study: { type: "geojson", data: { type: "Feature", properties: {}, geometry: manifest.boundary }, attribution: "IGN / CNIG" },
          ...(preview && { previous: { type: "geojson", data: { type: "Feature", properties: {}, geometry: preview.previous } } }),
          ...(southSlope && { slopes: { type: "geojson", data: { type: "Feature", properties: {}, geometry: southSlope } } }),
        },
        layers: [
          { id: "background", type: "background", paint: { "background-color": "#1c2623" } },
          raster("reference", "base", 1),
          ...(preview ? [
            { id: "draft-area", type: "fill", source: "study", paint: { "fill-color": "#dfad4b", "fill-opacity": 0.16 } },
            ...(southSlope ? [{ id: "draft-slopes", type: "fill", source: "slopes",
              paint: { "fill-color": "#d86527", "fill-opacity": 0.34 } }] : []),
            { id: "previous-outline", type: "line", source: "previous",
              paint: { "line-color": "#555574", "line-width": 2.2, "line-dasharray": [4, 3], "line-opacity": 0.92 } },
            { id: "draft-outline-halo", type: "line", source: "study", paint: { "line-color": "#fff3d4", "line-width": 4.8 } },
          ] : []),
          {
            id: "study-outline", type: "line", source: "study",
            paint: preview ? { "line-color": "#985013", "line-width": 2.9 } :
              { "line-color": "#f8e4ae", "line-width": 1.6, "line-opacity": 0.87, "line-dasharray": [3, 2] },
          },
        ],
      },
    });
    this.map = map;
    this.ready = new Promise((resolve) => map.once("load", resolve));
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 105, unit: "metric" }), "bottom-left");
    map.on("move", () => { if (!this.syncing) onMove(this.camera()); });
    map.on("click", (event) => onPoint(event.lngLat));
    map.on("error", (event) => {
      if (event.sourceId !== this.pending?.id) onError(event.error?.message || "A map tile failed to load.");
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

  retire(id) {
    if (this.closed) return;
    if (this.map.getLayer(id)) this.map.removeLayer(id);
    if (this.map.getSource(id)) this.map.removeSource(id);
  }

  async stage(frame, signal) {
    await this.ready;
    signal.throwIfAborted();
    if (this.closed) throw new DOMException("Map closed", "AbortError");
    if (this.pending) {
      this.retire(this.pending.id);
      this.pending = null;
    }
    if (!frame || frame.asset === this.baseAsset) {
      return () => {
        if (!this.current) return;
        const rendered = this.afterRender(signal);
        this.retire(this.current.id);
        this.current = null;
        return rendered;
      };
    }
    if (this.current?.asset === frame.asset) return () => {};
    const map = this.map;
    const id = "observation-" + ++this.serial;
    this.pending = { id, asset: frame.asset };
    return new Promise((resolve, reject) => {
      let timer;
      let rendered = 0;
      const cleanup = () => {
        clearTimeout(timer);
        signal.removeEventListener("abort", cancel);
        map.off("render", ready);
        map.off("error", failed);
      };
      const discard = (error) => {
        cleanup();
        this.retire(id);
        if (this.pending?.id === id) this.pending = null;
        reject(error);
      };
      const cancel = () => discard(signal.reason || new DOMException("Frame cancelled", "AbortError"));
      const failed = (event) => {
        if (event.sourceId === id || event.source?.id === id) {
          discard(event.error || new Error("Cannot read the requested frame."));
        }
      };
      const ready = () => {
        rendered += 1;
        if (rendered === 1) {
          map.triggerRepaint();
          return;
        }
        if (!map.getSource(id) || !map.isSourceLoaded(id)) return;
        cleanup();
        resolve(() => {
          if (signal.aborted || this.closed) {
            this.retire(id);
            if (this.pending?.id === id) this.pending = null;
            return;
          }
          const rendered = this.afterRender(signal);
          map.setPaintProperty(id, "raster-opacity", this.opacity);
          if (this.current) this.retire(this.current.id);
          this.current = { id, asset: frame.asset };
          if (this.pending?.id === id) this.pending = null;
          return rendered;
        });
      };
      signal.addEventListener("abort", cancel, { once: true });
      map.on("render", ready);
      map.on("error", failed);
      timer = setTimeout(() => discard(new Error("Map tiles took too long to load. Retry this date.")), 12_000);
      try {
        map.addSource(id, tileSource(this.archiveId, this.manifest.revision, frame));
        map.addLayer(raster(id, id, 0.001), "study-outline");
      } catch (error) {
        discard(error);
      }
    });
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
