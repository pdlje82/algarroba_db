import { evaluate } from "./calculated-layers.js";

export const directions = [[0,1],[1,1],[1,0],[1,-1],[0,-1],[-1,-1],[-1,0],[-1,1]];
export const terms = {
  step: ["Extra drop","Drop across 1.5 m minus the adjacent grade, scaled to 1 m."],
  span: ["Face width","Contiguous drop across the bed, scaled to 4 m."],
  banks: ["Banks","Height of the lower bank relative to the bed, scaled to 1.5 m."],
  bench: ["Flat approach","A level upstream bed scores highest, reaching zero at 40% grade."],
  series: ["Linked steps","Another candidate lies on the same route within 80 downstream steps in either direction."],
};

export function rank(info, weights) {
  const inputs = info.terms.map(key => ({ key, scale:[0,1] }));
  const values = Object.fromEntries(info.terms.map((key,j) => [key,info.hits.map(h => h.terms[j])]));
  return info.hits.map((hit,index) => {
    const {score} = evaluate({inputs}, {weights}, values, index, false);
    return {...hit, score:score == null ? null : Math.round(score*10)/10};
  }).filter(h => h.score != null).sort((a,b) => b.score-a.score || a.i-b.i);
}

const row = (i,w) => Math.floor(i/w);
export const distance = (a,b,w) => Math.hypot(row(a,w)-row(b,w), a%w-b%w)*.5;

// Interpolate between projected sheet corners over a maximum 2 km window.
export function coordinates({width:w,height:h,corners:[a,b,c,d]},i) {
  const x = (i%w+.5)/w, y = (row(i,w)+.5)/h;
  return [0,1].map(k => (1-y)*((1-x)*a[k]+x*b[k])+y*((1-x)*d[k]+x*c[k]));
}

export function cell({width:w,height:h,corners:[a,b,c,d]},[lon,lat]) {
  const dx = b[0]-a[0], dy = b[1]-a[1], ex = d[0]-a[0], ey = d[1]-a[1];
  const det = dx*ey-dy*ex;
  let x=0,y=0;
  for (let j=0;j<3;j++) {
    const u = lon-a[0]-x*y*(a[0]-b[0]+c[0]-d[0]), v = lat-a[1]-x*y*(a[1]-b[1]+c[1]-d[1]);
    x = (u*ey-v*ex)/det;
    y = (v*dx-u*dy)/det;
  }
  return x>=0 && y>=0 && x<1 && y<1 ? Math.floor(y*h)*w+Math.floor(x*w) : -1;
}

function adjacent(i, k, w, n) {
  if (k>=8) return -1;
  const [dy,dx] = directions[k], col = i%w+dx, j=i+dy*w+dx;
  return col<0 || col>=w || j<0 || j>=n ? -1 : j;
}

export function nearestChannel({width:w},{area,flags},i,threshold,radius=6) {
  if (i<0 || flags[i]===255 || !(flags[i]&1)) return -1;
  let best=i, min=Infinity;
  for(let dr=-radius; dr<=radius; dr++) for(let dc=-radius; dc<=radius; dc++) {
    if (i%w+dc<0 || i%w+dc>=w) continue;
    const j=i+dr*w+dc, d=dr*dr+dc*dc;
    if (d>radius*radius || d>=min || flags[j]!==1 && flags[j]!==3 || !(area[j]>=threshold)) continue;
    min=d;
    best=j;
  }
  return best;
}

export function trace(info, data, i) {
  const {width:w}=info, {flow,depth,flags,area}=data;
  if (i<0 || !flow || !depth || !area || !flags || flags[i]===255 || !(flags[i]&1)) return null;
  const mask=new Uint8Array(flow.length), stack=[i], path=[], upstream=[];
  let cells=0, volume=0, pondCells=0, pondEdge=false, end=i;
  mask[i]=1;
  while (stack.length) {
    const p=stack.pop();
    cells++;
    for (let k=0;k<8;k++) {
      const j=adjacent(p,k,w,flow.length);
      if (j>=0 && !mask[j] && flow[j]===(k+4)%8) {
        mask[j]=1;
        stack.push(j);
      }
    }
  }
  for (let p=i;p>=0 && !(mask[p]&2);p=adjacent(p,flow[p],w,flow.length)) {
    mask[p]|=2;
    path.push(p);
    end=p;
  }
  // Follow the largest tributary for the upstream part of the profile.
  let p=i;
  for (let n=0;n<100;n++) {
    let source=-1;
    for (let k=0;k<8;k++) {
      const j=adjacent(p,k,w,flow.length);
      if (j>=0 && flow[j]===(k+4)%8 && (source<0 || area[j]>area[source])) source=j;
    }
    if (source<0) break;
    upstream.push(source);
    p=source;
  }
  if (depth[i]>0) {
    stack.push(i);
    mask[i]|=4;
    while (stack.length) {
      const q=stack.pop();
      volume+=depth[q]*.25;
      pondCells++;
      for (let k=0;k<8;k++) {
        const j=adjacent(q,k,w,flow.length);
        if (j<0 || flags[j]===255) pondEdge=true;
        else if (!(mask[j]&4) && depth[j]>0) {
          mask[j]|=4;
          stack.push(j);
        }
      }
    }
  }
  return {i,mask,path,upstream,cells,end,volume,pondCells,pondEdge,cut:!!(flags[i]&2)};
}

