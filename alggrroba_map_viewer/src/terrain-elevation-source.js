import maplibregl from "maplibre-gl";
import { fineZoom, firstLocalZoom } from "./terrain-elevation.js";

const sources=new Map();
let sequence=0;
const cancelled=()=>new DOMException("Terrain request cancelled","AbortError");

// Keep the regional overview cheap. No worker or local raster reads until a
// close-up needs them. A split view shares the same worker and survey cache.
maplibregl.addProtocol("studyground",async ({url},{signal})=>{
  const [key,z,x,y]=new URL(url).pathname.slice(1).split("/");
  const source=sources.get(key);
  if (!source || signal.aborted) throw cancelled();
  if (+z<firstLocalZoom) {
    const response=await fetch(source.template.replace("{z}/{x}/{y}",[z,x,y].join("/")),{signal});
    if (!response.ok) throw new Error("Missing regional tile.");
    return {data:await response.arrayBuffer()};
  }
  return source.request(+z,+x,+y,signal);
});

export function elevationSource(dem,surveys,notify) {
  const key=[dem.revision,...surveys.map(row=>row.key)].join(".");
  let source=sources.get(key);
  if (!source) {
    const template=dem.tiles[0], jobs=new Map();
    let worker;
    function stop() {
      worker?.terminate();
      worker=null;
      for (const job of jobs.values()) job.reject(cancelled());
      jobs.clear();
    }
    function start() {
      const thread=new Worker(new URL("./terrain-elevation-worker.js",import.meta.url),{type:"module"});
      thread.onmessage=({data})=>{
        if (data.warning) {
          notify("Could not read the survey for "+data.warning+". Using regional heights there.");
          return;
        }
        const job=jobs.get(data.id);
        if (!job) { data.image?.close(); return; }
        jobs.delete(data.id);
        if (data.error) job.reject(new Error("Missing regional elevation tile."));
        else job.resolve({data:data.image});
      };
      thread.onerror=()=>{
        stop();
        notify("Cannot prepare the local elevation tiles. Using regional terrain.",true);
      };
      thread.postMessage({surveys,template,maxZoom:dem.maxZoom});
      return thread;
    }
    function request(z,x,y,signal) {
      if (!worker) {
        try { worker=start(); }
        catch {
          notify("This browser cannot prepare local elevation tiles. Using regional terrain.",true);
          throw cancelled();
        }
      }
      const id=++sequence;
      const abort=()=>{
        if (!jobs.has(id)) return;
        worker.postMessage({cancel:id});
        jobs.get(id).reject(cancelled());
        jobs.delete(id);
      };
      return new Promise((resolve,reject)=>{
        jobs.set(id,{resolve,reject});
        signal.addEventListener("abort",abort,{once:true});
        worker.postMessage({id,z,x,y});
      }).finally(()=>signal.removeEventListener("abort",abort));
    }
    source={template,request,stop,users:0};
    sources.set(key,source);
  }
  source.users++;
  return {
    tiles:["studyground://local/"+key+"/{z}/{x}/{y}"], maxzoom:fineZoom,
    close() {
      if (!--source.users) {
        source.stop();
        sources.delete(key);
      }
    },
  };
}
