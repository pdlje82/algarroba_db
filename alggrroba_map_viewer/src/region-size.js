import { area } from "@turf/area";
import { surveyXY } from "./landscape.js";
import grid from "./lidar-grid.json" with { type: "json" };

// Use the very same rounded coordinates for hovering and placing a corner.
export const notePoint = lngLat => lngLat.wrap().toArray().map(value => Number(value.toFixed(7)));

const turn = (a,b,c) => (b[0]-a[0])*(c[1]-a[1]) - (c[0]-a[0])*(b[1]-a[1]);
function crosses(a,b,c,d) {
  for (const i of [0,1]) {
    if (Math.max(a[i],b[i]) < Math.min(c[i],d[i]) || Math.max(c[i],d[i]) < Math.min(a[i],b[i])) return false;
  }
  return turn(a,b,c)*turn(a,b,d) <= 0 && turn(c,d,a)*turn(c,d,b) <= 0;
}

// Match the outward whole-metre rounding of lidar_worker.grid. The terrain
// budget covers the rectangle and its drainage margin, even for narrow ROIs.
export function terrainSize(west, south, east, north) {
  const width = Math.ceil(east) - Math.floor(west) + 2*grid.margin;
  const height = Math.ceil(north) - Math.floor(south) + 2*grid.margin;
  const cells = (width/grid.step)*(height/grid.step);
  const limit = grid.maxSideCells*grid.step;
  return {width, height, cells, fits:cells <= grid.maxCells && width <= limit && height <= limit};
}

// Cache the placed path. Only project the proposed corner on pointer moves.
export function regionMeasure(points) {
  const xy = points.map(([lng,lat]) => surveyXY(lng,lat));
  const x = xy.map(p=>p[0]), y = xy.map(p=>p[1]);
  const w = Math.min(...x), e = Math.max(...x), s = Math.min(...y), n = Math.max(...y);
  const last = points.at(-1);
  const crossed = points.some((b,i) => i >= 3 && points.some((d,j) =>
    j > 0 && j < i-1 && crosses(points[i-1],b,points[j-1],d)));
  return next => {
    const path = next ? [...points,next] : points;
    if (path.length < 2) return null;
    const [u,v] = next ? surveyXY(...next) : xy[0];
    const west = Math.min(w,u), east = Math.max(e,u), south = Math.min(s,v), north = Math.max(n,v);
    const invalid = crossed || points.some((b,i) => i > 0 && (
      (next && i < points.length-1 && crosses(last,next,points[i-1],b)) ||
      (i > 1 && i < path.length-1 && crosses(path.at(-1),points[0],points[i-1],b))));
    // Same area method as the saved region list. A crossing can cancel
    // part of the area, so suppress the reading until the outline is simple.
    const squareMetres = path.length >= 3 && !invalid
      ? area({type:"Polygon",coordinates:[[...path,path[0]]]}) : null;
    return {squareMetres, invalid, width:east-west, height:north-south, grid:terrainSize(west,south,east,north)};
  };
}
