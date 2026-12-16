import test from "node:test";
import assert from "node:assert/strict";
import { layerYears, timeline } from "../src/timeline.js";
import { layerStatus } from "../src/layer-status.js";

const weather = {
  id:"pti-rain", kind:"weather", title:"Rain", source:"PTI-grid", regionalBase:"pti",
  weatherDays:{first:"2019-12-30",last:"2020-03-03",prefix:"base-pti-1234567890abcdef-rain-",
    days:64, missing:["2020-02-28"]},
  frames:[{captured:"2019-12-30",regionalRevision:"mb-3-abc"}],
};

test("virtual daily maps expose years, leap days and date limits without filling missing dates",()=>{
  assert.deepEqual(layerYears(weather),["2019","2020"]);
  const feb = timeline(weather,{}, {filter:"2", years:["2020"]});
  assert.equal(feb.length,28);
  assert.equal(feb.at(-1).date,"2020-02-29");
  assert.equal(feb.at(-1).frame.asset,weather.weatherDays.prefix+"2020-02-29-1");
  assert.equal(feb.at(-1).frame.regionalRevision,"mb-3-abc");
  assert.deepEqual(timeline(weather,{}, {cadence:"daily",from:"2020-02-28",through:"2020-03-01"})
    .map(e=>e.date),["2020-02-29","2020-03-01"]);
  assert.equal(timeline(weather,{}, {cadence:"daily",years:["2019"]}).length,2);
});

test("weather windows preserve real lengths and blank incomplete observations",()=>{
  const series = timeline(weather,{});
  assert.equal(series[0].frame.days,1);
  assert.equal(series[1].frame.asset,weather.weatherDays.prefix+"2019-12-31-3");
  assert.equal(series.at(-2).status,"weather-gap");
  assert.equal(series.at(-2).frame,null);
  assert.equal(series.at(-1).frame.days,1);
  const {history} = layerStatus(weather,{},{});
  assert.equal(history.from,"2019-12-30");
  assert.equal(history.through,"2020-03-03");
  assert.equal(history.frameCount,64);
});
