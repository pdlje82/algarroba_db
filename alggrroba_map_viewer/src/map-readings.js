// The heading already gives the purpose. These examples explain the displayed
// values. Keep the numbers and colours in the key tied to the actual product.
const greenness = "Deeper green generally means more green vegetation. Compare the same season at the same place. Grass after rain can be as green as tree crowns. Check crown cover and height for structure.";
const light = "Trace paired bright and dark strips to find ridges and gullies. A dark patch can be high ground facing away from the simulated light. Check Elevation for height and Slope for steepness.";
const treeScore = "Brown through green ranks the strength of the selected tree evidence. A value of 80 means 80 points out of 100. It gives neither the percentage of land under trees nor the probability of finding one. Compare evidence quality before comparing years.";
const support = "Read this beside the score. More blue means more support. For example, two places can both score 80, yet only one may have several inputs that agree. Low support can mean missing inputs or disagreement. High support can still reflect a shared source error.";
const canopy = "A reading of 40% means crowns are estimated to cover about two fifths of the ground. It gives no tree count or height. Check the survey year, especially near a fire or a switch in the data source.";
const height = "The unit is metres above the ground. A height of 4 m says nothing about the height of the hillside above sea level. Compare with crown cover to distinguish tall scattered vegetation from dense cover.";
const example = {
  elevation:"Read metres above sea level. Two cells at 800 m and 850 m differ in height by 50 m. Their horizontal separation determines how steep the land is between them.",
  hillshade:light, relief:light,
  slope:"Larger angles indicate steeper ground. At 45° the surface rises one metre per horizontal metre along the steepest line. Use Slope aspect to find the direction it faces.",
  aspect:"Read clockwise from north. Both 0° and 360° face north, 90° east, 180° south and 270° west. On almost level ground a small height error can change this direction.",
  runoff:"A reading of 10 ha means that ten hectares of terrain drain towards this cell in the model. A channel can carry water through rapidly. For possible storage, check Depression depth in Local terrain.",
  watercourses:"A line marks a mapped channel. Flow can be seasonal. Compare with Potential runoff paths for branches that only appear in the terrain model.",
  ndvi:greenness,
  "ndvi-3day-hls":"A three-day window groups satellite observations. A value of 0.6 indicates a stronger greenness signal than 0.3. Check how much of the window was observed before attributing a sudden change to the vegetation.",
  "ndvi-monthly-fused":greenness,
  ndmi:"Brown marks lower moisture index values and blue higher ones. The index has no units. A reading of 0.3 cannot be converted directly to water content. Compare similar plant cover on similar dates and check recent rain.",
  "eco-annual":"Each cell shows the middle greenness value of its observed months. Dark green can reflect several green seasons. Compare summer and winter to see when the vegetation stayed green.",
  "eco-amplitude":"Orange marks a wider seasonal range. An upper value of 0.60 and a lower one of 0.25 give a swing of 0.35. Check Seasonal contrast to see which season was greener.",
  "eco-summer":"Green indicates a strong July–September signal. Compare nearby orchards, canopy and vegetation height before attributing a green patch to evergreen forest.",
  "eco-winter":"The year includes the preceding December. Green in winter followed by a much paler summer can indicate short-lived growth after rain.",
  "eco-contrast":"Blue means winter was greener and pink means summer was greener. If winter reads 0.45 and summer 0.30, the difference is +0.15. Check both seasonal maps where the difference is close to zero.",
  "eco-median":"The label marks the final year of three. Annual values of 0.20, 0.50 and 0.35 give 0.35. Neighbouring map years share two years of observations.",
  "eco-stability":"Dark blue means little variation between years. Orange means greater variation. Check the three-year greenness level. A bare surface can be just as stable as evergreen vegetation.",
  "eco-trend":"Blue means greening and pink means declining greenness. A slope of +0.05 means the annual index typically rose by 0.05 per decade. Look at individual years for a sudden disturbance that could influence the trend.",
  "eco-sensitivity":"Blue means filling gaps raised the annual median and pink means it lowered it. A change from 0.30 to 0.34 gives +0.04. A value near zero can hide changes in individual months.",
  "eco-quality":"Green marks a larger share of observed months. Nine observed months give 75%. If the missing months include a whole season, annual indicators can still be blank.",
  "eco-score":treeScore, "eco-history-score":treeScore,
  "eco-support":support, "eco-history-support":support,
  "eco-canopy":canopy, "eco-height":height,
  "eco-hatch":"Hatching flags a score below 70 points of support. Inspect Evidence quality to distinguish a well-supported cell from one with no score.",
  "eco-orchards":"Orange marks areas mapped as orchards in 2007. Grey includes ambiguous or other land uses. Check recent photographs before assuming that those trees are still there.",
  "eco-controls":"Blue cells are the unburned comparison sites. Orange marks burned ground. The two numbers in the key label groups. A blue patch can supply several matches.",
  "eco-recovery":"If expected greenness is 0.50 and measured greenness is 0.40, that month reaches 80%. Above 100% means greener than expected. Check canopy and height before concluding that woodland returned.",
  "eco-discrepancy":"Red means greenness is further along than canopy recovery. Greenness at 90% and canopy at 50% give +40 percentage points. Purple means canopy is further along. Near zero can also mean both are still low.",
  wildfires:"Solid red traces official fire perimeters and dashed red traces provisional satellite outlines. Gold draws attention to the active fire. A point alone gives a reported location. The mapped outline cannot tell you how severely each part burned.",
  "wildfire-ndvi":"Read the change as after minus before. A fall from 0.55 to 0.25 gives −0.30. Red marks a decline, pale tones little change and green a gain. Only pixels clear on both dates contribute to the paired comparison.",
  "eco-rain-anomaly":"A brown cell at −20 mm received 20 mm less than usual for this calendar month. A blue cell at +20 mm received 20 mm more. Compare with the monthly total to see how much actually fell.",
  "eco-rain-trend":"A value of −20 mm per decade means the fitted rate falls by 20 mm over ten years. Individual wet years can still occur. Check Trend confidence and try moving the start year.",
  "eco-rain-relative":"A decline of 10 mm per decade is −5% against a 200 mm average, but −10% against 100 mm. Compare with the trend in millimetres, especially in dry summers.",
  "eco-rain-difference":"If the earlier period averaged 400 mm and the later one 350 mm, the map reads −50 mm. The same change can come from a steady decline or a few unusual years.",
  "eco-rain-share":"If summer supplied 20% of annual rain before and 25% later, the change is +5 percentage points. Summer can gain share even as it dries if other seasons dry faster.",
  "eco-rain-confidence":"An interval from −30 to +5 mm per decade includes zero. Its direction is unresolved even if the estimated trend is negative. Check Rainfall trend for the size of the change.",
};

