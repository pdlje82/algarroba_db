// Display-only terrain. Heights here are metres above the same vertical datum
// as the archived IGN models. Never substitute the depression-filled D8 surface.
import { surveyXY } from "./landscape.js";

export const fineZoom = 18; // 0.477 m per 256-pixel XYZ texel near 37° N
export const firstLocalZoom = 14;
export const tileSize = 256;

export function surveyGrid(info) {
  const {key,region,name,created,width,height,metres,covered,left,top}=info;
  return {key,region,name,created,width,height,metres,covered,kind:"terrain",
    bounds:info.bounds || [left,top-height*metres,left+width*metres,top]};
}

// Use the latest published run per polygon, even with its colour layer hidden.
// While inspecting an older study, respect its original footprint and grid.
export function terrainSurveys(runs, opened) {
  const selected=new Map();
  for (const row of runs) {
    if (row.kind!=="terrain" || !row.covered || row.metres!==.5) continue;
    const previous=selected.get(row.region);
    if (!previous || row.created>previous.created) selected.set(row.region,surveyGrid(row));
  }
  if (opened) selected.delete(opened.region);
  const grids=[...selected.values()].sort((a,b)=>a.created.localeCompare(b.created) || a.key.localeCompare(b.key));
  if (opened) grids.push(opened);
  return grids;
}

// A two-pass distance transform follows the survey polygon, including holes.
// Orthogonal / diagonal costs use thirds of a cell for a compact 3-4 stencil.
function distanceTo(seed,w,h) {
  const d=new Uint16Array(w*h);
  for (let i=0;i<d.length;i++) {
    if (seed(i)) continue;
    const x=i%w;
    let m=x ? d[i-1]+3 : 32000;
    if (i>=w) {
      m=Math.min(m,d[i-w]+3);
      if (x) m=Math.min(m,d[i-w-1]+4);
      if (x+1<w) m=Math.min(m,d[i-w+1]+4);
    }
    d[i]=m;
  }
  for (let i=d.length-1;i>=0;i--) {
    if (!d[i]) continue;
    const x=i%w;
    let m=d[i];
    if (x+1<w) m=Math.min(m,d[i+1]+3);
    if (i+w<d.length) {
      m=Math.min(m,d[i+w]+3);
      if (x) m=Math.min(m,d[i+w-1]+4);
      if (x+1<w) m=Math.min(m,d[i+w+1]+4);
    }
    d[i]=m;
  }
  return d;
}

function smooth(t) {
  t=Math.min(t,1);
  return t*t*(3-2*t);
}

// Both flag 1 and flag 3 are surveyed ground. The upstream catchment flag
// describes runoff uncertainty and has no bearing on the elevation itself.
export function surveyPyramid(row, heights, flags) {
  const {width:w,height:h}=row;
  if (heights.length!==w*h || flags.length!==w*h) throw new Error("Incomplete local terrain grid.");
  let holes=false, cells=0;
  for (let i=0;i<flags.length;i++) {
    if (!Number.isFinite(heights[i]) || flags[i]===255) {
      flags[i]=255;
      heights[i]=0; // zero weight below, avoids NaN * 0 in interpolation
      holes=true;
    } else if (flags[i]&1) cells++;
  }
  if (!cells || cells!==row.covered) throw new Error("Local terrain coverage changed.");
  const outside=distanceTo(i=>flags[i]===1 || flags[i]===3,w,h);
  const gaps=holes ? distanceTo(i=>flags[i]===255,w,h) : null;
  // Fade through the 150 m drainage margin. In partial surveys also taper
  // over the last 10 m of valid ground beside a missing sheet.
  for (let i=0;i<flags.length;i++) {
    const edge=gaps ? smooth(gaps[i]/60) : 1;
    flags[i]=Math.round(255*edge*(1-smooth(outside[i]/900)));
  }
  const levels=[{w,h,z:heights,weight:flags}];
  for (let n=firstLocalZoom;n<fineZoom;n++) levels.push(reduce(levels.at(-1)));
  return levels;
}

