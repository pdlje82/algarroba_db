// The same probe or boundary can be compared twice with different terrain filters.
export const defaultTerrain = {aspect:"all", minElevation:0, maxElevation:4000, minSlope:0, maxSlope:90};
export const aspects = ["N","NE","E","SE","S","SW","W","NW"];
export const periodLabels = {hour:"Hourly", day:"Daily", month:"Monthly"};
export const heights = {
  temp: ["Air temperature", "°C", "Compare the lower and upper air. A rise in temperature with height is an inversion, which can keep cool, moist air near the ground."],
  humidity: ["Relative humidity", "%", "Near 100%, the air is close to saturation. Saturation alone cannot confirm fog or tell you how much liquid water reaches leaves."],
  liquid: ["Cloud water", "g/kg", "Grams of suspended cloud droplets per kilogram of air. Droplets overhead may pass above a slope. This value cannot tell you how much water a tree catches."],
};
export const ecologyFields = {
  ndvi:["Greenness", "NDVI", "The monthly greenness layer can include estimates between observations. Grass and shrubs can produce the same signal as trees."],
  ndmi:["Vegetation moisture", "NDMI", "The moisture index averages available Sentinel-2 observations. Clouds or an unfinished regional import can leave a month blank. A gap does not mean dry vegetation."],
  rain:["Monthly rainfall", "mm", "PTI-grid rainfall totals use a coarser grid. Nearby probes may share a rain estimate even on different slopes. Zero means no measured rain. A gap means no usable estimate."],
};

const day = 86400000;
const iso = stamp => new Date(stamp).toISOString().slice(0,10);
export function dateWindow(settings, status) {
  const min = status?.first || "2021-01-01", max = status?.last || "2025-12-31";
  const first = settings.first > min ? settings.first : min;
  const last = settings.last < max ? settings.last : max;
  return {min,max,first:first <= last ? first : min,last:first <= last ? last : max};
}

export function hourlyWindow({first,last}, anchor) {
  if (Date.parse(last)-Date.parse(first) <= 30*day) return {first,last};
  const start = Date.parse(anchor >= first && anchor <= last ? anchor : first);
  const a = Math.min(start, Date.parse(last)-30*day);
  return {first:iso(a),last:iso(a+30*day)};
}

export function checkDates({first,last,interval}, bounds) {
  if (!first || !last || first < bounds.min || last > bounds.max || first > last)
    return "Choose dates in order between " + bounds.min + " and " + bounds.max + ".";
  if (interval === "hour" && Date.parse(last)-Date.parse(first) > 30*day)
    return "Hourly charts cover up to 31 days. Shorten the range or switch to daily.";
}

export function terrainSelection(form) {
  const result = {aspect:form.aspect};
  for (const [axis,limit,unit] of [["Elevation",4000," m"],["Slope",90,"°"]]) {
    const min = form["min"+axis], max = form["max"+axis];
    if (min === "" || max === "" || !(+min >= 0 && +max <= limit && +min <= +max))
      return {error:axis + " needs a minimum and maximum from 0 to " + limit + unit + "."};
    result["min"+axis] = +min;
    result["max"+axis] = +max;
  }
  return result;
}

export const hasTerrain = form => Object.keys(defaultTerrain).some(key => String(form[key]) !== String(defaultTerrain[key]));

export function profileSite(point, slot, {regions=[], municipalities=[], probes=[], region}) {
  if (!point && slot === 1) return null;
  if (!point || point.all) return {value:"all", label:region ? "Weather region" : "Study area", site:{all:true}, area:true};
  if (point.roiId) {
    const roi = regions.find(r => r.id === point.roiId);
    return roi ? {value:"roi-"+roi.id, label:"ROI · " + roi.properties.name, site:{roiId:roi.id}, area:true,
      geometry:roi.geometry} : {error:"Region unavailable. Choose a saved region."};
  }
  if (point.municipality) {
    const town = municipalities.find(t => t.id === point.municipality);
    return town ? {value:"town-"+town.id, label:"Municipality · " + town.name,
      site:{municipality:town.id}, area:true} : {error:"Choose an active municipality."};
  }
  const probe = point.probeId ? probes.find(p => p.probeId === point.probeId) : point;
  if (!Number.isFinite(probe?.lat) || !Number.isFinite(probe?.lon)) return {error:"Choose a point on the map or a saved probe."};
  return {value:probe.probeId ? "probe-"+probe.probeId : "point",
    label:probe.probeId ? "Probe · " + probe.name : "Map · " + probe.lat.toFixed(3) + "°, " + probe.lon.toFixed(3) + "°",
    site:{lon:probe.lon,lat:probe.lat}, area:false};
}

