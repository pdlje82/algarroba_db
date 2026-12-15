import React from "react";

const symbols = {
  Probe: "M12 22S4.5 14.5 4.5 9.5a7.5 7.5 0 1 1 15 0C19.5 14.5 12 22 12 22ZM15 9.5a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  ROI: "M4 5l12-2 5 9-5 9L3 16Z",
  Municipality: "M3 21h18M5 18V9h14v9M3 9l9-6 9 6ZM10 18v-5h4v5",
};

export function LocationBadge({place}) {
  if (!place?.kind) return null;
  const hint = place.kind === "Probe" ? "One point on the source map."
    : (place.kind === "ROI" ? "Your saved region of interest." : "The whole municipal boundary, including land outside the village.") +
      " Area is shown before terrain filters and coverage limits.";
  return <span className="location-badge" data-kind={place.kind} title={hint}>
    <svg aria-hidden="true" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={symbols[place.kind]}/></svg>
    {place.kind}{place.size && " · " + place.size}
  </span>;
}

// Native options stay searchable by name and keep their stable selection IDs.
export function LocationOptions({areas}) {
  return ["Probes","Regions of interest","Municipalities"].map(group => {
    const choices = areas.filter(a=>a.group===group);
    return choices.length ? <optgroup key={group} label={group}>
      {choices.map(a=><option key={a.id} value={a.id}>{a.label}</option>)}
    </optgroup> : null;
  });
}
