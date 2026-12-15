import { allTerrain, bearings, north, south } from "./landscape.js";
import { periodRows } from "./history-statistics.js";
import { cycles } from "./rain-choices.js";
import { municipalityLocation, noteLocation } from "./location-labels.js";

export const bandDefaults = [400,900,1300,1700,2000,2700];
export const sides = ["north","south"]; // Keys shared with the existing paired chart contract.
export const sideColors = ["#87ceff","#ffc180"];
export const presets = {
  slopes:"North vs south", elevation:"Elevation", places:"Locations", custom:"Custom", profile:"Elevation profile",
};

export function bandEdges(step, text) {
  if (step === "custom") {
    const values = text.trim().split(/[,\s]+/).map(Number);
    return values.length && values.length <= 39 &&
      values.every((v,i)=>Number.isInteger(v) && v>0 && v<4000 && (!i || v>values[i-1]))
      ? [0,...values,4001] : null;
  }
  if (![100,200,250,500].includes(+step)) return null;
  return [...Array.from({length:4000/+step},(_,i)=>i*+step),4001];
}

export function areasFor(region, notes, fires) {
  const saved = notes.map(n=>({id:"note:"+n.id,...noteLocation(n),geometry:n.geometry}));
  if (!region) return saved;
  return [
    {id:"region",name:"Active study area",municipalities:region.ids},
    ...region.municipalities.map(m=>({id:"municipality:"+m.id, ...municipalityLocation(m), municipalities:[m.id]})),
    ...saved,
    ...fires.filter(f=>f.geometry).map(f=>({id:"fire:"+f.id,group:"Wildfires", geometry:f.geometry,
      name:[f.properties.start || f.properties.visibleFrom,f.properties.name].filter(Boolean).join(" · ")})),
  ];
}

const eq = (a,b) => a.length===b.length && a.every(x=>b.includes(x));
export function directionLabel(dirs) {
  if (eq(dirs,allTerrain.directions)) return "All aspects";
  if (eq(dirs,north)) return "North";
  if (eq(dirs,south)) return "South";
  return dirs.map(i=>bearings[i]).join("/");
}

export function presetConfig(mode, selected, filter, areas) {
  const valid = areas.find(a=>a.id===selected);
  const a = valid?.id ?? "region";
  const b = mode==="places" ? areas.find(item=>item.id!==a && item.id!=="region")?.id || "region" : a;
  const terrain = { ...filter };
  const lower = Math.max(0,filter.minElevation), upper = filter.maxElevation;
  const defaults = lower===0 && upper===4000;
  const mid = lower < 900 && upper >= 900 ? 900 : Math.ceil((lower+upper)/2);
  const filters = mode==="slopes" ? [{...terrain,directions:north},{...terrain,directions:south}]
    : mode==="elevation" ? [{...terrain,minElevation:defaults?400:lower,maxElevation:mid-1},
      {...terrain,minElevation:mid,maxElevation:defaults?1299:upper}]
    : mode==="custom" ? [{...terrain,directions:north},{...terrain,directions:south}]
    : [terrain,terrain];
  return {mode, match:false, profile:mode==="profile", step:"custom", boundaries:bandDefaults.join(", "),
    groups:filters.map((t,i)=>({area:i?b:a,terrain:t})), linked:mode!=="custom"};
}

export function resolveComparison(config, areas) {
  if (!config) return null;
  const {mode,match,profile,step,boundaries} = config;
  const bands = profile ? bandEdges(step,boundaries) : undefined;
  if (profile && !bands) return {error:"Enter up to 39 ascending whole metres between 1 and 3,999. Separate them with commas."};
  const groups = [], labels = {}, descriptions = {}, locations = {}, filters = {};
  const pair = mode!=="profile";
  for (const [i,group] of config.groups.slice(0,pair?2:1).entries()) {
    const key = sides[i], id = i ? "B" : "A";
    const place = areas.find(item=>item.id===group.area);
    if (!place) return {error:"Choose an available location for group "+id+"."};
    const t = {...group.terrain};
    for (const [axis,limit] of [["Elevation",4000],["Slope",90]]) {
      const min="min"+axis,max="max"+axis;
      if ([t[min],t[max]].some(v=>v==="" || !Number.isInteger(+v)) || +t[min]<0 || +t[max]>limit || +t[min]>+t[max])
        return {error:"Check the "+axis.toLowerCase()+" range for group "+id+" (0–"+limit+")."};
      t[min]=+t[min]; t[max]=+t[max];
    }
    if (!t.directions.length) return {error:"Choose a direction for group "+id+"."};
    if (place.geometry?.type==="Point" && (profile || match || mode==="slopes" || mode==="elevation"))
      return {error:"A point represents only one terrain cell. Choose an area or use Locations to compare probes."};
    const altitude=t.minElevation+"–"+t.maxElevation+" m", aspect=directionLabel(t.directions);
    const title = mode==="elevation" ? altitude : mode==="slopes" ? aspect
      : mode==="custom" ? "Custom "+id+" · "+(place.short ?? place.name) : place.short ?? place.name;
    labels[key] = (pair ? id+" · " : "") + title;
    const slope = t.minSlope+"–"+t.maxSlope+"°";
    locations[key] = place;
    filters[key] = [aspect!=="All aspects" && aspect, (t.minElevation || t.maxElevation!==4000) && altitude,
      (t.minSlope || t.maxSlope!==90) && slope].filter(Boolean).join(" · ");
    descriptions[key] = [place.label ?? place.name,aspect,altitude,slope].join(" · ");
    groups.push({municipalities:place.municipalities ?? areas[0].municipalities,
      ...(place.geometry && {geometry:place.geometry}),terrain:t});
  }
  if (pair && JSON.stringify(groups[0])===JSON.stringify(groups[1]))
    return {error:"The two groups are identical. Change a location or terrain filter."};
  if ((match || profile) && pair && Math.max(...groups.map(g=>g.terrain.minElevation))>Math.min(...groups.map(g=>g.terrain.maxElevation)))
    return {error:"Paired profiles and matching require overlapping elevations. Widen the ranges or compare histories without matching."};
  return {request:{groups,matchElevation:!!(match && pair),...(profile && {bands})}, labels, descriptions, locations, filters, pair};
}

