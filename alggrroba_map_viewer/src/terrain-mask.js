// Project the study boundary once into normalized Web Mercator and mask
// only the polygons intersecting each XYZ relief tile.
export function projectBoundary({ type, coordinates }) {
  const polygons = type === "Polygon" ? [coordinates] : coordinates;
  return polygons.map((polygon) => {
    let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    const rings = polygon.map((ring) => ring.map(([lon, lat]) => {
      const x = (lon + 180) / 360;
      const y = (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2;
      left = Math.min(left, x);
      right = Math.max(right, x);
      top = Math.min(top, y);
      bottom = Math.max(bottom, y);
      return [x, y];
    }));
    return { rings, left, top, right, bottom };
  });
}

export function paintBoundaryMask(context, polygons, z, x, y, outside = false) {
  const scale = 2 ** z;
  const { width, height } = context.canvas;
  // With the tile as an outer ring, even-odd fill erases only the part
  // outside the available relief, including tiles with no intersections.
  context.beginPath();
  if (outside) context.rect(0, 0, width, height);
  for (const { rings, left, top, right, bottom } of polygons) {
    if (left * scale >= x + 1 || right * scale <= x || top * scale >= y + 1 || bottom * scale <= y) continue;
    for (const ring of rings) {
      for (let i = 0; i < ring.length; i++) {
        const px = (ring[i][0] * scale - x) * width;
        const py = (ring[i][1] * scale - y) * height;
        if (i === 0) context.moveTo(px, py);
        else context.lineTo(px, py);
      }
      context.closePath();
    }
  }
  context.fill("evenodd");
}
