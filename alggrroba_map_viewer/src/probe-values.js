import { api, number } from "./eco.js";
import { pixelDetails, pixelIndex } from "./landscape.js";
import { yearRuns } from "./regional-dynamics.js";

export const MAX_PROBE_FPS = 4;
export const showReadings = (playing, fps) => !playing || fps <= MAX_PROBE_FPS;

// Cache by the displayed raster and observation, including the regional variant.
// Two dates can share a rendered tile but have different numerical values.
export function pixelFrame(archive, {frame, layer, mode}) {
  return {archive:frame?.localArchive ?? archive, asset:frame?.regionalTile ?? frame?.asset, layer:layer?.id,
    ...(frame?.regionalRevision && {regionalRevision:frame.regionalRevision}),
    captured:frame?.captured, interval:frame?.interval,
    mode:layer?.id === "ndmi" ? "ndmi" : layer?.dynamicsScope ? "ndvi" : mode};
}

// A trend tile can include a shorter or interrupted record in one municipality.
// These are eligible years for the block. Each pixel can have additional gaps.
export function vegetationDetail(data, detail) {
  const years = yearRuns(data?.eligibleYears ?? []);
  const observed = data?.layer === "eco-quality" && Number.isFinite(detail?.raw)
    ? Math.round(detail.raw * 12 / 100) + " of 12 months observed" : "";
  return [data?.provisional && "Provisional", observed, years && "Local map years "+years].filter(Boolean).join(" · ");
}

export function pixelText(data, detail) {
  if (!Number.isFinite(detail?.raw)) return "No data";
  if (detail.label != null) return detail.label;
  if (data.layer === "runoff") return number(detail.raw, 2) + " ha";
  const unit = data.unit === "dimensionless" ? "" : data.unit;
  const digits = data.layer === "eco-quality" || unit?.startsWith("mm") || unit === "percentage points" || unit === "%/decade" ? 1 : 4;
  return number(detail.raw, digits) + (unit ? " "+unit : "");
}

function summarize(data, {lon,lat}) {
  if (data.error) return {text:"Unavailable", info:data.error, failed:true};
  if (!data.available) return {text:"—", info:"No numerical reading for this layer or location"};
  const detail = pixelDetails(data, pixelIndex(data, {lng:lon,lat}));
  const dates = detail?.dates.length ? detail.dates : data.sourceDates;
  return {
    text: pixelText(data, detail),
    info: [detail?.status, vegetationDetail(data,detail), dates?.join(" – ")].filter(Boolean).join(" · "),
  };
}

// A viewer that was open during the upgrade still accepts single-pixel requests.
export async function readProbes(key, signal, token, batch, request = api) {
  const {points, ...frame} = JSON.parse(key);
  const values = [];
  for (let i=0; i<points.length; i+=64) {
    signal.throwIfAborted();
    const group = points.slice(i,i+64);
    if (batch) {
      const {readings} = await request("pixels", {...frame, compact:true, points:group}, token, signal);
      if (readings?.length !== group.length) throw new Error("Incomplete probe readings.");
      readings.forEach((data,j) => values.push(summarize(data, group[j])));
    } else {
      for (const point of group) {
        signal.throwIfAborted();
        try {
          const data = await request("pixels", {...frame, compact:true, ...point}, token, signal);
          values.push(summarize(data, point));
        } catch (error) {
          signal.throwIfAborted();
          values.push({text:"Unavailable", info:error.message, failed:true});
        }
      }
    }
  }
  return values;
}

// At most one read in flight per map pane. Skip superseded frames instead of
// filling the server queue with requests for frames that have already passed.
export function probeReader(load) {
  const cache = new Map();
  let active, wanted;
  async function drain() {
    while (wanted) {
      const {key} = wanted;
      active = new AbortController();
      let result;
      try {
        result = await load(key, active.signal);
        if (!active.signal.aborted && !result.some(r => r.failed)) {
          cache.set(key,result);
          if (cache.size > 32) cache.delete(cache.keys().next().value);
        }
      } catch (error) {
        result = [{text:"Unavailable",info:error.message,failed:true}];
      }
      const publish = !active.signal.aborted && wanted?.key === key && wanted.publish;
      active = null;
      if (publish) {
        wanted = null;
        publish(result);
      }
    }
  }
  return {
    cached: key => cache.get(key),
    request(key, publish) {
      wanted = key && !cache.has(key) ? {key,publish} : null;
      if (!key) active?.abort();
      else if (wanted && !active) void drain();
    },
  };
}
