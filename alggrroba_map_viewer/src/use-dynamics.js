import { useEffect, useMemo, useRef, useState } from "react";
import { scopeDynamicsLayer } from "./regional-dynamics.js";

// A vegetation release changes layer frames only. Replacing the whole archive
// would remount both maps, reset playback and restart unrelated analyses.
export function useDynamics(region, playing, read) {
  const [status,setStatus]=useState(region?.dynamics);
  const [snapshot,setSnapshot]=useState(null);
  const paused=useRef(!playing);
  paused.current=!playing;
  useEffect(()=>{
    if (!region?.dynamics || !region.municipalities.some(m=>m.area>m.overlap)) return;
    let timer;
    let published=region.dynamics.revision;
    const controller=new AbortController();
    const {signal}=controller;
    async function check() {
      let delay=15000;
      try {
        const next=await read("/api/eco/dynamics-status",signal);
        if (signal.aborted) return;
        if (next.state==="running") delay=5000;
        setStatus(next);
        if (paused.current && next.revision!==published) {
          const release=await read("/api/eco/dynamics-layers",signal);
          if (signal.aborted || !paused.current || release.key!==region.key) return;
          const replacements=new Map(release.layers.map(layer=>[layer.id,scopeDynamicsLayer(layer,region)]));
          setSnapshot(replacements);
          published=release.dynamics.revision;
        }
      } catch {
        if (!signal.aborted) setStatus({state:"error",error:"Could not refresh the local maps. Retrying automatically."});
      } finally {
        if (!signal.aborted) timer=setTimeout(check,delay);
      }
    }
    timer=setTimeout(check,2500);
    return ()=>{ clearTimeout(timer); controller.abort(); };
  },[region,read]);
  return {status,snapshot};
}

export function useUpdatedLayers(layers,snapshot) {
  return useMemo(()=>{
    if (!snapshot) return layers;
    const all=new Map(layers.map(l=>[l.id,l]));
    for (const [key,layer] of snapshot) all.set(key,layer);
    return [...all.values()];
  },[layers,snapshot]);
}
