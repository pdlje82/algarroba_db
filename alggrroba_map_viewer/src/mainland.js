// The gap between Alborán's 20 km buffer (ends at 36.123° N) and the
// mainland buffer (starts at 36.500° N). Keep whole polygons, including
// coastal islets and holes. The archive and its municipality IDs stay intact.
const south = 36.3;

export function mainlandPolygons(polygons, projected = false) {
  const cutoff = projected ? 4020000 : south; // ETRS89 / UTM zone 30N in the picker
  return polygons.filter(([ring]) => ring.some(([, y]) => y >= cutoff));
}

export function mainlandGeometry(geometry) {
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  const coordinates = mainlandPolygons(polygons);
  return coordinates.length === polygons.length ? geometry : { type: "MultiPolygon", coordinates };
}

// Vector labels can draw above the study mask. Skip their offshore tiles too.
export function mainlandBounds(bounds) {
  if (!bounds || bounds[1] >= south) return bounds;
  return [bounds[0], south, bounds[2], bounds[3]];
}
