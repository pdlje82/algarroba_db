import test from "node:test";
import assert from "node:assert/strict";
import { canProfile, changePartialFog, fogLocations, fogProbes, fogScopeKey, initialFog, fogFrames, withFog,
  publishedFogRange, quantities } from "../src/fog.js";

const frames = (changes, type = "all") => fogFrames({...initialFog,...changes}, "0123456789ab", type);

function partialHistory(months, settings = initialFog) {
  const history = {ready:true,partial:true,months,first:"2021-01-01",
    last:new Date(Date.UTC(2021,months,0)).toISOString().slice(0,10),revision:String(months).padStart(12,"0")};
  const info = {scope:"0123456789abcdef",history};
  return withFog([],settings.region ? {explorer:info} : {overview:info},settings);
}

test("a single published January opens immediately and later revisions append only calculated months", () => {
  const prior = {...initialFog, first:"2025-01-01", perspective:"annual", annual:"season"};
  const january = partialHistory(1,prior);
  for (const layer of january) {
    assert.equal(layer.fog.view.perspective,"history");
    assert.equal(layer.fog.view.last,"2021-01-31");
    assert.equal(layer.frames.length,1);
    assert.equal(layer.frames[0].label,"January 2021");
    assert.match(layer.frames[0].asset,/-20210101-20210131-/);
    assert.equal(publishedFogRange(layer.fog.status),"Jan 2021");
  }
  const longer = partialHistory(14,prior)[0];
  assert.equal( longer.frames.length,14);
  assert.notEqual(longer.frames[0].asset,january[0].frames[0].asset);
  assert.equal(longer.frames.at(-1).periodEnd,"2022-02-28");
  assert.equal(publishedFogRange(longer.fog.status),"Jan 2021 – Feb 2022");
});

test("partial dates stay inside the selected history without changing full-record settings", () => {
  const saved = {...initialFog,region:"roi",perspective:"daily",month:7};
  const narrowed = changePartialFog(saved,{first:"2022-01-01",last:"2022-12-31"}, "frequency");
  assert.equal(partialHistory(14,narrowed)[0].frames.length,2);
  assert.equal(partialHistory(25,narrowed)[0].frames.length,12);
  const daily = changePartialFog(narrowed,{history:"day"},"frequency");
  assert.equal(partialHistory(14,daily)[0].frames.length,59);
  const hourly = changePartialFog(daily,{history:"hour",day:"2025-01-01"},"frequency");
  assert.ok(partialHistory(14,hourly)[0].frames.every(frame => frame.captured === "2022-01-01"));
  const full = withFog([],{explorer:{scope:"0123456789abcdef",history:{ready:true,revision:"0123456789ab"}}},hourly)[0];
  assert.equal(full.fog.view.perspective,"daily");
  assert.equal(full.fog.view.last,"2025-12-31");
  assert.equal(full.frames.length,24);
  assert.equal(partialHistory(1,{...hourly,region:"other"})[0].frames.length,1);
});

test("redrawing the selected region invalidates the weather snapshot, renaming it does not", () => {
  const region = {id:"garden", properties:{name:"Garden"}, geometry:{type:"Polygon",
    coordinates:[[[-2.6,37],[-2.5,37],[-2.5,36.9],[-2.6,37]]]}};
  const settings = {...initialFog,region:region.id};
  const key = fogScopeKey(settings,[region]);
  assert.equal(fogScopeKey(settings,[{...region,properties:{name:"Other"}}]),key);
  assert.notEqual(fogScopeKey({...settings,source:"forecast"},[region]),key);
  assert.notEqual(fogScopeKey(settings,[]),key);
  region.geometry.coordinates[0][1][0] = -2.45;
  assert.notEqual(fogScopeKey(settings,[region]),key);
});

test("locations follow saved probes by id, clearing removed probes and retaining manual clicks", () => {
  const probe = (id,name,lon) => ({id,properties:{name},geometry:{type:"Point",coordinates:[lon,37]}});
  const click = {name:"Garden",lon:-2.6,lat:37};
  const sites = [{probeId:"p"},click];
  const original = probe("p","Garden",-2.6), moved = probe("p","Slope",-2.5);
  assert.equal(fogLocations(sites,fogProbes([original]))[0].lon,-2.6);
  assert.deepEqual(fogLocations(sites,fogProbes([probe("q","Garden",-2.6),moved])),
    [{probeId:"p",name:"Slope",lon:-2.5,lat:37}, click]);
  assert.deepEqual(fogLocations(sites,[]),[null,click]);
});

test("the profile tool requires published historical weather", () => {
  assert.equal(canProfile(undefined), false);
  for (const source of ["cerra","legacy","forecast"]) {
    assert.equal(canProfile({source,status:{ready:false}}),false);
    assert.equal(canProfile({source,status:{ready:true}}),source !== "forecast");
  }
});

