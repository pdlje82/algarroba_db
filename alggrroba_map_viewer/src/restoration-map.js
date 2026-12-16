// Native MapLibre vectors follow the same terrain and comparison cameras as fires.
// One catalogue per pane keeps timeline changes independent of the other pane.
export const restorationColors = {
  plantations: "#42e3e1",
  projects: "#c39bff",
  restoration: "#ffc15c",
};

const source = "restoration-sites";
const edge = "#0b1720";
const color = ["match", ["get", "group"], ...Object.entries(restorationColors).flat(), "#ffffff"];
const focus = ["feature-state", "focus"];
const selected = ["==", focus, "selected"];
const opacity = ["case", ["!=", focus, null], 1, 0];

function perimeter(evidence, pattern) {
  const dots = evidence === "context";
  return [true, false].map(casing => {
    const width = (dots ? 3.2 : 2) + (casing ? 1.8 : 0);
    return {
      id: "restoration-" + evidence + (casing ? "-edge" : ""), source, type: "line",
      filter: ["all", ["==", ["geometry-type"], "Polygon"], ["==", ["get", "evidence"], evidence]],
      layout: { "line-join": "round", "line-cap": dots ? "round" : "butt" },
      paint: {
        "line-color": casing ? edge : color, "line-opacity": opacity,
        "line-width": ["interpolate", ["linear"], ["zoom"],
          ...[[7, .45], [10, .72], [13, 1], [16, 1.25]].flatMap(([zoom, scale]) =>
            [zoom, ["case", selected, width * scale * 1.65, width * scale]])],
        // Dash lengths use stroke widths. Keep the two passes in phase at every zoom.
        ...(pattern && { "line-dasharray": pattern.map(length => length / width) }),
      },
    };
  });
}

const point = ["all", ["==", ["geometry-type"], "Point"], ["==", ["get", "evidence"], "location"]];
const layers = [
  ...perimeter("reconstructed", [7, 5]),
  ...perimeter("documented"),
  // Widely spaced dots leave the fire outline visible underneath. No area fill
  // on a fire footprint, which says nothing about the extent of actual planting.
  ...perimeter("context", [.1, 12]),
  { id: "restoration-location-edge", source, type: "circle", filter: point,
    paint: { "circle-color": edge, "circle-opacity": opacity, "circle-radius": ["case", selected, 10, 7] } },
  { id: "restoration-location", source, type: "circle", filter: point,
    paint: { "circle-color": color, "circle-opacity": opacity, "circle-radius": ["case", selected, 6, 4],
      "circle-stroke-width": ["case", selected, 2.4, 1.6], "circle-stroke-color": "#ffffff", "circle-stroke-opacity": opacity } },
];
const hitLayers = layers.map(layer => layer.id);

export class RestorationMap {
  constructor(map) {
    this.map = map;
    this.catalogue = null;
    this.visible = new Map();
  }

  // Index once per municipal selection. Incremental GeoJSON diffs can race an
  // unfinished tile during zoom. Dates and toggles only change feature state.
  update(view) {
    const visible = view?.visible ?? new Map();
    if (view && this.catalogue !== view.catalogue) {
      const features = view.catalogue.filter(item => item.geometry).map(({ geometry, properties }) => {
        const { id, group, evidence } = properties;
        return { type: "Feature", id, geometry, properties: { id, group, evidence } };
      });
      const data = { type: "FeatureCollection", features };
      const existing = this.map.getSource(source);
      if (existing) existing.setData(data);
      else {
        this.map.addSource(source, { type: "geojson", promoteId: "id", data });
        for (const layer of layers) this.map.addLayer(layer, "region-fill");
      }
      this.catalogue = view.catalogue;
    }
    for (const id of this.visible.keys()) {
      if (!visible.has(id)) this.map.removeFeatureState({ source, id }, "focus");
    }
    for (const [id, focus] of visible) {
      if (this.visible.get(id) !== focus) this.map.setFeatureState({ source, id }, { focus });
    }
    this.visible = visible;
  }

  pick(point) {
    if (!this.visible.size) return;
    return this.map.queryRenderedFeatures(point, { layers: hitLayers })
      .find(feature => this.visible.has(feature.properties.id))?.properties.id;
  }
}
