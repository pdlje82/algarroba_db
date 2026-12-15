import { area } from "@turf/area";

// Describe the saved footprint. Terrain filters and observation coverage affect
// the analysis, never the size displayed in a location picker.
function surface(value, unit, digits) {
  if (!Number.isFinite(value) || value <= 0) return "";
  const decimals = value < 1 ? 2 : digits;
  const n = value < .01 ? "<0.01" : value.toLocaleString("en-GB", {maximumFractionDigits:decimals});
  return n + " " + unit;
}

function location(name, kind, size, group) {
  const short = name + " · " + kind;
  return {name, kind, size, group, short, label:size ? short + " · " + size : short};
}

export function noteLocation({geometry,properties}) {
  if (geometry.type === "Point") return location(properties.name,"Probe","","Probes");
  return location(properties.name,"ROI",surface(area(geometry)/10000,"ha",1),"Regions of interest");
}

export function municipalityLocation(m) {
  return location(m.name,"Municipality",surface(m.area,"km²",2),"Municipalities");
}