const monthly = {
  difference:["Seasonal difference","Green means greener than usual for the same calendar month and red means less green. A value of 0.42 against a usual 0.32 gives +0.10. The reference is the 2017–2025 monthly median with five or more usable years."],
  observed:["Observed only","Only directly observed monthly values appear. A gap here that has colour in Monthly NDVI is an estimate. Blank does not mean bare ground."],
  evidence:["Evidence","Green marks observed values, gold linear estimates and purple seasonal estimates. Grey indicates insufficient evidence. These are source categories. Switch to Monthly NDVI to see the greenness level."],
};

export function mapReading(item,guide,view) {
  const id=item.id.replace(/^(?:eco-)?regional-tree-[a-f0-9]{16}-/,"eco-");
  const variant=id==="ndvi-monthly-fused" && monthly[view];
  const legend=(variant && item.ndviSeries?.views?.[view]?.legend) || item.legend || [];
  const interpretation=variant?.[1] || example[id] || (id.startsWith("eco-rain") &&
    "Follow the key from low to high totals. A value of 20 mm represents 20 litres of rain per square metre over the labelled period. Zero means no estimated rain. A blank cell lacks a complete result. Nearby probes can share a roughly 2.5 km grid cell.");
  return {
    title:variant?.[0] || "this map", legend,
    sections:[
      ["Reading the values",interpretation || guide.processing],
      [interpretation ? "What to check" : "Compare with",guide.compare],
    ],
  };
}
