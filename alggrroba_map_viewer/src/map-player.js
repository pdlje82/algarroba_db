import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { PlaybackCache, rasterView } from "./playback-cache.js";
import { visibleFires } from "./wildfire-timeline.js";
import { WildfireCallouts } from "./wildfire-callouts.js";
import { RestorationMap } from "./restoration-map.js";
import { TerrainView } from "./terrain-map.js";
import { firstOsmLayer } from "./terrain-osm.js";
import { imageryReference, imagerySource } from "./online-imagery.js";

const backgroundColor = "#1c2623";
const tileGrid = "{z}/{x}/{y}";
const noteSource = "map-notes";
const cornerSource = "next-region-corner";
const fireSource = "wildfires";
const noFires = [];
export const mapSymbolColors = {
  study: "#f8e4ae",
  marker: "#f2c463",
  region: "#78eee5",
  fire: "#e52b3c",
  activeFire: "#ffc247",
};
const fireLight = "#fff7ef";
const fireDark = "#201319";
const fireFocus = ["feature-state", "focus"];
// Updating feature state avoids asynchronous tile filter rebuilds when a loop rewinds.
const fireOpacity = ["case", ["!=", fireFocus, null], 1, 0];
const focusedFire = ["match", fireFocus, ["active", "selected"], true, false];
const fireColor = ["case", ["==", fireFocus, "active"], mapSymbolColors.activeFire, mapSymbolColors.fire];
const firePolygon = ["==", ["geometry-type"], "Polygon"];
const firePoint = ["==", ["geometry-type"], "Point"];
const officialFire = ["in", ["get", "status"], ["literal", ["Official perimeter", "Official mapped perimeter"]]];

function perimeterLayers(id, filter, dashed = false) {
  const strokes = [
    { suffix: "-edge", color: fireDark, width: 7 },
    { suffix: "-halo", color: fireLight, width: 4.8 },
    { suffix: "", color: fireColor, width: 2.4 },
  ];
  return strokes.map(({ suffix, color, width }) => ({
    id: id + suffix, type: "line", source: fireSource, filter,
    layout: { "line-join": "round" },
    paint: {
      "line-color": color, "line-opacity": fireOpacity,
      "line-width": ["interpolate", ["linear"], ["zoom"],
        ...[[7, 0.62], [10, 0.8], [12, 1]].flatMap(([zoom, scale]) =>
          [zoom, ["case", focusedFire, width * scale * 1.5, width * scale]]),
      ],
      // MapLibre measures dashes in stroke widths. Keep the pixel pattern aligned across strokes.
      ...(dashed && { "line-dasharray": [9 / width, 6 / width] }),
    },
  }));
}

