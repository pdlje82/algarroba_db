// The original 30 m vegetation series and individual 10 m regional studies
// have different inputs, especially for tree scores and their support.
const monthly = "Monthly NDVI from USGS Landsat, Copernicus Sentinel-2 and NASA HLS on the 30 m grid.";
const observed = "The main map uses calibrated months with direct observations. Validated maps also have a separate band with supported gap estimates. Provisional regional maps use observations alone.";
const validYear = "A cell needs observations in at least nine calendar months. At least two months must be observed in each season, July–September and the preceding December–February.";
const threeYears = "The viewer uses three consecutive annual NDVI medians ending in the displayed year. It excludes cells with a mapped fire in those years.";
const fireData = "Observed monthly NDVI, mapped fire perimeters and local terrain. The viewer also uses pre-fire land use when available.";
const treeData = "The 10 m score uses dated crown cover, laser survey heights and indicators of summer greenness, seasonal fluctuation and three-year variability. Mainland cover uses Su et al. for 2017–2021 and can use Copernicus Tree Cover Density for later years.";
const treeInputs = "The model scales the selected indicators to a common range for each year. Nine 10 m cells share one 30 m greenness value.";
const historicalData = "The 30 m model can use CSIC forest estimates, local cover and LiDAR surveys, GLAD canopy height, NASA GFCC or Copernicus TCD cover, GPW median vegetation height and indicators from monthly NDVI.";
const historicalInputs = "CSIC estimates cover and height from Landsat and laser data. Gaps use local averages where at least five of nine 10 m cells are available. GLAD can supply missing tree heights. Cover maps use their scene years or labelled reference periods. Where both canopy inputs are missing, GPW supplies modelled median vegetation height. Shrubs can contribute to that estimate.";
const supportCalculation = "The available share of selected weight is multiplied by one minus the weighted standard deviation of the scaled inputs, then expressed on a 0–100 scale.";

function guide(source, preprocessing, processing, use, compare) {
  return { source, preprocessing, processing, use, compare };
}

function annual(processing, use, compare) {
  return guide(monthly, observed + " " + validYear, processing, use, compare);
}

