import plantations from "../data/gador-plantations.geojson?url";
import projects from "../data/gador-projects.geojson?url";
import postfire from "../data/gador-postfire.geojson?url";
import { clipRecords } from "./gador.js";

// The local inventory contains thousands of vertices. Decode and clip once
// per study selection, off the animation thread. No provider calls at runtime.
self.onmessage = async ({ data: boundary }) => {
  try {
    const collections = await Promise.all([plantations, projects, postfire].map(async url => {
      const response = await fetch(url);
      if (!response.ok) throw new Error("Missing overlay.");
      return (await response.json()).features;
    }));
    self.postMessage({ records: clipRecords(collections.flat(), boundary) });
  } catch {
    self.postMessage({ error: true });
  }
};
