export function wildfireDay(entry) {
  return entry?.comparison ? entry.date : entry?.frame?.periodEnd ?? entry?.date ?? "";
}

export function firesCrossed(features, previous, current, windowStart) {
  if (!current || previous === current) return [];
  const reset = !previous || current < previous;
  return features.filter(({ properties }) => {
    const start = properties.start || properties.visibleFrom;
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