const vegetation = {
  "eco-annual": annual(
    "The viewer takes the median of the available monthly NDVI values from January through December.",
    "Compare typical greenness between years. A high annual value can come from trees, shrubs or crops.",
    "Monthly NDVI shows when greenness peaked. Three-year greenness smooths unusually wet or dry years.",
  ),
  "eco-amplitude": annual(
    "The viewer subtracts the 10th percentile of monthly NDVI from the 90th. This limits the influence of a single extreme month.",
    "Find places that green up and dry out strongly within a year. Larger NDVI differences mean greater fluctuation.",
    "Seasonal contrast tells you which season was greener. Three-year variability compares different years.",
  ),
  "eco-summer": annual(
    "The viewer takes the median NDVI for July, August and September.",
    "Find vegetation that stays green through summer. Irrigation can produce the same signal as persistent woody cover.",
    "Compare winter greenness for the seasonal difference and crown cover for evidence of trees.",
  ),
  "eco-winter": annual(
    "The viewer takes the median NDVI from December of the previous year through February of the displayed year. If December is missing, January and February must both be observed.",
    "Identify winter growth, including grasses that turn green after rain.",
    "Summer persistence shows which areas stay green later in the dry season.",
  ),
  "eco-contrast": annual(
    "The viewer subtracts the July–September median NDVI from the preceding December–February median. A winter value of 0.45 and a summer value of 0.30 give a contrast of +0.15 NDVI.",
    "Positive values mean greener winters. Negative values mean greener summers. Near zero can mean consistently green or consistently bare.",
    "Seasonal fluctuation measures the range across the year, including peaks in spring or autumn.",
  ),
  "eco-median": annual(
    threeYears + " The middle of the three values sets the result.",
    "Compare typical greenness across three-year periods while reducing the effect of one unusual year.",
    "Annual greenness preserves single-year changes. Three-year variability measures how much the years differ.",
  ),
  "eco-stability": annual(
    threeYears + " The map shows their standard deviation in NDVI units. Both tree models can use smaller differences as evidence of stable greenness.",
    "Find areas with similar greenness from year to year. Low variability can also occur on persistently bare land.",
    "Three-year greenness gives the typical level. Seasonal fluctuation measures variation within a year.",
  ),
  "eco-trend": annual(
    "With at least eight valid years, the viewer calculates the NDVI change per decade for every pair of years and takes the median slope (Theil–Sen). Fire years remain included.",
    "Find long-term gains or losses in annual greenness. Fire, irrigation and land-use changes can all influence the slope.",
    "Annual greenness shows individual years. Rainfall trend uses millimetres per decade and a coarser grid.",
  ),
  "eco-quality": guide(
    monthly, observed,
    "The viewer counts calendar months with a calibrated direct observation and divides by 12. It can show a percentage even where the annual greenness map lacks enough observations.",
    "Check how much of the year has direct observations. A value of 75% means nine observed months, 0% means none. Blank cells have no result.",
    "Gap sensitivity shows how much the annual result changes when supported estimates are included.",
  ),
  "eco-sensitivity": guide(
    monthly, validYear + " Both the observed and gap-filled series must pass these checks.",
    "The viewer subtracts the observed-only annual median NDVI from the median including supported estimates. Cells without both results remain blank.",
    "Check how gap filling affects annual greenness. Positive values mean estimates raise the annual median, and negative values mean they lower it.",
    "Observation quality counts measured months. A small difference here can still hide changes in individual months.",
  ),
  "eco-controls": guide(
    fireData,
    "The viewer excludes repeat burns from matching and searches for unburned cells 60 m to 2 km outside the fire.",
    "It pairs cells by pre-fire seasonal NDVI, elevation, slope, aspect and available land use. Several burned cells can share one reference.",
    "Check the comparison sites for a fire study. Blue marks nearby unburned reference cells. Orange shows the mapped burn within the study area.",
    "Greenness recovery uses the matched subset. The wildfire overlay shows the catalogue of events.",
  ),
  "eco-recovery": guide(
    fireData,
    "Each calendar month needs three observations in the five pre-fire years. The viewer adjusts its median by the change at a matched unburned cell.",
    "For years after ignition the map shows the median of monthly observed NDVI as a percentage of expected NDVI. It requires nine usable months, including summer and winter observations, and omits expected NDVI below 0.1.",
    "See where greenness has returned after fire. At 100% it matches the local seasonal expectation. Grass or shrubs can reach that level before trees return.",
    "The matched areas map shows the reference sites. The greenness–canopy gap checks whether crown cover has kept pace.",
  ),
  "eco-discrepancy": guide(
    "Greenness recovery and annual tree crown cover for the same fire and year.",
    "The viewer averages nine 10 m canopy cells per 30 m cell. It requires complete data and at least 10% cover in the latest available year within three years before ignition.",
    "The viewer subtracts current canopy as a percentage of pre-fire canopy from greenness recovery. The result is in percentage points.",
    "Find places where greenness has recovered faster than tree crowns. Positive gaps can flag grass or shrub regrowth for closer inspection.",
    "The two measures have different baselines. Check the original crown cover and greenness recovery maps before interpreting a gap.",
  ),
  "eco-orchards": guide(
    "REDIAM MUCVA25 land-cover survey of Andalucía from 2007.",
    "Survey polygons record agricultural land use. Some woody crop classes are ambiguous.",
    "The viewer maps olive, citrus and fruit cultivation in orange on the 10 m grid. Grey includes other surveyed land and ambiguous classes.",
    "Identify places where orchards could explain tree cover or summer greenness. Land use may have changed since 2007.",
    "This historical context has no weight in the tree score. Check recent aerial photos for current land use.",
  ),
  "eco-score": guide(
    treeData, treeInputs,
    "Edit model shows the source values and how they contribute to each score. A cell needs canopy or height. Missing inputs normally redistribute their weights. Require all selected inputs leaves incomplete cells blank.",
    "Rank possible tree cover from 0 to 100. A score of 80 does not mean an 80% chance of trees. Irrigated crops and shrubs can also score highly.",
    "Evidence quality shows how well the inputs agree. Compare similar survey coverage across years and check aerial photos.",
  ),
  "eco-support": guide(
    treeData, treeInputs,
    supportCalculation,
    "Check whether the tree score draws on enough evidence and whether its indicators agree. High support alone cannot establish accuracy.",
    "Tree evidence score ranks possible tree cover. Hatching flags support below 70 points.",
  ),
  "eco-history-score": guide(
    historicalData, historicalInputs,
    "The score combines selected inputs for each reference year from 2008. Each cell needs tree cover or height. Gaps stay blank across years. Available weights rescale unless you require all selected inputs.",
    "Explore historical tree evidence from 0 to 100. Blank areas lack enough data. A higher score can reflect a change in sources or coverage.",
    "Check historical evidence quality and compare the same cells with similar sources. Gaps in early Landsat scenes can create stripes where the available inputs change. Compare with the Structure only preset to check the influence of greenness. A reference period can span a wildfire.",
  ),
  "eco-history-support": guide(
    historicalData, historicalInputs,
    supportCalculation,
    "Check how much of the selected evidence is available and how closely the inputs agree. High support alone cannot establish accuracy.",
    "Read alongside the 30 m historical score. Forest estimates and NDVI can share Landsat inputs. Agreement between them provides limited independent evidence.",
  ),
  "eco-hatch": guide(
    "Evidence quality for the same year as the tree evidence score.", treeInputs,
    "The viewer hatches scored cells with support below 70 out of 100. Cells without a score stay unmarked.",
    "Locate tree scores with limited or conflicting evidence.",
    "Evidence quality shows the full range of support values.",
  ),
};

