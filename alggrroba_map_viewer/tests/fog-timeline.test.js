import test from "node:test";
import assert from "node:assert/strict";
import { fogBars } from "../src/fog-timeline.js";

const origin = Date.parse("2021-01-01");
const hour = 3600000;
const clock = new Intl.DateTimeFormat("en-GB",{
  timeZone:"Europe/Madrid", hour:"2-digit", hourCycle:"h23",
});

// Generate a full Madrid window independently, using the platform time-zone
// database. UTC hour zero is the first hour supplied by the actual archive.
function history(first, last=first, cells=4) {
  const data = {first,last,cells,utc:[],local:[],valid:[],hits:[]};
  const begin = (Date.parse(first)-origin)/hour, stop = (Date.parse(last)-origin)/hour+24;
  for (let t=Math.max(0,begin-2);t<stop;t++) {
    const madrid = +clock.format(origin+t*hour);
    const local = t+(madrid-t%24+24)%24;
    if (local < begin || local >= stop) continue;
    data.utc.push(t);
    data.local.push(local);
    data.valid.push(cells);
    data.hits.push(0);
  }
  return data;
}

test("frequency weights cells, hours adds hourly fractions, widespread requires complete observations", () => {
  const data = history("2022-06-01");
  data.valid.fill(0);
  data.valid.splice(0,4,4,4,2,1);
  data.hits.splice(0,4,1,0,2,1);
  const [frequency] = fogBars(data,{interval:"day"});
  assert.equal(frequency.value,100*4/11);
  assert.equal(frequency.expectedHours,24);
  assert.equal(frequency.validHours,4);
  assert.equal(frequency.coverage,100*11/(24*4));
  assert.equal(frequency.partial,true);
  const [hours] = fogBars(data,{metric:"hours"});
  assert.equal(hours.value,2.25);
  const [widespread] = fogBars(data,{metric:"widespread"});
  assert.equal(widespread.value,50);
  assert.equal(widespread.validHours,2);
  assert.equal(widespread.coverage,frequency.coverage);
  assert.equal(fogBars(data,{interval:"hour",metric:"widespread"})[2].value,null);
});

test("zero hits, missing support and incomplete geographic coverage are distinct", () => {
  const data = history("2023-02-01","2023-02-03");
  data.valid.fill(0,24,48);
  data.valid.fill(1,48);
  const days = fogBars(data,{interval:"day"});
  assert.deepEqual(days.map(d=>d.value),[0,null,0]);
  assert.deepEqual(days.map(d=>d.coverage),[100,0,25]);
  assert.deepEqual(days.map(d=>d.partial),[false,true,true]);
  assert.deepEqual(fogBars(data,{interval:"day",metric:"hours"}).map(d=>d.value),[0,null,0]);
  assert.deepEqual(fogBars(data,{interval:"day",metric:"widespread"}).map(d=>d.value),[0,null,null]);
});

test("Madrid January 2021 starts at 01:00, with the absent midnight counted against support", () => {
  const data = history("2021-01-01");
  const [day] = fogBars(data,{interval:"day"});
  assert.equal(day.validHours,23);
  assert.equal(day.expectedHours,24);
  assert.equal(day.coverage,100*23/24);
  assert.ok(day.partial);
  const hours = fogBars(data,{interval:"hour"});
  assert.equal(hours.length,24);
  assert.equal(hours[0].value,null);
  assert.equal(hours[1].value,0);
  assert.equal(hours[1].key,"2021-01-01 01:00 +01:00");
});

test("Madrid spring skips 02:00 and autumn counts two distinct 02:00 hours", () => {
  const spring = history("2024-03-31");
  const springHours = fogBars(spring,{interval:"hour"});
  assert.equal(springHours.length,23);
  assert.equal(springHours[2].label,"03:00");
  const springClock = fogBars(spring,{interval:"clock"});
  assert.equal(springClock.length,24);
  assert.equal(springClock[2].expectedHours,0);
  assert.equal(springClock[2].coverage,null);
  assert.equal(springClock[2].value,null);
  const autumn = history("2024-10-27");
  autumn.hits[2] = 4;
  const autumnHours = fogBars(autumn,{interval:"hour"});
  assert.equal(autumnHours.length,25);
  assert.equal(new Set(autumnHours.map(h=>h.key)).size,25);
  assert.deepEqual(autumnHours.slice(2,4).map(h=>h.label),["02:00 +02:00","02:00 +01:00"]);
  assert.deepEqual(autumnHours.slice(2,4).map(h=>h.value),[100,0]);
  const pooled = fogBars(autumn,{interval:"clock"})[2];
  assert.equal(pooled.expectedHours,2);
  assert.equal(pooled.value,50);
  for (const data of [spring,autumn]) {
    const [day] = fogBars(data,{interval:"day"});
    assert.equal(day.expectedHours,data.utc.length);
    assert.equal(day.coverage,100);
    assert.equal(day.partial,false);
  }
});

test("clipped months and meteorological seasons respect leap years and the January winter year", () => {
  const data = history("2023-11-25","2024-03-03");
  const winter = fogBars(data,{interval:"season",season:"winter"});
  assert.equal(winter.length,1);
  assert.deepEqual(winter[0],{key:"2024-winter",label:"Winter 2024",start:"2023-12-01",end:"2024-02-29",
    value:0,expectedHours:91*24,validHours:91*24,coverage:100,partial:false});
  assert.deepEqual(fogBars(data,{interval:"season"}).map(r=>r.partial),[true,false,true]);
  const months = fogBars(data,{first:"2023-12-18",last:"2024-02-13"});
  assert.deepEqual(months.map(m=>m.key),["2023-12","2024-01","2024-02"]);
  assert.deepEqual(months.map(m=>m.expectedHours),[14*24,31*24,13*24]);
  assert.deepEqual(months.map(m=>m.partial),[true,false,true]);
  assert.equal(months[0].start,"2023-12-18");
  assert.equal(months[2].end,"2024-02-13");
  assert.equal(months[2].coverage,100);
});

test("an unselected season or out-of-range dates do not produce artificial zero bars", () => {
  const data = history("2025-06-01","2025-06-30");
  for (const interval of ["month","season","clock","day","hour"]) {
    assert.deepEqual(fogBars(data,{interval,season:"spring"}),[]);
  }
  assert.deepEqual(fogBars(data,{first:"2025-07-01"}),[]);
  assert.deepEqual(fogBars(null),[]);
  const [june] = fogBars(data,{first:"2025-01-01",last:"2025-12-31"});
  assert.equal(june.start,data.first);
  assert.equal(june.end,data.last);
  assert.equal(june.partial,false);
});

test("five years keep all monthly and seasonal positions and both clipped winters", () => {
  const data = history("2021-01-01","2025-12-31",1);
  const months = fogBars(data);
  assert.equal(months.length,60);
  assert.ok(months.slice(1).every(row=>row.coverage===100 && !row.partial));
  assert.equal(months.reduce((sum,row)=>sum+row.validHours,0),1826*24-1);
  const seasons = fogBars(data,{interval:"season"});
  assert.equal(seasons.length,21);
  assert.deepEqual(seasons.filter(row=>row.partial).map(row=>row.key),["2021-winter","2026-winter"]);
  assert.equal(seasons.reduce((sum,row)=>sum+row.expectedHours,0),1826*24);
  const summer = fogBars(data,{interval:"clock",season:"summer"});
  assert.equal(summer.length,24);
  assert.ok(summer.every(row=>row.validHours===92*5 && !row.partial));
});