export const fogTypes = {
  all: ["All fog types", "Where could fog form? An hour counts once when any of the three mechanisms fits. Look for pockets in valleys, coastal corridors and mountain slopes."],
  radiation: ["Radiation fog", "On clear, quiet nights the ground loses heat. Air above it cools towards its dew point. Look for cold air collecting in valleys just before sunrise."],
  advection: ["Advection fog", "Wind can carry moist air over a cooler surface. Look for moving, cooling air under low cloud. Local cooling is only a clue to transport, especially inland."],
  orographic: ["Orographic fog", "Moist air cools as the wind pushes it up a slope. If it reaches saturation, cloud can touch the hillside. Compare opposite sides of a ridge."],
};
export const quantities = {
  agreement: ["Forecast agreement", "Bright mint means both models favour fog in this cell. Gold means ICON alone and violet means the UK model alone. Muted colours mean the other model has no usable data. Dark blue means neither, grey means one available and unfavourable. Blank cells have no estimate."],
  adjustment: ["Elevation adjustment", "How many degrees the local terrain adds to or subtracts from the blended near-surface air temperature. A positive correction higher up can indicate an inversion."],
  support: ["Atmospheric support", "Share of usable hours with the terrain height covered by the weather profile. Lower values mean more extrapolation above the top level or below model ground. This measures vertical support, not fog probability."],
  inversion: ["Temperature inversion", "Share of hours with air warming uphill along the profile segment used here. An inversion can trap cool air below warmer air. It does not by itself establish fog."],
  liquid: ["Cloud liquid water", "Cloud droplets in grams per kilogram of air at the closest available level within 100 m of the site. Blank where there is no nearby level. This does not measure water reaching leaves or soil."],
  frequency: ["Frequency", "The share of hours with favourable conditions among hours with usable inputs. A value of 5% means five hours in every hundred. On an hourly map each cell is either favourable or unfavourable."],
  duration: ["Episode duration", "Mean length of consecutive favourable hours. Each selected time window cuts off episodes at its edges. A blank cell has no measurable episode."],
  dominant: ["Dominant mechanism", "Which mechanism accounts for the most favourable hours? This always compares all three. Each overlapping hour goes to upslope flow first, then moving air, then night cooling."],
  humidity: ["Relative humidity", "How close the air is to saturation at its temperature. At 100% the air is saturated. Fog also needs tiny droplets near the ground."],
  spread: ["Dew-point gap", "Air temperature minus dew point. A small gap means a little cooling could bring the air to saturation."],
  speed: ["Wind speed", "Average speed 10 metres above ground. Light winds can let cold air collect, while stronger winds can carry moisture uphill."],
  direction: ["Wind direction", "The most common incoming direction in eight compass sectors, or the actual bearing for one hour. North is 0°, east 90°, south 180° and west 270°. Calm hours are excluded."],
  cloud: ["Low cloud cover", "Average share of the sky covered by low cloud. The cloud may still be well above the ground."],
  cold: ["Cold-air pooling", "A terrain index. Valleys below their surroundings can collect dense, cold air. A hollow 150 metres or more below the local mean scores 100%."],
  exposure: ["Windward exposure", "How often wind blows onto this slope, discounted for shelter from nearby higher terrain. Compare the wind and the opposite hillside."],
  lift: ["Upslope lift", "Share of hours when wind and slope suggest at least 0.2 metres per second of upward motion. Dry air can rise without forming fog."],
  immersion: ["Cloud immersion", "Imagine a level cloud bank between the two heights. Highlighted ground lies within that band. Adjust its base to see which ridges emerge. This is a scenario, independent of weather."],
};
export const initialFog = { source:"cerra", region:"", threshold:25, model:"agreement", perspective:"annual", annual:"month", history:"month", quantity:"frequency",
  first:"2021-01-01", last:"2025-12-31", day:"2025-07-01", month:0, base:900, top:1500 };

// A redraw preserves the note id. The old terrain and weather no longer
// describe this polygon, even while the viewer is checking the new scope.
export function fogScopeKey({source, region}, regions) {
  const geometry = region && regions.find(item => item.id === region)?.geometry;
  return JSON.stringify([source, region, geometry]);
}

export function fogProbes(notes) {
  return notes.filter(note => note.geometry.type === "Point").map(note => ({
    probeId:note.id, name:note.properties.name, lon:note.geometry.coordinates[0], lat:note.geometry.coordinates[1],
  }));
}

export function fogLocations(sites, probes) {
  return sites.map(site => site?.probeId ? probes.find(p => p.probeId === site.probeId) ?? null : site);
}

export function canProfile(fog) {
  return !!fog?.status.ready && fog.source !== "forecast";
}