const copernicusCanopy = guide(
  "Copernicus Land Monitoring Service Tree Cover Density.",
  "The annual 10 m product estimates the percentage of ground covered by tree crowns, including agricultural trees.",
  "The viewer aligns the source cells to the study grid by nearest neighbour. The midyear date represents the whole year.",
  "Compare annual tree crown cover from 0 to 100%. The estimates can smooth short-term changes, so avoid using the fire year as a baseline.",
  "Vegetation height measures metres above ground. Aerial photos help distinguish orchards from forest.",
);

const canopy = guide(
  "Su et al. (2025) Iberian tree coverage estimates for 2017–2021.",
  "The authors trained a model on GEDI laser observations using Sentinel-1 radar and Sentinel-2 optical imagery.",
  "The viewer clips annual 10 m estimates to the study area. A midyear date represents the whole year and can combine observations before and after a fire.",
  "Estimate the percentage of ground under tree crowns. Scrub and orchards can be confused, and some unmodelled areas may show zero.",
  "The model shares satellite inputs with NDVI. Check vegetation height and aerial photos for additional evidence.",
);

const mixedCanopy = guide(
  "Su et al. Iberian tree coverage and Copernicus Land Monitoring Service Tree Cover Density.",
  "The Iberian model combines GEDI laser observations with Sentinel-1 and Sentinel-2 imagery. Copernicus estimates crown cover, including agricultural trees.",
  "The mainland series uses Su et al. for 2017–2021 and saved Copernicus maps for later years. Each midyear date represents an annual estimate.",
  "Compare the percentage of ground covered by tree crowns. A change at the switch between sources can reflect how the estimates were made.",
  "Check the source for the displayed year and compare with height surveys and aerial photos before interpreting changes.",
);

const height = guide(
  "IGN PNOA airborne laser surveys from December 2014–January 2015 and July–October 2020, where available.",
  "The older survey reports vegetation returns at 2.5 m. Guerra-Hernández et al. derived the 2020 canopy surface using a different method.",
  "For 2014 the viewer keeps the highest positive return per 10 m cell and masks ambiguous zeros. Preparation offers a mainland survey beyond the pilot sites. Recalculate the 10 m tree map to use it. The 2020 surface is already at 10 m.",
  "Compare vegetation height in metres above ground. Differences between surveys can reflect changing methods as well as growth.",
  "Crown cover measures how much ground trees cover. Check the survey dates against the fire date before interpreting recovery.",
);

const regionalSources = "Saved Su et al. crown cover and PNOA vegetation heights for this municipality or fire, where available.";
const regionalInputs = "The viewer uses only structural measurements assigned to the same year. It scales crown cover from 0–100% and height from 1–6 m.";
const regional = {
  canopy, height,
  score: guide(
    regionalSources, regionalInputs,
    "The score weights crown cover at 45 and height at 30, redistributing weight over available inputs. A single survey can supply the entire score.",
    "Rank possible tree cover from 0 to 100 within this study. A score of 80 does not mean an 80% chance of trees.",
    "Evidence support reveals incomplete coverage. The original tree model can also use seasonal greenness.",
  ),
  support: guide(
    regionalSources, regionalInputs,
    "The viewer calculates the available fraction of the 45 canopy and 30 height weight points, then reduces it for disagreement between scaled inputs.",
    "Check coverage and agreement on a 0–100 scale. A single survey gives partial support. This measure cannot confirm accuracy.",
    "Compare tree evidence between years with similar support. A new height survey can change the score.",
  ),
};

export function vegetationGuide(item) {
  if (item.id === "eco-height") return height;
  if (item.id === "eco-canopy") {
    if (!/Copernicus/i.test(item.source)) return canopy;
    return /Su et al/i.test(item.source) ? mixedCanopy : copernicusCanopy;
  }
  const study = /^(?:eco-)?regional-tree-[a-f0-9]{16}-(canopy|height|score|support)$/.exec(item.id);
  if (study) return regional[study[1]];
  return vegetation[item.id];
}
