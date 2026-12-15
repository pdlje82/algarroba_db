import { useEffect, useRef, useState } from "react";
import { analysisRequest } from "./analysis-request.js";

// An archive reload gets a new manifest. No old analysis can survive into it.
const archives = new WeakMap();

export function useObservations(path, query, token, manifest) {
  const [record,setRecord] = useState(null);
  const [attempt,setAttempt] = useState(0);
  const pending = useRef(null);
  const key = query && path+"|"+query;
  const cached = key && archives.get(manifest)?.get(key);
  const current = record && record.key===key && record.manifest===manifest ? record : null;
  useEffect(()=>{
    if (!key || !token || cached) return;
    const controller = new AbortController();
    const update = fields => {
      if (!controller.signal.aborted) setRecord({key,manifest,...fields});
    };
    update({});
    const timer=setTimeout(async ()=>{
      try {
        const data = await analysisRequest(path,JSON.parse(query),token,controller.signal,
          progress=>update({progress}));
        if (controller.signal.aborted) return;
        if (manifest) {
          if (!archives.has(manifest)) archives.set(manifest,new Map());
          const cache=archives.get(manifest);
          cache.set(key,data);
          if (cache.size>5) cache.delete(cache.keys().next().value);
        }
        update({data});
      } catch (reason) { update({error:reason.message}); }
    },140);
    const stop=()=>{clearTimeout(timer);controller.abort();};
    pending.current=stop;
    return stop;
  },[key,path,query,token,manifest,attempt,cached]);
  function cancel() {
    pending.current?.();
    setRecord({key,manifest,error:"Analysis cancelled. Your saved maps are unchanged."});
  }
  return { ...current, data:cached || current?.data, cancel, retry:()=>setAttempt(n=>n+1) };
}
