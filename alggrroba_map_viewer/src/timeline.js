import { dynamicsFrameText } from "./regional-dynamics.js";
import { observationFrameText } from "./regional-ndvi.js";

const DAY = 86_400_000;
const toTime = (date) => Date.parse(date + "T00:00:00Z");
const iso = (time) => new Date(time).toISOString().slice(0, 10);

export const MIN_LANDSAT_PLAYBACK_COVERAGE = 70;

// Keep small but real gaps visible when a regional map is almost complete.
export function coveragePercent(value) {
  if (!Number.isFinite(value)) return "—";
  if (value > 0 && value < 0.01) return "<0.01%";
  if (value > 99.99 && value < 100) return ">99.99%";
  return value.toLocaleString("en-GB", {maximumFractionDigits: 2}) + "%";
}

export function slots(start, end) {
  const result = [];
  let from = toTime(start);
  for (let day = from; day <= toTime(end); day += DAY) {
    const weekday = new Date(day).getUTCDay();
    if (weekday === 1 || weekday === 4 || iso(day) === end) {
      result.push({ start: iso(from), date: iso(day), partial: weekday !== 1 && weekday !== 4 });
      from = day + DAY;
    }
  }
  return result;
}

export function seasonalMatch(date, filter) {
  if (filter === "all") return true;
  const month = Number(date.slice(5, 7));
  const groups = { winter: [12, 1, 2], spring: [3, 4, 5], summer: [6, 7, 8], autumn: [9, 10, 11] };
  return groups[filter]?.includes(month) ?? month === Number(filter);
}

function captureEntry(frame) {
  return { date: frame.captured, label: frame.label || frame.captured, frame, status: "observed" };
}

function matchedSeason(frames, monthDay) {
  if (frames.length === 0) return [];
  const firstYear = Number(frames[0].periodStart.slice(0, 4));
  const lastYear = Number(frames.at(-1).periodEnd.slice(0, 4));
  const entries = [];
  for (let year = firstYear; year <= lastYear; year++) {
    let target = year + "-" + monthDay;
    if (monthDay === "02-29" && iso(toTime(target)) !== target) target = year + "-02-28";
    const frame = frames.find((entry) => entry.periodStart <= target && target <= entry.periodEnd);
    if (frame) entries.push({ ...captureEntry(frame), date: target, comparison: true });
  }
  return entries;
}

export function hasSatelliteGaps(layer, manifest) {
  return layer.kind === "satellite" && !layer.ndviSeries && !(layer.coverage || manifest.coverage).some(
    ([start, end]) => start <= manifest.start && end >= manifest.end,
  );
}

export function isSparseLandsatFrame(frame) {
  return frame?.interval === "month" && Number.isFinite(frame.coverage) && frame.coverage < MIN_LANDSAT_PLAYBACK_COVERAGE;
}

export function isPlayableEntry(entry, skipSparseMonths = false) {
  return entry.status !== "unprepared" && (!skipSparseMonths || !isSparseLandsatFrame(entry.frame));
}

export function nextPlayableIndex(series, position, step, skipSparseMonths = false) {
  let index = position + step;
  while (series[index] && !isPlayableEntry(series[index], skipSparseMonths)) index += step;
  return series[index] ? index : -1;
}

export function upcomingFrames(series, position, loop, limit, skipSparseMonths = false) {
  const upcoming = new Map();
  const current = series[position]?.frame?.asset;
  const end = loop ? position + series.length : series.length;
  for (let index = position + 1; index < end && upcoming.size < limit; index += 1) {
    const entry = series[index % series.length];
    if (isPlayableEntry(entry, skipSparseMonths) && entry.frame && entry.frame.asset !== current) {
      if (!upcoming.has(entry.frame.asset)) upcoming.set(entry.frame.asset, entry.frame);
    }
  }
  return [...upcoming.values()];
}

// Year choices follow the layer, including sparse historical surveys and the
// Landsat years before the main satellite archive. A month filter must not hide them.
export function layerYears(layer) {
  if (layer.weatherDays) {
    const first = Number(layer.weatherDays.first.slice(0,4)), last = Number(layer.weatherDays.last.slice(0,4));
    return Array.from({length:last-first+1},(_,i)=>String(first+i));
  }
  return [...new Set(layer.frames.map(({ captured }) => captured?.slice(0, 4)).filter(Boolean))].sort();
}

