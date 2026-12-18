import { rainGuide } from "./rain-guides.js";
import { vegetationGuide } from "./vegetation-guides.js";
import { fogTypes } from "./fog.js";
import { atmosphereFields } from "./atmosphere.js";

export function gridLabel(resolution) {
  return typeof resolution === "number" ? resolution + " m" : resolution;
}

function description(source, preprocessing, processing, use, compare) {
  return { source, preprocessing, processing, use, compare };
}

export function weatherCoverage(days, municipalities) {
  const rows = municipalities.map(town=>days.municipalities[town.id]).filter(Boolean);
  const available = rows.filter(row=>row.days === days.days).length;
  const partial = rows.filter(row=>row.completeDays < row.days).length;
  return [
    days.days.toLocaleString("en-GB") + " daily maps · " + days.first + " to " + days.last + ".",
    available + " of " + municipalities.length + " selected municipalities have readings on every mapped day.",
    partial && "Some grid cells stay blank on one or more days in " + partial + (partial === 1 ? " municipality." : " municipalities."),
    days.missing?.length && "Dates missing across the entire mainland · " + days.missing.length + "."
  ].filter(Boolean).join(" ");
}

const shadedRelief = description(
  "IGN digital terrain elevations",
  "A terrain model places bare-ground elevations on a regular grid.",
  "A simulated light source shades the slopes and highlights the shape of the terrain.",
  "Follow ridges, gullies and valley edges. Brightness represents simulated illumination.",
  "Elevation gives height in metres. Slope gives the steepness in degrees.",
);