const fireShapes = [
  { id: "wildfire-fill", type: "fill", source: fireSource, filter: firePolygon,
    paint: { "fill-color": fireColor, "fill-opacity": ["match", fireFocus, "active", 0.17, "selected", 0.12, "past", 0.06, 0] } },
  ...perimeterLayers("wildfire-official", ["all", firePolygon, officialFire]),
  ...perimeterLayers("wildfire-provisional", ["all", firePolygon, ["!", officialFire]], true),
  { id: "wildfire-location-edge", type: "circle", source: fireSource, filter: firePoint,
    paint: { "circle-color": fireDark, "circle-opacity": fireOpacity, "circle-radius": ["case", focusedFire, 9.5, 6.5] } },
  { id: "wildfire-location", type: "circle", source: fireSource, filter: firePoint,
    paint: { "circle-color": fireColor, "circle-opacity": fireOpacity, "circle-stroke-opacity": fireOpacity,
      "circle-radius": ["case", focusedFire, 5.4, 3.6],
      "circle-stroke-width": ["case", focusedFire, 2.4, 1.6], "circle-stroke-color": fireLight } },
];
const noteLayers = [
  { id: "region-fill", type: "fill", source: noteSource, filter: ["==", ["geometry-type"], "Polygon"],
    paint: { "fill-color": "#63d8d1", "fill-opacity": 0.18 } },
  { id: "region-halo", type: "line", source: noteSource,
    filter: ["all", ["==", ["geometry-type"], "Polygon"], ["==", ["get", "selected"], true]],
    paint: { "line-color": "#032d34", "line-width": 6, "line-opacity": 0.9 } },
  { id: "region-outline", type: "line", source: noteSource, filter: ["==", ["geometry-type"], "Polygon"],
    paint: { "line-color": ["case", ["==", ["get","selected"], true], "#cdfff5", mapSymbolColors.region],
      "line-width": ["case", ["==", ["get","selected"], true], 3.5, 2.4] } },
  { id: "region-draft", type: "line", source: noteSource, filter: ["==", ["geometry-type"], "LineString"],
    paint: { "line-color": "#b6fff4", "line-width": 2.2, "line-dasharray": [2, 1.5] } },
  { id: "region-edit-fill", type: "fill", source: cornerSource, filter: ["==", ["geometry-type"], "Polygon"],
    paint: { "fill-color": "#63d8d1", "fill-opacity": .16 } },
  { id: "region-edit-halo", type: "line", source: cornerSource, filter: ["==", ["geometry-type"], "Polygon"],
    paint: { "line-color": "#04292f", "line-width": 5 } },
  { id: "region-preview", type: "line", source: cornerSource,
    paint: { "line-color": "#ffe18e", "line-width": 2, "line-dasharray": [3, 2] } },
  { id: "map-note-corners", type: "circle", source: noteSource,
    filter: ["all", ["==", ["geometry-type"], "Point"], ["==", ["get", "draft"], true]],
    paint: { "circle-color": ["case", ["==", ["get", "marker"], true], mapSymbolColors.marker, "#b6fff4"],
      "circle-radius": 4.5, "circle-stroke-width": 1.8, "circle-stroke-color": "#202820" } },
];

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

export function tileUrl(archiveId, revision, frame, coords, showDataAge) {
  const palette = frame.gapQuality && !showDataAge ? "?palette=ndvi" : "";
  return `${location.origin}/api/archives/${frame.localArchive ?? archiveId}/tiles/${frame.regionalRevision ?? revision}/${frame.regionalTile ?? frame.asset}/${coords}${palette}`;
}

function tileSource(frame, url) {
  return {
    type: "raster",
    tiles: [url],
    minzoom: frame.minZoom,
    maxzoom: frame.maxZoom,
    tileSize: 256,
  };
}

function raster(id, source, opacity, resampling = "nearest") {
  return {
    id, source, type: "raster",
    paint: { "raster-opacity": opacity, "raster-fade-duration": 0, "raster-resampling": resampling },
  };
}

