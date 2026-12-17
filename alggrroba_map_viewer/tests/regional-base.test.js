import test from "node:test";
import assert from "node:assert/strict";
import { entryTitle, frameDescription, layerYears, timeline, weatherReading } from "../src/timeline.js";
import { pixelFrame } from "../src/probe-values.js";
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

test("the weather timeline, saved probes and pixel inspector use the same period and statistic",()=>{
  const fields = [["rain","rainfall total","total"],["tmin","minimum temperature","low"],["tmax","maximum temperature","high"]];
  for (const [provider,product] of [["pti","pti"],["era5-land","era5"]]) {
    for (const [field,measure,caption] of fields) {
      const id = provider + "-" + field;
      const prefix = "base-" + product + "-1234567890abcdef-" + field + "-";
      const layer = {...weather,id,regionalBase:product,weatherDays:{...weather.weatherDays,prefix}};
      const [edge,slot,long] = timeline(layer,{});
      const daily = timeline(layer,{}, {cadence:"daily",from:slot.date})[0];
      assert.equal(entryTitle(slot,layer),"31 Dec 2019 to 2 Jan 2020");
      assert.equal(frameDescription(slot,layer),"3-day " + measure);
      assert.equal(slot.frame.label,"2019-12-31 to 2020-01-02");
      assert.deepEqual(weatherReading(layer,slot.frame),{
        date:"31 Dec 2019 to 2 Jan 2020", measure:"3-day "+measure, caption:"3-day "+caption,
        description:"31 Dec 2019 to 2 Jan 2020 · 3-day "+measure,
      });
      assert.equal(weatherReading(layer,long.frame).caption,"4-day "+caption);
      assert.equal(weatherReading(layer,edge.frame).caption,"Daily "+caption);
      assert.equal(entryTitle(daily,layer),"2 Jan 2020");
      assert.equal(frameDescription(daily,layer),"Daily "+measure);
      assert.equal(weatherReading(layer,daily.frame).description,"2 Jan 2020 · Daily "+measure);
      // The dates can end on the same day. Preserve distinct numerical requests.
      assert.equal(pixelFrame("andarax",{layer,frame:slot.frame}).asset,prefix+"2019-12-31-3");
      assert.equal(pixelFrame("andarax",{layer,frame:daily.frame}).asset,prefix+"2020-01-02-1");
    }
  }
});

test("a missing weather window keeps its dates and never claims a measurement",()=>{
  const gap = timeline(weather,{}).at(-2);
  assert.equal(entryTitle(gap,weather),"28 Feb 2020 to 2 Mar 2020");
  assert.match(frameDescription(gap,weather),/unavailable/);
  assert.equal(weatherReading(weather,gap.frame),null);
  assert.equal(weatherReading({id:"eco-rain"},{captured:"2020-02-01"}),null);
});
