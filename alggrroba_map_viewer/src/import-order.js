// The sidebar lists individual layers. A weather package appears only once,
// at the first of its layers. Keep unknown products available on older archives.
export function orderedProducts(productGroups = [], layerGroups = []) {
  if (!layerGroups.length) return productGroups;
  const byLayer = new Map();
  for (const { items } of productGroups) {
    for (const product of items) {
      for (const id of product.layers) byLayer.set(id, product);
    }
  }
  const placed = new Set();
  const result = [];
  function add(label, candidates) {
    const items = [];
    for (const product of candidates) {
      if (!product || placed.has(product.id)) continue;
      placed.add(product.id);
      items.push(product);
    }
    if (items.length) result.push({ label, items });
  }
  for (const [label, layers] of layerGroups) add(label, layers.map(({ id }) => byLayer.get(id)));
  for (const { label, items } of productGroups) add(label, items);
  return result;
}

export function orderedSeries(series = {}, layerGroups = []) {
  const ids = layerGroups.flatMap(([, layers]) => layers.map(({ id }) => id));
  const order = new Map(ids.map((id, index) => [id, index]));
  const rank = (source) => order.get(series[source].layer) ?? ids.length;
  return ["hls", "monthly"].filter((source) => series[source]).sort((a, b) => rank(a) - rank(b));
}

// A weather archive can be current even when the provider publishes months
// behind. Track the provider check separately from the last observation.
export function weatherStatus(status, product) {
  if (!["pti-weather", "era5-land-weather"].includes(product.id)) return null;
  const ends = product.layers.map(key => status.layerOutputs?.[key]?.through);
  const through = ends.length && ends.every(Boolean) ? ends.sort()[0] : null;
  const checked = status.weatherChecks?.[product.id] ?? null;
  return { through, checked, needsCheck: Boolean(through && status.weatherChecks && checked !== status.through) };
}

// Batch captures are dates common to every requested satellite product.
// Only show a breakdown when the available counts reconcile for NDVI alone.
export function ndviDates(status) {
  const total = status.layerOutputs?.ndvi?.frames ?? 0;
  const regular = status.captures;
  const extra = status.extraNdvi?.imported;
  if (status.products?.length === 1 && status.products[0] === "ndvi" &&
      Number.isInteger(regular) && Number.isInteger(extra) && regular + extra === total) {
    return { total, regular, extra };
  }
  return { total };
}