export function profile({width:w}, {height}, picked, cross, hit) {
  const {i,upstream,path}=picked;
  let indices,centre;
  if (cross) {
    const up=upstream[Math.min(5,upstream.length-1)] ?? i, down=path[Math.min(6,path.length-1)];
    const angle = hit ? (hit.bearing-90)*Math.PI/180 : Math.atan2(row(down,w)-row(up,w), down%w-up%w);
    indices=Array.from({length:61},(_,j)=>i+Math.round(Math.cos(angle)*(j-30))*w-Math.round(Math.sin(angle)*(j-30)));
    centre=30;
  } else {
    indices=[...upstream.slice(0,40).reverse(),...path.slice(0,61)];
    centre=Math.min(40,upstream.length);
  }
  let d=0;
  const samples=indices.map((id,j) => {
    if(j) d+=distance(id,indices[j-1],w);
    return {i:id, d:cross ? (j-centre)*.5 : d, z:height[id]};
  });
  const origin=samples[centre].d;
  return samples.map(p=>({...p,d:p.d-origin}));
}

export const products = {
  shade:["Hillshade","Four light directions · light and shadow",0,100,["#101b25","#17252c","#273e4f","#627878","#b0b9a2","#fff1d2","#fff9e8"]],
  height:["Elevation","m above sea level",0,1,["#103342","#259b99","#b4c479","#c78a52","#fff3d4"]],
  relief:["Local relief","m from local terrain · 5 m smoothing",-2,2,["#0c2243","#124566","#317a9f","#76b3b0","#e7e1bd","#d3a362","#ac6844","#824229","#632921"]],
  slope:["Slope","degrees",0,70,["#193b3c","#65ba91","#ffe5a0","#e15346"]],
  curvature:["Curvature","1/m · hollows positive",-0.6,0.6,["#9a4f26","#fbefd1","#007c99"]],
  area:["Contributing area","m² · logarithmic scale",0,5,["#1b3038","#28565b","#47bbbc","#c1fffb"]],
  flow:["Flow direction","Next cell · grid north at top",0,8,["#f2ab62","#dc6047","#c0529e","#8364cf","#4488ef","#2cc6d7","#37bb82","#d6dc50","#faf2dd"]],
  depth:["Depression depth","m below spill level",0,1,["#303e44","#1c75af","#55eff3","#efffff"]],
};
export function reading(mode,value,maximumFractionDigits=2) {
  if (!Number.isFinite(value) || mode==="flow" && value===255) return "No data";
  if (mode==="flow") return ["E","SE","S","SW","W","NW","N","NE","Outlet"][value];
  const unit={area:" m²",height:" m",relief:" m",slope:"°",depth:" m",curvature:" /m",shade:" /100"}[mode];
  return value.toLocaleString("en-GB",{maximumFractionDigits})+unit;
}

export function ramp(info, mode) {
  if (mode==="height") return info.range;
  if (mode==="area") return [1,100000];
  return products[mode].slice(2,4);
}

export function surface(info, data, mode, minArea, streams, picked, domain=ramp(info,mode), canvas=document.createElement("canvas")) {
  if (canvas.width!==info.width) canvas.width=info.width;
  if (canvas.height!==info.height) canvas.height=info.height;
  const ctx=canvas.getContext("2d"), image=ctx.createImageData(canvas.width,canvas.height);
  const bytes=image.data, band=data[mode], {flags,area}=data;
  const colors=products[mode][4].map(v=>[1,3,5].map(k=>parseInt(v.slice(k,k+2),16)));
  const [lo,hi]=mode==="area" ? domain.map(Math.log10) : domain;
  const lut=Array.from({length:256},(_,j)=>{
    const t=j/255*(colors.length-1), k=Math.min(colors.length-2,Math.floor(t));
    return colors[k].map((v,b)=>v+(colors[k+1][b]-v)*(t-k));
  });
  const wet=[54,223,255], cut=[255,179,93], route=[255,255,255], water=[166,133,255];
  for(let i=0;i<flags.length;i++) {
    const f=flags[i], part=picked?.mask[i] ?? 0;
    if (f===255 || (!(f&1) && !part) || !Number.isFinite(band[i])) continue;
    const value=mode==="area"?Math.log10(Math.max(domain[0],band[i])):band[i];
    let color=mode==="flow" ? colors[value] : lut[Math.max(0,Math.min(255,Math.round((value-lo)*255/(hi-lo || 1))))];
    if (!color) continue;
    if (streams && area[i]>=minArea) color=f&2?cut:wet;
    if (part&2) color=route;
    else if (part&4) color=water;
    const mask=picked?.mask;
    const outline=part===1 && !(mask[i-1]&mask[i+1]&mask[i-info.width]&mask[i+info.width]&1);
    if (outline) color=[6,75,134];
    const mix=part===1 && !outline ? .48 : 0;
    bytes[i*4]=color[0]*(1-mix)+25*mix;
    bytes[i*4+1]=color[1]*(1-mix)+189*mix;
    bytes[i*4+2]=color[2]*(1-mix)+231*mix;
    bytes[i*4+3]=255;
  }
  ctx.putImageData(image,0,0);
  return canvas;
}
