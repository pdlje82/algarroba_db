import test from "node:test";
import assert from "node:assert/strict";
import {
  atmosphereFields, atmosphereReading, initialAtmosphere, monthEnd, thresholdValid, withAtmosphere,
} from "../src/atmosphere.js";

const scope = "0123456789abcdef";
const revision = "0123456789ab";
const history = {ready:true,partial:true,revision,first:"2021-01-01",last:"2021-02-28",months:2};
const overview = {scope,history};
const full = {scope,history:{ready:true,revision,partial:false}};
const layer = (field,settings={},info=overview) =>
  withAtmosphere([],{overview,explorer:info},settings).find(item=>item.id==="cerra-"+field);

test("CERRA atmospheric layers expose independent profiles and reuse the published history",()=>{
  const existing = [{id:"fog-all"}];
  const items = withAtmosphere(existing,{overview},initialAtmosphere);
  assert.equal(items[0],existing[0]);
  assert.equal(items.length,18);
  for (const item of items.slice(1)) {
    const {field,settings,status,info} = item.atmosphere;
    assert.equal(item.id,"cerra-"+field);
    assert.equal(item.fog,undefined);
    assert.equal(settings.field,field);
    assert.equal(settings.source,"cerra");
    assert.equal(item.unit,atmosphereFields[field].unit);
    assert.equal(status.partial,true);
    assert.equal(info.scope,scope);
    assert.equal(settings.first,history.first);
    assert.equal(settings.last,history.last);
    assert.equal(item.frames.length,field==="cold"?1:2);
    assert.ok(item.frames.every(frame=>frame.fog && frame.asset.startsWith("fog-a2-"+scope+"-"+revision+"-"+field+"-")));
    assert.equal(item.frames.at(-1).periodEnd,history.last);
  }
  assert.equal(layer("temp").frames[0].asset,"fog-a2-"+scope+"-"+revision+"-temp-2-grid-mean-0-20210101-20210131-fff-24");
  assert.equal(layer("temp",{},full).frames.length,60);
});

test("An unavailable region or missing CERRA history never borrows a different area or ERA5",()=>{
  for (const [data,settings] of [
    [{overview,ready:true},{region:"missing"}],
    [{overview,explorer:{scope,history:{ready:false}},ready:true},{}],
    [{ready:true,revision:"legacy"},{}],
  ]) {
    const [item] = withAtmosphere([],data,settings);
    assert.equal(item.atmosphere.status.ready,false);
    assert.equal(item.frames.length,1);
    assert.equal(item.frames[0].asset,"fog-empty");
  }
  const region = {...overview,scope:"abcd0123456789ef"};
  const item = layer("vpd",{region:"roi"},region);
  assert.equal(item.resolution,30);
  assert.equal(item.frames[0].maxZoom,13);
  assert.ok(item.frames[0].asset.includes(region.scope));
  assert.equal(layer("temp",{region:"roi"},region).resolution,5500);
});

test("Only compatible height, spatial method and statistic combinations are encoded",()=>{
  const high = {level:200,mode:"blend",aggregation:"max"};
  for (const key of ["temp","humidity","dew","spread","liquid"])
    assert.ok(layer(key,high).frames[0].asset.includes("-200-blend-max-0-"));
  assert.equal(layer("liquid",{level:2}).atmosphere.settings.level,15);
  assert.equal(layer("speed",high).atmosphere.settings.level,10);
  assert.equal(layer("solar",high).atmosphere.settings.level,0);
  assert.ok(layer("localtemp",high).frames[0].asset.includes("-2-terrain-max-0-"));
  for (const key of ["cold","inversion","lift","exposure","direction"])
    assert.equal(layer(key,high).atmosphere.settings.aggregation,"mean");
  assert.equal(atmosphereReading(layer("direction",high).atmosphere.settings),"Circular mean");
});

test("Thresholds retain sign and decimals, use the percentage scale and stay scoped to the field",()=>{
  const scales = {atmshare:{unit:"%",legend:[{text:"100",color:"#fff"}]},atmtemp:{unit:"°C",legend:[]}};
  const settings = {aggregation:"below",thresholds:{temp:-3.5}};
  const [temp,humidity] = withAtmosphere([],{overview,scales},settings);
  assert.ok(temp.frames[0].asset.includes("-below-m3.5-"));
  assert.equal(temp.legend,scales.atmshare.legend);
  assert.equal(temp.unit,"%");
  assert.equal(atmosphereReading(temp.atmosphere.settings),"Hours below -3.5 °C");
  assert.equal(humidity.atmosphere.settings.threshold,90);
  assert.equal(layer("vpd",{aggregation:"above"}).atmosphere.settings.threshold,1.5);
  assert.equal(layer("temp",{...settings,thresholds:{temp:10000}}).atmosphere.settings.threshold,30);
  assert.equal(thresholdValid(-9999.999999),true);
  assert.equal(thresholdValid(1e-7),false);
  assert.equal(thresholdValid(Infinity),false);
});

test("Incomplete years offer only published months, including partial seasons",()=>{
  const settings = {perspective:"annual"};
  assert.deepEqual(layer("temp",settings).frames.map(f=>f.label),["January","February"]);
  const winter = layer("humidity",{...settings,annual:"season"}).frames;
  assert.equal(winter.length,1);
  assert.equal(winter[0].mask,3);
  assert.ok(winter[0].label.includes("Jan, Feb"));
  assert.deepEqual(layer("humidity",{...settings,annual:"period"}).frames.map(f=>f.mask),[3]);
  const daily = layer("temp",{perspective:"daily",month:8});
  assert.equal(daily.atmosphere.settings.month,0);
  assert.equal(daily.frames.length,24);
  assert.equal(layer("temp",{perspective:"daily",month:2}).frames[3].mask,2);
  assert.equal(layer("temp",{first:"2021-02-01",history:"day"}).frames.length,28);
  assert.equal(monthEnd("2024-02"),"2024-02-29");
});

test("Madrid daylight saving changes use distinct physical hours and exclude the missing first hour",()=>{
  const hours = day => layer("temp",{history:"hour",day},full).frames;
  assert.equal(hours("2021-01-01").length,23);
  assert.equal(hours("2024-03-31").length,23);
  const autumn = hours("2024-10-27");
  assert.equal(autumn.length,25);
  assert.equal(new Set(autumn.map(f=>f.asset)).size,25);
  assert.equal(autumn.filter(f=>f.hour===2).length,2);
  assert.ok(autumn[2].label.includes("00:00 UTC"));
  assert.ok(autumn[3].label.includes("01:00 UTC"));
});
