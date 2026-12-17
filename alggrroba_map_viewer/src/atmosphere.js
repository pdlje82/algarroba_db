import { initialFog, monthNames, weatherPeriods } from "./fog.js";

const heights = [15,50,100,200,300,500];
const air = [2,...heights];
const wind = [10], sky = [0], local = [2];
const field = (title, unit, levels, threshold, description, example) => ({
  title, unit, levels, level:levels[0], threshold, description, example, terrain:levels === local,
});

// Thresholds are starting points for exploration, never calibrated risk limits.
export const atmosphereFields = {
  temp:field("Air temperature", "°C", air, 30,
    "The temperature of the air at the selected height above the model ground.",
    "Compare 2 m and 200 m before sunrise. Warmer air above a cooler layer is a clue to an inversion."),
  humidity:field("Relative humidity", "%", air, 90,
    "How close the air is to saturation at its current temperature. Cooling alone can raise this percentage.",
    "Compare dew point at the same hour to see whether a humid night also brought more water vapour."),
  dew:field("Dew point", "°C", air, 15,
    "The temperature to which air would need to cool to reach saturation. A higher dew point generally means more water vapour.",
    "Compare nearby valleys with similar air temperatures. The one with the higher dew point is closer to saturation."),
  spread:field("Dew-point gap", "°C", air, 2,
    "Air temperature minus dew point. A small gap means a little cooling could bring the air to saturation.",
    "Count hours below 2 °C and compare them with low cloud. Near-saturation alone cannot confirm fog."),
  speed:field("Wind speed", "m/s", wind, 5,
    "Horizontal wind speed at 10 m above model ground, derived from the east and north wind components.",
    "Check the daily cycle to find the windiest hours. Hourly wind does not resolve brief gusts."),
  direction:field("Wind direction", "°", wind, 0,
    "Where wind comes from, measured clockwise from north. Easterly wind is 90° and southerly wind is 180°.",
    "Winds from 350° and 10° average to north. Speeds below 0.5 m/s and cancelling directions have no bearing."),
  low:field("Low cloud cover", "%", sky, 50,
    "The fraction of the sky covered by low clouds. A low cloud deck may still be well above a valley.",
    "Compare low cloud with the dew-point gap and local elevation to look for ridges that could enter cloud."),
  cloud:field("Total cloud cover", "%", sky, 50,
    "The fraction of sky covered by cloud across all heights, including cloud high above the landscape.",
    "Compare with low cloud. A fully overcast sky can occur while the air near the ground is dry."),
  liquid:field("Cloud liquid water", "g/kg", heights, 0.05,
    "Liquid droplets in grams per kilogram of air at the selected height. This differs from water vapour and from rain reaching the ground.",
    "Compare 15 m with 200 m. Droplets at the higher level alone suggest cloud above the surface."),
  solar:field("Solar radiation", "W/m²", sky, 600,
    "Incoming sunlight at the surface, expressed as average power per square metre over the preceding hour.",
    "Compare midday values on clear and cloudy days. Model radiation does not resolve shade from individual trees."),
  localtemp:field("Local air temperature", "°C", local, 30,
    "The viewer blends nearby temperature profiles and adjusts near-surface air temperature to the terrain elevation.",
    "Compare a valley floor with a ridge. In an inversion the colder air can sit lower down."),
  localhumidity:field("Local relative humidity", "%", local, 90,
    "Relative humidity estimated from the air temperature and dew point adjusted to the local terrain.",
    "Compare against regional humidity at 2 m to see how elevation changes the estimate."),
  inversion:field("Temperature inversions", "%", local, 0,
    "The share of hours when temperature rises with height along the part of the vertical profile used at this location.",
    "Use the daily cycle to check whether inversions are more common before dawn. An inversion can trap cool air near the ground."),
  cold:field("Cold-air pooling", "%", local, 0,
    "A terrain index describing how far a site lies below its surroundings. A depression of 150 m or more reaches 100%.",
    "Look for hollows where dense cold air might settle, then check local night temperatures. The index is fixed across all dates."),
  exposure:field("Windward exposure", "%", local, 0,
    "The share of hours with wind blowing onto the slope, reduced where higher ground provides shelter.",
    "Compare opposite sides of a ridge. A sheltered slope can have low exposure even in a windy region."),
  lift:field("Upslope lift", "%", local, 0,
    "The share of hours when wind and slope indicate upward movement of at least 0.2 metres per second.",
    "Compare with local humidity. Rising air can cool towards saturation, but dry air can also rise."),
  vpd:field("Vapour pressure deficit", "kPa", local, 1.5,
    "How far the air is from saturation in kilopascals. Each hour the model multiplies saturation vapour pressure at the local temperature by the fraction of humidity missing from 100%.",
    "Compare hours above 1.5 kPa between a ridge and a valley. Larger deficits indicate greater atmospheric drying demand. Actual plant water loss also depends on soil moisture and plant behaviour."),
};

export const initialAtmosphere = {
  source:"cerra", region:"", mode:"grid", level:2, aggregation:"mean", thresholds:{},
  perspective:"history", history:"month", annual:"month", month:0,
  first:initialFog.first, last:initialFog.last, day:initialFog.first,
};

