export const monthNames = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
export const cycles = {
  annual: ["Calendar year", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]],
  hydro: ["Water year", [10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8, 9]],
  winter: ["Winter", [12, 1, 2]],
  spring: ["Spring", [3, 4, 5]],
  summer: ["Summer", [6, 7, 8]],
  autumn: ["Autumn", [9, 10, 11]],
};

export function orderedMonths(months, first) {
  const offset = m => (m + 12 - first) % 12;
  return [...months].sort((a, b) => offset(a) - offset(b));
}

export function monthLabel(months) {
  const names = months.map(m => monthNames[m - 1]);
  if (months.length >= 3 && months.every((m, i) => !i || m === months[i - 1] % 12 + 1)) {
    return names[0] + "–" + names.at(-1);
  }
  return names.join(", ");
}

export function totalLayer(months) {
  const base = Object.keys(cycles).find(key => cycles[key][1].join() === months.join());
  return "eco-rain-" + (base || "custom");
}

export function completeYears(frames, months) {
  if (!months.length) return [];
  const observed = new Set(frames.map(f => f.captured.slice(0, 7)));
  const years = [...new Set(frames.map(f => Number(f.captured.slice(0, 4))))].sort((a, b) => a - b);
  return years.filter(year => months.every(m =>
    observed.has(String(year - Number(m > months.at(-1))) + "-" + String(m).padStart(2, "0"))
  ));
}

export function splitYears(years) {
  const half = Math.floor(years.length / 2);
  return {
    periodA: [years[0], years[half - 1]],
    periodB: [years[half], years.at(-1)],
    trend: [years[0], years.at(-1)],
  };
}

export function validateYears(years, { periodA, periodB, trend }) {
  if (years.length < 10) return "Choose months with at least ten complete years.";
  for (const [from, to] of [periodA, periodB, trend]) {
    if (from > to) return "The first year must precede or equal the last.";
    for (let year = from; year <= to; year++) {
      if (!years.includes(year)) return "Incomplete data for " + year + ". Change the period or selected months.";
    }
  }
  if (periodA[1] >= periodB[0]) return "The earlier period must finish before the later one starts.";
  if (trend[1] - trend[0] < 9) return "Select at least ten years for a trend.";
  return "";
}
