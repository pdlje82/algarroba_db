import { nextPlayableIndex } from "./timeline.js";

const MAX_CACHE_MEMORY = 192 * 1024 ** 2;
const MAX_DECODED_MEMORY = 80 * 1024 ** 2;
export const MAX_LIVE_FPS = 12;
export const MAX_PLAYBACK_FPS = 25;

export function rasterView(corners, zoom, overviewZoom, pixelRatio = 1) {
  const left = Math.min(...corners.map((point) => point.x));
  const right = Math.max(...corners.map((point) => point.x));
  const top = Math.min(...corners.map((point) => point.y));
  const bottom = Math.max(...corners.map((point) => point.y));
  const detailed = zoom > overviewZoom + 0.75;
  const scale = 512 * 2 ** zoom * (detailed ? Math.min(pixelRatio, 1.5) : 0.85);
  const columns = (right - left) * scale;
  const rows = (bottom - top) * scale;
  const shrink = Math.min(1, (detailed ? 1920 : 1152) / Math.max(columns, rows));
  const width = Math.max(1, Math.round(columns * shrink));
  const height = Math.max(1, Math.round(rows * shrink));
  const level = Math.round(Math.log2(scale * shrink / 256));
  const bounds = [left, top, right, bottom];
  return { bounds, width, height, level, key: JSON.stringify([bounds, width, height, level]) };
}

export function viewportTiles(view, frame) {
  const [left, top, right, bottom] = view.bounds;
  const z = Math.max(frame.minZoom, Math.min(frame.maxZoom, view.level));
  const n = 2 ** z;
  const dx = (column) => Math.round((column / n - left) * view.width / (right - left));
  const dy = (row) => Math.round((row / n - top) * view.height / (bottom - top));
  const tiles = [];
  for (let y = Math.max(0, Math.floor(top * n)); y < Math.min(n, Math.ceil(bottom * n)); y++) {
    for (let x = Math.max(0, Math.floor(left * n)); x < Math.min(n, Math.ceil(right * n)); x++) {
      tiles.push({ z, x, y, destination: [dx(x), dy(y), dx(x + 1) - dx(x), dy(y + 1) - dy(y)] });
    }
  }
  return tiles;
}