export class MapPlayer {
  constructor(node, archiveId, manifest, { camera, references, onMove, onViewportChange, onPoint, onError, onTerrainError, onImageryError }) {
    this.archiveId = archiveId;
    this.manifest = manifest;
    this.opacity = 0.96;
    this.serial = 0;
    this.current = null;
    this.playbackCache = null;
    this.cachedLayer = null;
    this.showingCache = false;
    this.observations = new Map();
    this.callouts = null;
    this.fireFeatures = noFires;
    this.displayedFires = new Map();
    this.viewport = 0;
    this.closed = false;
    const hatch = manifest.layers.find(layer => layer.id === "eco-hatch" && layer.frames?.length);
    const overlays = (hatch ? [hatch, ...references] : references).map(({ id, frames: [frame] = [] }) => ({
      id: "reference-" + id, layer: id, frame,
      source: id === imageryReference.id ? imagerySource(manifest.bounds)
        : tileSource(frame, tileUrl(archiveId, manifest.revision, frame, tileGrid, false)),
    }));
    this.overlays = overlays;
    const preview = manifest.boundaryPreview;
    const southSlope = preview?.southSlope;
    const clipped = manifest.contextMap;
    this.observationAnchor = overlays[0]?.id ?? (preview ? "draft-area" : clipped ? "outside-study" : "study-outline");
    const map = new maplibregl.Map({
      container: node,
      ...(camera ?? { bounds: manifest.bounds, fitBoundsOptions: { padding: 62, duration: 0 } }),
      minZoom: manifest.regional ? 6 : 7,
      maxZoom: clipped ? 20 : 18,
      dragRotate: false,
      pitchWithRotate: true,
      maxPitch: 75,
      attributionControl: false,
      renderWorldCopies: false,
      fadeDuration: 0,
      maxTileCacheSize: 96,
      style: {
        version: 8,
        transition: { duration: 0, delay: 0 },
        sources: {
          ...Object.fromEntries(overlays.map(({ id, source }) => [id, source])),
          study: { type: "geojson", data: { type: "Feature", properties: {}, geometry: manifest.boundary }, attribution: "IGN / CNIG" },
          ...(manifest.regional && { municipalities: { type: "geojson", data: { type: "FeatureCollection",
            features: manifest.regional.municipalities.map(({ geometry, name }) => ({ type: "Feature", properties: { name }, geometry })) } } }),
          [noteSource]: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
          [cornerSource]: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
          [fireSource]: { type: "geojson", promoteId: "id", data: { type: "FeatureCollection", features: [] } },
          ...(clipped && { outside: { type: "geojson", data: outsideBoundary(manifest.boundary) } }),
          ...(preview && { previous: { type: "geojson", data: { type: "Feature", properties: {}, geometry: preview.previous } } }),
          ...(southSlope && { slopes: { type: "geojson", data: { type: "Feature", properties: {}, geometry: southSlope } } }),
        },
        layers: [
          { id: "background", type: "background", paint: { "background-color": backgroundColor } },
          ...(manifest.regional ? [{ id: "selection-base", type: "fill", source: "study",
            paint: { "fill-color": "#34605e", "fill-opacity": .47 } }] : []),
          ...overlays.map(({ id, layer }) => ({
            ...raster(id, id, 0, layer === imageryReference.id ? "linear" : "nearest"), layout: { visibility: "none" },
          })),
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
              { "line-color": mapSymbolColors.study, "line-width": 1.6, "line-opacity": 0.87, ...(!clipped && { "line-dasharray": [3, 2] }) },
          },
          ...(manifest.regional ? [{ id: "municipal-lines", type: "line", source: "municipalities",
            paint: { "line-color": "#e6faff", "line-width": .8, "line-opacity": .38 } }] : []),
          ...fireShapes,
          ...noteLayers,
        ],
      },
    });
    this.map = map;
    this.restoration = new RestorationMap(map);
    this.onTerrainError = onTerrainError;
    if (archiveId === "andarax" && clipped) {
      this.terrain = new TerrainView(map, manifest.boundary, manifest.regional);
      // A north-facing, directly overhead 3D view also needs to survive opening Compare dates.
      if (camera?.elevation != null || camera?.pitch || camera?.bearing) {
        this.terrain.look = { pitch: camera.pitch, bearing: camera.bearing };
      }
    }
    this.ready = new Promise((resolve) => map.once("load", resolve));
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new maplibregl.ScaleControl({ maxWidth: 105, unit: "metric" }), "bottom-left");
    map.on("move", event => {
      this.viewport += 1;
      // The terrain settings apply the lens directly to both panes.
      if (!this.syncing && !event.lensOnly) onMove(this.camera());
    });
    map.on("movestart", () => { if (!this.updatingTerrain) onViewportChange(); });
    map.on("render", () => {
      // Upcoming layers finish loading independently. Remember which camera
      // they covered so a prepared frame never needs a redundant render pass.
      for (const observation of this.observations.values()) {
        if (observation.viewport !== this.viewport && map.isSourceLoaded(observation.id)) {
          observation.viewport = this.viewport;
        }
      }
    });
    map.on("resize", () => {
      this.viewport += 1;
      if (!this.updatingTerrain) onViewportChange();
    });
    this.onPoint = onPoint;
    map.on("click", (event) => {
      if (event.originalEvent?.target?.closest?.(".map-note-marker")) return;
      const match = map.getLayer("wildfire-fill") ? map.queryRenderedFeatures(event.point,
        { layers: fireShapes.map(({ id }) => id) }).find(({ properties }) => this.displayedFires.has(properties.id)) : null;
      onPoint(event.lngLat, match?.properties.id, this.restoration.pick(event.point));
    });
    map.on("error", (event) => {
      const source = event.sourceId ?? event.source?.id;
      if (source === "reference-" + imageryReference.id) {
        if (!this.closed && !this.imageryFailed && map.getLayoutProperty(source, "visibility") === "visible") {
          this.imageryFailed = true;
          onImageryError();
        }
        return;
      }
      const error = event.error || new Error("A map tile failed to load.");
      if (source === "terrain-dem" || source === "terrain-light" || source === "terrain-relief") {
        this.onTerrainError("A local elevation tile could not be loaded. Open Terrain to repair the saved tiles.", this.terrain?.enabled);
        return;
      }
      const observation = [...this.observations.values()].find((item) => item.id === source);
      if (observation) observation.error = error;
      if (this.cachedLayer?.id === source) this.cachedLayer.error = error;
      if (!source?.startsWith("observation-") || (observation && observation === this.current)) onError(error.message);
    });
  }

  camera() {
    return { center: this.map.getCenter(), zoom: this.map.getZoom(),
      pitch: this.map.getPitch(), bearing: this.map.getBearing(),
      ...(this.terrain?.enabled && { elevation: this.map.getCenterElevation() }) };
  }

  get observationBefore() {
    // Even an archive without reference layers must keep new frames below the shading.
    return this.observationAnchor === "outside-study" && this.map.getLayer("terrain-light")
      ? "terrain-light" : this.observationAnchor;
  }

  setTerrain(options) {
    if (!this.terrain) return;
    this.terrainOptions = options;
    this.ready.then(() => {
      if (this.closed || this.terrainOptions !== options) return;
      this.updatingTerrain = true;
      try {
        this.terrain.update(options);
      } finally {
        this.updatingTerrain = false;
      }
    }).catch(error => {
      if (!this.closed) this.onTerrainError(error.message, options.settings.enabled);
    });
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
    this.map.fitBounds(this.manifest.bounds, { padding: 62, duration: 250,
      pitch: this.map.getPitch(), bearing: this.map.getBearing() });
    this.settleTerrain();
  }

  bookmark(position, zoom) {
    const target = { center: position, zoom, pitch: this.map.getPitch(), bearing: this.map.getBearing() };
    this.map.easeTo({ center: position, zoom, duration: 350 });
    // The camera can be lifted by much coarser elevations during a long
    // flight. Recover the requested close-up once the actual ground arrives.
    this.settleTerrain(zoom >= 18 ? target : undefined);
  }

  restoreCamera({ center, zoom, pitch, bearing, focalLength }) {
    const view = { center, zoom, pitch, bearing };
    this.ready.then(() => {
      if (this.closed || !this.map.getTerrain()) return;
      this.terrain.setLens(focalLength);
      // Use today's terrain at the saved coordinates. A move on the primary map
      // also updates the comparison pane through the usual camera link.
      this.map.jumpTo({ ...view, elevation: this.map.queryTerrainElevation(center) });
      this.settleTerrain(view);
    });
  }

  settleTerrain(view) {
    const map = this.map;
    if (!map.getTerrain()) return;
    // A fast flight can end with the overview tile's elevation. Once the fine
    // terrain has arrived, re-centre vertically unless the user has moved on.
    const cancel = event => {
      // Changing perspective preserves the target, even while finer tiles load.
      if (event.lensOnly) return;
      map.off("movestart", cancel);
      map.off("idle", settle);
    };
    const settle = () => {
      map.off("movestart", cancel);
      const ground = map.queryTerrainElevation(view?.center ?? map.getCenter());
      if (ground == null) return;
      const adjusted = view && (Math.abs(view.zoom - map.getZoom()) > 1e-6 ||
        Math.abs(view.pitch - map.getPitch()) > 1e-6);
      if (adjusted || Math.abs(ground - map.getCenterElevation()) > 0.5) {
        map.jumpTo({ ...view, elevation: ground });
      }
    };
    map.on("movestart", cancel);
    map.once("idle", settle);
  }

  // Keep the user's close-up if they can already reach a corner.
  revealRegion(note) {
    if (this.closed) return;
    const container = this.map.getContainer();
    const canvas = this.map.getCanvas();
    if (container.clientHeight !== canvas.clientHeight || container.clientWidth !== canvas.clientWidth) this.map.resize();
    const {clientWidth,clientHeight} = container;
    const corners = note.geometry.coordinates[0].map(point => this.map.project(point));
    const visible = corners.some(({x,y}) => x >= 0 && x < clientWidth && y >= 0 && y < clientHeight);
    const span = values => Math.max(...values) - Math.min(...values);
    if (!visible || Math.max(span(corners.map(p=>p.x)),span(corners.map(p=>p.y))) < 90) {
      this.locateFeature(note);
    }
  }

  locateFeature({ geometry }) {
    if (geometry.type === "Point") {
      this.bookmark(geometry.coordinates, Math.max(14, this.map.getZoom()));
      return;
    }
    const bounds = new maplibregl.LngLatBounds();
    const polygons = geometry.type === "MultiPolygon" ? geometry.coordinates : [geometry.coordinates];
    for (const [outer] of polygons) {
      for (const point of outer) bounds.extend(point);
    }
    this.locateBounds(bounds);
  }

  locateBounds(bounds) {
    const {clientWidth,clientHeight} = this.map.getCanvas();
    const padding = Math.min(64, Math.floor(Math.min(clientWidth,clientHeight) / 6));
    this.map.fitBounds(bounds, { padding, maxZoom: 16, duration: 350,
      pitch: this.map.getPitch(), bearing: this.map.getBearing() });
    this.settleTerrain();
  }

  // Only the two proposed edges move. Leave saved features and placed
  // corners alone while the pointer moves, including on tilted terrain.
  previewCorner(coordinates) {
    this.previewGeometry(coordinates && {type:"LineString", coordinates});
  }

  previewGeometry(geometry) {
    if (this.closed) return;
    this.map.getSource(cornerSource)?.setData(geometry
      ? {type:"Feature", properties:{}, geometry}
      : {type:"FeatureCollection", features:[]});
  }

  setNotes(notes, drawing) {
    this.ready.then(() => {
      if (this.closed) return;
      this.map.getSource(noteSource).setData(notes);
      this.map.getCanvas().classList.toggle("placing-map-note", drawing);
      if (drawing) this.map.doubleClickZoom.disable();
      else this.map.doubleClickZoom.enable();
    });
  }

  setRestoration(collection) {
    if (this.restorationData === collection) return;
    this.restorationData = collection;
    this.ready.then(() => {
      if (!this.closed && this.restorationData === collection) this.restoration.update(collection);
    });
  }

  setWildfireData(features) {
    if (this.fireFeatures === features) return;
    this.fireFeatures = features;
    this.ready.then(() => {
      if (!this.closed && this.fireFeatures === features) {
        this.map.getSource(fireSource).setData({ type: "FeatureCollection", features });
      }
    });
  }

  setWildfireDate(day, options) {
    const visible = options.enabled ? visibleFires(this.fireFeatures, day, options) : new Map();
    this.ready.then(() => {
      if (this.closed) return;
      for (const id of this.displayedFires.keys()) {
        if (!visible.has(id)) this.map.removeFeatureState({ source: fireSource, id }, "focus");
      }
      for (const [id, focus] of visible) {
        if (this.displayedFires.get(id) !== focus) this.map.setFeatureState({ source: fireSource, id }, { focus });
      }
      this.displayedFires = visible;
      const markers = (options.markers ?? noFires).filter(({ feature }) => visible.has(feature.id));
      if (markers.length && !this.callouts) {
        this.callouts = new WildfireCallouts(this.map, this.manifest.boundary, feature => {
          this.onPoint(maplibregl.LngLat.convert(feature.properties.coordinates), feature.id);
        }, options.labels.change, options.hold);
      }
      this.callouts?.update(markers, options.labels.positions);
    });
  }

  setOpacity(opacity) {
    this.opacity = opacity;
    const visible = this.showingCache ? this.cachedLayer : this.current;
    if (visible) this.map.setPaintProperty(visible.id, "raster-opacity", opacity);
  }

  setShowContext(show) {
    if (!this.manifest.contextMap) return;
    this.ready.then(() => {
      if (!this.closed) this.map.setLayoutProperty("outside-study", "visibility", show ? "none" : "visible");
    });
  }

  setReferenceOverlays(settings, hatch) {
    this.ready.then(() => {
      if (this.closed) return;
      for (const overlay of this.overlays) {
        const { id, layer } = overlay;
        const setting = layer === "eco-hatch" ? { enabled: !!hatch, opacity: 100 } : settings[layer];
        const visible = setting?.enabled && setting.opacity > 0;
        if (layer === imageryReference.id && this.imageryFailed && visible) {
          this.imageryFailed = false;
          this.map.getSource(id).setTiles(overlay.source.tiles);
        }
        if (layer === "eco-hatch" && hatch && overlay.frame !== hatch) {
          this.map.getSource(id).setTiles([tileUrl(this.archiveId, this.manifest.revision, hatch, tileGrid, false)]);
          overlay.frame = hatch;
        }
        this.map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
        if (visible) this.map.setPaintProperty(id, "raster-opacity", setting.opacity / 100);
      }
    });
  }

  // The cutline is already in the saved tiles. Keep the photograph above
  // both the study mask and surrounding relief, below labels and probes.
  setSitePhoto(photo) {
    this.ready.then(() => {
      if (this.closed) return;
      const map = this.map;
      const id = "site-aerial";
      const frame = photo?.frame;
      if (map.getLayer(id) && this.siteAsset !== frame?.asset) {
        map.removeLayer(id);
        map.removeSource(id);
      }
      if (!frame) return;
      if (!map.getLayer(id)) {
        const url = tileUrl(this.archiveId, this.manifest.revision, frame, tileGrid, false);
        map.addSource(id, { ...tileSource(frame, url), bounds: frame.bounds });
        const analysis = map.getStyle().layers.find(layer => layer.id.startsWith("result-") || layer.id === "lidar-surface");
        map.addLayer(raster(id, id, photo.opacity / 100, "linear"), analysis?.id || firstOsmLayer(map) || "study-outline");
        this.siteAsset = frame.asset;
      } else {
        map.setPaintProperty(id, "raster-opacity", photo.opacity / 100);
      }
    });
  }

  retire({ id, key }) {
    this.observations.delete(key);
    if (this.map.getLayer(id)) this.map.removeLayer(id);
    if (this.map.getSource(id)) this.map.removeSource(id);
  }

  prepare({ frame, key, url }, reduced) {
    if (!frame) return null;
    const saved = this.observations.get(key);
    if (saved && (!saved.error || saved === this.current)) return saved;
    if (saved) this.retire(saved);
    const id = "observation-" + ++this.serial;
    const observation = { id, key, viewport: null, error: null, reduced };
    this.observations.set(key, observation);
    try {
      const source = tileSource(frame, url);
      if (this.terrain && !this.manifest.regional) source.bounds = this.manifest.bounds;
      // Keep canonical XYZ coordinates. A larger logical tile requests one level
      // less detail across the visible slopes, including at a high pitch.
      if (reduced) source.tileSize = 512;
      this.map.addSource(id, source);
      // Keep the layer in the style so its tiles load while its pixels are hidden.
      this.map.addLayer(raster(id, id, 0), this.observationBefore);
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

  async stage(frame, signal, { upcoming = [], showDataAge = false, reduced = false } = {}) {
    await this.ready;
    signal.throwIfAborted();
    if (this.closed) throw new DOMException("Map closed", "AbortError");
    const template = (item) => {
      const url = item && tileUrl(this.archiveId, this.manifest.revision, item, tileGrid, showDataAge);
      return { frame: item, url, key: reduced ? "overview:" + url : url };
    };
    const current = template(frame);
    const buffer = upcoming.map(template);
    const keep = new Set([this.current?.key, current.key, ...buffer.map((item) => item.key)]);
    for (const observation of this.observations.values()) {
      if (!keep.has(observation.key)) this.retire(observation);
    }

    const next = this.prepare(current, reduced);
    if (next && next !== this.current) await this.waitForTiles(next, signal);
    signal.throwIfAborted();
    for (const item of buffer) this.prepare(item, reduced);

    return async () => {
      signal.throwIfAborted();
      if (next === this.current && !this.showingCache) return;
      // A pan or zoom between staging and the display deadline can change the required tiles.
      if (next) await this.waitForTiles(next, signal);
      signal.throwIfAborted();
      if (this.closed) return;
      const rendered = this.afterRender(signal);
      if (next) this.map.setPaintProperty(next.id, "raster-opacity", this.opacity);
      if (this.current && this.current !== next) this.map.setPaintProperty(this.current.id, "raster-opacity", 0);
      if (this.showingCache) {
        this.map.setPaintProperty(this.cachedLayer.id, "raster-opacity", 0);
        this.pauseCachedPlayback();
        this.showingCache = false;
      }
      this.current = next;
      return rendered;
    };
  }

  async cachePlayback(frames, signal, progress, showDataAge) {
    await this.ready;
    signal.throwIfAborted();
    const map = this.map;
    const { clientWidth: width, clientHeight: height } = map.getCanvas();
    const geographic = [[0, 0], [width, 0], [width, height], [0, height]].map((point) => map.unproject(point));
    const corners = geographic.map((point) => maplibregl.MercatorCoordinate.fromLngLat(point));
    const overview = map.cameraForBounds(this.manifest.bounds, { padding: 62 })?.zoom ?? 7;
    const view = rasterView(corners, map.getZoom(), Math.max(overview, map.getMinZoom()), window.devicePixelRatio || 1);
    // The same original frame can gain new regional tiles while the camera stays put.
    view.key += "-" + [...new Set(frames.map(f => f?.regionalRevision ?? this.manifest.revision))].join(",");
    if (showDataAge) view.key += "-age";
    if (this.playbackCache?.closed || this.playbackCache?.view.key !== view.key) {
      this.playbackCache?.dispose();
      this.playbackCache = new PlaybackCache(view,
        (frame, z, x, y) => tileUrl(this.archiveId, this.manifest.revision, frame, `${z}/${x}/${y}`, showDataAge));
    }
    const cache = this.playbackCache;
    await cache.prepare(frames, signal, progress);
    return cache;
  }

  async showCached(cache, bitmap, signal) {
    signal.throwIfAborted();
    const { view } = cache;
    if (this.cachedLayer?.key !== view.key) {
      const previous = this.cachedLayer;
      const id = "observation-cache-" + ++this.serial;
      const canvas = document.createElement("canvas");
      canvas.width = view.width;
      canvas.height = view.height;
      const context = canvas.getContext("2d");
      if (bitmap) context.drawImage(bitmap, 0, 0);
      const [left, top, right, bottom] = view.bounds;
      const coordinates = [[left, top], [right, top], [right, bottom], [left, bottom]].map(([x, y]) =>
        new maplibregl.MercatorCoordinate(x, y).toLngLat().toArray());
      const next = { id, key: view.key, canvas, context, viewport: null, error: null };
      this.cachedLayer = next;
      this.map.addSource(id, { type: "canvas", canvas, animate: false, coordinates });
      this.map.addLayer(raster(id, id, 0), this.observationBefore);
      try {
        await this.waitForTiles(next, signal);
        signal.throwIfAborted();
      } catch (error) {
        if (!this.closed) {
          this.map.removeLayer(id);
          this.map.removeSource(id);
          this.cachedLayer = previous;
        }
        throw error;
      }
      if (previous) {
        this.map.removeLayer(previous.id);
        this.map.removeSource(previous.id);
      }
    } else {
      const { context } = this.cachedLayer;
      context.clearRect(0, 0, view.width, view.height);
      if (bitmap) context.drawImage(bitmap, 0, 0);
    }
    const { id } = this.cachedLayer;
    const drawn = this.afterRender(signal);
    this.map.getSource(id).play();
    if (!this.showingCache || this.map.getPaintProperty(id, "raster-opacity") !== this.opacity) {
      this.map.setPaintProperty(id, "raster-opacity", this.opacity);
      if (this.current) this.map.setPaintProperty(this.current.id, "raster-opacity", 0);
    }
    this.showingCache = true;
    return drawn;
  }

  pauseCachedPlayback() {
    if (!this.closed && this.cachedLayer) this.map.getSource(this.cachedLayer.id)?.pause();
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
    this.callouts?.close();
    this.playbackCache?.dispose();
    this.terrain?.release();
    this.map.remove();
  }
}
