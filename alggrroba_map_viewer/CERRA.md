# Preparing historical fog weather for 2021–2025

The viewer uses one weather archive for all 72 mainland municipalities. Each saved region reuses that archive. The older ERA5 maps and the short forecast work independently.

## First use

1. Sign in to the [Copernicus Climate Data Store (CDS)](https://cds.climate.copernicus.eu/how-to-api). On the Download tabs, accept the terms for both [CERRA single levels](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-single-levels?tab=download) and [CERRA height levels](https://cds.climate.copernicus.eu/datasets/reanalysis-cerra-height-levels?tab=download).
2. Follow the [CDS API setup instructions](https://cds.climate.copernicus.eu/how-to-api). Save your personal configuration in `%USERPROFILE%\.cdsapirc` on Windows or `~/.cdsapirc` on other platforms. Alternatively set `CDSAPI_KEY` for the viewer process. Keep the token outside the repository and chat. NASA Earthdata and Copernicus Data Space use separate accounts.
3. In the viewer directory install the optional reader in the repository's Python environment. On Windows run `..\.venv\Scripts\python.exe -m pip install -r requirements-cds.txt`. To use another environment set `MAP_VIEWER_CDS_PYTHON` to its Python executable. QGIS uses the reader through a separate process.
4. Restart the viewer after changing environment variables. Open a fog layer. The default **CERRA · terrain** view has a preparation menu above the map. Choose **Download CERRA & calculate**. The local check looks for packages and a key entry in the configuration file or environment. Only the first live request can verify the account, licences and regional extraction.

For a long regional run you can also run `..\.venv\Scripts\python.exe -B fog_jobs.py --overview` from the viewer folder. This uses the same progress panel, local archive, cancellation control and storage limits. Keep that process running. The viewer itself may close. A saved regional overview only applies to the selection used to calculate it.

## What happens before the full download

CERRA's native 5.5 km Lambert grid covers Europe. The viewer asks CDS to regrid and crop it to 0.05° over the approved mainland plus an extra cell around it. Requests cover 528 points from 36.60 to 37.35° N and 3.40 to 1.80° W. Regridding cannot add weather detail. Check wind directions near north against local measurements. If the service averages angles as ordinary numbers, 359° and 1° could incorrectly become a southerly wind before the viewer receives the data.

**The regional test succeeded for both products.** On 17 December 2026 the live service returned the requested regular grid for all five parts of the 31 December 2020 21:00 UTC cycle, a total of 197,660 bytes. The viewer needs this cycle for the first two valid times. It checks orography, surface and height analyses, and both forecasts. It then verifies January 2021 before continuing through December 2025. The first cycle is a separate check and contributes zero to the 60-month progress count.

Every transfer must advertise a size within the limit for the requested fields. Unbounded results, a rejected crop, an incorrect grid, unexpected units, missing fields or duplicate hours stop preparation. The viewer never retries with a full European grid. If CDS rejects the crop, retain the previous ERA5 maps while the regional request is investigated.

Allow approximately **2.9 GB of transfer** based on measured field sizes in the first cycle. The unpacked time series occupies about **2.3 GB** before compression. The estimate excludes the later terrain calculations. Each month requires 50 GB of free space plus a 500 MB working margin. Preparation resumes from verified months and saved parts of an interrupted month. Weather files and their provenance are in `regional/fog/cerra` under the map archive. Keep `manifest.json` with these files.

For a network interruption, a short transfer or a temporary server error,
the viewer can retry the same file up to three times. It keeps the original
Copernicus request and respects server wait times. If the requested wait is
over 15 minutes or retries run out, resume later from the saved progress.
A rejected crop or an unexpected file size above the limit stops the transfer
immediately.

The first four January files provide enough weather to calculate the first
map. Once the calculations for all four fog types are saved, January 2021
appears in **Historical dates**. Each new month extends the timeline. The
partial label shows the dates available for analysis. Months still waiting
for weather or calculation are excluded from both the maps and the profiles.

Each calculated region keeps a separate monthly file index. Resuming verifies
checksums for both the weather archive and the calculated maps. If a map file
is damaged, preparation can rebuild that month from the saved weather.
Changing the fog calculation can require rebuilding the maps while keeping
the same weather archive.

## Reading a weather map

The same archive powers 10 **Atmospheric conditions** layers, seven
**Local microclimate** layers and the four **Fog potential** maps.
The map uses the published months for the chosen footprint. Preparing a
saved polygon adds local terrain information. It reuses the downloaded
weather. A month still being calculated appears after publication.

* **Source grid** shows the nearest point of the cropped 0.05° grid.
  **Interpolated** blends nearby estimates. Both views start with the same
  5.5 km weather model. Neither yields independent weather observations
  on individual slopes. A sharp line that moves or disappears when you
  change this control may reflect the weather grid.
* **Local microclimate** combines these estimates with terrain sampled
  at roughly 490 m across the mainland or 30 m in a prepared region.
  Local air temperature and humidity reuse the fog calculation. It stores
  temperature corrections in 0.2 °C steps and humidity in 0.5 percentage
  point steps. Windward exposure includes shelter. Cold-air pooling describes
  terrain alone and stays fixed when the date changes.
* **Vapour pressure deficit** describes the drying demand of the air in
  kilopascals. For each hour the viewer estimates saturation pressure over
  liquid water at the local temperature, then multiplies it by the fraction
  of relative humidity missing from saturation. For example, at 20 °C and
  50% relative humidity the deficit is about 1.17 kPa. The same humidity
  at 30 °C gives about 2.12 kPa. The thresholds are exploratory. Soil water,
  light and plant responses also influence actual water loss.
  See [FAO irrigation guidance, chapter 3](https://www.fao.org/4/x0490e/x0490e07.htm).
* **Historical dates** uses Madrid time, including the clock changes in
  spring and autumn. A day can have 23 or 25 hours. The first local hour
  of January 2021 precedes the archive. Monthly and daily statistics use
  the available hours. Threshold maps give the percentage of usable hours
  strictly above or below the selected value. Wind direction averages
  compass bearings around north and excludes calm or undefined directions.

### Comparing two places

**Profile → Heights** shows the regional atmosphere above model ground
for the period on the map. Temperature and humidity start at 2 m. The
lowest cloud liquid water estimate is at 15 m. A warmer layer above a
cooler one suggests an inversion. Inspect nearby hours to see if it lasts.

**Time series** uses its own date range. Hourly charts support up to
31 days. To compare two slopes, choose the same municipality for A and B,
match their elevation and slope limits and select opposite directions.
The calculation uses the terrain cell centres inside each selection.
Area summaries give equal weight to each valid cell-hour. The valid hours
count includes each clock hour with some coverage once. Missing estimates
contribute no weight. A tiny region without an overview centre gets an
explicitly labelled interior sample where possible.

**Ecology** compares the weather series with saved monthly greenness,
vegetation moisture or rainfall for a point or an unfiltered saved region.
It pairs complete calendar windows and reports gaps and available area.
Check coverage before interpreting differences. Two series changing
together can reflect the seasons or elevation, even when neither causes
the other.

## Local fog in a saved polygon

Open a fog layer under **02 · Water, moisture & local climate** and select
**Local analysis**. Draw a polygon in **Probes & Regions** first. Start with
**30 m** and **One hour**. Check the equivalent Madrid time and choose
**Run analysis**. Look under **Local fog** in the analysis panel for saved
results. Choose **Try 5 m** to repeat the same window and change the terrain.

**Date range** includes both UTC endpoints. **All available** stops at the
last hour in the contiguous saved CERRA archive. The first run can start
as soon as the first month is ready, even during a regional import.
To include new months, select **All available** again. Completed full
months with identical terrain, model and weather are reused. Stopping a
local calculation leaves regional weather preparation running. The work
uses a separate folder under `regional/fog/local`.

### What changes with the grid

Both resolutions use the same hourly weather, height profiles and three
fog screens as the regional CERRA calculation. The active municipalities
and saved polygon select cell centres. The geographic extent can therefore
differ slightly between grids. A small polygon may contain no 30 m centre.
Limits are 100,000 selected cells and a bounding rectangle of two million
cells. At 5 m the selected area is at most about 2.5 square kilometres.
At 30 m it is about 90 square kilometres.

* **30 m** uses the viewer's regional analysis terrain. A centred gradient
  spans 60 m. Regional and local terrain inputs remain fixed across dates.
* **5 m** reads the original [IGN MDT05 heights](https://centrodedescargas.cnig.es/CentroDescargas/modelo-digital-terreno-mdt05-primera-cobertura)
  already saved with the regional terrain. A least-squares plane over 5 by
  5 samples estimates slope and aspect over 25 m to reduce sensitivity to
  height rounding. If original coverage is missing, prepare the regional
  terrain. The viewer will never enlarge the 30 m grid to fill missing heights.
* Both estimate cold-air pooling and openness in eight directions using
  terrain up to 2 km away. The weather model still has a 5.5 km grid.
  A sharp boundary can result from crossing a model threshold. The 5 m
  output represents experimental terrain sensitivity. It cannot resolve
  wind around individual trees, visibility or fog-water collection.

### Reading a result

For a single hour, the percentage is the fraction of usable cells where
conditions favour the chosen mechanism. For a batch, each map cell counts
favourable hours divided by usable hours at that cell. **Local scale** changes
only the colour range. For comparisons leave the 0–100% scale on. The
headline and chart combine favourable and valid cell-hours across the
region. An hour with no usable input remains missing. Total fog counts a
cell-hour at most once even when several mechanisms are plausible.

Choose a daily bar to inspect its hours or **Hour of day · Madrid** to
compare clock hours across dates. Select an individual UTC hour to open
a matching study. The input table reports the actual terrain and weather
summaries. Expand the model explanation for the thresholds and vertical
corrections. Values are calculated per cell and hour before aggregation.
High coverage indicates usable data. It does not measure predictive skill.

**Hourly CSV** includes UTC counts and denominators. **GeoTIFF** exports
ETRS89 / UTM zone 30N (EPSG 25830) with four bands in order of favourable
percentage, favourable hours, valid hours and valid hours with vertical
extrapolation. Values outside the region use −9999. Where all hours are
missing, the percentage is also −9999. **Full report** includes geometry,
source checksums, parameters, weather levels, input statistics and hourly
counts for all mechanisms. It contains the location of the saved polygon.

The [LANFEX study](https://doi.org/10.1175/BAMS-D-16-0299.1) shows why local
terrain and field observations matter for fog modelling. The thresholds
in this viewer are exploratory assumptions. They have no local calibration.
Matching one-hour and batch runs tests software consistency. Comparing grids
tests sensitivity. Confirming real fog requires independent observations.

## Interpreting the weather inputs

The [ECMWF CERRA product guide](https://confluence.ecmwf.int/spaces/CKB/pages/272323672/Copernicus%2BEuropean%2BRegional%2BReAnalysis%2BCERRA%2Bproduct%2Buser%2Bguide) describes the two products in sections 5.1.1 and 5.1.2 and Tables 1 and 2. CERRA reconstructs atmospheric conditions using a model and observations. A terrain estimate of fog still requires local validation.

- Surface temperature and relative humidity at 2 m, wind at 10 m, cloud cover, profile temperature and profile humidity use analyses every three hours and forecasts one and two hours after each analysis. Wind components are positive east and north. Temperatures and dew points are in °C. Dew points use an approximate mixed water and ice saturation curve below freezing.
- Table 2 lists heights of 15, 30, 50, 75, 100, 150, 200, 250, 300, 400 and 500 m above model ground. The viewer samples **15, 50, 100, 200, 300 and 500 m**. It adds the model ground elevation to each height to obtain altitude above sea level. The profile does not resolve cloud layers above the highest sampled point.
- Specific cloud liquid water and surface solar energy come from forecasts at hours one, two and three. Liquid water is converted from kilograms per kilogram to grams per kilogram. To calculate mean solar power over the preceding hour, the reader differences accumulated energy within each forecast cycle and divides by 3,600 seconds. Each new forecast starts a new accumulation.
- The regional test included saturation values of 100.0015% and clear-air liquid water near −8 × 10⁻¹⁹ kg/kg. The reader limits humidity and cloud cover to 0–100% when the excursion is at most 0.01 percentage points and rounds liquid water between −10⁻¹² and zero kg/kg to zero. It accepts a wind bearing within 0.01° outside 0–360° as north. Larger excursions remain missing. This avoids selectively dropping saturated or clear cells during interpolation.
- Each month supplies UTC hours plus the preceding 23:00 UTC sample so the first hour has a previous value. Missing cells remain missing. The manifest records missing values per variable, byte counts and each month's checksum. A changed monthly checksum changes the weather revision used for dependent calculations.

Contains modified Copernicus Climate Change Service information, [CERRA single levels](https://doi.org/10.24381/cds.622a565a) and [CERRA height levels](https://doi.org/10.24381/cds.38b394e6), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
