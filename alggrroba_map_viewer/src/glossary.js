// Public reference links only. Definitions travel with the offline viewer.
const vegetation = "https://www.usgs.gov/landsat-missions/landsat-normalized-difference-vegetation-index";
const bands = "https://science.nasa.gov/mission/landsat/spectral-bands-and-applications/";
const quality = "https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands";
const harmonization = "https://hls.gsfc.nasa.gov/algorithms/";
const products = "https://hls.gsfc.nasa.gov/data-products/";
const rapidMapping = "https://emergency.copernicus.eu/mapping/sites/default/files/citations/JRCTechnicalReport_2020_Manual%20for%20Rapid%20Mapping%20Products_final.pdf#page=9";

export const glossary = new Map();

function define(key, name, description, url, aliases = []) {
  const definition = { name, description, url };
  for (const token of [key, ...aliases]) glossary.set(token, definition);
}

// Satellite observations and vegetation
define("NDVI", "Normalized Difference Vegetation Index",
  "Compares near-infrared and red reflectance. Higher values usually indicate more green vegetation.", vegetation);
define("ΔNDVI", "Change in Normalized Difference Vegetation Index",
  "Greenness after a fire minus greenness before it. A negative value means greenness declined between the two observations.", vegetation);
define("NDMI", "Normalized Difference Moisture Index",
  "Compares near-infrared and shortwave infrared reflectance to estimate vegetation moisture. Bare soil also affects the signal.",
  "https://www.usgs.gov/landsat-missions/normalized-difference-moisture-index");
define("HLS", "Harmonized Landsat and Sentinel-2",
  "NASA aligns both satellite families on a 30 m grid and adjusts their reflectance so observations are easier to compare.", harmonization);
define("NASA", "National Aeronautics and Space Administration",
  "The US space agency produces harmonized satellite imagery and provides access through Earthdata.", "https://www.nasa.gov/about/");
define("GFCC", "Global Forest Cover Change",
  "NASA estimates tree canopy cover from Landsat imagery collected around each reference year.",
  "https://developers.google.com/earth-engine/datasets/catalog/NASA_MEASURES_GFCC_TC_v3");
define("TCD", "Tree Cover Density",
  "Copernicus estimates the share of ground covered by tree crowns in each cell for a given reference period.",
  "https://land.copernicus.eu/en/products/high-resolution-layer-forests-and-tree-cover?tab=tree_cover_density");
define("GPW", "Global Pasture Watch",
  "The model estimates median vegetation height within a 30 m cell. Shrubs can contribute, so height alone offers weaker evidence for trees.",
  "https://doi.org/10.1038/s41597-025-05739-6");
define("UMD", "University of Maryland",
  "Researchers at this university map historical tree height in Europe using Landsat imagery and laser survey data.",
  "https://doi.org/10.1016/j.rse.2023.113797");
define("GLAD", "Global Land Analysis and Discovery",
  "The University of Maryland group models tree canopy height from Landsat observations calibrated with laser surveys.",
  "https://doi.org/10.1016/j.rse.2023.113797");
define("LiDAR", "Light Detection and Ranging",
  "Laser pulses measure the distance to vegetation and the ground. Their difference gives an estimate of height.",
  "https://pnoa.ign.es/pnoa-lidar/modelo-digital-de-superficie-normalizado");
define("LP DAAC", "Land Processes Distributed Active Archive Center",
  "The NASA Earthdata archive that distributes land observations, including the harmonized Landsat and Sentinel-2 data used here.",
  "https://www.earthdata.nasa.gov/centers/lp-daac");
define("USGS", "United States Geological Survey",
  "The US science agency provides the Landsat archive used for historical greenness and fire comparisons.",
  "https://www.usgs.gov/landsat-missions");
define("L30", "Harmonized Landsat at 30 metres",
  "The Landsat 8 and 9 observations in NASA’s harmonized imagery.", products);
define("S30", "Harmonized Sentinel-2 at 30 metres",
  "Sentinel-2 observations adjusted to match Landsat on the same grid.", products);
define("L2A", "Level-2A surface reflectance",
  "Sentinel-2 measurements corrected for atmospheric effects. The product includes a scene classification for screening clouds and shadows.",
  "https://documentation.dataspace.copernicus.eu/Data/Sentinel2.html", ["Level-2A"]);
define("L2", "Level-2 science products",
  "The viewer uses Landsat surface reflectance corrected for atmospheric effects, together with pixel quality flags.",
  "https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products", ["Level-2"]);