const guides = {
  "wildfire-ndvi": description(
    "Satellite greenness maps selected for the fire. The comparison lists the source and acquisitions for each pair.",
    "Both dates use a common 30 m grid and exclude unusable pixels.",
    "The change map subtracts pre-fire greenness from post-fire greenness where both readings are available.",
    "Compare the same ground before and after the fire. Red marks a decline in greenness and green marks a gain.",
    "Check the share clear on both dates. Season and rainfall can affect either image. Greenness recovery also considers nearby unburned sites.",
  ),
  "result-fog": description(
    "Copernicus CERRA weather on a 5.5 km grid and local IGN terrain.",
    "The saved analysis combines hourly weather with 30 m or experimental 5 m terrain. A finer grid adds terrain detail while the weather observations stay the same.",
    "Each cell shows the share of usable hours with favourable conditions. All fog types counts overlapping hours once. The date range comes from the saved study.",
    "Explore where conditions favour fog in your saved regions. Actual fog and water deposition require field observations.",
    "Use matching dates and a fixed colour range to compare regions. The regional fog maps follow the timeline separately.",
  ),
  "result-terrain": description(
    "Local terrain derived from Spanish PNOA LiDAR surveys.",
    "Each study uses a 0.5 m ground grid. Blank cells have no survey result.",
    "The viewer traces downslope routes and ranks steps along channels. The focused survey takes priority where valid results overlap.",
    "Inspect local relief, drainage and potential walls on an aerial photograph. Check candidate steps in the field.",
    "Regional runoff maps show wider catchments. Routes at the survey boundary may have additional upstream sources.",
  ),
  topography: description(
    "IGN / CNIG raster topographic maps",
    "The map combines contours, roads, paths, waterways and place names.",
    "The viewer caches map tiles for offline use and clips them to the selected study outline where available.",
    "Orient yourself and identify features while viewing the satellite layers.",
    "IGN topography at 1:25,000 gives finer cartographic detail in Andarax. Aerial photographs show the landscape during specific surveys.",
  ),
  "topography-wide": description(
    "IGN / CNIG raster topographic maps",
    "Official contours, roads, paths and geographic names are rendered as a reference map.",
    "The original Alhama field-map package retains a wider extract extending to Rágol.",
    "See the location of Alhama, surrounding terrain and the Rágol station in one view.",
    "The local topographic map gives a closer view of Alhama. The elevation layer supplies numeric heights.",
  ),
  mtn25: description(
    "Spain’s IGN / CNIG Mapa Topográfico Nacional at 1:25,000 (MTN25).",
    "IGN renders contours, paths, waterways and place names together as a raster map.",
    "The viewer reads the saved 4 m map offline and clips it to the study outline. The opacity slider affects all map features together.",
    "Zoom in to follow paths, ravines and contour lines over the selected map in 2D or 3D.",
    "OpenStreetMap lets you switch individual features on and off. Online imagery shows satellite and aerial photographs.",
  ),
  "ign-imagery": description(
    "Spain’s IGN / CNIG supplies the current Sentinel-2 and PNOA Máxima Actualidad mosaic.",
    "IGN combines satellite scenes for the overview and uses terrain-corrected aerial photographs for close views. Capture dates vary by location and zoom.",
    "Your browser requests visible tiles directly from IGN while the layer is on. No archive import is needed. Probes and analysis still use the underlying data layer.",
    "See the latest published Sentinel-2 overview. Zoom in for detailed PNOA aerial photos. The imagery stays fixed as you move the timeline. Capture dates vary.",
    "Reduce opacity to compare fields and tree crowns with NDVI. Use dated observations to study change over time.",
  ),
  osm: description(
    "OpenStreetMap contributors, via the Geofabrik Andalucía extract.",
    "Contributors map settlement names, residential areas, transport routes and channels. Coverage varies by place.",
    "Offline regional tiles split roads and channels at municipal borders. Reference settings apply inside your selection. Show surrounding map adds nearby roads and places outside it. Settlement outlines follow residential areas. Watercourses include seasonal channels and drains.",
    "Locate features on the greenness map. The same snapshot appears on every date. A mapped channel may be dry.",
    "IGN topography includes contours and shaded relief. The separate Watercourses layer uses IGN hydrography.",
  ),
  ndvi: description(
    "Copernicus Sentinel-2 Level-2A red and near-infrared bands from Element 84 Earth Search",
    "The Level-2A source provides surface reflectance. The regional import uses scene quality to screen clouds and shadows.",
    "NDVI is the difference between near-infrared and red reflectance divided by their sum. Each capture keeps its original date and usable footprint.",
    "Inspect greenness at an actual acquisition date. Compare the same season when studying changes across years.",
    "Three-day HLS combines Landsat and Sentinel-2 on a regular 30 m timeline. NDMI responds to vegetation and surface moisture.",
  ),
  "ndvi-3day-hls": description(
    "NASA Harmonized Landsat and Sentinel-2 (HLS) v2.0 L30 and S30 surface reflectance. The viewer downloads it from NASA Earthdata (LP DAAC) or the Microsoft Planetary Computer public mirror from 2020.",
    "NASA puts both sensor families on a common 30 m grid and adjusts reflectance for atmosphere, viewing geometry and spectral differences. The import screens out poor-quality pixels using HLS flags.",
    "The viewer calculates daily NDVI from red and near-infrared reflectance. Both NDVI builds reuse these daily crops. Only the three-day layer combines them into three-day windows and estimates short gaps from observations on both sides.",
    "Follow changes in greenness in three-day windows. These maps combine Landsat and Sentinel-2 observations and may include estimates for short gaps.",
    "Monthly NDVI covers a longer period and shows evidence for each estimate. Use individual Sentinel-2 captures for 10 m detail and the Wildfires comparison for observed changes around a fire.",
  ),
  "ndvi-monthly-fused": description(
    "USGS Landsat Collection 2 Level-2 via Microsoft Planetary Computer from 2008, with matching files from Digital Earth Africa as backup. NASA HLS v2.0 via Earthdata (LP DAAC) from April 2013 or the Microsoft mirror from 2020. Extra Copernicus Sentinel-2 Level-2A scenes via Element 84 Earth Search where needed. Regional imports can also use USGS LandsatLook, the Copernicus catalogue and matching Sentinel-2 images on AWS.",
    "Quality-screened daily observations share the approved 30 m grid. NASA harmonizes HLS reflectance across sensors. The viewer checks adjustments for the other observations against paired dates.",
    "The viewer checks monthly coverage using saved observations, historical Landsat and HLS. It requests extra originals for sparse coverage and calibration, including former cutouts. Each month uses the median of clear, distinct dates. Only validated short gaps receive estimates.",
    "Track monthly greenness since 2008. Each map combines clear observations and fills short gaps where validation supports an estimate.",
    "Three-day HLS shows short-term changes. Monthly NDVI works directly from daily observations. Use Observed only and Evidence to distinguish measurements from estimates and download the validation report and GeoTIFF for analysis.",
  ),
  rgb: description(
    "Copernicus Sentinel-2 Level-2A red, green and blue bands from Element 84 Earth Search",
    "The satellite product provides corrected surface reflectance. Scene quality flags identify usable observations.",
    "The viewer combines visible bands to form a dated natural-colour image and stretches reflectance for display.",
    "Identify visible vegetation, bare ground, settlements and the context of a particular acquisition.",
    "NDVI quantifies greenness from red and near-infrared reflectance. Aerial photographs can show finer detail for survey dates.",
  ),
  ndmi: description(
    "Copernicus Sentinel-2 Level-2A near-infrared and shortwave-infrared bands from Element 84 Earth Search",
    "The two inputs are aligned at 20 m and screened using scene quality.",
    "The viewer calculates the normalized difference moisture index from near-infrared and shortwave-infrared reflectance.",
    "Compare how moist or dry vegetation appears. Vegetation cover and exposed ground also affect the signal.",
    "NDVI primarily describes greenness. Rainfall shows water supplied by precipitation over a period.",
  ),
  aerial: description(
    "IGN / CNIG historical American Series B and recent PNOA aerial photographs",
    "Orthorectification corrects the position of features for camera geometry and terrain.",
    "The viewer displays the individual photographic campaigns at their recorded dates.",
    "Compare terraces, buildings and other visible landscape features between the historical and recent photographs.",
    "Natural-colour satellite imagery offers more dates at a coarser scale. Land-cover surveys show classified polygons.",
  ),
  "al20-pnoa-current": description(
    "IGN / CNIG PNOA recent aerial orthophoto mosaic",
    "Aerial photographs are geometrically corrected and mosaicked across neighbouring flights.",
    "The import clips the aerial mosaic and saves local display tiles. For a single site, open Probes & Regions and choose Photos beside a saved probe or region.",
    "Inspect recent visible detail such as terraces, tracks, walls and buildings. Adjacent parts of the mosaic may come from different flights.",
    "Historical Series B shows an earlier aerial survey. Natural-colour Sentinel-2 adds dated views over time.",
  ),
  "al20-ams-series-b": description(
    "IGN / CNIG American Series B aerial survey from 1956–57",
    "The historical photographs are aligned to a geographic grid and assembled as a mosaic.",
    "The viewer clips the historic image for offline use. For a single site, open Probes & Regions and choose Photos beside a saved probe or region.",
    "Look for historical terraces, settlements and land-use patterns and compare them with recent aerial coverage.",
    "The current PNOA mosaic shows recent detail. Land-cover surveys record mapped categories for their survey dates.",
  ),
  elevation: description(
    "IGN digital terrain model",
    "The provider represents bare-ground height on a regular grid.",
    "The viewer clips the elevation grid and maps metres above sea level to colours.",
    "Read elevation zones and compare terrain height across the study area.",
    "Shaded relief reveals surface shape. Slope is derived from how rapidly elevation changes.",
  ),
  relief: shadedRelief,
  hillshade: shadedRelief,
  slope: description(
    "IGN digital terrain model",
    "The source grid gives elevations at consistently spaced positions.",
    "The layer derives local steepness from elevation differences and displays it in degrees.",
    "Find flat ground, steep slopes and breaks in slope at the resolution of the terrain grid.",
    "Aspect gives the direction a slope faces. Elevation gives its height above sea level.",
  ),
  aspect: description(
    "IGN digital terrain model",
    "The source elevations are arranged on a regular terrain grid.",
    "The layer derives the downslope direction in degrees clockwise from north. Zero and 360 both represent north.",
    "Compare slope exposure when looking at differences in sunshine, moisture and vegetation.",
    "Slope measures steepness. Shaded relief shows how terrain would look under one simulated light direction.",
  ),
  runoff: description(
    "IGN MDT05 · 5 m ground elevations from the 8 × 8 km Alhama field map.",
    "Across a 16 × 16 km window the model fills depressions, then routes water downhill to one of eight neighbouring cells. This can hide ponding behind a wall.",
    "The 8 × 8 km map shows cells with at least 2 hectares upstream. It excludes catchments touching the outer calculation boundary. Smaller gullies can stay blank.",
    "Follow blue paths to see where runoff may converge and flow downhill. A probe reads upstream area in hectares. Darker blue means more land drains here. A channel can drain freely without holding water.",
    "IGN and OpenStreetMap show mapped channels. These potential paths can reveal smaller branches. Water flow and retention walls need field verification.",
  ),
  soils: description(
    "The soil survey supplied with this archive. AL20 and Andarax use the LUCDEME survey.",
    "Soil mapping units are represented as polygons and can include mixtures of soil types.",
    "The viewer clips those units to the study area and retains the source attributes for download.",
    "Compare broad soil groups and plan where to verify them with local field observations.",
    "Land-cover surveys describe what covers the surface. Slope and elevation describe the shape of the terrain.",
  ),
  watercourses: description(
    "The mapped hydrography supplied with this archive. The regional inventory comes from IGN / CNIG.",
    "The source represents channel locations and connections as lines.",
    "The viewer clips the lines to the study area and displays them over the reference map.",
    "Locate rivers and ravines, including channels that may carry water only seasonally.",
    "Potential runoff paths are calculated from terrain. Rainfall shows the amount of precipitation over a date or period.",
  ),
  "land-cover": description(
    "Dated land-cover surveys from the source archive. The regional series uses REDIAM MUCVA25.",
    "The survey assigns surface-cover or land-use classes to mapped polygons.",
    "The viewer groups related classes with a common colour palette and retains the survey dates.",
    "Compare mapped forest, shrubland, agriculture and other broad cover classes between surveys.",
    "NDVI tracks greenness more frequently. Aerial photographs help you inspect visible features within the survey polygons.",
  ),
  ragol: description(
    "AEMET station 6312E at Rágol",
    "The field-map package contains daily station observations.",
    "The viewer locates the station and lists its recorded rainfall and temperature extremes.",
    "Inspect local measured weather and compare it with conditions around the relevant acquisition dates.",
    "The weather grids show broader spatial patterns. The station records conditions at one point.",
  ),
};

