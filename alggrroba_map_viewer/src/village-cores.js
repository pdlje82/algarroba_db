// The same static settlement footprints apply to every observation date.
// Project once into normalized Web Mercator, then draw only the polygons
// intersecting each XYZ tile. The NDVI playback cache remains independent.
const size = 256;
export const villageProtocol = "villagecores";
let footprints;

export function projectCores(collection) {
  return collection.features.flatMap(({ geometry }) => {
    const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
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
  });
}

function loadCores() {
  // The promise is shared by both comparison maps. Cancelling one tile
  // must not cancel the geometry read for the other visible tiles.
  footprints ??= fetch(new URL("./andarax-village-cores.geojson", import.meta.url))
    .then((response) => {
      if (!response.ok) throw new Error("Cannot read the local village boundaries.");
      return response.json();
    })
    .then(projectCores)
    .catch((error) => { footprints = null; throw error; });
  return footprints;
}

export function paintCoreMask(context, polygons, z, x, y) {
  const scale = 2 ** z;
  let intersects = false;
  for (const { rings, left, top, right, bottom } of polygons) {
    if (left * scale >= x + 1 || right * scale <= x || top * scale >= y + 1 || bottom * scale <= y) continue;
    intersects = true;
    context.beginPath();
    for (const ring of rings) {
      for (let i = 0; i < ring.length; i++) {
        const px = (ring[i][0] * scale - x) * size;
        const py = (ring[i][1] * scale - y) * size;
        if (i === 0) context.moveTo(px, py);
        else context.lineTo(px, py);
      }
      context.closePath();
    }
    // Preserve holes within each polygon and combine adjacent settlements.
    context.fill("evenodd");
  }
  return intersects;
}

export async function villageTile({ url }, { signal }) {
  const path = new URL(url).pathname;
  if (!path.startsWith("/api/archives/")) throw new Error("Invalid village tile path.");
  const [z, x, y] = path.split("/").slice(-3).map(Number);
  const polygons = await loadCores();
  signal.throwIfAborted();
  const canvas = new OffscreenCanvas(size, size);
  const context = canvas.getContext("2d");
  if (paintCoreMask(context, polygons, z, x, y)) {
    const response = await fetch(path, { signal });
    if (!response.ok) throw new Error("Cannot read the saved IGN topographic tile.");
    const image = await createImageBitmap(await response.blob());
    try {
      signal.throwIfAborted();
      context.globalCompositeOperation = "source-in";
      context.drawImage(image, 0, 0, size, size);
    } finally {
      image.close();
    }
  }
  return { data: canvas.transferToImageBitmap() };
}
