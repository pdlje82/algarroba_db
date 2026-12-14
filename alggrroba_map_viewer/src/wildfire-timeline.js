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

export function visibleFireDate(features, day) {
  if (!day) return "0000-00-00";
  let latest = "0000-00-00";
  for (const { properties } of features) {
    if (properties.visibleFrom <= day && properties.visibleFrom > latest) latest = properties.visibleFrom;
  }
  return latest;
}