// Use the same complete-month rules as the history chart. Only years with
// evidence on both sides contribute to a paired mean within an elevation band.
export function profilePeriods(profile,kind,cycle,estimated=false) {
  const field = kind==="rain" ? "rain" : kind==="dry" ? "days" : estimated ? "includingEstimates" : "ndvi";
  return profile.map(band=>{
    const values = {};
    for (const k of sides) {
      const group = band.comparison[k];
      if (!group) continue;
      const periods = kind==="dry" ? group.series :
        periodRows(group.series,[field],cycles[cycle][1],kind==="rain"?"sum":"mean");
      values[k] = new Map(periods.filter(r=>Number.isFinite(r[field])).map(r=>[r.year,r[field]]));
    }
    return {...band,values};
  });
}

export function summariseBands(bands,from,to,paired) {
  const keys=paired ? sides : ["north"];
  return bands.map(b=>{
    const years=[...(b.values.north?.keys() ?? [])].filter(y=>y>=from && y<=to && keys.every(k=>b.values[k]?.has(y)));
    const means=keys.map(k=>years.length ? years.reduce((sum,y)=>sum+b.values[k].get(y),0)/years.length : null);
    return {...b, years,means,diff:paired && years.length ? means[1]-means[0] : null};
  });
}

// A missing month on either side keeps its place on the time axis, but
// cannot contribute to a trend, annual mean or total on just one side.
export function pairedMonths(comparison, field) {
  if (!comparison) return [];
  const rows = new Map();
  for (const k of sides) {
    for (const item of comparison[k].series) {
      const month = item.date.slice(0,7);
      if (!rows.has(month)) rows.set(month,{date:month+"-01"});
      rows.get(month)[k]=item[field];
    }
  }
  const result=[];
  const months=[...rows.keys()].sort();
  if (!months.length) return result;
  const d=new Date(months[0]+"-01T00:00:00Z");
  while (d.toISOString().slice(0,7)<=months.at(-1)) {
    const date=d.toISOString().slice(0,10);
    const row=rows.get(date.slice(0,7));
    result.push(sides.every(k=>Number.isFinite(row?.[k])) ? row : {date,north:null,south:null});
    d.setUTCMonth(d.getUTCMonth()+1);
  }
  return result;
}

// Describe the spatial gradient over the displayed bands. Equal band weights
// prevent a broad lowland from dominating. Exclude years absent from any band.
export function elevationGradient(rows, paired) {
  const bands=rows.filter(b=>b.years.length);
  if (bands.length<3) return null;
  const years=bands[0].years.filter(y=>bands.every(b=>b.years.includes(y)));
  if (!years.length) return null;
  const slopes=[];
  for (const k of paired?sides:["north"]) {
    const x=bands.map(b=>b.comparison[k].terrain.elevation);
    if (!x.every(Number.isFinite) || Math.max(...x)-Math.min(...x)<100) return null;
    const mean=x.reduce((s,v)=>s+v,0)/x.length;
    const y=bands.map(b=>years.reduce((s,t)=>s+b.values[k].get(t),0)/years.length);
    const numerator=x.reduce((s,v,i)=>s+(v-mean)*y[i],0);
    const denominator=x.reduce((s,v)=>s+(v-mean)**2,0);
    slopes.push(100*numerator/denominator);
  }
  return {slopes,years,count:bands.length};
}

export function csvText(value) {
  return '"'+String(value ?? "").replaceAll('"','""')+'"';
}

export function downloadCsv(name, contents) {
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([contents],{type:"text/csv;charset=utf-8"}));
  link.download=name+".csv";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
