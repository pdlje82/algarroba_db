const hourMs = 3600000;
const local = new Intl.DateTimeFormat("en-GB", {
  timeZone:"Europe/Madrid", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit",
});

export function localHour(value) {
  const date = new Date(value);
  return value != null && Number.isFinite(+date) ? local.format(date) : "Unknown time";
}

// Rank future and ongoing windows only. The shared area must pass the threshold
// every hour. Independent site totals cannot establish spatial agreement.
export function visitWindows(hours, threshold, now) {
  const windows = [];
  let active;
  hours.forEach(({time, both, coverage}, index) => {
    const start = Date.parse(time);
    if (!Number.isFinite(start) || start + hourMs <= now || !(coverage > 0) ||
        !Number.isFinite(both) || both < threshold) {
      active = null;
      return;
    }
    if (active?.end !== start) {
      active = {index, start, duration:0, total:0};
      windows.push(active);
    }
    active.end = start + hourMs;
    active.duration++;
    active.total += both;
  });
  return windows.sort((a,b) => b.duration-a.duration || b.total-a.total || a.start-b.start);
}

export function freshness({start, retrieved, hours}, now) {
  const last = Date.parse(hours?.at(-1)?.time) + hourMs;
  const end = Number.isFinite(last) ? last : Date.parse(start) + 48 * hourMs;
  if (end <= now) return "Expired";
  const age = now - Date.parse(retrieved);
  if (!Number.isFinite(age) || age < -hourMs) return "Check time";
  if (age >= 12*hourMs) return "Refresh advised";
  return "";
}
