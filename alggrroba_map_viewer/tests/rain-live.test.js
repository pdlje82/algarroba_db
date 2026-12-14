import test from "node:test";
import assert from "node:assert/strict";
import { initialClimate, liveRainLayers, changeMonths, areaComparison, areaTrend, seasonalShares } from "../src/rain-live.js";
import { rainfallLayers } from "../src/regional.js";
import { cycles } from "../src/rain-choices.js";

const spec = (first, count = 1) => ({first, count, palette: [[-100, "#82401c"], [0, "#f7f5eb"], [100, "#184280"]]});
const regional = {key: "f".repeat(32), liveRain: true, rainfall: {
  ready:true, revision:"release", periods: {
    monthly:spec("1961-01-01",788), annual:spec("1961-01-01",65),
    trend:spec("2025-01-01"), difference:spec("2025-01-01"), confidence:spec("2025-01-01"),
  }, difference:{months:cycles.annual[1], trendYears:[1961,2025], periodA:[1961,1990],periodB:[1991,2020]},
}};
const manifest = {regional, layers:rainfallLayers(regional, [])};
const source = manifest.layers.find(l => l.id === "eco-rain").frames;
const defaults = initialClimate(manifest);
const layer = (climate, key) => liveRainLayers(manifest, climate).find(l => l.id === "eco-rain-" + key);
const rows = source.map(({captured: date}) => ({date, rain: Number(date.slice(0,4))-1960}));

test("the regional viewer defaults to complete calendar years and two reference periods", () => {
  assert.deepEqual(defaults.trend,[1961,2025]);
  assert.deepEqual(defaults.periodA,[1961,1990]);
  assert.deepEqual(defaults.periodB,[1991,2020]);
  const recent = {...defaults,trend:[2008,2025],dim:true};
  assert.deepEqual(initialClimate(manifest,recent), recent);
  assert.deepEqual(initialClimate(manifest,{...recent,trend:[2019,2025]}), defaults);
  assert.deepEqual(initialClimate(manifest,{...recent,months:[12,12]}), defaults);
  assert.equal(initialClimate({...manifest,regional:{...regional,liveRain:false}}), null);
  assert.equal(liveRainLayers(manifest, null), manifest.layers);
});

test("changes to months, periods and confidence use distinct tile keys valid for the HTTP server", () => {
  const muted = {...defaults,dim:true};
  const frame = layer(muted,"relative").frames[0];
  assert.ok(frame.asset.length <= 96);
  assert.match(frame.asset,/^rg-[a-f0-9]+-rainlive-relativedim-123456789abc-19612025-1961199019912020$/);
  for (const alternate of [defaults, {...muted,trend:[1991,2020]}, {...muted,months:[3,4,5]}]) {
    assert.notEqual(layer(alternate,"relative").frames[0].asset,frame.asset);
  }
  assert.equal(layer(defaults,"relative").legend.at(-1).text,"20");
  assert.equal(layer(defaults,"share").legend.at(-1).text,"10");
  assert.equal(layer(muted,"difference").frames[0].label,"1991–2020 − 1961–1990");
  const winter = changeMonths(source,defaults,[12,1,2]);
  assert.deepEqual(winter.trend,[1962,2026]);
  assert.deepEqual(winter.periodA,[1962,1990]);
  const custom = layer(changeMonths(source,defaults,[12,2]),"custom");
  assert.equal(custom.frames[0].periodStart,"1961-12-01");
  assert.equal(custom.frames.at(-1).periodEnd,"2026-02-28");
});

test("a complete spring can be compared before the annual denominator becomes available", () => {
  const climate = {...changeMonths(source, defaults, [3,4,5]), periodB:[2017,2026]};
  assert.deepEqual(layer(climate,"difference").frames[0].periodB,[2017,2026]);
  assert.deepEqual(layer(climate,"share").frames[0].periodB,[2017,2025]);
  assert.deepEqual(annualComparison(rows), [186,546]);
  function annualComparison(data) { return areaComparison(data,cycles.annual[1],defaults); }
  assert.equal(annualComparison(rows.slice(1))[0],null);
  const recent = areaTrend(rows, {...defaults,trend:[2008,2025]});
  assert.equal(recent.fit.slope * 10,120);
  assert.equal(recent.percent,12000/recent.mean);
});

test("seasonal redistribution partitions calendar years and keeps missing rainfall distinct from zero", () => {
  const varying = rows.map(r => ({ ...r, rain: r.date > "1990-12-31" && r.date.slice(5,7) === "12" ? 100 : r.rain }));
  const shares = seasonalShares(varying, defaults);
  assert.ok(shares[0].delta > 0);
  assert.ok(shares[1].amounts[1] > shares[1].amounts[0]);
  assert.ok(shares[1].delta < 0);
  assert.ok(Math.abs(shares.reduce((sum,r) => sum + r.delta,0)) < 1e-10);
  for (const invalid of [varying.slice(1),rows.map(r => ({...r,rain:0}))]) {
    assert.ok(seasonalShares(invalid, defaults).every(s => s.delta == null));
  }
});
