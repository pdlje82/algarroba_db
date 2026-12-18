import { ramp } from "./lidar.js";

export const fogColours = ["#16334a","#58ebd1"];
const valid = r => Array.isArray(r) && r.length === 2 && r.every(Number.isFinite) && r[0] < r[1];
const limits = {fog:[0,100], slope:[0,90], shade:[0,100], area:[.01,Infinity], depth:[0,Infinity]};

export function savedScale(value, mode) {
  const [min,max] = limits[mode] || [-Infinity,Infinity];
  const custom = value?.custom;
  const usable = valid(custom) && custom[0] >= min && custom[1] <= max;
  const style = value?.style === "local" || (value?.style === "custom" && usable) ? value.style : "full";
  return usable ? {style,custom} : {style};
}

// A single transfer function for all the regions in a layer. Focusing a
// different survey changes Local, while Custom keeps comparisons fixed.
export function scaleSpec(kind, mode, run, observed, setting) {
  const fog = kind === "fog";
  const key = fog ? "fog" : mode;
  const reference = fog ? [0,100] : ramp(run,mode);
  const local = valid(observed) ? observed : null;
  const full = valid(reference) ? reference : local || [0,1];
  const choice = savedScale(setting,key);
  const style = mode === "flow" ? "full" : choice.style;
  const domain = style === "custom" ? choice.custom : style === "local" && local ? local : full;
  const bounds = limits[key] || [-Infinity,Infinity];
  return {style, domain, local, full, bounds, custom:choice.custom, log:mode==="area"};
}

export function observedRange(values,flags) {
  let lo=Infinity, hi=-Infinity;
  for(let i=0;i<values.length;i++) {
    if (flags && (flags[i]===255 || !(flags[i]&1))) continue;
    const value=values[i];
    if (!Number.isFinite(value) || (!flags && (value<0 || value>100))) continue;
    if (value<lo) lo=value;
    if (value>hi) hi=value;
  }
  return lo<=hi ? [lo,hi] : null;
}

// Read only favourable percent, the first band of the original local export.
// The overview PNG has already quantised many distinct frequencies to one colour.
export async function readFog(file, grid, signal) {
  const response = await fetch(file+".tif",{signal});
  if (!response.ok) throw new Error("Cannot read the saved fog GeoTIFF.");
  const [{fromArrayBuffer},bytes] = await Promise.all([import("geotiff"),response.arrayBuffer()]);
  signal.throwIfAborted();
  const image = await (await fromArrayBuffer(bytes)).getImage();
  if (image.getWidth()!==grid.width || image.getHeight()!==grid.height) throw new Error("Unexpected fog grid.");
  const [values] = await image.readRasters({samples:[0],signal});
  signal.throwIfAborted();
  return values;
}

export function fogPixels(pixels,values,[lo,hi]) {
  for (let i=0;i<values.length;i++) {
    const v=values[i];
    if (!(v>=0 && v<=100)) continue;
    const t=Math.max(0,Math.min(1,(v-lo)/(hi-lo)));
    pixels[i*4]=22+66*t;
    pixels[i*4+1]=51+184*t;
    pixels[i*4+2]=74+135*t;
    pixels[i*4+3]=255;
  }
}

export function drawFog(canvas, values, domain) {
  const ctx=canvas.getContext("2d");
  const image=ctx.createImageData(canvas.width,canvas.height);
  fogPixels(image.data,values,domain);
  ctx.putImageData(image,0,0);
}