test("CERRA region hourly playback is unambiguous through both Madrid time changes", () => {
  const explorer = {scope:"0123456789abcdef",history:{ready:true,revision:"0123456789ab"}};
  const local = day => withFog([], {explorer}, {...initialFog,day,history:"hour",perspective:"history",
    quantity:"adjustment",source:"cerra",region:"garden"})[3].frames;
  assert.equal(local("2024-03-31").length,23);
  const autumn = local("2024-10-27");
  assert.equal(autumn.length,25);
  assert.equal(new Set(autumn.map(f=>f.asset)).size,25);
  assert.equal(new Set(autumn.map(f=>f.label)).size,25);
  assert.ok(autumn.every(f=>f.maxZoom===13 && /^fog-h2-[a-z0-9-]{1,89}$/.test(f.asset)));
  assert.equal(autumn.filter(f=>f.label.includes("02:00 Madrid")).length,2);
  assert.equal(local("2021-01-01").length,23);
});

test("a new forecast region never displays old history and a single model cannot imply agreement", () => {
  const s = {...initialFog,source:"forecast",region:"garden"};
  const status = {ready:true, revision:"0123456789ab"};
  assert.equal(withFog([],status,s)[0].frames[0].asset,"fog-empty");
  const forecast = {revision:"111111111111", ready:true, models:{icon:{available:true},ukmo:{available:false}},
    hours:Array.from({length:48},(_,h)=>({time:new Date(Date.UTC(2025,9,25,h)).toISOString()}))};
  const explorer = {scope:"0123456789abcdef",forecast};
  const series = () => withFog([],{...status,explorer},s)[0].frames;
  assert.equal(series().length,48);
  assert.match(series()[47].asset,/-icon-frequency-47$/);
  forecast.models.ukmo.available = true;
  assert.match(series()[0].asset,/-agreement-frequency-0$/);
  assert.equal(new Set(series().map(f=>f.label)).size,48);
});

test("fog cycles keep overlapping months and hours distinct in tile and comparison keys", () => {
  const months = frames({});
  assert.equal(months.length,12);
  assert.equal(months[0].label,"January");
  assert.match(months[11].asset,/-800-24-/);
  const seasons = frames({annual:"season"});
  assert.equal(seasons.length,4);
  assert.match(seasons[0].asset,/-803-24-/);
  const hours = frames({perspective:"daily",month:7});
  assert.equal(new Set(hours.map(f=>f.asset)).size,24);
  assert.match(hours[23].asset,/-40-23-/);
  assert.equal(hours[23].label,"23:00 UTC · July");
  assert.equal(frames({annual:"custom",first:"2022-05-01",last:"2023-08-20"})[0].periodEnd, "2023-08-20");
});

test("historical dates include leap day and avoid unsupported initial cooling estimates", () => {
  const history = {perspective:"history"};
  assert.equal(frames(history).length,60);
  assert.equal(frames({...history,history:"year"}).length,5);
  const days = frames({...history,history:"day"});
  assert.equal(days.length,1826);
  assert.ok(days.some(f => f.captured === "2024-02-29"));
  assert.equal(days.at(-1).periodEnd,"2025-12-31");
  const hourly = {...history,history:"hour",day:"2021-01-01"};
  assert.equal(frames(hourly).length,23);
  assert.equal(frames(hourly, "radiation").length,24);
  assert.equal(frames({...hourly,quantity:"dominant"}, "radiation").length,23);
  assert.equal(frames({...hourly,quantity:"speed"}).length,24);
});

test("CERRA is the default even when the ERA5 reference is already present", () => {
  const reference = {ready:true,revision:"0123456789ab"};
  const overview = {scope:"0123456789abcdef",history:{ready:true,revision:"111111111111"}};
  assert.equal(initialFog.source, "cerra");
  for (const layer of withFog([],reference,initialFog)) {
    assert.equal(layer.frames[0].asset,"fog-empty");
    assert.equal(layer.fog.status.ready,false);
    assert.match(layer.source,/CERRA/);
  }
  const saved = {...reference,overview};
  for (const layer of withFog([],saved,initialFog)) {
    assert.equal(layer.frames.length,12);
    assert.match(layer.frames[0].asset,/^fog-h2-0123456789abcdef-111111111111-/);
  }
  const roi = {...initialFog,region:"garden"};
  assert.equal(withFog([],saved,roi)[0].frames[0].asset,"fog-empty");
  const other = {scope:"fedcba9876543210",job:{kind:"history",scope:overview.scope,state:"failed",error:"Elsewhere"}};
  assert.equal(withFog([],{...saved,explorer:other},roi)[0].fog.status.error,"");
});

test("the optional ERA5 reference stays available for all four mechanisms", () => {
  assert.deepEqual(withFog([],null,initialFog),[]);
  const legacy = {...initialFog,source:"legacy"};
  assert.equal(withFog([],{ready:false},legacy).filter(l=>!l.frames.length).length,4);
  for (const quantity of Object.keys(quantities)) {
    const layers = withFog([],{ready:true,revision:"0123456789ab"},{...legacy,quantity});
    assert.equal(layers.length,4);
    for(const l of layers) {
      assert.equal(l.frames.length,["cold","immersion"].includes(quantity) ? 1 : 12);
      assert.match(l.frames[0].asset,/^[a-z0-9-]{1,96}$/);
    }
  }
  assert.notEqual(frames({quantity:"immersion"})[0].asset,frames({quantity:"immersion",base:1200})[0].asset);
});
