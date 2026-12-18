import { blendSurvey, decodeTile, encodeTile, firstLocalZoom, footprint, intersects,
  regionalChild, surveyPyramid, tileSize as size } from "./terrain-elevation.js";

// One worker serves terrain and hillshade in both map panes. All imagery here
// comes from the running offline viewer. Only intersecting survey grids load.
let template, maxZoom, surveys;
const rasters=new Map(), loading=new Map(), tiles=new Map(), borders=new Map(), pending=new Set();
const canvas=new OffscreenCanvas(size,size);
const ctx=canvas.getContext("2d",{willReadFrequently:true});

function cached(store,key,capacity,load) {
  const found=store.get(key);
  if (found) {
    store.delete(key);
    store.set(key,found);
    return found;
  }
  const value=load();
  store.set(key,value);
  if (store.size>capacity) store.delete(store.keys().next().value);
  return value;
}

async function local(row) {
  try {
    const read=async band=>{
      const response=await fetch("/api/eco/lidar/"+row.key+"/"+band+".bin");
      if (!response.ok) throw new Error();
      return response.arrayBuffer();
    };
    const [heights,flags]=await Promise.all([read("height"),read("flags")]);
    return surveyPyramid(row,new Float32Array(heights),new Uint8Array(flags));
  } catch {
    // Keep the rest of the map usable if one study is incomplete or unreadable.
    self.postMessage({warning:row.name});
    return null;
  }
}

// A study can span many tiles. Keep pending reads separate from the bounded
// cache so looking across four nearby studies cannot evict an in-flight read.
function survey(row) {
  const key=row.key;
  if (loading.has(key)) return loading.get(key);
  if (rasters.has(key)) {
    const levels=rasters.get(key);
    rasters.delete(key);
    rasters.set(key,levels);
    return levels;
  }
  const result=local(row).then(levels=>{
    loading.delete(key);
    rasters.set(key,levels);
    if (rasters.size>3) rasters.delete(rasters.keys().next().value);
    return levels;
  });
  loading.set(key,result);
  return result;
}

function regional(z,x,y) {
  const key=[z,x,y].join("/");
  return cached(tiles,key,48,async()=>{
    const response=await fetch(template.replace("{z}/{x}/{y}",key));
    if (!response.ok) return null;
    const bitmap=await createImageBitmap(await response.blob(),{colorSpaceConversion:"none"});
    try { ctx.drawImage(bitmap,0,0); } finally { bitmap.close(); }
    return decodeTile(ctx.getImageData(0,0,size,size).data);
  });
}

// Adjacent parent pixels are needed for the half-pixel along each tile edge.
// Only clamp where the regional archive itself stops.
function padded(x,y) {
  return cached(borders,x+"/"+y,12,async()=>{
    const blocks=await Promise.all(Array.from({length:9},(_,i)=>
      regional(maxZoom,x+i%3-1,y+Math.floor(i/3)-1)));
    if (!blocks[4]) throw new Error("Missing regional tile.");
    const out=new Float32Array((size+2)**2);
    for (let j=-1;j<=size;j++) for (let i=-1;i<=size;i++) {
      const dx=Math.floor(i/size), dy=Math.floor(j/size);
      const block=blocks[4+dy*3+dx];
      out[(j+1)*(size+2)+i+1]=block ? block[(j-dy*size)*size+i-dx*size]
        : blocks[4][Math.min(size-1,Math.max(0,j))*size+Math.min(size-1,Math.max(0,i))];
    }
    return out;
  });
}

async function baseTile(z,x,y) {
  if (z<=maxZoom) {
    const tile=await regional(z,x,y);
    if (!tile) throw new Error("Missing regional tile.");
    return tile.slice();
  }
  const scale=2**(z-maxZoom);
  const parent=await padded(Math.floor(x/scale),Math.floor(y/scale));
  return regionalChild(parent,scale,x%scale,y%scale);
}

async function render({id,z,x,y}) {
  pending.add(id);
  try {
    const {bounds,corners}=footprint(z,x,y);
    const rows=surveys.filter(row=>z>=firstLocalZoom && intersects(bounds,row.bounds));
    const heights=await baseTile(z,x,y);
    if (!pending.has(id)) return;
    for (const row of rows) {
      const levels=await survey(row);
      if (!pending.has(id)) return;
      if (levels) blendSurvey(heights,corners,row,levels,z);
    }
    const pixels=ctx.createImageData(size,size);
    encodeTile(heights,pixels.data);
    ctx.putImageData(pixels,0,0);
    const image=canvas.transferToImageBitmap();
    self.postMessage({id,image},[image]);
  } catch {
    if (pending.has(id)) self.postMessage({id,error:true});
  } finally { pending.delete(id); }
}

self.onmessage=({data})=>{
  if (data.surveys) ({template,maxZoom,surveys}=data);
  else if (data.cancel) pending.delete(data.cancel);
  else render(data);
};