// Average valid elevations in metres before zooming out, keeping fractional
// support separate so a missing sheet can never turn into a zero-height cliff.
function reduce(src) {
  const w=Math.ceil(src.w/2), h=Math.ceil(src.h/2);
  const z=new Float32Array(w*h), weight=new Uint8Array(w*h);
  for (let y=0;y<src.h;y+=2) for (let x=0;x<src.w;x+=2) {
    const i=y*src.w+x, j=(y>>1)*w+(x>>1);
    let sum=0, mass=0;
    for (let dy=0;dy<2 && y+dy<src.h;dy++) for (let dx=0;dx<2 && x+dx<src.w;dx++) {
      const p=i+dy*src.w+dx;
      sum+=src.z[p]*src.weight[p];
      mass+=src.weight[p];
    }
    if (mass) z[j]=sum/mass;
    weight[j]=Math.round(mass/4);
  }
  return {w,h,z,weight};
}

// Transform the corners of a small Mercator tile to ETRS89 / UTM 30N.
// Evaluate the same shared edges for neighbouring tiles.
export function footprint(z,x,y) {
  const n=2**z;
  const point=(u,v)=>surveyXY(360*u/n-180,180/Math.PI*Math.atan(Math.sinh(Math.PI*(1-2*v/n))));
  const corners=[point(x,y),point(x+1,y),point(x,y+1),point(x+1,y+1)];
  const xs=corners.map(p=>p[0]), ys=corners.map(p=>p[1]);
  return {corners,bounds:[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)]};
}

export function intersects([a,b,c,d],[x,y,r,t]) {
  return a<r && c>x && b<t && d>y;
}

// MapLibre addresses DEM texel 0 at the NW tile vertex, whereas the IGN
// raster records cell centres. Offset the input only. Moving both by half
// a pixel would displace small steps, and the regional fallback at low zoom.
export function blendSurvey(tile, corners, row, levels, zoom) {
  const level=fineZoom-zoom, {w,h,z,weight}=levels[level];
  const step=row.metres*2**level;
  const [a,b,c,d]=corners.map(([u,v])=>[(u-row.bounds[0])/step-.5,(row.bounds[3]-v)/step-.5]);
  for (let j=0;j<tileSize;j++) {
    const t=j/tileSize;
    const x0=a[0]+t*(c[0]-a[0]), y0=a[1]+t*(c[1]-a[1]);
    const dx=(b[0]+t*(d[0]-b[0])-x0)/tileSize, dy=(b[1]+t*(d[1]-b[1])-y0)/tileSize;
    for (let i=0;i<tileSize;i++) {
      const x=x0+i*dx,y=y0+i*dy;
      if (x<0 || y<0 || x>=w-1 || y>=h-1) continue;
      const u=Math.floor(x), v=Math.floor(y), p=v*w+u, fx=x-u, fy=y-v;
      const A=weight[p]*(1-fx)*(1-fy), B=weight[p+1]*fx*(1-fy);
      const C=weight[p+w]*(1-fx)*fy, D=weight[p+w+1]*fx*fy;
      const k=j*tileSize+i;
      tile[k]+=(A*(z[p]-tile[k])+B*(z[p+1]-tile[k])+C*(z[p+w]-tile[k])+D*(z[p+w+1]-tile[k]))/255;
    }
  }
}

export function decodeTile(bytes) {
  const z=new Float32Array(tileSize**2);
  for (let i=0;i<z.length;i++) z[i]=bytes[4*i]*256+bytes[4*i+1]+bytes[4*i+2]/256-32768;
  return z;
}

export function encodeTile(z,bytes) {
  for (let i=0;i<z.length;i++) {
    const n=Math.round((z[i]+32768)*256);
    bytes[4*i]=n>>16;
    bytes[4*i+1]=(n>>8)&255;
    bytes[4*i+2]=n&255;
    bytes[4*i+3]=255;
  }
}

// Resample decoded parent heights, with a one-pixel apron for continuous
// interpolation on the edges of neighbouring regional tiles.
export function regionalChild(padded,scale,col,row) {
  const w=tileSize+2,out=new Float32Array(tileSize**2);
  for (let y=0;y<tileSize;y++) {
    const v=(row*tileSize+y)/scale+1, j=Math.floor(v), dy=v-j;
    for (let x=0;x<tileSize;x++) {
      const u=(col*tileSize+x)/scale+1, i=Math.floor(u), dx=u-i;
      const p=j*w+i;
      out[y*tileSize+x]=(padded[p]*(1-dx)+padded[p+1]*dx)*(1-dy)+
        (padded[p+w]*(1-dx)+padded[p+w+1]*dx)*dy;
    }
  }
  return out;
}
