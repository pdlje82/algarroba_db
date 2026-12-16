export const fogTypes = {
  all: ["All fog types", "Where could fog form? An hour counts once when any of the three mechanisms fits. Look for pockets in valleys, coastal corridors and mountain slopes."],
  radiation: ["Radiation fog", "On clear, quiet nights the ground loses heat. Air above it cools towards its dew point. Look for cold air collecting in valleys just before sunrise."],
  advection: ["Advection fog", "Wind can carry moist air over a cooler surface. Look for moving, cooling air under low cloud. Local cooling is only a clue to transport, especially inland."],
  orographic: ["Orographic fog", "Moist air cools as the wind pushes it up a slope. If it reaches saturation, cloud can touch the hillside. Compare opposite sides of a ridge."],
};
export const quantities = {
  frequency: ["Frequency", "The share of hours with favourable conditions among hours with usable inputs. A value of 5% means five hours in every hundred. On an hourly map each cell is either favourable or unfavourable."],
  duration: ["Episode duration", "Mean length of consecutive favourable hours. Each selected time window cuts off episodes at its edges. A blank cell has no measurable episode."],
  dominant: ["Dominant mechanism", "Which mechanism accounts for the most favourable hours? This always compares all three. Each overlapping hour goes to upslope flow first, then moving air, then night cooling."],
  humidity: ["Relative humidity", "How close the air is to saturation at its temperature. At 100% the air is saturated. Fog also needs tiny droplets near the ground."],
  spread: ["Dew-point gap", "Air temperature minus dew point. A small gap means a little cooling could bring the air to saturation."],
  speed: ["Wind speed", "Average speed 10 metres above ground. Light winds can let cold air collect, while stronger winds can carry moisture uphill."],
  direction: ["Wind direction", "The most common incoming direction in eight compass sectors, or the actual bearing for one hour. North is 0°, east 90°, south 180° and west 270°. Calm hours are excluded."],
  cloud: ["Low cloud cover", "Average share of the sky covered by low cloud. The cloud may still be well above the ground."],
  cold: ["Cold-air pooling", "A terrain index. Valleys below their surroundings can collect dense, cold air. A hollow 150 metres or more below the local mean scores 100%."],
  exposure: ["Windward exposure", "How often wind blows onto this slope, discounted for shelter from nearby higher terrain. Compare the wind and the opposite hillside."],
  lift: ["Upslope lift", "Share of hours when wind and slope suggest at least 0.2 metres per second of upward motion. Dry air can rise without forming fog."],
  immersion: ["Cloud immersion", "Imagine a level cloud bank between the two heights. Highlighted ground lies within that band. Adjust its base to see which ridges emerge. This is a scenario, independent of weather."],
};
export const initialFog = { perspective:"annual", annual:"month", history:"month", quantity:"frequency",
  first:"2021-01-01", last:"2025-12-31", day:"2025-07-01", month:0, base:900, top:1500 };
export const monthNames = "January February March April May June July August September October November December".split(" ");
const seasons = [["Winter", [12,1,2]], ["Spring", [3,4,5]], ["Summer", [6,7,8]], ["Autumn", [9,10,11]]];
const iso = d => new Date(d).toISOString().slice(0,10);
const hourText = h => String(h).padStart(2, "0") + ":00";
export const hourly = s => s.perspective === "daily" || (s.perspective === "history" && s.history === "hour");
export const staticFog = s => ["immersion", "cold"].includes(s.quantity);
export const fogRange = s => s.first.slice(0,4) + (s.first.slice(0,4) === s.last.slice(0,4) ? "" : "–" + s.last.slice(0,4));
export function fogFrames(s, revision, type) {
  const {first, last, base, top, quantity} = s;
  const frame = (label, a=first, b=last, mask=4095, hour=24, tick=label) => {
    const asset = ["fog", revision, type, quantity, a.replaceAll("-",""), b.replaceAll("-",""), mask.toString(16), hour, base, top].join("-");
    return { asset, captured:b, label, tick, minZoom:5, maxZoom:8, fog:true, hour,
      periodStart:a, periodEnd:b, composite:s.perspective !== "history" || staticFog(s) };
  };
  if (staticFog(s)) return [frame(quantity === "cold" ? "Local relief" : base + "–" + top + " m")];
  const hours = Array.from({length:24}, (_, h) => h);
  if (s.perspective === "daily") return hours.map(h => frame(hourText(h) + " UTC · " +
    (monthNames[s.month - 1] || "All months"), first, last, s.month ? 1 << (s.month - 1) : 4095, h, hourText(h)));
  if (s.perspective === "annual") {
    if (s.annual === "season") return seasons.map(([name, months]) => frame(name, first, last,
      months.reduce((v, m) => v | (1 << (m - 1)), 0)));
    if (s.annual === "month") return monthNames.map((name,i) => frame(name, first, last, 1 << i, 24, name.slice(0,3)));
    return [frame(s.annual === "year" ? "All months · " + fogRange(s) : first + " – " + last)];
  }
  if (s.history === "hour") {
    const day = [first, s.day, last].sort()[1];
    const needsPrevious = quantity === "dominant" || (quantity === "frequency" && ["all","advection"].includes(type));
    return hours.filter(h => !(day === "2021-01-01" && !h && needsPrevious))
      .map(h => frame(day + " · " + hourText(h) + " UTC", day, day, 4095, h, hourText(h)));
  }
  const frames = [];
  for (let a = first; a <= last;) {
    const d = new Date(a), y = d.getUTCFullYear(), m = d.getUTCMonth();
    const next = iso(s.history === "year" ? Date.UTC(y+1, 0) : s.history === "month" ? Date.UTC(y,m+1) : +d + 86400000);
    const b = next > last ? last : iso(Date.parse(next) - 86400000);
    const title = s.history === "year" ? String(y) : s.history === "month" ? monthNames[m] + " " + y : a;
    frames.push(frame(title, a, b, 4095, 24, s.history === "year" ? title : a.slice(0,7)));
    a = next;
  }
  return frames;
}

export function withFog(layers, status, settings) {
  if (!status) return layers;
  const {quantity} = settings;
  const scale = status.scales?.[quantity];
  return layers.concat(Object.entries(fogTypes).map(([type, [title, description]]) => ({
    id:"fog-"+type, title, description, kind:"event", group:"Water, moisture and climate",
    fog:{type, quantity, status}, resolution:490, legend:scale?.legend || [],
    note:quantities[quantity][1], unit:scale?.unit, source:"ERA5 via Open-Meteo · IGN MDT05",
    sourceUrl:"https://open-meteo.com/en/docs/historical-weather-api",
    frames:status.ready ? fogFrames(settings, status.revision, type) : [],
  })));
}