export const statistics = {mean:"Mean", min:"Minimum", max:"Maximum", above:"Hours above", below:"Hours below"};
export const thresholdMode = aggregation => aggregation === "above" || aggregation === "below";
export const fixedStatistic = key => ["direction","inversion","cold","exposure","lift"].includes(key);
export const thresholdValid = v => Number.isFinite(v) && Math.abs(v) < 10000 && +v.toFixed(6) === v;
export const monthEnd = month => new Date(Date.UTC(+month.slice(0,4),+month.slice(5,7),0)).toISOString().slice(0,10);

function dateWindow(settings, history) {
  const start = history.first || initialAtmosphere.first;
  const end = history.last || initialAtmosphere.last;
  const first = settings.first >= start && settings.first <= end ? settings.first : start;
  const last = settings.last >= first && settings.last <= end ? settings.last : end;
  const day = settings.day >= first && settings.day <= last ? settings.day : first;
  const cursor = new Date(first);
  let monthMask = 0;
  while (cursor <= Date.parse(last) && monthMask !== 4095) {
    monthMask |= 1 << cursor.getUTCMonth();
    cursor.setUTCMonth(cursor.getUTCMonth()+1,1);
  }
  const month = monthMask & (1 << (settings.month-1)) ? settings.month : 0;
  return {...settings, source:"cerra", first, last, day, month, monthMask};
}

function fieldSettings(key, options) {
  const spec = atmosphereFields[key];
  const mode = spec.terrain ? "terrain" : options.mode === "blend" ? "blend" : "grid";
  const level = spec.levels.includes(options.level) ? options.level : spec.level;
  const aggregation = fixedStatistic(key) || !Object.hasOwn(statistics,options.aggregation) ? "mean" : options.aggregation;
  const value = options.thresholds?.[key] ?? options.threshold;
  const threshold = thresholdValid(value) ? value : spec.threshold;
  return {...options, field:key, mode, level, aggregation, threshold};
}

function selectedPeriods(s) {
  const periods = weatherPeriods(s);
  if (s.perspective !== "annual") return periods;
  return periods.filter(frame => frame.mask & s.monthMask).map(frame => {
    const mask = frame.mask & s.monthMask;
    if (mask === frame.mask || s.annual !== "season") return {...frame,mask};
    const months = monthNames.filter((_,i) => mask & (1 << i)).map(m => m.slice(0,3));
    return {...frame,mask,label:frame.label+" · "+months.join(", ")};
  });
}

export function atmosphereFrames(s, info, periods) {
  const history = info?.history;
  if (!history?.ready) return [{fog:true,minZoom:5,maxZoom:s.region ? 13 : 8,
    asset:"fog-empty",captured:s.first,label:"Prepare CERRA history"}];
  const threshold = thresholdMode(s.aggregation) ? String(s.threshold).replace("-","m") : "0";
  const prefix = ["fog-a2",info.scope,history.revision,s.field,s.level,s.mode,s.aggregation,threshold].join("-");
  const dates = s.field === "cold" ? weatherPeriods(s,{fixed:"Terrain · all dates"}) : periods ?? selectedPeriods(s);
  return dates.map(frame => ({
    ...frame, asset:[prefix,frame.periodStart.replaceAll("-",""),frame.periodEnd.replaceAll("-",""),
      frame.mask.toString(16),frame.hourCode].join("-"),
  }));
}

export function atmosphereReading(s) {
  const spec = atmosphereFields[s.field];
  if (s.field === "cold") return "Terrain index";
  if (s.field === "direction") return "Circular mean";
  if (fixedStatistic(s.field)) return s.field === "exposure" ? "Shelter-adjusted share" : "Share of hours";
  return statistics[s.aggregation] + (thresholdMode(s.aggregation) ? " " + s.threshold + " " + spec.unit : "");
}

export function withAtmosphere(layers, status, settings = initialAtmosphere) {
  if (!status) return layers;
  const options = {...initialAtmosphere,...settings};
  const info = status.explorer ?? (!options.region ? status.overview : undefined);
  const job = info?.job;
  const current = job?.kind === "history" && job.scope === info.scope;
  const state = {ready:false,partial:false,busy:current && job.state === "running",error:current ? job.error : "",
    ...info?.history};
  const dates = dateWindow(options,state);
  const periods = state.ready ? selectedPeriods(dates) : [];
  const local = !!options.region;
  return layers.concat(Object.entries(atmosphereFields).map(([key,spec]) => {
    const s = fieldSettings(key,dates);
    const share = thresholdMode(s.aggregation);
    const scale = status.scales?.[share ? "atmshare" : "atm"+key];
    return {
      id:"cerra-"+key, title:spec.title, kind:"event", group:"Water, moisture and climate",
      description:spec.description, note:spec.example, resolution:spec.terrain ? (local ? 30 : 490) : 5500,
      source:spec.terrain ? "Copernicus CERRA · IGN MDT05 terrain" : "Copernicus CERRA · 5.5 km",
      sourceUrl:"https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-" +
        (spec.terrain || s.level >= 15 ? "height-levels" : "single-levels"),
      unit:scale?.unit ?? (share ? "%" : spec.unit), legend:scale?.legend || [],
      atmosphere:{field:key, settings:s, status:state, info},
      frames:atmosphereFrames(s,info,periods),
    };
  }));
}
