import test from "node:test";
import assert from "node:assert/strict";
import {pool, track, eventCsv, eventPresets, compareEvents, defaultRules, measures, measureHints} from "../src/rain-event-stats.js";

test("every rainfall measure has help reflecting the active event rules",()=>{
  const hints=measureHints(defaultRules);
  assert.deepEqual(Object.keys(hints).sort(),Object.keys(measures).sort());
  assert.match(hints.heavyShare,/at least 20 mm/);
  assert.match(hints.dryArea,/no day received at least 1 mm/);
  const changed=measureHints({...defaultRules,wet:0.1,minimum:50,separation:3});
  assert.match(changed.frequency,/3 consecutive dry days/);
  assert.match(changed.gapDays,/at least 50 mm/);
  assert.match(changed.longestDry,/less than 0.1 mm/);
  assert.match(changed.wetDays,/at least 0.1 mm/);
  assert.match(changed.heavyShare,/at least 50 mm/);
  assert.match(changed.dryArea,/no wet spell reached 50 mm/);
});

const rows = [
  {year:1961, frequency:0, depth:null, gapCount:0, gapTotal:0, wetTotal:0, heavyTotal:0, total:.5, dryArea:100},
  {year:1962, frequency:1, depth:4, gapCount:0, gapTotal:0, wetTotal:4, heavyTotal:0, total:5, dryArea:0},
  {year:1963, frequency:3, depth:10, gapCount:2, gapTotal:6, wetTotal:30, heavyTotal:20, total:34.5, dryArea:0},
];
test("rainfall windows pool events, intervals and all rainfall with the right denominators",()=>{
  assert.equal(pool(rows,"frequency"),4/3);
  assert.equal(pool(rows,"depth"),8.5);
  assert.equal(pool(rows,"gapDays"),3);
  assert.equal(pool(rows,"heavyShare"),50);
  assert.equal(pool(rows,"dryArea"),100/3);
  assert.equal(pool(rows.slice(0,1),"depth"),null);
  assert.equal(pool(rows.slice(0,2),"gapDays"),null);
  assert.equal(pool(rows.slice(0,1),"heavyShare"),0);
});
test("moving event means honour gaps and retain dry summers",()=>{
  assert.deepEqual(track(rows,"depth",2,null).mean,[null,4,8.5]);
  assert.deepEqual(track([rows[0],rows[2]],"frequency",2,null).mean,[null,null]);
  const incomplete=[rows[0],{...rows[1],partial:true},rows[2]];
  assert.deepEqual(track(incomplete,"frequency",2,null).mean,[null,null,null]);
  assert.match(compareEvents(incomplete,{periodA:[1961,1962],periodB:[1963,1963]}).error,/missing/);
});
test("trend follows the chosen years and uses raw individual years",()=>{
  const data = Array.from({length:36},(_,i)=>({year:1961+i,frequency:i}));
  const output = track(data,"frequency",30,[1962,1971]);
  assert.equal(output.fit.slope,1);
  assert.equal(output.fit.count,10);
  assert.equal(output.fitted[0],null);
  assert.equal(output.fitted[1],1);
  assert.equal(output.fitted[11],null);
  assert.equal(output.mean[29],14.5);
  assert.equal(track(data,"frequency",0,[1961,1969]).fit,null);
});
test("climate normals, most recent 30 complete summers and wettest-period sensitivity",()=>{
  const years=Array.from({length:66},(_,i)=>1961+i);
  const presets=eventPresets(years);
  assert.deepEqual(presets[0].periodA,[1961,1990]);
  assert.deepEqual(presets[0].periodB,[1991,2020]);
  assert.deepEqual(presets[1].periodB,[1997,2026]);
  const result=compareEvents(rows,{periodA:[1961,1961],periodB:[1962,1963]});
  assert.equal(result.without,4);
  assert.equal(result.wettest.year,1963);
  assert.equal(result.items.find(i=>i.key==="depth").delta,null);
  assert.match(compareEvents(rows,{periodA:[1961,1962],periodB:[1962,1963]}).error,/overlap/);
});
test("export keeps both exposures, undefined depth, missing periods and six depth classes",()=>{
  const data={series:{north:{cells:1,coverage:100,rows:[{...rows[0],date:"1961-08-31",partial:false,
    binCount:Array(6).fill(0),binDepth:Array(6).fill(0)}]},south:{cells:1,coverage:96,rows:[{year:1961,partial:true}]}}};
  const [header,north,south] = eventCsv(data,defaultRules).trim().split("\r\n").map(l=>l.split(","));
  assert.equal(north.length,header.length);
  assert.equal(south.length,header.length);
  assert.equal(north[header.indexOf("mm_per_spell")],"");
  assert.equal(north[header.indexOf("spells_100plus")],"0");
  assert.equal(north[header.indexOf("months")],"6|7|8");
  assert.equal(south[header.indexOf("mm_under5")],"");
  assert.equal(south[0],"south");
});
