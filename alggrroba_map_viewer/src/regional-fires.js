// Keep one event and one timeline marker even where a fire crosses several
// boundaries. Server-side GIS has already cut the geometry by municipality.
export function activeFires(payload, ids) {
  if (!payload?.parts || ids == null) return payload?.features ?? [];
  const active = new Set(ids);
  return payload.features.flatMap(event => {
    const parts = payload.parts[event.id];
    const inside = parts.filter(part => active.has(part.id));
    if (!inside.length) return [];
    if (inside.length === parts.length || event.geometry.type === "Point") return [event];
    return [{
      ...event,
      properties: {
        ...event.properties, coordinates: inside[0].coordinates,
        studyAreaHa: inside.reduce((sum, part) => sum + part.ha, 0),
      },
      geometry: {
        type: "MultiPolygon",
        coordinates: inside.flatMap(({ geometry }) => geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates),
      },
    }];
  });
}

export const fireFilters = { municipality: "", from: "", to: "", min: "", max: "", type: "", evidence: "" };

export function filterFires(catalogue, { municipality, from, to, min, max, type, evidence }, parts, analysis) {
  return catalogue.filter(({id, geometry, properties: props}) => {
    const year = (props.start || props.visibleFrom).slice(0, 4);
    if ((from && year < from) || (to && year > to)) return false;
    if (municipality && !parts[id].some(part => part.id === municipality)) return false;
    // Filter the actual mapped event size, independent of how much is on screen.
    if ((min || max) && props.mappedAreaHa == null) return false;
    if ((min && props.mappedAreaHa < Number(min)) || (max && props.mappedAreaHa > Number(max))) return false;
    const status = geometry.type === "Point" ? "location" : props.status.startsWith("Official") ? "official" : "satellite";
    if (type && status !== type) return false;
    const ready = analysis[id];
    if (evidence === "none") return !ready?.comparison && !ready?.history;
    return !evidence || !!ready?.[evidence];
  });
}