define("NIR", "Near infrared",
  "Green leaves reflect much of this light. Comparing it with red light helps measure vegetation greenness.", bands, ["nir", "nir08"]);
define("SWIR", "Shortwave infrared",
  "Water absorbs this light. Comparing it with near infrared helps estimate vegetation moisture.", bands, ["swir16"]);
define("QA", "Quality assessment", "Flags that help identify which satellite measurements are usable.", quality);
define("QA_PIXEL", "Pixel quality assessment",
  "Landsat flags for conditions such as cloud, cloud shadow, snow and missing measurements.", quality);
define("QA_RADSAT", "Radiometric saturation quality assessment",
  "Landsat flags for saturated measurements and, on some missions, dropped pixels or terrain occlusion.", quality);
define("Fmask", "Function of mask",
  "A classification algorithm used to flag clouds, cloud shadows, snow and water in satellite images.", harmonization, ["FMASK"]);

// Reference maps, terrain and environmental surveys
define("RGB", "Red, green and blue",
  "Three colour channels form a visible image. Colours in a published mosaic may be adjusted for clarity.",
  "https://pnt.ign.es/visualizadores-y-servicios-web");
define("IGN", "Instituto Geográfico Nacional",
  "Spain’s national mapping agency supplies topographic maps, imagery and elevation data.", "https://www.ign.es/");
define("CNIG", "Centro Nacional de Información Geográfica",
  "Spain’s national geographic information centre distributes official maps and geospatial data.", "https://www.cnig.es/");
define("MTN25", "Mapa Topográfico Nacional 1:25,000",
  "Spain’s detailed national topographic map. One centimetre on the printed map represents 250 metres on the ground.",
  "https://centrodedescargas.cnig.es/CentroDescargas/mtn25-raster");
define("MDT05", "Modelo Digital del Terreno de 5 metros",
  "A bare-ground elevation grid with points five metres apart, used to shape the 3D terrain.",
  "https://centrodedescargas.cnig.es/CentroDescargas/modelo-digital-terreno-mdt05-primera-cobertura");
define("PNOA", "Plan Nacional de Ortofotografía Aérea",
  "Spain’s aerial photography programme corrects photos for terrain and camera geometry so they line up with maps.", "https://pnoa.ign.es/");
define("OSM", "OpenStreetMap",
  "Contributors map features such as villages, roads and watercourses. The viewer uses an offline extract for orientation.",
  "https://www.openstreetmap.org/copyright");
define("REDIAM", "Red de Información Ambiental de Andalucía",
  "Andalusia’s environmental information network provides fire perimeters and historical land-cover surveys.",
  "https://www.juntadeandalucia.es/medioambiente/portal/acceso-rediam");
define("MUCVA25", "Mapa de Usos y Coberturas Vegetales del Suelo de Andalucía",
  "Andalusian surveys classify land use and vegetation cover at a scale of 1:25,000 for several historical dates.",
  "https://www.juntadeandalucia.es/medioambiente/portal/landing-page-servicio-ogc/-/asset_publisher/1qlWV3LW9vV6/content/rediam-wms-mapa-de-usos-y-coberturas-vegetales-del-suelo-de-andalucia-escala-1-25-000-multitemporal-anos-1930-1956-1977-1984-1999-2003-y-2007/20151");
define("MITECO", "Ministerio para la Transición Ecológica y el Reto Demográfico",
  "Spain’s environment ministry publishes the soil survey used in the regional maps.", "https://www.miteco.gob.es/es/ministerio.html");
define("LUCDEME", "Lucha contra la Desertificación en el Mediterráneo",
  "This Spanish programme maps soils to support research and action on desertification.",
  "https://www.miteco.gob.es/es/biodiversidad/temas/desertificacion-restauracion/lucha-contra-la-desertificacion/lch_lucdeme.html");
define("INSPIRE", "Infrastructure for Spatial Information in the European Community",
  "European standards for sharing geographic information, including mapped watercourses.", "https://knowledge-base.inspire.ec.europa.eu/hydrography_en");
define("AL20", "Alpujarra–Sierra Nevada Almeriense",
  "The code for the rural development area of 32 municipalities used for the original regional archive.",
  "https://www.juntadeandalucia.es/organismos/agriculturapescaaguaydesarrollorural/areas/desarrollo-rural/grupos-desarrollo-rural/paginas/gdr-almeria-sierranevada-2023-2027.html");

// Weather and climate
define("CERRA", "Copernicus European Regional Reanalysis",
  "A reconstruction of past European weather from observations and a regional model. The viewer uses its 5.5 km weather estimates for fog and microclimate maps.",
  "https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-single-levels?tab=overview");
