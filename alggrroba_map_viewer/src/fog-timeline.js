import { monthNames } from "./fog.js";

const DAY = 86400000;
const ORIGIN = Date.UTC(2021,0,1);
const seasons = ["winter","spring","summer","autumn"];
const pad = n => String(n).padStart(2,"0");
const iso = ms => new Date(ms).toISOString().slice(0,10);

// Mirror fog_history.local_clock for the historical CERRA years. Enumerate
// expected slots independently of observations so even a missing boundary
// hour (Madrid midnight at the start of 2021) counts against coverage.
function lastSunday(year, month) {
  const end = Date.UTC(year,month,31);
  return end-new Date(end).getUTCDay()*DAY;
}

function bucket(key, label, date, clipped=false) {
  return {key,label,start:date,end:date,clipped,expectedHours:0,observed:0,full:0,
    valid:0,hits:0,equivalent:0,widespread:0};
}

function add(row, valid, hits, cells) {
  row.expectedHours++;
  if (!Number.isInteger(valid) || valid <= 0 || valid > cells ||
      !Number.isInteger(hits) || hits < 0 || hits > valid) return;
  row.observed++;
  row.valid += valid;
  row.hits += hits;
  row.equivalent += hits/valid;
  if (valid === cells) {
    row.full++;
    if (hits*4 >= cells) row.widespread++;
  }
}

function finish(row, metric, cells) {
  const {key,label,start,end,expectedHours,valid,hits,full} = row;
  const validHours = metric === "widespread" ? full : row.observed;
  const expected = expectedHours*cells;
  const value = !validHours ? null : metric === "hours" ? row.equivalent
    : metric === "widespread" ? 100*row.widespread/full : 100*hits/valid;
  return {key,label,start,end,value,validHours,expectedHours,
    coverage:expected ? 100*valid/expected : null, partial:row.clipped || valid < expected};
}

/**
 * Group hourly counts on the Europe/Madrid calendar. The window is inclusive.
 * Coverage measures cell-hours within it. A clipped month or season can
 * therefore have full coverage of its selected days and still be partial.
 */
export function fogBars(data, {
  interval="month", season="all", first=data?.first, last=data?.last, metric="frequency",
}={}) {
  if (!Number.isInteger(data?.cells) || data.cells <= 0 ||
      !["hour","day","month","season","clock"].includes(interval) ||
      !["frequency","hours","widespread"].includes(metric)) return [];
  const begin = Math.max(Date.parse(first),Date.parse(data.first));
  const stop = Math.min(Date.parse(last),Date.parse(data.last));
  if (!(begin <= stop)) return [];
  const index = new Map();
  data.utc.forEach((utc,i) => index.set(utc,i));
  const rows = new Map();
  let spring, autumn, year;
  for (let stamp=begin; stamp<=stop; stamp+=DAY) {
    const date = new Date(stamp), month = date.getUTCMonth();
    const part = Math.floor((month+1)%12/3);
    const name = seasons[part];
    if (season !== "all" && season !== name) continue;
    if (year !== date.getUTCFullYear()) {
      year = date.getUTCFullYear();
      spring = lastSunday(year,2);
      autumn = lastSunday(year,9);
    }
    const day = iso(stamp);
    let period;
    if (interval === "clock") {
      // Keep all 24 positions, even if a single spring day lacks 02:00.
      if (!rows.size) for (let h=0;h<24;h++) {
        const key = pad(h)+":00";
        rows.set(key,bucket(key,key,day));
      }
      for (const row of rows.values()) row.end = day;
    } else if (interval === "day") {
      period = bucket(day,day,day);
      rows.set(day,period);
    } else if (interval !== "hour") {
      // December belongs to the winter named for the following January.
      const seasonal = interval === "season";
      const y = seasonal && month === 11 ? year+1 : year;
      const key = seasonal ? y+"-"+name : day.slice(0,7);
      if (!rows.has(key)) {
        const m = seasonal ? part*3-1 : month;
        const clipped = begin > Date.UTC(y,m,1) || stop < Date.UTC(y,m+(seasonal ? 3 : 1),0);
        const label = seasonal ? name[0].toUpperCase()+name.slice(1) : monthNames[m].slice(0,3);
        rows.set(key,bucket(key,label+" "+y,day,clipped));
      }
      period = rows.get(key);
      period.end = day;
    }

    const midnight = (stamp-ORIGIN)/DAY*24;
    const offset = stamp > spring && stamp <= autumn ? 2 : 1;
    const count = stamp === spring ? 23 : stamp === autumn ? 25 : 24;
    for (let n=0;n<count;n++) {
      const hour = stamp === spring && n >= 2 ? n+1 : stamp === autumn && n >= 3 ? n-1 : n;
      const utc = midnight-offset+n, local = midnight+hour;
      const i = index.get(utc);
      if (interval === "hour") {
        const time = pad(hour)+":00";
        const zone = " +"+pad(local-utc)+":00";
        const key = day+" "+time+zone;
        const label = (begin === stop ? "" : day+" ")+time+(stamp === autumn && hour === 2 ? zone : "");
        period = bucket(key,label,day);
        rows.set(key,period);
      } else if (interval === "clock") {
        period = rows.get(pad(hour)+":00");
      }
      // Missing or inconsistent timestamps must never shift the next reading.
      add(period, data.local[i] === local ? data.valid[i] : 0, data.hits[i], data.cells);
    }
  }
  return Array.from(rows.values(), row => finish(row,metric,data.cells));
}