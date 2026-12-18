import { gridXY } from "./landscape.js";
import { products } from "./lidar.js";
import { savedScale } from "./result-scale.js";

export const resultNames = {terrain:"Local terrain", fog:"Local fog"};
export const resultItems = [
  {id:"result-terrain", result:"terrain", title:resultNames.terrain, source:"Saved analysis results · LiDAR elevation runoff paths retention walls"},
  {id:"result-fog", result:"fog", title:resultNames.fog, source:"Saved analysis results · CERRA fog frequency 5 m 30 m"},
];
export const kinds = Object.keys(resultNames);
export const fogModes = ["all", "radiation", "advection", "orographic"];
export const resultKey = "algarroba.local-results.v1";

export function preferences(saved = {}) {
  const state = {active:saved.active === "fog" ? "fog" : "terrain"};
  for (const kind of kinds) {
    const item = saved[kind] || {};
    const valid = kind === "terrain" ? Object.keys(products) : fogModes;
    state[kind] = {
      enabled:item.enabled === true, focus:item.focus || "",
      mode:valid.includes(item.mode) ? item.mode : kind === "terrain" ? "relief" : "all",
      scales:Object.fromEntries(valid.filter(mode => item.scales?.[mode] && mode!=="flow")
        .map(mode => [mode,savedScale(item.scales[mode],kind==="fog" ? "fog" : mode)])),
      opacity:Number.isFinite(item.opacity) ? Math.min(100, Math.max(0, item.opacity)) : 70,
      walls:item.walls !== false, streams:item.streams === true,
      minArea:Number.isFinite(item.minArea) ? item.minArea : 2000,
      minScore:Number.isFinite(item.minScore) ? item.minScore : 80,
      weights:item.weights || null,
      hidden:Array.isArray(item.hidden) ? item.hidden : [],
      versions:item.versions || {},
    };
  }
  return state;
}

// A saved run belongs to the original polygon ID. Editing or renaming a note
// must never clip an old result to the current geometry.
export function groupRuns(rows, kind, options) {
  const grouped = new Map();
  for (const row of rows) {
    if (row.kind !== kind) continue;
    if (!grouped.has(row.region)) grouped.set(row.region, []);
    grouped.get(row.region).push(row);
  }
  return Array.from(grouped, ([id, runs]) => {
    runs.sort((a,b) => b.created.localeCompare(a.created) || a.key.localeCompare(b.key));
    const selected = runs.find(r => r.key === options.versions[id]) || runs[0];
    return {id, runs, selected, visible:!options.hidden.includes(id)};
  });
}

export function visibleRuns(groups, focus) {
  const visible = groups.filter(g => g.visible).map(g => g.selected);
  // Highest priority comes last in painter's order.
  const key = visible.find(item => item.region === focus)?.key || visible[0]?.key;
  return visible.reverse().sort((a,b) => Number(a.key === key) - Number(b.key === key));
}

export function focusRun(options, row, latest) {
  const versions = {...options.versions};
  if (row.key === latest?.key) delete versions[row.region];
  else versions[row.region] = row.key;
  return {...options, enabled:true, focus:row.region, versions,
    hidden:options.hidden.filter(id => id !== row.region)};
}

// Invert the same ETRS89 / UTM 30N conversion used by the inspector.
// Iteration stays local to the study area, including at the four grid edges.
export function corners(row) {
  const [west,south,east,north] = row.bounds;
  const grid = {bounds:row.bounds, resolution:1};
  return [[west,north],[east,north],[east,south],[west,south]].map(([x,y]) => {
    let lon = -3, lat = 37;
    for (let n=0; n<7; n++) {
      const [col,line] = gridXY(grid,lon,lat);
      lon += (x-west-col)/(111320*Math.cos(lat*Math.PI/180));
      lat += (y-north+line)/111000;
    }
    return [lon,lat];
  });
}

export function fitResults(player, rows) {
  if (!player || player.closed || !rows.length) return;
  const pts = rows.flatMap(corners);
  const x = pts.map(p => p[0]), y = pts.map(p => p[1]);
  player.locateBounds([[Math.min(...x),Math.min(...y)],[Math.max(...x),Math.max(...y)]]);
}

// Project a higher priority survey into a lower one's native pixel grid.
// Only the alpha of measured cells erases pixels below, including in holes.
export function overlap(target, source) {
  const [w,s,e,n] = target.bounds, [x,b,r,y] = source.bounds;
  if (r <= w || x >= e || b >= n || y <= s) return null;
  return [(x-w)/target.metres, (n-y)/target.metres, (r-x)/target.metres, (y-b)/target.metres];
}