// Still previews use the very same XYZ tiles as playback. Project the outline
// and the raster together, including interior rings and disconnected areas.
export function stillView(bounds, boundary) {
  const [west, south, east, north] = bounds;
  const xy = ([lng, lat]) => ({ x: (lng + 180) / 360,
    y: (1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 });
  const nw = xy([west, north]), se = xy([east, south]);
  const scale = Math.min(1152 / (se.x - nw.x), 850 / (se.y - nw.y));
  const zoom = Math.log2(scale / 512 / .85);
  const view = rasterView([nw, se], zoom, zoom);
  const polygons = boundary?.type === "MultiPolygon" ? boundary.coordinates :
    boundary?.type === "Polygon" ? [boundary.coordinates] : [];
  const path = polygons.flatMap(polygon => polygon.map(ring => "M" + ring.map(point => {
    const {x, y} = xy(point);
    return ((x - nw.x) * view.width / (se.x - nw.x)).toFixed(2) + "," +
      ((y - nw.y) * view.height / (se.y - nw.y)).toFixed(2);
  }).join(" ") + "Z")).join("");
  return { ...view, path };
}

function frameRequest(asset) {
  return location.origin + "/playback-cache/" + encodeURIComponent(asset);
}

export async function drawFrame(context, view, frame, tileUrl, signal, cache = "force-cache") {
  context.imageSmoothingEnabled = false;
  await Promise.all(viewportTiles(view, frame).map(async ({ z, x, y, destination }) => {
    const response = await fetch(tileUrl(frame, z, x, y), { cache, signal });
    if (!response.ok) throw new Error("A map tile could not be cached. Retry playback.");
    const bitmap = await createImageBitmap(await response.blob());
    try {
      signal.throwIfAborted();
      context.drawImage(bitmap, ...destination);
    } finally {
      bitmap.close();
    }
  }));
  signal.throwIfAborted();
}

async function composeFrame(view, frame, tileUrl, signal) {
  const canvas = new OffscreenCanvas(view.width, view.height);
  await drawFrame(canvas.getContext("2d"), view, frame, tileUrl, signal);
  return canvas.convertToBlob({ type: "image/png" });
}

export class PlaybackCache {
  constructor(view, tileUrl) {
    this.view = view;
    this.tileUrl = tileUrl;
    this.assets = new Set();
    this.memory = new Map();
    this.memoryBytes = 0;
    this.closed = false;
    this.name = "algarroba-playback-" + (globalThis.crypto?.randomUUID?.() || Math.random().toString(36).slice(2));
    this.storage = globalThis.caches?.open(this.name).catch(() => null);
    this.lookAhead = Math.max(4, Math.min(20, Math.floor(MAX_DECODED_MEMORY / (4 * view.width * view.height))));
    this.onPageHide = () => this.dispose();
    window.addEventListener("pagehide", this.onPageHide, { once: true });
  }

  async prepare(frames, signal, progress) {
    const unique = [...new Map(frames.filter(Boolean).map((frame) => [frame.asset, frame])).values()];
    const pending = unique.filter((frame) => !this.assets.has(frame.asset));
    let done = unique.length - pending.length;
    progress(done, unique.length);
    const queue = pending.values();
    const storage = await this.storage;
    await Promise.all(Array.from({ length: Math.min(4, pending.length) }, async () => {
      for (const frame of queue) {
        signal.throwIfAborted();
        const blob = await composeFrame(this.view, frame, this.tileUrl, signal);
        signal.throwIfAborted();
        if (storage && await storage.put(frameRequest(frame.asset), new Response(blob)).then(() => true, () => false)) {
          this.assets.add(frame.asset);
        } else {
          if (this.memoryBytes + blob.size > MAX_CACHE_MEMORY) {
            throw new Error("There is not enough browser cache space for this view. Try a shorter date range.");
          }
          this.memory.set(frame.asset, blob);
          this.memoryBytes += blob.size;
          this.assets.add(frame.asset);
        }
        signal.throwIfAborted();
        progress(++done, unique.length);
      }
    }));
  }

  async decode(frame, signal) {
    if (!frame) return null;
    signal.throwIfAborted();
    const stored = this.memory.get(frame.asset);
    const response = stored ? null : await (await this.storage)?.match(frameRequest(frame.asset));
    const blob = stored || await response?.blob();
    if (!blob) throw new Error("A cached map is unavailable. Retry playback.");
    signal.throwIfAborted();
    const bitmap = await createImageBitmap(blob);
    if (signal.aborted) {
      bitmap.close();
      signal.throwIfAborted();
    }
    return bitmap;
  }

  dispose() {
    if (this.closed) return;
    this.closed = true;
    window.removeEventListener("pagehide", this.onPageHide);
    this.memory.clear();
    this.assets.clear();
    this.storage?.then(() => globalThis.caches.delete(this.name)).catch(() => {});
  }
}


function waitUntil(time, signal) {
  signal.throwIfAborted();
  const delay = time - performance.now();
  if (delay <= 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, delay);
    signal.addEventListener("abort", abort, { once: true });
  });
}

export async function playCachedTimeline(cache, series, start, { fps, loop, signal, present, skipSparseMonths }) {
  const queue = [];
  const first = nextPlayableIndex(series, -1, 1, skipSparseMonths);
  let next = start;
  let previousAsset;
  const refill = () => {
    while (next >= 0 && queue.length < cache.lookAhead) {
      const index = next;
      const entry = series[index];
      const frame = entry.frame;
      const asset = frame?.asset ?? null;
      const render = asset !== previousAsset;
      previousAsset = asset;
      const ready = render ? cache.decode(frame, signal).then((bitmap) => ({ bitmap }), (error) => ({ error })) : null;
      queue.push({ index, ready });
      next = nextPlayableIndex(series, index, 1, skipSparseMonths);
      if (next === -1 && loop) next = first;
    }
  };
  let target = performance.now();
  const period = 1000 / fps;
  try {
    refill();
    while (queue.length) {
      signal.throwIfAborted();
      const { index, ready } = queue.shift();
      refill();
      const prepared = ready ? await ready : {};
      if (prepared.error) throw prepared.error;
      try {
        await waitUntil(target - 10, signal);
        await present(index, prepared.bitmap, !!ready);
      } finally {
        prepared.bitmap?.close();
      }
      target = Math.max(target + period, performance.now());
    }
  } finally {
    for (const entry of queue) entry.ready?.then(({ bitmap }) => bitmap?.close());
  }
}
