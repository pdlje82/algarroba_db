import { intersection } from "polyclip-ts";
import { selectedNotes } from "./regional.js";

export const groups = {
  plantations: "Historical plantations",
  projects: "Planting projects",
  restoration: "Post-fire restoration",
};
export const evidence = {
  reconstructed: "Reconstructed stand outline",
  documented: "Documented project boundary",
  location: "Location only",
  context: "Reconstructed overlap",
  record: "No mapped location",
};

export function overlaySettings(saved) {
  return {
    ...Object.fromEntries(Object.keys(groups).map(key => [key, saved?.[key] === true])),
    follow: saved?.follow !== false,
  };
}

// A source area is the full reference area. Never relabel it as the clipped
// or planted area, or turn a location or an unsited record into a polygon.
export function clipRecords(items, boundary) {
  const shape = boundary.type === "Polygon"
    ? { type: "MultiPolygon", coordinates: [boundary.coordinates] } : boundary;
  const ids = new Set();
  return items.map(item => {
    const { properties: p, geometry } = item;
    const valid = p.evidence === "record" ? geometry === null :
      p.evidence === "location" ? geometry?.type === "Point" :
      Object.hasOwn(evidence, p.evidence) && ["MultiPolygon", "Polygon"].includes(geometry?.type);
    if (!valid || !p.id || ids.has(p.id) || !Object.hasOwn(groups, p.group) ||
        !/^\d{4}-\d\d-\d\d$/.test(p.start) || !p.source || !p.url?.startsWith("https://")) {
      throw new Error("Invalid restoration record.");
    }
    ids.add(p.id);
    if (!geometry) return item;
    if (geometry.type === "Point") {
      return selectedNotes({ features: [item] }, shape).features[0] ?? { ...item, geometry: null, outside: true };
    }
    const coordinates = intersection(shape.coordinates, geometry.coordinates);
    return coordinates.length ? { ...item, geometry: { type: "MultiPolygon", coordinates } }
      : { ...item, geometry: null, outside: true };
  });
}

// Date thresholds are inclusive. Before the first presented frame, withhold
// dated records so a scrub or loop never briefly reveals future work.
export function eligibleRecords(records, settings) {
  return records.filter(item => item.geometry && settings[item.properties.group])
    .sort((a, b) => a.properties.start.localeCompare(b.properties.start));
}

export function through(records, day, follow) {
  if (!follow) return records.length;
  if (!day) return 0;
  const future = records.findIndex(item => item.properties.start > day);
  return future < 0 ? records.length : future;
}

export function restorationView(catalogue, eligible, count, selected) {
  if (!count) return null;
  const visible = new Map(eligible.slice(0, count).map(({ properties: { id } }) =>
    [id, id === selected ? "selected" : "shown"]));
  return { catalogue, visible };
}