export function timeline(layer, manifest, { cadence = "slots", filter = "all", from = "", through = "", years = [], monthDay = "05-01" } = {}) {
  const selected = years.length ? new Set(years) : null;
  const inRange = (date) => !date || ((!from || date >= from) && (!through || date <= through)
    && (!selected || selected.has(date.slice(0, 4))));
  if (layer.weatherDays) {
    const {first,last,prefix,missing} = layer.weatherDays;
    const absent = new Set(missing);
    const build = (start,date,interval,days) => ({
      asset:prefix + start + "-" + days, minZoom:5,maxZoom:10, captured:date,
      label:days > 1 ? start + " to " + date : date, start, days, interval,
      regionalRevision:layer.frames[0]?.regionalRevision,
    });
    if (cadence === "daily" || filter !== "all") {
      const entries = [];
      for (let t=toTime(first),end=toTime(last);t<=end;t+=DAY) {
        const date = iso(t);
        if (inRange(date) && seasonalMatch(date,filter) && !absent.has(date))
          entries.push(captureEntry(build(date,date,"daily",1)));
      }
      return entries;
    }
    return slots(first,last).filter(s=>inRange(s.date)).map(slot=>{
      const days = 1 + (toTime(slot.date)-toTime(slot.start))/DAY;
      const gap = Array.from({length:days},(_,i)=>iso(toTime(slot.start)+DAY*i)).some(d=>absent.has(d));
      const frame = gap ? null : build(slot.start,slot.date,"slot",days);
      return {...slot, frame, status:gap ? "weather-gap":"observed"};
    });
  }
  const observed = layer.frames.slice().sort((a, b) => a.captured.localeCompare(b.captured));
  if (layer.kind === "static" || layer.kind === "station") {
    return observed.map(captureEntry);
  }
  if (layer.kind === "event") return observed.filter((frame) => inRange(frame.captured)).map(captureEntry);
  if (layer.ndviSeries) {
    if (cadence === "same-season") return matchedSeason(observed, monthDay).filter((entry) => inRange(entry.date));
    return observed.filter((frame) => inRange(frame.captured) && seasonalMatch(frame.captured, filter)).map(captureEntry);
  }
  if (layer.kind === "weather") {
    if (cadence === "daily" || filter !== "all") {
      return observed.filter((frame) => frame.interval === "daily" && inRange(frame.captured) && seasonalMatch(frame.captured, filter)).map(captureEntry);
    }
    const byDate = new Map(observed.filter((frame) => frame.interval === "slot").map((frame) => [frame.captured, frame]));
    return slots(manifest.start, manifest.end).filter((slot) => inRange(slot.date)).map((slot) => {
      const frame = byDate.get(slot.date);
      return { ...slot, frame, status: frame ? "observed" : "weather-gap" };
    });
  }
  if (cadence === "captures" || filter !== "all") {
    return observed.filter((frame) => inRange(frame.captured) && seasonalMatch(frame.captured, filter)).map(captureEntry);
  }
  let previous = null;
  let cursor = 0;
  let currentCoverage = null;
  const output = [];
  for (const slot of slots(manifest.start, manifest.end)) {
    const coverage = (layer.coverage || manifest.coverage).find(([start, end]) => slot.date >= start && slot.date <= end);
    if (coverage !== currentCoverage) previous = null;
    currentCoverage = coverage;
    let chosen = null;
    while (cursor < observed.length && observed[cursor].captured <= slot.date) {
      const candidate = observed[cursor++];
      if (candidate.captured < slot.start) continue;
      if (candidate.supplemental) continue;
      const valid = candidate.selectionCoverage ?? candidate.coverage ?? 100;
      if (valid < 50) continue;
      if (chosen === null || valid >= (chosen.selectionCoverage ?? chosen.coverage ?? 100)) chosen = candidate;
    }
    if (chosen && coverage && chosen.captured >= coverage[0]) previous = chosen;
    if (!inRange(slot.date)) continue;
    if (!coverage && !chosen) {
      output.push({ ...slot, frame: null, status: "unprepared" });
      continue;
    }
    const frame = chosen || previous;
    const age = frame ? (toTime(slot.date) - toTime(frame.captured)) / DAY : null;
    output.push({
      ...slot, age, frame,
      status: chosen ? "observed" : previous ? "reused" : "gap",
    });
  }
  return output;
}

const dates = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const months = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });
export function niceDate(date) {
  return date ? dates.format(new Date(toTime(date))) : "";
}

