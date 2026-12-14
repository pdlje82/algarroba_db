// The preview is independent of the selected playback archive. Work in metres on
// the IGN grid, translated near the viewport origin with north pointing up.
export function searchKey(name) {
  return name.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().trim();
}

export const xy = ([east, north]) => [east - 500000, 4100000 - north];
export const outlinePath = polygons => polygons.flatMap(polygon =>
  polygon.map(ring => "M" + ring.map(xy).join("L") + "Z")).join("");

export function boundsOf(items) {
  return items.reduce(([w, n, e, s], { bounds: [left, top, right, bottom] }) =>
    [Math.min(w, left), Math.min(n, top), Math.max(e, right), Math.max(s, bottom)],
  [Infinity, Infinity, -Infinity, -Infinity]);
}

function polygonBounds(polygons) {
  const points = polygons.flatMap(([ring]) => ring.map(xy));
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

export function previewData(data, settings) {
  const match = data.boundaryKey === settings.boundaryKey;
  const coverageKnown = !settings.hasMonthly || match;
  const items = data.municipalities.map(({ polygons, center, ...item }) => {
    // Almería also includes the distant Isla de Alborán. Keep it selectable
    // and in area totals, but frame mainland polygons for everyday navigation.
    const mainland = polygons.filter(([ring]) => ring[0][1] > 4020000);
    const islands = polygons.filter(([ring]) => ring[0][1] <= 4020000);
    const overlap = match && settings.hasMonthly ? Math.min(item.overlap, item.area) : 0;
    return {
      ...item, overlap, center: xy(center), path: outlinePath(polygons),
      bounds: polygonBounds(mainland),
      islandBounds: islands.length ? polygonBounds(islands) : null,
      key: searchKey(item.name),
      coverage: !coverageKnown ? null : overlap / item.area,
    };
  }).sort((a, b) => a.name.localeCompare(b.name, "es"));
  return {
    items, proposal: items.filter(item => item.proposed).map(item => item.id),
    outline: match && settings.hasMonthly ? outlinePath(data.outline) : "",
    coverageKnown, source: data.source, date: data.date,
  };
}

export function selectionStats(selected) {
  const area = selected.reduce((sum, item) => sum + item.area, 0);
  const overlap = selected.reduce((sum, item) => sum + item.overlap, 0);
  const extra = Math.max(0, area - overlap);
  // Approximate storage including retained crops and estimated network traffic
  // for monthly NDVI only. Rates are decimal GB per 1,000 additional km².
  return { area, overlap, extra, disk: [extra * .010, extra * .013], transfer: [extra * .015, extra * .035] };
}

const formatter = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 1 });
export const areaText = n => formatter.format(n) + " km²";
export function rangeText([low, high]) {
  if (!high) return "0 GB";
  if (high < .1) return "<0.1 GB";
  if (low >= 10) return Math.round(low) + "–" + Math.round(high) + " GB";
  return formatter.format(low) + "–" + formatter.format(high) + " GB";
}
export function footprintText(fraction) {
  if (fraction == null) return "Unknown";
  if (fraction === 0) return "Outside";
  if (fraction < .01) return "<1%";
  if (fraction > .99 && fraction < .99999) return ">99%";
  return Math.round(100 * fraction) + "%";
}

export function fitBounds([w, n, e, s], width, height) {
  const scale = Math.min(.25, .90 * width / Math.max(500, e - w), .90 * height / Math.max(500, s - n));
  return { x: (w + e) / 2, y: (n + s) / 2, scale };
}

export function zoomAt(view, factor, dx, dy, minScale) {
  const scale = Math.max(minScale, Math.min(.25, view.scale * factor));
  const move = 1 / view.scale - 1 / scale;
  return { x: view.x + dx * move, y: view.y + dy * move, scale };
}