const weatherSources = {
  pti: ["CSIC PTI-grid daily weather data from AEMET stations", "CSIC interpolates station observations onto a 0.025° grid (about 2.5 km).", "ERA5-Land combines a land model with a reanalysis."],
  "era5-land": ["Copernicus ERA5-Land land reanalysis", "ERA5-Land estimates gridded conditions using a land model driven by atmospheric reanalysis.", "PTI-grid supplies a regional weather grid with its own spacing and coverage."],
};

const weatherVariables = {
  rain: ["Daily maps show rainfall in millimetres. Twice-weekly windows sum the complete daily values.",
         "Compare rainfall in millimetres for individual days or twice-weekly windows with later changes in greenness.",
         "A station can show rainfall at its specific location."],
  tmin: ["The daily layer reports the lowest temperature in degrees Celsius. A twice-weekly window takes the lowest daily value.",
         "Find the lowest air temperature in °C for each day or time window and compare potential frost exposure.",
         "Maximum temperature describes the warmest part of the same period."],
  tmax: ["The daily layer reports the highest temperature in degrees Celsius. A twice-weekly window takes the highest daily value.",
         "Find the highest air temperature in °C for each day or time window and compare periods of heat stress.",
         "Minimum temperature describes the coldest part of the same period."],
};

export function guideFor(layer, manifest = {}, archiveId) {
  const field = layer.id?.startsWith("cerra-") && atmosphereFields[layer.id.slice(6)];
  if (field) {
    const cold = layer.id === "cerra-cold";
    return description(
      cold ? "Spain’s IGN MDT05 terrain model." : "Copernicus European Regional Reanalysis (CERRA)" +
        (field.terrain ? " with IGN MDT05 terrain." : " surface and height fields."),
      cold ? "Terrain is sampled on the overview or saved region grid." :
        "Copernicus combines observations and weather modelling. Analyses and short forecasts provide hourly values on a regional grid.",
      cold ? "Local relief estimates how easily cold air could collect in hollows." : field.terrain
        ? "The viewer combines weather and local terrain on the same grid as the fog maps. Finer terrain does not add weather observations."
        : "Use the nearest saved weather cell or interpolate between neighbouring cells. Times follow Madrid local time.",
      field.description, field.example);
  }
  if (layer.id?.startsWith("fog-") && fogTypes[layer.id.slice(4)]) return description(
    "Copernicus CERRA or ERA5 for historical weather. ICON Europe and the UK Met Office via Open-Meteo for forecasts. Saved IGN MDT05 terrain.",
    "The regional overview uses roughly 490 m terrain. Saved regions use a 30 m grid with CERRA or the 48 h forecast. Atmospheric inputs remain much coarser.",
    "The viewer tests hourly conditions for night cooling, moving moist air or upslope flow. Overlapping hours count once in the combined map.",
    fogTypes[layer.id.slice(4)][1],
    "Compare the daily and annual cycles, then use Fog profile to check two sites. The screen estimates potential and needs local observations to confirm fog.");
  const settings = layer.regional ? manifest.regional?.rainfall?.difference : manifest.eco?.rain;
  const analysis = rainGuide(layer, settings) || vegetationGuide(layer);
  if (analysis) return analysis;
  if (layer.id === "wildfires") return description(
    layer.sources?.filter(row => row.records > 0).map(row => row.name).join(", ") || "REDIAM fire records and Copernicus EMS and EFFIS mapping.",
    "Official surveys and satellite estimates have different levels of precision. A point marks a reported location with no mapped extent.",
    "The viewer matches duplicate events and clips perimeters to the study area. Solid red lines show official boundaries, dashed red lines show provisional satellite outlines and gold highlights the active fire.",
    "Locate recorded fires and see when they occurred. Choose Browse fires to inspect the dates, mapped area and source for each event.",
    "Before / after shows the change in greenness between two dates. Greenness recovery compares the burned area with nearby unburned sites where a matched study is available.",
  );
  if (layer.id === "ndvi" && archiveId === "alhama") return description(
    "Copernicus Sentinel-2 scenes from the Alhama field-map archive.",
    "The archive supplies seasonal NDVI maps and two extra June observations from 2024 and 2025.",
    "The viewer colours the supplied NDVI values and retains each capture date. A repeated time slot shows the same observation.",
    "Compare seasonal greenness around Alhama at 10 m resolution. Check the capture date when comparing years.",
    "Aerial photographs show visible landscape features. The regional monthly NDVI series offers more regular dates at 30 m.",
  );
  if (layer.id==="lidar") return guides["result-terrain"];
  if (guides[layer.id]) return guides[layer.id];
  const weather = /^(pti|era5-land)-(rain|tmin|tmax)$/.exec(layer.id);
  if (weather) {
    const [source, preprocessing, otherGrid] = weatherSources[weather[1]];
    const [processing, use, comparison] = weatherVariables[weather[2]];
    if (layer.weatherDays) {
      const {first,last} = layer.weatherDays;
      const aggregation = weather[1] === "era5-land" ? "The viewer calculates daily values from hourly data." :
        "The viewer uses the daily values on the original climate grid.";
      return description(layer.values?.sourceRelease || source,
        [preprocessing, layer.values?.dayDefinition].filter(Boolean).join(" "),
        "Mainland archive · " + first + " to " + last + ". " + aggregation + " " + processing +
          " A missing day leaves that cell blank for the whole window.",
        use, otherGrid + " " + comparison);
    }
    if (weather[1] === "era5-land" && layer.sourceUrl?.startsWith("https://eodc.eu/")) {
      const release = layer.values?.sourceRelease;
      const day = layer.values?.dayDefinition || layer.note || "Hours after the consolidated period may be provisional.";
      return description(release || "Copernicus ERA5-Land via EODC Orbit",
        preprocessing + " " + day,
        "The viewer calculates daily values from hourly data for all years from 2017. Older CSIC files are kept separately for cross-checks. " + processing,
        use, otherGrid + " " + comparison);
    }
    if (weather[1] === "era5-land" && layer.sourceUrl?.startsWith("https://thredds.climate.ifca.es/")) {
      return description(layer.values?.sourceRelease || "Copernicus ERA5-Land via CSIC PTI-Clima",
        preprocessing + " The public CSIC daily series ends in 2021.", processing, use, otherGrid + " " + comparison);
    }
    return description(source, preprocessing, processing, use, otherGrid + " " + comparison);
  }
  return description(layer.source, null, null,
    layer.note || "This archive has no description for this layer.", null);
}