// Use the actual frame, including a one-day boundary window or a pinned
// comparison. The cadence menu alone cannot tell us what a probe measures.
export function weatherReading(layer, frame) {
  const field = /^(?:pti|era5-land)-(rain|tmin|tmax)$/.exec(layer?.id)?.[1];
  if (!field || !frame?.captured) return null;
  const days = frame.interval === "slot" ? frame.days : 1;
  const date = days > 1 ? niceDate(frame.start) + " to " + niceDate(frame.captured) : niceDate(frame.captured);
  const period = days > 1 ? days + "-day" : "Daily";
  const name = {rain:"rainfall total", tmin:"minimum temperature", tmax:"maximum temperature"}[field];
  const measure = period + " " + name;
  const caption = period + " " + {rain:"total", tmin:"low", tmax:"high"}[field];
  return {date, measure, caption, description:date + " · " + measure};
}

export function frameDescription(entry, layer) {
  if (!entry) return "Choose dates with available maps";
  if (entry.status === "unprepared") return "This interval is outside prepared satellite coverage";
  if (entry.status === "weather-gap") return "Weather values are unavailable for this interval";
  if (entry.status === "gap") return "Awaiting the first usable capture";
  const { frame } = entry;
  if (layer.weatherDays) {
    const reading = weatherReading(layer,frame);
    if (reading) return reading.measure;
  }
  if (frame.regionalTree) return frame.label + " · " + coveragePercent(frame.coverage) + " of approved mainland";
  if (layer.dynamicsScope) return dynamicsFrameText(layer, frame);
  if (layer.archiveScope && layer.kind === "satellite") {
    const moistureDate = layer.id === "ndmi" && entry.date !== frame.captured &&
      (entry.status === "reused" ? "Reused from " : "Captured ") + niceDate(frame.captured);
    return [moistureDate, frame.periodStart && niceDate(frame.periodStart) + " to " + niceDate(frame.periodEnd),
      observationFrameText(frame) || (layer.outside ? "Regional observations" : frame.regionalTile ? "Original archive + prepared regional blocks" : "Original archive only")].filter(Boolean).join(" · ");
  }
  if (layer.ndviSeries) {
    const dates = niceDate(frame.periodStart) + " to " + niceDate(frame.periodEnd);
    const source = frame.dataSource || (layer.mixedCadence ? "Saved Sentinel-2" : "");
    const coverage = frame.coverage ? frame.coverage.toFixed(1) + "% coverage" : "No supported NDVI";
    const landsat7Gaps = frame.interval === "month" && frame.coverage > 0 && frame.coverage < 100
      && frame.acquisitions?.length && frame.acquisitions.every(({ platform }) => platform === "landsat-7");
    return [dates, source, coverage, landsat7Gaps && "Landsat 7 scan-line gaps"].filter(Boolean).join(" · ");
  }
  if (layer.kind === "satellite") {
    const date = niceDate(frame.captured);
    if (frame.gapQuality) {
      if (entry.status === "reused") return `Held composite from ${date} · ${entry.age} days old`;
      const percent = 100 * frame.gapQuality.observed / frame.gapQuality.areaPixels;
      return `Composite ${date} · ${frame.coverage.toFixed(1)}% coverage · ${percent.toFixed(1)}% same day`;
    }
    if (frame.supplemental) return `Additional capture ${date} · ${frame.pixelsAdded.toLocaleString()} new pixels`;
    const coverage = Number.isFinite(frame.coverage) ? " · " + frame.coverage.toFixed(1) + "% valid" : "";
    if (entry.status === "reused") return "Reused from " + date + " · " + entry.age + " days old" + coverage;
    return "Captured " + date + coverage;
  }
  if (frame.interval === "slot") return niceDate(frame.start) + " to " + niceDate(frame.captured) + " · " + frame.days + " days";
  return frame.label || layer.source;
}

export function entryTitle(entry, layer) {
  if (!entry) return layer.title;
  if (layer.kind === "event") return entry.label;
  if (layer.weatherDays) {
    const reading = weatherReading(layer,entry.frame);
    if (reading) return reading.date;
    if (entry.start && entry.start !== entry.date) return niceDate(entry.start) + " to " + niceDate(entry.date);
  }
  if (!entry.comparison && entry.frame?.interval === "month") return months.format(new Date(toTime(entry.date)));
  if (entry.date) return niceDate(entry.date);
  return layer.title;
}