export const monthNames = "January February March April May June July August September October November December".split(" ");
const seasons = [["Winter", [12,1,2]], ["Spring", [3,4,5]], ["Summer", [6,7,8]], ["Autumn", [9,10,11]]];
const iso = d => new Date(d).toISOString().slice(0,10);
const hourText = h => String(h).padStart(2, "0") + ":00";
export const hourly = s => s.perspective === "daily" || (s.perspective === "history" && s.history === "hour");
export const staticFog = s => ["immersion", "cold"].includes(s.quantity);
export const fogRange = s => s.first.slice(0,4) + (s.first.slice(0,4) === s.last.slice(0,4) ? "" : "–" + s.last.slice(0,4));

// Keep partial date choices separate from the full historical and ERA5
// controls. In particular, never persist the moving end as a user filter.
export function fogHistoryView(settings, status) {
  if (settings.source !== "cerra" || !status?.ready || !status.partial) {
    return hourly(settings) && settings.quantity === "duration" ? {...settings,quantity:"frequency"} : settings;
  }
  const saved = settings.partialDates?.region === settings.region ? settings.partialDates : {};
  const first = saved.first >= status.first && saved.first <= status.last ? saved.first : status.first;
  const last = saved.last >= first && saved.last <= status.last ? saved.last : status.last;
  const day = saved.day >= first && saved.day <= last ? saved.day : first;
  const history = ["day","hour"].includes(saved.history) ? saved.history : "month";
  const quantity = history === "hour" && settings.quantity === "duration" ? "frequency" : settings.quantity;
  return {...settings, first, last, day, quantity, perspective:"history", history};
}

export function changePartialFog(settings, values, quantity) {
  const partialDates = settings.partialDates?.region === settings.region
    ? {...settings.partialDates} : {region:settings.region};
  const next = {...settings, partialDates};
  for (const [key,value] of Object.entries(values)) {
    if (["first","last","day","history"].includes(key)) partialDates[key] = value;
    else next[key] = value;
  }
  next.quantity = quantity;
  return next;
}

export function publishedFogRange(status) {
  const label = date => monthNames[Number(date.slice(5,7))-1].slice(0,3) + " " + date.slice(0,4);
  return status.partial ? [...new Set([label(status.first), label(status.last)])].join(" – ") : "2021–2025";
}

// Shared by the atmospheric layers and fog. A clock hour describes a daily
// cycle, while an individual Madrid hour also needs its unique UTC index.
export function weatherPeriods(s, {local=true, fixed="", needsPrevious=false} = {}) {
  const {first, last} = s;
  const frame = (label, a=first, b=last, mask=4095, hour=24, tick=label, hourCode=hour) => ({
    captured:b, label, tick, minZoom:5, maxZoom:local && s.region ? 13 : 8, fog:true, hour, mask, hourCode,
    periodStart:a, periodEnd:b, composite:s.perspective !== "history" || !!fixed,
  });
  if (fixed) return [frame(fixed)];
  const hours = Array.from({length:24}, (_, h) => h);
  if (s.perspective === "daily") return hours.map(h => frame(hourText(h) + (local ? " Madrid · " : " UTC · ") +
    (monthNames[s.month - 1] || "All months"), first, last, s.month ? 1 << (s.month - 1) : 4095, h, hourText(h)));
  if (s.perspective === "annual") {
    if (s.annual === "season") return seasons.map(([name, months]) => frame(name, first, last,
      months.reduce((v, m) => v | (1 << (m - 1)), 0)));
    if (s.annual === "month") return monthNames.map((name,i) => frame(name, first, last, 1 << i, 24, name.slice(0,3)));
    return [frame(s.annual === "year" ? "All months · " + fogRange(s) : first + " – " + last)];
  }
  if (s.history === "hour") {
    const day = [first, s.day, last].sort()[1];
    if (local) {
      // Walk the UTC clock. Spring days have 23 steps, autumn days have 25.
      const frames = [];
      for (let h=-2;h<24;h++) {
        const dt = new Date(Date.parse(day)+h*3600000);
        const stamp = madrid(dt);
        if (!stamp.startsWith(day) || dt.getUTCFullYear()<2021) continue;
        frames.push(frame(stamp+" Madrid · "+dt.toISOString().slice(11,16)+" UTC",
          day,day,4095,+stamp.slice(11,13),stamp.slice(11),27+h));
      }
      return frames;
    }
    return hours.filter(h => !(day === "2021-01-01" && !h && needsPrevious))
      .map(h => frame(day + " · " + hourText(h) + " UTC", day, day, 4095, h, hourText(h)));
  }
  const frames = [];
  for (let a = first; a <= last;) {
    const d = new Date(a), y = d.getUTCFullYear(), m = d.getUTCMonth();
    const next = iso(s.history === "year" ? Date.UTC(y+1, 0) : s.history === "month" ? Date.UTC(y,m+1) : +d + 86400000);
    const b = next > last ? last : iso(Date.parse(next) - 86400000);
    const title = s.history === "year" ? String(y) : s.history === "month" ? monthNames[m] + " " + y : a;
    frames.push(frame(title, a, b, 4095, 24, s.history === "year" ? title : a.slice(0,7)));
    a = next;
  }
  return frames;
}

