export function wildfireDay(entry) {
  return entry?.comparison ? entry.date : entry?.frame?.periodEnd ?? entry?.date ?? "";
}

export function wildfireWindowStart(entry) {
  return entry?.comparison ? entry.date : entry?.frame?.periodStart ?? entry?.start ?? entry?.date ?? "";
}

export function firesInWindow(features, entry) {
  const end = wildfireDay(entry);
  if (!end) return [];
  const start = wildfireWindowStart(entry);
  return features.filter(({ properties }) => {
    const first = properties.start || properties.visibleFrom;
    const last = properties.end >= first ? properties.end : first;
    return first <= end && last >= start;
  });
}

export function firesCrossed(features, previous, current, windowStart, years) {
  if (!current || previous === current) return [];
  const reset = !previous || current < previous;
  return features.filter(({ properties }) => {
    const start = properties.start || properties.visibleFrom;
    // A jump over an excluded year should not announce its fires.
    if (years?.length && !years.includes(start.slice(0, 4))) return false;
    return start <= current && (reset ? start >= (windowStart || current) : start > previous);
  });
}

// One visibility decision for outlines, active highlights, pop-ups and map clicks.
// A standalone before/after comparison uses its selected perimeter on both maps.
export function visibleFires(features, day, { selectedId, activeIds, comparison } = {}) {
  const visible = new Map();
  if (comparison) {
    if (selectedId) visible.set(selectedId, "selected");
    return visible;
  }
  if (!day) return visible;
  for (const { id, properties } of features) {
    const start = properties.start || properties.visibleFrom;
    if (!start || start > day) continue;
    if (activeIds?.has(id)) visible.set(id, "active");
    else if (id === selectedId) visible.set(id, "selected");
    else if (properties.visibleFrom <= day) visible.set(id, "past");
  }
  return visible;
}