define("VPD", "Vapour pressure deficit",
  "The difference between saturation vapour pressure and actual vapour pressure. A larger gap means the air can draw more moisture from wet surfaces.",
  "https://www.fao.org/4/x0490e/x0490e07.htm");
define("AEMET", "Agencia Estatal de Meteorología",
  "Spain’s national weather service operates the Rágol weather station.", "https://www.aemet.es/es/conocenos/quienes_somos");
define("CSIC", "Consejo Superior de Investigaciones Científicas",
  "The Spanish National Research Council provides climate and forest datasets for the Iberian Peninsula.", "https://www.csic.es/es/el-csic");
define("PTI", "Plataforma Temática Interdisciplinar",
  "The climate research initiative brings together researchers working on climate data and services.",
  "https://www.csic.es/es/actualidad-del-csic/aemet-y-csic-desarrollan-una-nueva-plataforma-de-consulta-y-analisis-de-informacion-climatica", ["PTI-Clima"]);
define("PTI-grid", "Plataforma Temática Interdisciplinar · climate grid",
  "Daily rainfall and temperature estimates based on weather stations, interpolated to a grid of roughly 2.5 km.",
  "https://sarai-data.igme.es/ayuda");
define("ERA5-Land", "Fifth-generation ECMWF reanalysis · land",
  "The European Centre for Medium-Range Weather Forecasts uses a land model and reconstructed weather to estimate surface conditions on a roughly 9 km grid.",
  "https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land-timeseries");
define("ECMWF", "European Centre for Medium-Range Weather Forecasts",
  "The centre produces the ERA5 climate reconstruction for Copernicus.", "https://www.ecmwf.int/en/about");
define("CDS", "Climate Data Store", "The Copernicus service for accessing datasets such as ERA5-Land.", "https://cds.climate.copernicus.eu/en/");
define("UTC", "Coordinated Universal Time",
  "The time standard used for satellite timestamps. Local time in Spain changes with daylight saving time.",
  "https://www.nist.gov/pml/time-and-frequency-division/time-realization/utcnist-time-scale");

// Wildfire mapping
define("EMS", "Copernicus Emergency Management Service",
  "Provides maps and monitoring for disasters, including wildfires.", "https://mapping.emergency.copernicus.eu/about/", ["CEMS"]);
define("EFFIS", "European Forest Fire Information System",
  "Monitors fires across Europe. The viewer marks satellite-derived fire perimeters as provisional.",
  "https://forest-fire.emergency.copernicus.eu/about-effis");
define("EMSR", "Emergency Management Service Rapid Mapping",
  "The prefix of a Copernicus request to map a particular disaster.", rapidMapping);
define("EMSR370", "Emergency Management Service Rapid Mapping · activation 370",
  "The mapping response for the July 2019 Sierra de Gádor wildfire. The activation date can follow the fire’s start.",
  "https://mapping.emergency.copernicus.eu/activations/EMSR370/");
define("AOI", "Area of interest", "The numbered area covered by a Copernicus emergency mapping request.", rapidMapping, ["AOI01"]);
define("GRA", "Grading map", "An emergency map assessing the extent and severity of damage.", rapidMapping);
define("JRC", "Joint Research Centre", "The European Commission’s science service develops wildfire monitoring tools.", "https://ec.europa.eu/jrc/");
define("MODIS", "Moderate Resolution Imaging Spectroradiometer",
  "A satellite instrument used to detect fires and map burned areas at a regional scale.", "https://modis.gsfc.nasa.gov/about/");
define("GlobFire", "Global fire events database",
  "Groups satellite observations of burned areas into individual fire events.", "https://gwis.jrc.ec.europa.eu/apps/country.profile/downloads");

// Match full terms before shorter prefixes. Underscores and dots delimit scene
// identifiers, but embedded letters and numbers must not produce partial links.
const tokens = [...glossary.keys()].sort((a, b) => b.length - a.length)
  .map(token => token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
const pattern = new RegExp("(?<![\\p{L}\\p{N}])(" + tokens.join("|") + ")(?![\\p{L}\\p{N}])", "gu");

export function splitTerms(text) {
  return text.split(pattern);
}

// Native select options support plain text only.
export function termTitle(text) {
  if (!text) return undefined;
  return splitTerms(text).filter((_, i) => i % 2).map(key => {
    const { name, description } = glossary.get(key);
    return name + ". " + description;
  }).join("\n") || undefined;
}
