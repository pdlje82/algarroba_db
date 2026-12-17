import test from "node:test";
import assert from "node:assert/strict";
import {
  chartDomain, chartRows, ecologySupport, checkDates, connected, dateWindow, defaultTerrain, frameIndex, hourlyWindow,
  profileRequest, profileSite, terrainSelection,
} from "../src/atmosphere-profile-utils.js";

const saved = {
  regions:[{id:"r",properties:{name:"Garden"},geometry:{type:"Polygon"}}],
  probes:[{probeId:"p",name:"Garden",lon:-2.1,lat:36.7}],
  municipalities:[{id:"m",name:"Garden"}],
};
const controls = {asset:"sample",region:"",view:"series",first:"2022-01-01",last:"2022-01-31",
  interval:"hour",threshold:"0.007",operator:"above"};

test("profile sites keep matching names distinct and use the latest probe coordinates", () => {
  assert.deepEqual(profileSite(null,0,saved).site,{all:true});
  assert.equal(profileSite(null,1,saved),null);
  const a = profileSite({probeId:"p",lon:-1,lat:32},0,saved);
  const b = profileSite({roiId:"r"},1,saved);
  const c = profileSite({municipality:"m"},1,saved);
  assert.deepEqual(a.site,{lon:-2.1,lat:36.7});
  assert.deepEqual(b.site,{roiId:"r"});
  assert.deepEqual(c.site,{municipality:"m"});
  assert.equal(new Set([a.label,b.label,c.label]).size,3);
  assert.ok(profileSite({roiId:"deleted"},1,saved).error);
  assert.ok(profileSite({municipality:"disabled"},1,saved).error);
});

test("terrain filters only apply to areas and never leak into point observations", () => {
  const form = {...defaultTerrain,aspect:"S",minElevation:"800",maxSlope:"31"};
  const a = profileRequest(profileSite(null,0,saved),form,controls);
  assert.equal(a.body.threshold,.007);
  assert.deepEqual(a.body.filters,{...defaultTerrain,aspect:"S",minElevation:800,maxSlope:31});
  const b = profileRequest(profileSite({lon:-2,lat:37},1,saved),form,controls);
  assert.deepEqual(b.body.filters,defaultTerrain);
  assert.ok(terrainSelection({...form,minSlope:40}).error);
  assert.ok(terrainSelection({...form,minElevation:""}).error);
  assert.ok(profileRequest(profileSite(null,0,saved),form,{...controls,threshold:""}).error);
});

test("ecology accepts only unfiltered regions and points and always requests monthly pairs", () => {
  const roi = profileSite({roiId:"r"},1,saved);
  const ec = {...controls,view:"ecology"};
  assert.ok(profileRequest(profileSite(null,0,saved),defaultTerrain,ec).error);
  assert.ok(profileRequest(roi,{...defaultTerrain,aspect:"N"},ec).error);
  const request = profileRequest(roi,{...defaultTerrain,minElevation:"0"},ec);
  assert.equal(request.body.interval,"month");
  assert.deepEqual(request.body.site,{roiId:"r"});
  assert.equal(request.body.geometry,undefined);
});

test("hourly selection covers at most 31 inclusive days within the published dates", () => {
  const bounds = dateWindow({first:"2021-01-01",last:"2025-12-31"}, {first:"2024-01-01",last:"2024-02-29"});
  assert.deepEqual(hourlyWindow(bounds,"2024-02-20"), {first:"2024-01-30",last:"2024-02-29"});
  assert.equal(checkDates({...hourlyWindow(bounds),interval:"hour"},bounds),undefined);
  assert.ok(checkDates({...bounds,interval:"hour"},bounds));
  assert.ok(checkDates({...bounds,interval:"day",first:""},bounds));
  assert.equal(checkDates({...bounds,interval:"day"},bounds),undefined);
});

test("compare distinct Madrid autumn clock hours and leave unavailable dates blank", () => {
  const a = "2024-10-27 02:00 +02:00", b = "2024-10-27 02:00 +01:00";
  const rows = chartRows([{data:{series:[{date:b,mean:11}]}},{data:{series:[{date:a,mean:12}]}}],"series");
  assert.deepEqual(rows.map(row=>row.key),[a,b]);
  assert.equal(rows[1].time-rows[0].time,3600000);
  assert.equal(frameIndex(rows,"hour","2024-10-27",{hourCode:27}),0);
  assert.equal(frameIndex(rows,"hour","2024-10-27",{hourCode:28}),1);
  assert.equal(rows[0].values[0].mean,undefined);
  assert.equal(rows[1].values[1].mean,undefined);
});

test("profile alignment preserves liquid zeros, blank levels and monthly ecology", () => {
  const samples = [{data:{vertical:[{height:50,liquid:0},{height:2,liquid:null}],
    series:[{date:"2021-06",mean:20}],ecology:[{date:"2021-06-01",ndvi:.3,ndmi:null,rain:0}]}},{}];
  const levels = chartRows(samples,"vertical");
  assert.deepEqual(levels.map(row=>row.key),[2,50]);
  assert.equal(levels[1].values[0].liquid,0);
  assert.equal(levels[0].values[0].liquid,null);
  assert.deepEqual(chartDomain(levels,"liquid"),[0,.08]);
  const months = chartRows(samples,"ecology");
  assert.equal(months.length,1);
  assert.equal(months[0].values[0].mean,20);
  assert.equal(months[0].values[0].rain,0);
  assert.equal(months[0].values[0].ndmi,null);
});

test("ecology pairs full months with usable readings and retains partial ROI coverage", () => {
  const rows = chartRows([{data:{
    series:["2021-05","2021-06","2021-07"].map(date => ({date,mean:2})),
    ecology:[{date:"2021-06",ndmi:null,ndvi:.1,rain:0,coverage:{rain:85}},
             {date:"2021-07",ndmi:.12,ndvi:.3,rain:null,coverage:{ndmi:47}}],
  }}],"ecology");
  assert.deepEqual(ecologySupport(rows,0,"ndmi","mean"),{months:2,paired:1});
  assert.deepEqual(ecologySupport(rows,0,"rain","mean"),{months:2,paired:1});
  assert.deepEqual(ecologySupport(rows,0,"ndvi","mean"),{months:2,paired:2});
  assert.deepEqual(ecologySupport(rows,1,"ndvi","mean"),{months:0,paired:0});
  assert.equal(rows[1].values[0].coverage.rain,85);
  assert.equal(rows[2].values[0].coverage.ndmi,47);
});

test("chart segments break across unsupported dates and the north bearing", () => {
  assert.equal(connected({time:0,value:359},{time:3600000,value:1},"hour",true),false);
  assert.equal(connected({time:0,value:2},{time:3600000,value:1},"hour"),true);
  assert.equal(connected({time:0,value:2},{time:7200000,value:1},"hour"),false);
  assert.equal(connected({time:0,value:null},{time:3600000,value:1},"hour"),false);
});