export function fogFrames(s, revision, type, local=false) {
  const {quantity, base, top} = s;
  const fixed = staticFog(s) ? quantity === "cold" ? "Local relief" : base + "–" + top + " m" : "";
  const needsPrevious = quantity === "dominant" || (quantity === "frequency" && ["all","advection"].includes(type));
  return weatherPeriods(s,{local, fixed, needsPrevious}).map(({mask,hourCode,...frame}) => ({
    ...frame, asset:["fog", revision, type, quantity, frame.periodStart.replaceAll("-",""),
      frame.periodEnd.replaceAll("-",""), mask.toString(16), hourCode, base, top].join("-"),
  }));
}

export const modelLabels = ["Neither","ICON only","UK only","Both","ICON favourable · UK missing","UK favourable · ICON missing","One available · unfavourable"];
const localDate = new Intl.DateTimeFormat("sv-SE", {timeZone:"Europe/Madrid", year:"numeric", month:"2-digit",
  day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const madrid = date => localDate.format(date).replace(",", "");
export function forecastModel(settings, forecast) {
  const available = ["icon","ukmo"].filter(m => forecast?.models?.[m]?.available);
  return available.length === 1 ? available[0] : settings.model || "agreement";
}
function v2Frames(s, info, type, status, model) {
  const preview = {minZoom:5,maxZoom:s.region ? 13 : 8,fog:true};
  if (!status.ready) return [{...preview, asset:"fog-empty",label:s.source === "forecast"
    ? s.region ? "No saved forecast" : "Choose a saved region" : "Prepare CERRA history",captured:s.first}];
  if (s.source === "forecast") {
    return info.forecast.hours.map(({time}, index) => {
      const dt = new Date(time);
      const local = madrid(dt);
      return {...preview, captured:local.slice(0,10), label:local+" Madrid · "+dt.toISOString().slice(11,16)+" UTC",
        tick:local.slice(11), composite:false,
        asset:["fog-f2", info.scope, status.revision, type, model, s.quantity, index].join("-")};
    });
  }
  return fogFrames(s,"h2-"+info.scope+"-"+status.revision,type,true);
}

export function withFog(layers, status, settings) {
  if (!status) return layers;
  const {source="cerra",region=""} = settings;
  const legacy = source === "legacy", outlook = source === "forecast";
  // A prepared regional overview is never a substitute for a saved polygon.
  const info = status.explorer ?? (!region && !outlook ? status.overview : undefined);
  const job = info?.job;
  const matches = job && job.kind === (outlook ? "forecast" : "history") && job.scope === info.scope;
  const model = outlook && forecastModel(settings,info?.forecast);
  const local = !legacy && !!region;
  const state = legacy ? status : {ready:false, revision:"", busy:!!matches && job.state==="running",
    error:matches ? job.error : "", referenceReady:status.ready, ...(outlook ? info?.forecast : info?.history)};
  const view = fogHistoryView(settings, state);
  const quantity = model === "agreement" ? "agreement" : view.quantity;
  const scale = status.scales?.[quantity];
  return layers.concat(Object.entries(fogTypes).map(([type, [title, description]]) => ({
    id:"fog-"+type, title, description, kind:"event", group:"Water, moisture and climate",
    fog:{type, quantity, status:state, source, region, model, view}, resolution:local ? 30 : 490,
    legend:quantity==="agreement" ? scale?.legend.map((v,i)=>({...v,text:modelLabels[i]})) : scale?.legend || [],
    note:quantities[quantity][1], unit:scale?.unit,
    source:legacy ? "ERA5 via Open-Meteo · IGN MDT05" : outlook ? "ICON Europe & UK Met Office via Open-Meteo · IGN MDT05" : "Copernicus CERRA · IGN MDT05",
    sourceUrl:legacy ? "https://open-meteo.com/en/docs/historical-weather-api" : outlook ?
      "https://open-meteo.com/en/docs" : "https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-height-levels",
    frames:legacy ? status.ready ? fogFrames(settings, status.revision, type) : status.canExplore ?
      [{asset:"fog-empty",label:"Choose a fog source",captured:settings.first,minZoom:5,maxZoom:8,fog:true}] : []
      : v2Frames(view,info,type,state,model),
  })));
}