export function profileRequest(selection, form, controls) {
  if (!selection || selection.error) return selection;
  const {view, first, last, interval, threshold, operator, asset, region} = controls;
  const filters = selection.area ? terrainSelection(form) : defaultTerrain;
  if (filters.error) return filters;
  if (view === "ecology" && selection.area && (!selection.site.roiId || hasTerrain(filters)))
    return {error:"Choose a probe, map point or saved region without terrain filters for ecology."};
  if (!asset) return {error:"Choose a published atmospheric frame."};
  if (threshold === "" || !(Math.abs(+threshold) < 10000)) return {error:"Enter a threshold between −10,000 and 10,000."};
  return {body:{asset,region,site:selection.site,filters,view,first,last,
    interval:view === "ecology" ? "month" : interval,threshold:+threshold,operator}};
}

// Hour labels carry the Madrid UTC offset. The autumn clock change produces
// two distinct 02:00 readings that must stay in chronological order.
function timestamp(key) {
  return typeof key === "number" ? key : Date.parse(key.replace(" ","T").replace(/ ([-+])/, "$1"));
}

export function chartRows(results, view) {
  const rows = new Map();
  function append(slot, key, values) {
    if (!rows.has(key)) rows.set(key, {key, time:timestamp(key), values:[{},{}]});
    Object.assign(rows.get(key).values[slot], values);
  }
  results.forEach(({data}, i) => {
    if (view === "vertical") {
      for (const row of data?.vertical || []) append(i,row.height,row);
    } else {
      for (const row of data?.series || []) append(i,view === "ecology" ? row.date.slice(0,7) : row.date,row);
      if (view === "ecology") for (const row of data?.ecology || [])
        append(i,row.date.slice(0,7),{ndvi:row.ndvi,ndmi:row.ndmi,rain:row.rain,coverage:row.coverage});
    }
  });
  return [...rows.values()].sort((a,b) => a.time-b.time);
}

export function frameIndex(rows, interval, frameDate, frame) {
  if (!frameDate) return -1;
  if (interval === "month") return rows.findIndex(row => row.key.slice(0,7) === frameDate.slice(0,7));
  if (interval === "day") return rows.findIndex(row => row.key === frameDate);
  // A single-hour frame stores its UTC hour relative to midnight of the
  // requested local day, offset by 27 to leave codes 0–24 for daily cycles.
  if (frame?.hourCode > 24) {
    const utc = Date.parse(frameDate) + (frame.hourCode-27)*3600000;
    return rows.findIndex(row => row.time === utc);
  }
  return rows.findIndex(row => row.key.slice(0,10) === frameDate);
}

export function ecologySupport(rows, slot, companion, metric) {
  let months = 0, paired = 0;
  for (const row of rows) {
    const values = row.values[slot];
    // The API omits incomplete months but includes complete ones with no imagery.
    if (!Object.hasOwn(values,companion)) continue;
    months++;
    if (Number.isFinite(values[metric]) && Number.isFinite(values[companion])) paired++;
  }
  return {months,paired};
}

export function chartDomain(rows, metric, direction=false) {
  if (direction) return [0,360];
  if (metric === "exceedance") return [0,100];
  const values = rows.flatMap(r => r.values.map(v => v[metric])).filter(Number.isFinite);
  if (!values.length) return [0,1];
  const min = Math.min(...values), max = Math.max(...values);
  const pad = (max-min || Math.abs(max) || 1)*.08;
  return [min >= 0 ? Math.max(0,min-pad) : min-pad, max+pad];
}

// Never connect a gap in support, a missing time step or a wind direction
// crossing north (359° to 1° would otherwise draw a spurious reversal).
export function connected(a, b, interval, direction) {
  if (!a || !Number.isFinite(a.value) || !Number.isFinite(b.value)) return false;
  if (direction && Math.abs(a.value-b.value) > 180) return false;
  return !interval || b.time-a.time <= ({hour:day/24,day,month:31*day})[interval];
}
