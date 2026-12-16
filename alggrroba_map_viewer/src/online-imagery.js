// A visual reference only. Keep it out of the dated layers and import catalogue.
export const imageryReference = {
  id: "ign-imagery", title: "Satellite RGB · online", group: "Reference maps", kind: "online",
  source: "IGN/CNIG · Sentinel-2 / PNOA Máxima Actualidad",
  sourceUrl: "https://pnt.ign.es/visualizadores-y-servicios-web",
};

const root = "https://tms-pnoa-ma.idee.es/1.0.0/pnoa-ma";
export const imageryZoom = { minZoom: 0, maxZoom: 19 };

export function imagerySource(bounds) {
  return {
    type: "raster", tiles: [root + "/{z}/{x}/{y}.jpeg"], scheme: "tms", bounds,
    minzoom: imageryZoom.minZoom, maxzoom: imageryZoom.maxZoom, tileSize: 256,
  };
}

// MapLibre flips TMS rows itself. The non-WebGL still preview supplies XYZ.
export function previewImageryUrl(_, z, x, y) {
  return `${root}/${z}/${x}/${2 ** z - 1 - y}.jpeg`;
}
