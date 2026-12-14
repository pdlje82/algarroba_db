import { cycles, monthLabel } from "./rain-choices.js";

const source = "CSIC PTI-grid daily precipitation, based on AEMET weather station observations.";
const grid = "CSIC estimates rainfall between stations on a 0.025° grid (about 2.5 km). Nearby plots can share the same estimate.";
const complete = "A total needs every day of each selected month. Blank cells lack complete data.";
const direction = "Brown means drier, blue means wetter and near-white means little change.";

function guide(use, processing, compare) {
  return { source, preprocessing: grid, processing, use, compare };
}

const totals = {
  annual: "Compare calendar years from January through December. A year still in progress is excluded.",
  hydro: "Follow a water year from October to September to keep the wet season together.",
  winter: "Compare wet-season precipitation from December through February, including the previous December.",
  spring: "Compare March through May rainfall with the timing of spring greening.",
  summer: "Check how much rain fell from June through August during the dry season.",
  autumn: "Compare September through November rainfall as vegetation starts to recover from summer drought.",
  custom: "Compare the same selected months across years.",
};

function years(pair) {
  return pair[0] === pair[1] ? String(pair[0]) : pair.join("–");
}

export function rainGuide(item, settings = {}) {
  if (item.id === "eco-rain-daily") return guide(
    "See how much rain fell on a specific day in millimetres. Use this to check individual storms and breaks in a dry spell.",
    "The viewer displays the daily PTI-grid estimate for each cell. Zero means the estimated rainfall was 0 mm. Blank cells have no value.",
    "Monthly rainfall adds all days together. The dry-spell chart counts consecutive days below its rainfall threshold.",
  );
  if (item.id === "eco-rain") return guide(
    "See the total rain in millimetres for each complete calendar month. Compare rainfall with greenness in the months that follow.",
    "The viewer adds daily rainfall within each month. " + complete,
    "Rainfall anomaly compares each month with its usual total. Annual rainfall combines twelve complete months.",
  );
  if (item.id === "eco-rain-anomaly") return guide(
    "See how much wetter or drier a month was than usual, in millimetres. Positive values mean more rain than usual.",
    "The viewer subtracts the 2008–2025 mean for that calendar month from its total. Each cell needs at least ten complete examples of that month.",
    "Monthly rainfall shows the actual amount. Rainfall change compares the averages of two periods.",
  );
  if (!item.id.startsWith("eco-rain-")) return;
  const key = item.id.slice("eco-rain-".length);
  const frame = item.frames?.[0] || {};
  const months = frame.months || cycles[key]?.[1] || settings.months;
  const period = months?.length ? monthLabel(months) : "the selected months";
  const crossYear = months?.[0] > months?.at(-1)
    ? " Each period is labelled by the year in which it ends." : "";
  if (totals[key]) return guide(
    totals[key] + " Totals are in millimetres.",
    "The viewer adds monthly rainfall for " + period + "." + crossYear + " " + complete,
    "Monthly rainfall shows individual months. Rainfall change compares average totals for two sets of years.",
  );
  const a = frame.periodA || settings.periodA;
  const b = frame.periodB || settings.periodB;
  const trend = frame.trendYears || settings.trendYears || settings.trend;
  const span = trend ? " over " + years(trend) : " over the selected years";
  const limit = Number.parseFloat(item.legend?.at(-1)?.text);
  const saturation = Number.isFinite(limit) && limit > 0
    ? " The colours stop getting darker at ±" + limit + (key === "trend" ? " mm per decade." : " mm.") : "";
  if (key === "difference") return guide(
    "Average rainfall for " + period + " in " + (b ? years(b) : "the later period") +
      " minus the average in " + (a ? years(a) : "the earlier period") + ", in mm. " + direction,
    "Each year contributes one total for the same months. Both averages require every selected year." + crossYear +
      " A value of −50 mm means those months received 50 mm less rain on average in the later years." + saturation,
    "Rainfall trend estimates the rate of change per decade. Rainfall change compares two averages and ignores the order of years within each period.",
  );
  if (key === "share") return guide(
    "See whether " + period + " gained or lost a share of the year’s rain between " +
      (a ? years(a) : "the earlier period") + " and " + (b ? years(b) : "the later period") +
      ". Blue means a larger share and brown a smaller share.",
    "For each period, divide mean seasonal rainfall by mean annual rainfall. A shift from 20% to 25% is +5 percentage points. " +
      "Winter groups January, February and December of the same year, so the four shares add to 100%. A zero annual mean leaves a blank cell.",
    "A season can gain share even as it dries if other seasons dry faster. Check the amounts in mm alongside the shares.",
  );
  if (key === "relative") return guide(
    "How fast " + period + " rainfall changed" + span + ", as a percentage of the average for those same years per decade. " + direction,
    "The viewer divides the Theil–Sen slope per decade by the selected years’ mean and multiplies by 100. " +
      "A loss of 10 mm per decade at a mean of 200 mm is −5% per decade. A zero mean stays blank. Very dry seasons can give large percentages." + crossYear,
    "Rainfall trend shows mm per decade. Dim uncertain mutes cells whose 95% slope interval includes zero. " +
      "The interval assumes independent years and applies to each cell separately.",
  );
  if (key === "trend") return guide(
    "Rate of change in " + period + " rainfall" + span + ", in mm per decade. " + direction,
    "The viewer compares every pair of complete years and divides the difference in rainfall by the years between them. " +
      "It takes the median rate (Theil–Sen) and scales it to ten years. Each cell needs at least ten complete years." + crossYear + saturation,
    "Rainfall change compares two period averages. Dim uncertain mutes cells whose 95% slope interval includes zero. Unusually wet or dry years near either end can influence a short record.",
  );
  if (key === "confidence") return guide(
    "Check the direction of the " + period + " rainfall trend" + span +
      ". Brown indicates drying and blue indicates wetting. Neutral means the direction is uncertain.",
    "The viewer checks whether the 95% interval for the Theil–Sen slope lies entirely below or above zero. It assumes independent years and tests each cell separately, without a correction for multiple comparisons." + crossYear,
    "Rainfall trend shows the estimated rate in mm per decade. A neutral confidence cell can still have a large estimated change.",
  );
}
