# Algarroba landscape time-lapse

Double-click **OpenMapViewer.cmd** in this folder. Its command window runs the
viewer and opens it in your browser. The window shows the local address, which
starts at port 8770 when that port is free. Close the window or press **Ctrl+C**
there to stop that viewer. Satellite imports run separately.

The same launcher runs map preparation when given a command. Run
`./OpenMapViewer.cmd --help` for the list. Use `./OpenMapViewer.cmd --no-browser`
to start the server for an existing browser tab.

For a fresh checkout, run these once from this folder.

```powershell
npm.cmd ci
npm.cmd run build
```

After pulling changes to the interface, run `npm.cmd run build` in this
folder again and refresh the browser tab.

Each timeline opens at the first available map in the selected interval.
Play, step or drag the slider to explore later dates.
The year buttons stay in one row between **All years** and **Exact dates**.
Drag the scrollbar below the years or use the mouse wheel over them to
see more years. When a year has focus, use the left and right arrow keys,
Home or End to move, then Enter or Space to select.
Click a year below the slider to show only that year. Each click replaces
the previous selection. Turn on **Select multiple** to add or remove years
by clicking them, or Shift-click to include the years in between. Turning
it off keeps the current selection until you click a year. **All years**
clears the interval.
**Exact dates** opens the optional From and To fields. **Choose years**
returns to your year selection. The two modes work independently, and
switching layers resets the interval.

## Shared mainland maps

Open **Open analysis → Shared maps**, choose a product and prepare it, or
expand **Prepare all missing products** to queue the remaining products.
Keep the viewer server open. One product runs at a time. If one fails,
the next can still run. Pick the failed product again to resume. After
publication choose **Load mainland maps** or **Reload archive**.

The shared products cover the 72 approved mainland municipalities. Your
study selection clips the display and probes. A downloaded analysis file
includes all prepared municipalities. Expand **Coverage by municipality**
in the layer details to inspect gaps. Watercourses count intersecting
segments. A channel can be dry. Weather reports distinguish dates with
some readings from dates with readings in every contributing grid cell.

The four 20 m terrain maps reuse local 5 m heights. Flat ground has no
aspect. Regional soils use the original ED50 / UTM zone 30N assumption
for the provincial surveys. The six REDIAM land-cover surveys keep their
individual dates. Orchard context comes from the 2007 survey. Both 10 m
aerial mosaics combine reusable saved coverage with missing IGN imagery.

Weather archives keep the native daily grids and generate maps on demand.
The Monday and Thursday playback windows sum rain and retain the lowest
minimum or highest maximum temperature. A missing day invalidates that
cell for the window. Automatic comparisons require matching weather periods.
Choose **Daily weather** to inspect a single day. Maps with missing cells
stay blank there. The Rágol weather station remains a separate point record.

## Explore weather and local conditions

Open **02 · Water, moisture & local climate**. Use **All layers** to see
the full list. **Atmospheric conditions · CERRA** shows regional weather.
**Local microclimate** shows what changes when the calculation uses the
elevation, slope and shelter of each location. Both groups use the same
saved months as **Fog potential**. No second weather download is needed.

Try **Air temperature** at 2 m. Switch between **Source grid** and
**Interpolated**, then open **Local air temperature** for the same month.
The first view shows where the nearest weather point changes. The second
blends nearby points. The third uses the temperature profile and local relief.
The 30 m option for a prepared region refines the terrain, while the
underlying weather estimates still come from a 5.5 km model.

Choose **Profile** above the map. **Heights** follows the displayed frame.
**Time series** compares two locations, including municipalities or saved
regions filtered by elevation, slope and direction. **Ecology** compares
weather with monthly greenness, vegetation moisture or rainfall at probes
and saved regions. See [the weather guide](CERRA.md#reading-a-weather-map)
for timing, coverage and limitations.

## Fog Explorer

Open **Water, moisture & local climate → Fog potential → All fog types**.
History opens with CERRA. Its preparation menu above the map shows how many
months are verified, the current step, space requirements and any access issues.
One calculation prepares radiation, advection, orographic and combined fog.
After the first month is calculated, **Historical dates** opens with January
2021. The timeline adds each calculated month automatically. A partial label
shows the available dates. You can inspect each day and hour or compare sites
over their shared period. Seasonal cycles and yearly summaries become available
when all five years are ready. To compare with the earlier estimates, choose
**ERA5 · reference** in the weather source selector.
Choose **Guide** for a short exercise. Follow a valley through a daily cycle
and compare it with a nearby ridge in **Fog profile → Site comparison**. With the hand tool,
click for A, choose **Place B**, then click again. Profiles follow saved probes
when you move them. Deleting a probe clears its selection. Redrawing a saved
polygon clears the previous result until the new footprint has been checked.
Annual and daily cycles pool matching dates.
Historical dates reconstruct a specific period. Profiles always cover the
date range printed above the charts, regardless of the current animation frame.

### When does the model favour fog?

On a CERRA fog layer, choose **Open analysis → Water & climate → Fog profile**
or **Fog profile → Fog timeline**.
The first chart covers the active mainland study area. Choose a saved probe,
map point or region for A and optionally another location for B.
Changing the dates, grouping or season inside the chart uses the hourly
counts already loaded. The chart follows the selected fog type even when
you display a supporting variable such as wind on the map.

* **Months** keeps January of each year separate. **Days** pages by
  month and **Hours** by day. If the bar and map cover the same interval,
  click the bar or press Enter to move the map. Use the arrow keys to
  inspect bars, drag an axis to zoom and drag the plot to pan.
* **Seasons** shows one bar for each successive three-month season.
  Winter includes December of the previous year plus January and February.
  The season selector also filters other charts. Partial bars flag missing
  inputs or a window that cuts through a season or month.
* **Hour of day** groups matching Madrid hours across dates. Select
  summer to see how often, for example, conditions favour fog at 07:00
  across the available summer days. Both occurrences of the repeated
  autumn hour count. A missing hour has a cross. Zero has a baseline mark.
* **Frequency** is the percentage of usable terrain cell-hours favourable
  to the selected mechanism. **Favourable hours** adds the favourable
  fraction of each hour. For example, two hours affecting half the area
  each contribute one area-average hour in total. **Widespread** counts
  the percentage of fully observed hours with at least a quarter of the
  cells favourable, the rule used by **Site comparison**.

Saved regions use their own 30 m terrain history if it covers the full
requested period. Otherwise the chart identifies the regional overview
sample, including when a tiny polygon requires one interior point. The
surrounding ring is excluded. These estimates describe potential fog.
Measuring water deposited on trees would require additional observations.

### Choose the weather source

* **CERRA · terrain** uses a shared European regional reanalysis for 2021–2025.
  Choose **Regional overview** for roughly 490 m terrain, or select
  a saved region for 30 m. Check storage and [set up Copernicus access](CERRA.md)
  before starting. The download first tests whether the service accepts a small
  regional crop. The historical maps require that check to pass.
* **ERA5 · reference** keeps the original 2021–2025 regional maps and UTC clock.
  Their 18 weather points can leave straight boundaries at the nearest-point transitions.
  The separate ERA5-Land rainfall and temperature maps are independent of this choice.
* **48 h forecast** works independently. Draw and save a polygon under
  **Probes & Regions**, select it in the fog toolbar, then click **Get 48 h forecast**.
  Use **Fit region** to zoom there. This is a manual request. It sends a grid of
  coordinates around the region to Open-Meteo, without the region name or vertices.
  The viewer reopens the last saved run until you refresh it.

The new views use Madrid local time. Each hourly frame also gives UTC.
In March a local day can have 23 steps. In October it can have 25.
The hourly CERRA archive covers 43,824 UTC hours. Its first hour is 01:00
in Madrid. The last UTC hour falls on 1 January 2026 locally and stays outside
the 2021–2025 chart. The two repeated autumn hours both enter daily cycles.

### Choose a place and read the map

The terrain grid uses 30 m cells from the saved IGN terrain. The historical
calculation publishes the polygon first, then adds a kilometre of surroundings.
Only cell centres inside the polygon and active mainland count in area totals.
The 30 m spacing describes terrain detail. Weather inputs are several kilometres apart.
Nearby weather points are blended by distance, including separate east and north
wind components. Temperature and dew point use the same neighbours at each
level. This avoids creating artificial saturation from unrelated measurements.
The moving-air test skips an hour if a change in surface data coverage could
be mistaken for cooling. Temperature and dew point follow the estimated vertical profile
to two metres above the local ground. Between levels the calculation is linear.
Beyond the profile it extends the nearest gradient by up to 1 km. The temperature
gradient is bounded between −9.8 and +10 °C per kilometre. If no upper level is
usable the fallback gradients are −6.5 °C per kilometre for temperature and
−2 °C per kilometre for dew point. These are exploratory assumptions.

Use **Atmospheric support** to check how often the profile covers the local height.
**Temperature inversion** flags warming with height on the selected segment.
**Cloud liquid water** uses the nearest CERRA level within 100 m of the target
height where droplets are reported. Missing support stays blank. None of these
layers measures how much water reaches vegetation.

**Fog profile** compares sites or calculated CERRA regions. A region hour needs
usable data throughout the polygon and at least 25% of its cells favourable.
The chart credits the most frequent qualifying mechanism and wind sector for
each such hour. Individual cells can have different conditions.

### Compare forecasts

The [German ICON Europe forecast](https://open-meteo.com/en/docs/dwd-api) and
[UK Met Office global forecast](https://open-meteo.com/en/docs/ukmo-api) use
different atmospheric grids. **Agreement** highlights where both forecast
favourable conditions in the same cell and hour. Choose a single model to see
its input maps. **Inspect pixels** explains individual results.

The 48 bars show fractions of the entire polygon. A visit window joins consecutive
hours when both models favour at least the selected percentage in the same cells.
The patch can move between hours. Windows are ordered by length, then average
shared area. A single model remains usable when its partner fails. Agreement
and visit windows require both. The viewer recommends refreshing after 12 hours
and stops proposing visits when the run expires. A failed refresh preserves
the last published forecast. Agreement does not give a measured probability.

### Vegetation and setup

**Years & ecology** compares summer upslope hours with rainfall and vegetation
at the same sites. The app reads saved PTI-grid rain, monthly greenness and
clear vegetation moisture from the original maps and municipal extensions.
June, July and August must each have data for the corresponding indicator.
An association can suggest where to check cloud interception in the field.
Irrigation, elevation and soil differences can also explain green vegetation.

For a fresh setup, install NumPy and Pillow in the viewer environment
(`..\.venv\Scripts\python.exe -m pip install numpy pillow` on Windows).
Prepare mainland terrain. For the optional ERA5 reference choose **Prepare ERA5 reference**.
The preparation worker uses the existing QGIS installation. It reuses saved
terrain and complete weather cells if interrupted. The non-commercial
[Open-Meteo historical API](https://open-meteo.com/en/docs/historical-weather-api)
provides [Copernicus ERA5](https://doi.org/10.24381/cds.adbb2d47) weather
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
The viewer stores terrain and hourly inputs under `regional/fog`, calculates
maps on demand and keeps a bounded in-memory cache. Run `node tests/fog-browser.mjs`
against a prepared full study area to check the workflow without writing maps.

The [National Weather Service fog guide](https://www.weather.gov/media/zhu/ZHU_Training_Page/fog_stuff/fog_guide/fog.pdf)
describes the physical mechanisms. The thresholds in **How the model works**
are experimental choices for this viewer. No local visibility data have been
used to calibrate them. The first ERA5 combined and advection hour lacks a previous
temperature. Overlap goes to rising air first, then moving air, then night
cooling. A cloud immersion scenario simply tests an elevation band.

The new calculations use `regional/fog/v2`. A geometry, active area, terrain
or model-version change selects a different cache. A changed weather revision
invalidates the historical calculation. The worker saves monthly classifications
and compact display fields separately from the shared CERRA files. Classification
uses the original values before display rounding. Keep 50 GB free beyond the
working estimate. The current local worker supports up to 100,000 terrain cells
including the surrounding kilometre. Cancel and resume from the data panel.

If the browser cannot start WebGL, **Map preview** shows the selected
layer's saved tiles in a north-up still. Use the date slider, year buttons
or step arrows. Imports and calculations remain available. **Retry
interactive map** returns to the full viewer when graphics support is
available. Online imagery works in the preview. Playback, local overlays,
map tools and 3D need the interactive view.

During a satellite import, **Capture dates** plays the available observations across
years. Choose **Twice weekly** to inspect individual calendar slots. Use
**Compare dates** to keep a reference date at the same pan and zoom. Select a
month or season to compare actual acquisitions across years. Use **Download
analysis data** to get the georeferenced values associated with the selection.
Playback prepares upcoming frames for the current view and holds the last
rendered map while a slow frame loads. The speed control sets the target frame rate.
Switching layers keeps the current map center and zoom. **Fit area** returns
to the full study area.

Open **Probes & Regions** and choose **Add probe** or **Draw ROI**. Give the
point or region a name, click the map to place the point or draw the polygon,
then click **Save probe** or **Save ROI**. Existing markers become probes
with their original names and locations. Both the pin and its measurement
are on by default. The viewer restores names, locations and visibility from
`map-notes.geojson` in the local map directory at startup.

Point probes use gold pins. A region has a turquoise polygon badge on its
northernmost corner. When the selected municipalities split a region into
several parts, the badge follows the largest visible part. Click the badge
in Navigate to open the region's analysis in the regional viewer.

Under **Regions of interest**, turn off **Symbol & polygon** to hide the
badge, name, outline and fill together. Turn off just **Label** to keep
the shape and badge visible. **Show** restores a hidden region and zooms
to it. Its label preference stays as you set it.

Use **Hide all** beside **Probes & Regions** to hide saved pins, readings
and polygons in both map panes and pause automatic probe sampling.
**Show all** restores each probe's and region's individual display settings.
The browser remembers this switch. Hidden locations remain available for
analysis, and you can still see a new drawing while editing it.
Choosing **Show** on an individual location turns the overlay back on.

### Aerial photographs for a saved site

Open **Probes & Regions** and choose **Photos** on a saved probe or ROI.
The **Aerial photos → View or download** menu also lists all saved photos.
Select the [1956–57 American Series B](https://pnoa.ign.es/pnoa-imagen/fotogramas-y-ortofotos-historicas)
or the [recent PNOA mosaic](https://pnoa.ign.es/pnoa-imagen/ortofotos-pnoa-maxima-actualidad)
from IGN/CNIG. Flight dates vary across the recent mosaic. For a probe choose a
250 m, 500 m, 1 km or 2 km radius. A region uses its polygon. Its bounding box
can cover up to 25 km² with a maximum side of 12.5 km.

Check the estimated disk space, then select **Download site photo**. Keep the
viewer server open until it finishes. The viewer reuses overlapping saved
1 m imagery from the same survey. An interrupted download can reuse complete
blocks. **Show photo on map** zooms to the crop. Adjust opacity or hide it in
**Probes & Regions**. The photo stays fixed in 2D and 3D while playback and
probe measurements continue on the underlying layer. Survey gaps stay transparent.
The 1 m output grid does not establish the resolution of the original film.

Photos remain in `regional/site-aerial` in the local archive. Opening the menu
never starts an imagery download. A saved recent mosaic is a snapshot. Renaming
a site keeps its photo, and moving the site leaves the old photo at its original
location in **Saved on this PC**.

## Choose the study area and prepare regional maps

Open **Study area** in the header to review 119 whole municipalities in Almería
and Granada. The first view selects the 72 approved municipalities in green.
Click a polygon or checkbox to toggle it. Search accepts names without accents.
Use the magnifier beside a municipality to locate it, **Fit selection** to frame
the mainland selection and **Show all** to review neighbouring municipalities.
The map and the picker omit Isla de Alborán and its separate 20 km sea margin.
Almería remains selectable. Area totals and downloads use the saved municipal boundaries.

**Saved selections** lets you save, load, rename or delete named sets of checks.
The last selection, including an empty one, is remembered automatically in
`study-area-preview.json` in the local archive directory. **Proposal (72)**
restores the initial selection. **Done** applies it to the Andarax viewer.
An empty selection hides the map. Neighbours marked **Preview only** are outside
the approved data catalogue. Selecting areas does not start a download or delete files.

Open **Monthly NDVI by municipality** for the saved coverage of each place.
**Prepare missing data** opens regional jobs. Choose the Almería and Tabernas
pilot, one municipality or all active municipalities for monthly NDVI. Review
the estimates before **Confirm and prepare**. The regional folder starts with a
100 GB allowance including working space. To change it, choose **Regional
storage allowance** and review the estimate. **Save allowance and prepare**
saves the new limit for this archive and starts the job. The drive must retain
50 GB free regardless of the allowance. Changing it never removes files.
**Load saved maps** reads the latest published results. To resume an interrupted
job, choose the same area and product. Regional files live under `regional/`
beside the original databases. Selection changes leave both sets intact.

For detailed Sentinel-2 and three-day HLS maps, select **All active**, then
choose an interval of up to 366 days. The viewer follows the original
archive's timeline. Start with a short interval to check actual disk use.
**Use this interval and area** recalls the previous detailed request.
**Download sources** shows provider activity while it runs.

For **Vegetation moisture · NDMI**, the satellite import adds observation
dates inside the original Andarax boundary. To extend those dates, open
**02 Water, moisture & local climate → Moisture & drainage → Vegetation moisture · NDMI**
and select **Prepare regional moisture**. Choose **All active** or a smaller
area and an interval of up to 366 days. Check the estimated transfer and
disk use, confirm preparation, then choose **Load saved maps**. The first
suggested month contains an unchecked observation. If new dates arrive in
the original import later, run that interval again to include them.

For the full set of 72 municipalities, run `..\.venv\Scripts\python.exe -B ndmi_continue.py`
from this folder to preview missing dates. Add `--run` to queue only moisture
observations after the current moisture job finishes. It checks each year,
skips completed dates and locations, and respects the regional storage allowance.
If a whole year would exceed that allowance, the queue tries smaller sets of
observations for the same municipalities. If even one date needs space reserved
for an active monthly import, it waits until that import finishes and checks again.
Use `--first YYYY-MM-DD` and `--through YYYY-MM-DD` for a shorter interval.
`--stop` prevents another batch starting and leaves the active batch alone.
Remove the reported hold file before restarting the queue.

The regional worker reads Sentinel-2 L2A scene classification, narrow
near-infrared (B8A) and shortwave-infrared (B11) bands on a 20 m grid.
It only processes land outside the original footprint. Clouds or missing
imagery leave blanks, including on dates that have been checked. The
regional moisture series is independent of 10 m NDVI and natural colour.
It has its own progress and storage files and may run alongside an
established monthly NDVI import once its municipal grids exist. The
estimate reserves space for the outstanding monthly work. Local probes
use the displayed mosaic. The original raster export still covers Andarax.

On greenness and moisture layers, **areas checked** counts municipalities that
need more land beyond the original Andarax maps. A date counts as checked
for a municipality once all its additional blocks have been processed.
**With data** counts municipalities with at least one usable pixel on the
added land, including supported estimates. A cloudy date can be checked
and still have no usable pixels. Provisional monthly results can change
after validation. Open the layer details for totals across the whole timeline.
**Review regional preparation** opens the regional controls. The separate
**Open import status** button covers the original archive.

During monthly preparation, the viewer retries failed Landsat reads up to
three attempts per crop, keeping the bands it has already read. If a batch
still lacks source imagery, other dates and municipalities continue. The
viewer makes one more pass over pending batches at the end. **View dates
and errors** lists up to ten outstanding batches with the affected places,
dates and available scene IDs. For any remaining gaps, use **Confirm and
resume** with the same area. Completed batches are reused. Only blocks with
a complete inventory can advance to gap filling and validation. Storage
limits and local processing errors can still stop the run.

Open **Prepare missing data → Download sources** to see successful catalogue
lookups, image reads, recent transfer speeds, errors and alternate reads
for this run. Expand a provider to see the last error or remaining pause.
Rate limits pause searches and image requests independently. The batch
counter measures completed source periods, which can vary greatly in size.

Regional monthly NDVI can switch between Microsoft and NASA Earthdata
for matching HLS products from 2020 onwards. Earlier HLS still needs
`earthdata-token.txt`. Sentinel-2 can use the Copernicus catalogue and a
second public AWS copy when the product matches. The USGS LandsatLook
catalogue is public. Direct USGS Landsat image fallback additionally needs
a USGS Machine-to-Machine application token. To enable it, save
`{"username":"your USGS username","token":"your USGS application token"}`
in `%LOCALAPPDATA%\Algarroba\usgs-m2m.json`, or set `USGS_M2M_USERNAME`
and `USGS_M2M_TOKEN` before starting the viewer. Keep credentials outside
the repository. Without this optional account, the USGS catalogue can
still locate Landsat images for download from Microsoft.

The monthly extension uses the original 30 m grid and skips the original
footprint. Observed monthly medians can appear before the full series is ready.
Public Landsat and HLS batches run first. Earlier HLS requires NASA Earthdata
access. Missing batches remain pending. Only a complete inventory proceeds to
calibration checks and gap filling. For close inspection choose **Three-day NDVI**
or **Sentinel-2 observations** for up to 366 days at a time. These use matching
dates on the original timeline. Raster exports from the original layer still
refer to the original footprint.

### Automatic vegetation maps for the selected municipalities

The desktop viewer follows the published regional monthly files, including
an import running in another viewer window. Leave that import window open.
There is no separate satellite download for **Vegetation dynamics**.
The first calculation can take several minutes. The sidebar counts spatial
blocks with at least one full calendar year, separately from the monthly
download batches. Inspect the layer's year strip and expand the current map
in the sidebar to check which municipalities contribute to that date.

- **Annual greenness**, **Seasonal fluctuation** and **Summer persistence**
  use the calibrated observations as soon as all twelve monthly maps for a
  year exist. The usual per-pixel coverage checks still apply. When the
  previous December arrives later, the winter check runs again.
- **Three-year greenness** requires three consecutive supported years and
  excludes mapped fire perimeters for that window. **Long-term trend** uses
  the actual calendar distances between at least eight observed years.
  Probes show which map years are available locally. Check them before
  comparing provisional trends across areas with different histories.
- **Gap sensitivity** needs the final validated monthly release for each
  added block. While it is pending, the map leaves the added area blank.
  Identical medians on a validated release can legitimately give zero.

The original Andarax maps and fire recovery studies remain in place.
Regional maps are stored separately under `regional/dynamics` in the map
data folder. The viewer reuses unchanged years and refreshes the map
after a block is published. During playback the refresh waits for a pause.
Closing the updated viewer stops its local calculations. Reopening it
resumes outstanding work from the saved monthly maps and checkpoints.
Raster download links on these layers still cover the original area only.

Rainfall and wildfire updates cover the full approved area. In **Open analysis → Water & climate → Totals**,
choose **Entire study area** for the active selection or pick one municipality.
The combined series includes a monthly NDVI mean only where every required block
is present. It weights observed pixels by count. The coverage series reports
the observed fraction. Rainfall uses the area of each intersecting PTI-grid cell
with data. Coastal gaps stay blank. **Compare municipalities** shows values for
the displayed month. Select **Original analysis footprint** for the archive study.
Prepare regional elevation before applying slope filters beyond the Andarax grid.

**Browse fires** can search the whole catalogue. Active maps clip fires at the
selected borders and count each incident once. Official and provisional sources
remain distinct. Use **Prepare regional comparison** for observed before and
after pairs, or **Prepare height and canopy** for a single fire. Original studies
retain their original footprints and reference cells. A mapped perimeter alone
does not supply a matched recovery study. Detailed tree evidence outside the
saved canopy surveys may rely on 2020 height alone. Check the support layer.

The dashed gold outline shows the matching published monthly NDVI archive.
Overlap measures geographic extent only. Gaps can vary by month. For every
1,000 km² of additional land, allow roughly 10–13 GB on disk with source crops
and 15–35 GB transferred. Estimates exclude other products and temporary files.
If the boundary has changed or the monthly release is unavailable the estimate
assumes no reuse.

The offline snapshot uses [IGN/CNIG administrative units](https://api-features.ign.es/collections/administrativeunit)
from 14 December 2026. Display borders are simplified. Areas are calculated from
the original boundaries in EPSG 25830. To regenerate the snapshot, run
`python-qgis-ltr.bat -B study_boundaries.py <archive-folder>` with QGIS Python
and Shapely 2, review the result and rebuild. Run `node tests/study-preview.mjs`
to check the built preview against a temporary archive.

## Browse map layers

In Alpujarra–Andarax, use **All layers** to browse the full library. Opening
a field or a group keeps the displayed map, date, camera and comparisons.
A dot on a closed branch marks a visible layer. Circles select a main map,
switches toggle independent overlays, and chart icons open studies.

| Field | Where to look |
| --- | --- |
| Reference maps | IGN 1:25,000, online imagery and OpenStreetMap. Inspect a reference to adjust opacity and map details. |
| 01 · Landscape, terrain & soils | Terrain, soils, land use and dated imagery. |
| 02 · Water, moisture & local climate | Rainfall totals, trends and change, vegetation moisture (NDMI), drainage and weather archives. |
| 03 · Vegetation & ecosystem condition | Monthly NDVI, three-day HLS and 10 m observations under **Greenness**. Also vegetation dynamics, tree evidence and canopy. |
| 04 · Ecological restoration | Planting history, planting projects and post-fire work in the Sierra de Gádor. |
| 05 · Environmental risks | Wildfires, fire recovery and dry spells. Choose **Fire study** to browse fires or compare available dates. |

Search by layer name, source or resolution. **Customize** shows stars and
filters for field and availability. Star a layer or a study to include it in
**My layers**. Switching maps leaves the selected list and filters in place.
This browser remembers your choices. The first list combines your old
shortcuts, keeping an entry you explicitly included in any task.
**Restore defaults** resets the stars without touching the map files.

Hover over a row to preview its details. The information button pins that
entry without changing the map. Use the pin again to resume previews.
Expand **Processing and validation** for sources, processing and comparisons.
Inspect a tree score or its quality layer to open **Edit model**.
**Review samples** is available in that editor. Look below the tree for
municipality coverage, map symbols and **Legend, sources & downloads**.

Drag the six-dot handle on **Map layers** to the left or top edge. Move
**Layer details** independently to the right or bottom edge. Release on
the highlighted edge to dock the panel. Press Escape or drop in the centre
to cancel. You can also click, tap or press Enter on either handle and
choose a position. The browser remembers each choice across restarts.

Choose **Automatic** on either handle to follow the screen orientation.
By default the panels sit beside the map in landscape and above and below
it in portrait. Collapse either panel to enlarge the map. On very narrow
screens, opening one side panel folds the other away. The bottom panel
fits its columns to the available width. Scroll down for additional
details. On small screens,
**•••** reveals the remaining map controls and **Dates & speed** opens
the full timeline.

**Open analysis → Browse by field** groups tasks by the same five fields.
Use **Landscape** to compare slopes and elevations, **Water & climate** for
rainfall and fog, and **Vegetation** for greenness, indicators and tree scores.
**Restoration** links project records with recovery studies. **Risks** opens
the fire catalogue, impact studies and dry spells. **Data & preparation**
links to analysis inputs, regional data and shared maps.

**Edit model**, **Browse fires** and **Analyze** sit beside the layer name.
They share one resizable panel below the map with preparation and regional
data. Use the tabs, or the tool selector on a phone, to switch tools.
Switching tools keeps your model draft until you close the panel or reload
the archive. On short screens the top and bottom panels temporarily fold
to make room. Reopen either by its title or close the tool to return.

- Use **Compare layers** to align two maps and **Compare dates** for the
  same map at two dates. Check both dates. A nearby available survey may
  be the closest match. Sparse surveys do not measure each intervening year.
- Use **Open analysis** to select the entire study area, a saved probe,
  a saved region or a wildfire. Drag the panel’s top edge to resize it. Select a metric,
  then click a month on the chart to open the corresponding monthly map.
  **CSV ↓** downloads the history with missing entries left blank. Annual
  canopy estimates and lidar survey periods have separate date columns.
  **Indicators** shows values for the active year at points and regions.
- Update the original monthly observations and wildfire catalogue in **Map
  import**. Use **Prepare analysis** for the derived maps. Check the planned
  downloads, storage and dependencies before selecting **Confirm and prepare**.
  After completion select **Load results**. A tree-only run reuses existing
  structure and vegetation archives. If a source is missing, its preparation
  step is included in the preview. Refresh outdated dynamics before rebuilding
  the tree model. Imports and analysis have independent progress indicators.

The additional analysis allowance is 50 GB in decimal units. The preview
uses conservative allowances for new data and temporary files. Actual
transfers depend on the cached source tiles. Fire detail initially covers
Terque (13 July 2019) and Alhama (25 March 2014). Add another mapped fire or
saved polygon in **Detail area**. A selected fire receives a 2 km buffer
for the height surveys and can be added to the detailed comparisons when
rebuilding dynamics. Previously prepared areas remain available.

## Read rainfall and greenness histories

Open **Analysis → Overview** with **Open analysis**. Choose the study area,
a named probe, a saved region or a wildfire. **Rainfall** and **Greenness**
use the full history for this selection. The map date moves the chart cursor.
A terrain filter restricts the measurements. Comparing north and south gives
each exposure its own series and trend.

Drag the **bottom axis** right to zoom in on time or left to zoom out.
Drag the **left axis** up to zoom in on values or down to zoom out.
Start near the date or value you want to keep in view. Drag inside the
zoomed plot to pan, or click once to open the corresponding map date.
Use **Reset zoom**, double-click an axis or press **0** with the plot
focused to restore the full view.

Paired rainfall charts share a time axis and have separate value scales.
Paired heatmaps share both axes. Zooming only changes the display.
The trend, statistics and CSV export still use the chosen analysis periods.

- **12-month mean** draws a trailing average including the selected month.
  It requires twelve consecutive measurements. A missing month interrupts
  the line.
- **Trend** fits a Theil–Sen slope to complete years. Choose an annual,
  October–September or seasonal view for rainfall totals and mean monthly
  greenness. December–February and October–September belong to their ending
  year. Each estimate requires at least ten complete periods. On the monthly
  rain chart the fitted annual total is divided by twelve to share the bars’
  scale. The statistics always report change per decade in the selected
  period’s units. For rainfall, the **Chart only** dates adjust the chart fit
  independently of the map. The percentage uses the mean for those same
  complete years. Greenness starts at its first available observation.
- The 95% slope interval assumes independent years. An interval crossing zero
  leaves the direction uncertain. The calculation uses the selected area’s
  series. For wildfire greenness the overlays follow the analysis area, with
  the unburned and expected series shown for context. A fire or change in
  observation coverage can affect a long-term estimate.

### Compare locations, slopes and elevation bands

Open **Open analysis → Overview** in the municipal viewer. Choose **Rainfall**
to read just the rain archive. The progress bar shows the current step,
elapsed time and counts where available. **Cancel** stops the analysis
request and leaves downloads running. **Retry** starts a fresh attempt.
Repeated selections can reuse local results. Use **Reload archive** to
pick up newly published maps.

**Compare groups** changes the analysis charts while leaving the map filters
and camera in place. Choose one of these comparisons, then select **Compare
groups** in the dialog.

- **North vs south** uses northwest through northeast for A and southwest
  through southeast for B, with shared elevation and slope limits. Terrain
  below 5 degrees counts as flat.
- **Elevation** starts with 400–899 m and 900–1,299 m when the map has no
  height restrictions. Both ends of a range are included. Change either
  range to fit the question. The groups share aspect and slope limits.
- **Locations** compares municipalities, saved probes, regions and wildfire
  perimeters within the active selection. Pick **Probe** on both sides to
  compare two pins. A probe samples the rainfall cell at one point.
  An **ROI** is a drawn region of interest. A **Municipality** includes the
  full municipal territory, which can extend far beyond the village.
  Both use area-weighted rainfall over the selected land. The coloured
  badges show the original areas in hectares or square kilometres.
  **Terrain and coverage** shows how many cells contribute after filtering.
  Choose **Custom** for independent locations, directions and ranges.
  A wildfire here represents its mapped perimeter. Use **05 → Wildfires → Fire study**
  separately for matched unburned controls.

The blue and orange series share the same scale. The readout shows B minus A.
Monthly comparisons require evidence on both sides. **Greenness** starts
with calibrated observations. **Include estimates** adds supported gap fills.
An unfinished monthly import can limit the available locations. **Edit groups**
changes the selection. **End comparison** returns to the original history.

**Match elevation distributions** reweights the two groups to the smaller
available area in each shared 100 m interval. The viewer splits intervals
at range and profile boundaries and drops unshared heights. It repeats
matching for the available rainfall area and for each month's NDVI evidence.
Check the retained share and mean elevation. Matching can discard most of
a group and does not balance distance to the coast, geology or land use.

Each 30 m terrain cell contributes area to its native rainfall cell, about
2.5 km across. **Rainfall weight overlap** sums the smaller of the two
normalized weights in each rain cell. At 100% the two series have identical
rainfall inputs. Many terrain cells can share one estimate. These comparisons
cannot establish the local effect of slope direction on rain.

Choose **Elevation profile** for one group, or check **Show both groups as
elevation profiles** before comparing. Set custom boundaries or regular
100, 200, 250 or 500 m intervals. The boundaries are numerical. Actual
bioclimatic belts depend on local climate. For example, choose **Alhama
de Almería → Every 500 m → Build profile**, then select **Rainfall** and
**1991–2020**. Switch between annual and seasonal totals, mean greenness
and the annual longest dry spell. Select a row to inspect coverage.

Each row averages complete periods, paired within the band when comparing.
An empty result is a gap. **CSV** exports the underlying values by year.
For three or more supported bands spanning at least 100 m, the rainfall
gradient fits a straight line to band means against actual mean terrain
elevations. Every band has equal weight and uses the same complete years.
This describes spatial variation in the gridded product. It cannot establish
how much rainfall a particular hillside would gain with elevation alone.

Run `node tests/comparison-browser.mjs` after building the viewer with
regional terrain, rainfall and Alhama monthly NDVI available. The check
uses an isolated viewer and only permits analysis requests.

### Rainfall events

Select **Open analysis → Overview** and choose **Rainfall events** from the
chart menu. You can also use the **Rainfall events** button on the Rainfall
or Dry spells chart. The viewer reads the saved [CSIC PTI-grid daily
rainfall](https://sarai-data.igme.es/rejilla-pti) archive. If it is missing,
prepare **Daily and monthly rainfall** in Regional data first. No additional
imagery or rain product is required.

The two charts initially show how often it rained in June through August
and how many millimetres fell per wet spell. Hover over a year to read both
charts together. Select a year to open the last month of that season on the
rain map. The arrow keys and Enter also work. Choose calendar years, water
years, seasons or custom months. December through February belongs to the
year in which February falls. Only complete periods enter the comparisons.

**Event rules** starts with consecutive days of at least 1 mm, following
the daily wet-spell approach described by [Reiser and Kutiel, section
2](https://adgeo.copernicus.org/articles/12/101/2007/adgeo-12-101-2007.pdf#page=2).
With two dry days required to split a spell, for example, 3 mm on Monday,
zero on Tuesday and 4 mm on Wednesday count as one 7 mm spell. Only wet
days contribute to depth. The minimum spell total applies after grouping.
Season boundaries and skipped months always split spells. Daily observations
cannot separate storms within a day or measure peak rain intensity.

The viewer counts spells separately in each native rain cell before
weighting by the selected area. A result of 1.5 spells describes the
average across locations. Nearby slopes can share one rainfall estimate.
The longest dry run and wet-day count use the daily threshold alone.
Time between spells uses only intervals with a qualifying spell at each
end. A season with no qualifying spells has zero events and undefined mean
depth. Missing days invalidate the season. Check the coverage above the
comparison for land outside the supported grid.

Switch to **Heatmap · frequency** to compare spell counts by depth, or
**Heatmap · rain share** to see how much each size class contributes to
all rainfall. Filtered showers can leave the total below 100%. The default
heavy-spell threshold is 20 mm. Grey shows zero and hatching marks an
undefined share or missing data. Use the up and down arrows to change class.

The gold line shows a trailing mean of 5, 10 or 30 complete years. Period
comparisons and moving averages pool rainfall per spell, days per interval
and heavy rainfall as a share of all rain. The dashed trend uses the median
of pairwise slopes of yearly values, with at least ten defined years. The
95% interval assumes independent years. **Compare periods** offers climate
normals, recent years, two halves and custom ranges where available. Expand
the wettest-year check to see how much one unusually wet season affects
the later period. **CSV** exports the annual or seasonal measurements,
thresholds, coverage and all six depth classes, including both groups.
In **Both groups**, the two series use a common scale and the heatmaps
use the same colour limits. Select a single group to compare time periods
within that group.

### Longest dry spell

Select **Rainfall → Dry spells** or choose **Longest dry spell** from the
metric menu. Each bar counts the longest run of days below the selected
daily rainfall threshold. The default of 1 mm follows the dry-day threshold
in the [Copernicus climate extremes guide](https://dast.data.compute.cci2.ecmwf.int/documents/sis-extreme-indicators/C3S_COP69_ETCCDI-HSI_product-user-guide_v3-1.pdf#page=28).
The viewer counts days within each calendar or water year, splitting runs at
the chosen boundary. A reading exactly at the threshold ends the spell.
Try 5 mm to see what happens if lighter showers are ignored.

Hover over a year or use the arrow keys to see its dates and rainfall
during the spell. Select a bar to open the start month in the greenness
timeline. Ties use the first run. A dashed bar denotes a partial final year
and is excluded from the trend and record. A missing daily observation
leaves the year blank. **CSV ↓** exports the annual dates, lengths,
threshold, rainfall, coverage and boundary flags in this view.

Daily totals come from saved PTI-grid files. For an area, the viewer averages
the rainfall across the selected terrain each day before applying the
threshold. A regional average can conceal local showers. Use a probe for
a single rainfall cell. A dry spell measures low rainfall. It cannot date
the onset of plant water stress or locate the exact rainy-season boundaries.
[Root-zone water storage](https://www.fao.org/4/r4082e/r4082e03.htm),
irrigation and evaporation also matter.

## Navigate, inspect and compare slopes

The hand (**Navigate**) is active when you start. Drag to move the map.
In the Alpujarra–Andarax study archive, click a probe's pin or name to
open **Browse by field** with that probe selected. The region badge does
the same for a saved polygon. No time series starts until you choose a tool.
Clicking elsewhere on the landscape leaves your analysis selection unchanged.

**Inspect pixels** switches to a crosshair. Hover for the numerical value
in the current frame, with units, data quality and dates where available.
Click a location or an existing probe to lock the inspector there. Change
the date or layer to follow the same spot. Press **Esc** to release it.
To keep a new location, click **Save as probe**, enter a **Probe name**
and click **Save probe**. You can also use **Place probe** or **Draw region**
on the map toolbar. Hovering and locking alone do not save anything.

Each probe reads the current map. In **Compare dates** and **Compare layers**,
each panel shows its own reading at the same location. An aerial photograph
or reference overlay may have no numerical value. At up to **4 frames per
second**, probe readings follow playback. Above that speed, visible pins
and names stay on the map while the numbers disappear. Pause or slow down
to 4 frames per second or less to see the current readings again.

In **Probes & Regions**, select a saved name to highlight it without moving
the camera or opening a tool. Its symbol and name appear in the toolbar.
The viewer remembers this choice in the same browser. Select **×** beside
the name to clear it. Hidden locations stay hidden until you show them.

**Linked** charts follow the toolbar selection. Click **Linked** to keep a
chart at its current location while you explore elsewhere. Click **Unlinked**
to follow the toolbar again. The tree model preview accepts point probes.
Runoff, wall detection and local fog require a saved polygon.

Comparisons keep A and B independent of the toolbar. To replace one side of
a rainfall or greenness comparison, select a location above, open **Edit
groups → Locations**, choose **Use selection** beside A or B and confirm.
Fog and weather profiles keep both locations fixed once you add B.
Changing the toolbar selection never starts a download or a new study.

Each probe has separate controls for **Symbol**
(the pin) and **Measurement** (the name and value). Turn off both to hide
a probe and keep it available for analysis. Use **Show** to centre the map,
**Analyze** to choose a tool, **Edit** to rename it or **Move probe** to
change its location while editing. **Remove** deletes the saved probe.

For a saved region, choose **Analyze → Landscape → Terrain · 0.5 m** to
check that polygon's survey coverage. Use **Region of interest** at the top
of Local terrain to change the polygon. A running calculation or an open
result keeps its original region. To switch from a saved terrain result to
the toolbar region, click **Unlinked**. For local fog, use **New analysis**.
Your earlier results remain available.

If the visibility controls are missing in a viewer started before this
update, run the map viewer launcher again to enable grouped readings and
saved visibility settings. Leave any active download window open.

In Andarax, use **Filters** on the map to select one or more compass sectors,
slope limits in degrees and elevation limits in metres. The viewer derives
these from local IGN MDT05 terrain on the 30 m study grid. Each compass
sector spans 45°. Slopes below 5° form a separate flat category. Choose
**Dim**, **Hide** or **Grey** for excluded terrain, then **Apply filter**.
The analysis uses only matching cells. Inspecting an excluded location
still shows its underlying measurement with a warning.

**Compare terrain** synchronizes two maps. The left contains NW, N and NE
and the right contains SW, S and SE. Both use the same height and steepness
limits. **Open analysis** shows the two histories and **CSV ↓** includes a
group column. Check cell counts, altitude and coverage before interpreting
a difference. The two sides can differ in vegetation and altitude as well
as orientation. The × beside the filter resets both views.

## Online colour imagery

Under **Reference maps**, switch on **Satellite RGB · online**. Spain’s
[IGN / CNIG service](https://pnt.ign.es/visualizadores-y-servicios-web)
shows a Sentinel-2 overview and detailed PNOA aerial photos at close zooms.
The imagery is the latest published mosaic. Acquisition dates vary across
the map and stay independent of the timeline. Pin the layer details to
adjust opacity. Probes and analysis keep using the selected data layer.

The switch starts off. The viewer remembers it and the opacity in this
browser. When enabled, the browser requests tiles for the viewed area
directly from IGN. No key or archive import is required. If a tile fails,
the viewer switches off the overlay and offers **Retry imagery**.

## Explore Alpujarra–Andarax in 3D

Select **3D** beside **Places**. If the terrain is missing, choose **Prepare
3D terrain**. The **Terrain** menu shows progress, pause, resume and retry.
It uses the same QGIS installation as map preparation and needs about 3 GB
of free space during a first build. You can keep using the flat map while it
runs. Elevation becomes available before OpenStreetMap finishes. Satellite
imports run independently. Only the optional online reference requests
new imagery as you move the camera.

Drag to pan, right-drag to rotate and tilt, and scroll to zoom. On touch
screens, use two fingers to tilt, rotate or zoom. Drag the compass ring or
click it to face north. Reset orientation returns to a 45° tilt facing north.
Use **Lens** below **Tilt** to adjust perspective from 18 to 120 mm. Try a
50° tilt and 18–24 mm to make the foreground stand out against distant
ridges. At 85–120 mm the landscape appears flatter. The viewer keeps the
map centre and its scale steady as you change the lens. Use zoom to change
that scale. The lens uses a virtual 24 mm frame height and starts at 24 mm.
**Compare dates** applies the same lens to both maps. The viewer remembers
your lens and terrain preferences and opens in 2D each session.

In 3D, use **Camera** in the map toolbar to save a view. Adjust your view,
choose **New item**, double-click the field, type a name and click **Save**.
Select a saved name to return to its centre, zoom, compass direction, tilt
and lens. The list and save confirmation show focal length in millimetres.
Older views use their original 36 mm perspective. To store another lens,
select the view, adjust **Lens** and press **Save**. The current
layer, date, shading and vertical exaggeration stay in place. The first
name appears by default when you enter 3D. Choose it from the list to move
there. With a saved name selected, **Save** updates that position and
**Delete** removes it. Positions are stored in `andarax-camera-positions.json`
in the local map directory.

Use **3D → Terrain → Elevation source** to choose the ground beneath all maps.
The viewer remembers this choice separately from playback quality.

* **Enhanced · 0.5 m** is the default. Run **Local terrain** for a saved region,
  then zoom in. The viewer reads the original IGN MDT50cm-cob3 elevations
  for nearby surveys, even with result colours hidden. It averages heights
  at wider scales and blends into the regional grid through the survey
  margin. Missing sheets or unreadable surveys fall back to regional ground.
  The newest saved study per region wins, with a study open in Local terrain
  taking priority. An older study can have less coverage.
* **Regional · 5 m** uses Spain's [IGN / CNIG MDT05](https://datos.gob.es/es/catalogo/e00125901-spaignmdt05)
  across the study area. Both modes retain the 20 m surroundings.

Try **Terrain shading** and a low viewing angle to see small channels in
relief. The 0.5 m spacing belongs to the source grid. Screen detail also
depends on zoom, angle and the 3D mesh. The same ground serves all dates.
A historical photo cannot reveal past changes in elevation or acquire
extra image detail from this setting.

In **2D → Terrain**, **Terrain shading** starts on at 35% when a local elevation
map is available. Adjust the intensity or turn it off to read the original map
colours. The viewer remembers 2D and 3D shading separately. The surrounding
map has its own relief. In 3D, use **1×** for true terrain proportions.
Shading and vertical exaggeration affect the display only. Analysis downloads
keep their source values, and ROI areas remain horizontal map areas.
**Smooth playback** reduces display detail at 5 fps and above and restores it
on pause. **Maximum detail** can run more slowly. Both preload upcoming
georeferenced tiles for the tilted view and keep the selected dates in order.

In **Reference maps**, turn on **OpenStreetMap** to show village names and
watercourses over greenness or any other layer. Hover over the row or pin
its details to adjust opacity and choose village names, watercourses,
settlement outlines, roads, local streets and paths independently. Zoom
in for smaller places, streets and tracks. **Reset details** restores the
two default features at full opacity. Both comparison panes use the same
settings in 2D and 3D.

The OpenStreetMap switch, all six detail choices and opacity save automatically
in `andarax-osm-settings.json` in the local map directory. Turning the overlay
off preserves its detail choices. They apply across camera positions, map
layers and viewer restarts.

**Show surrounding map** adds muted relief, roads, paths, settlement
outlines and place names outside your active municipalities. In both 2D
and 3D the selection keeps its own map and reference settings, even if an
older terrain archive covers only part of it. The regional maps include
the other approved municipalities and a 20 km margin around the full area.
In both views the Mediterranean is blue. Its outline comes from the bundled
OpenStreetMap coastline and preserves the small islands near the coast. This display colour
does not change elevation, rainfall, NDVI or their statistics.
Watercourses appear only inside the outline. They include canals, drains
and seasonal channels, so a blue line alone gives no evidence of flow.
Settlement outlines follow mapped residential areas. Coverage varies.

Both views use one offline [Geofabrik Andalucía extract](https://download.geofabrik.de/europe/spain/andalucia.html)
and show the same features on every date. © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
ODbL. Use **Terrain → Prepare regional terrain** for the approved area.
This also builds missing OpenStreetMap tiles from the saved extract when
available. **Terrain → Refresh OpenStreetMap** opens the storage estimate
for updating the vector maps alone. Confirm to check for a newer snapshot.
During a regional satellite import, open **Prepare missing data → Check
OpenStreetMap update → Confirm OpenStreetMap update**. The imagery job
keeps running. The viewer checks the Andalucía extract and replaces the
street map only after the new tiles pass verification.
Changing active municipalities reuses these maps without a new download.

The coastline in `src/mediterranean.json` is derived from © OpenStreetMap
contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright). To refresh
the bundled outline, run `terrain_sea.py <andalucia-extract.osm.pbf>` with
QGIS Python before building the viewer.

The regional products live in `regional/terrain` under the map data directory.
They reuse the elevation samples and Andalucía extract from the original
archive in `sources/andarax/terrain`. Each product becomes available separately
after verification. Run `node tests/terrain-context.mjs` with regional rainfall
and terrain prepared to check both views against a smaller terrain boundary.

For the original archive, the following controls and commands still apply.
The viewer reuses compatible Alhama and AL20 height samples and verified
download blocks. **Repair terrain tiles** rebuilds the display from these
heights. The last published version stays available until a replacement is
verified. The command-line equivalent is `"OpenMapViewer.cmd" terrain-3d`,
with optional `--repair` or `--refresh-osm`. After building the viewer,
`npm run test:terrain` checks the prepared maps in a separate read-only Edge
session and measures playback at 5, 12, 20 and 25 fps.

## Prepare and update the maps

Select **Alpujarra–Andarax** for the approved study area. The map shows
the approved boundary and hides data outside it by default. Check **Show
surrounding map** above the map to see the surroundings. The original
AL20 maps remain available as a separate area, with their import on hold.

Hover over a layer to open its full menu. Use the buttons below the title
to import, update, retry or load maps. Hovering alone starts no downloads.
The menu stays open for half a second after the pointer leaves. Move back
into the menu to keep using it. Select the **pushpin** beside a layer to
keep its menu open or open it by keyboard or touch. A filled turquoise pin
marks the pinned menu. Select it again, press **Esc** or select **×** to close.
The information icons inside the menu explain individual status fields.

Hover over a dotted abbreviation such as **HLS** or **LP DAAC** for its
full name and a short explanation. The definitions work offline. Select
a blue term to open the reference in a new tab. On touchscreens tap once
for the definition and again for the reference. Inside a button or an
existing source link, the original action stays available and the hover
card offers **Open reference**.

**Map import → By layer** follows the sidebar order. Choose **Open import
status** in a layer menu to highlight its card. Expand the guide to see
where the data come from and what the viewer builds. **View NDVI source**
jumps to the original Sentinel-2 captures. **View extra dates** opens the
additional screening job. These links only navigate.

**Greenness · NDVI** counts distinct saved dates, including extra captures.
The regular import counts windows checked, even if they had no usable image.
For a shared run, **Batch import** shows its combined progress. **View in
batch** highlights the product without changing your selection. Each weather
package covers rainfall and both temperature extremes. Starting a single
product from **By layer** leaves your saved batch unchanged.

For monthly NDVI, expand **Current activity** in either location. During
Sentinel-2 recovery, the counter advances after each observation date.
A date can involve several scenes, quality masks and image bands. Recent
events include full-band retries. Transfer figures refer to the current date.

The Alpujarra–Andarax import checks twice-weekly Sentinel-2 windows from
January 2017 through the selected end date. NDVI is selected by default and reuses saved
same-date NDVI values from AL20 where they overlap. Red and near-infrared
bands fill in valid pixels from the newly included area on those dates.
Other layers are listed in the sidebar with their import status. The
checkboxes under **Layers to import** set the products for the next run.
The import uses the approved boundary. Run `OpenMapViewer.cmd andarax --through
YYYY-MM-DD` to prepare or resume NDVI from the command line.

Open **Map import → Batch import** in the viewer toolbar and tick the products under **Layers
to import** before selecting **Start import** or **Resume import**. The viewer
saves the selection with the local archives. **Load new maps** opens a selected
layer from the updated local archive. The panel shows how many twice-weekly windows have been
checked, the current step, and the number of published satellite captures.
Windows without a usable image still count as checked. Use **Load new maps**
to make newly published captures available in the timeline. A running import
continues after the viewer closes and uses its saved checkpoints on resume.
During a transfer the panel shows source bands read, bytes received in the
current window, and the recent receive rate. The rate uses HTTP image bytes.
Expand **Recent import log** to see stages and retry messages.

Map preparation uses the Python installation included with QGIS. The supplied
launcher recognizes the installed QGIS LTR or accepts `QGIS_PYTHON` pointing
to another QGIS Python launcher. The playback server uses standard Python.
Archives and analysis files initially use `%LOCALAPPDATA%\Algarroba\MapViewer`.
Use `OpenMapViewer.cmd relocate D:\Algarroba\MapViewer` to copy and verify the
existing archives and select a larger local data directory for both launchers.
`--data-dir` overrides the selected location for one invocation.

Import the already clipped Alhama QField project by passing its extracted folder
containing `Seasonal_scenes.csv`, the QGIS project and `data`.

```powershell
& '.\OpenMapViewer.cmd' alhama 'path-to\Algarroba_Alhama_Seasonal'
```

When the Alhama archive is present, Alpujarra–Andarax also lists **Potential
runoff paths** under **Water, moisture & local climate → Moisture & drainage**.
Choose **Zoom to runoff map** in the layer details. Map tiles, probe values and
the GeoTIFF download all come from the saved 8 × 8 km Alhama survey. Zoom
follows the selected municipalities. The download covers the entire survey.

The Alhama field guide describes eight-direction flow routing on a
depression-filled 5 m IGN terrain grid over a 16 × 16 km window. Values are
hectares draining to each cell. The map omits catchments touching the outer
calculation boundary and cells below 2 hectares. A blank cell can still
contain a small gully. Compare with **Mapped watercourses** or the
**Watercourses** switch in OpenStreetMap and check possible walls in the field.

### Compare saved studies with a photograph

1. In **01 Landscape, terrain & soils → Terrain & hydrology**, switch on
   **Local terrain**. For **Local fog**, go to **02 Water, moisture & local
   climate → Fog potential**. Inspect either overlay to change its opacity,
   map and colour scale. You can also click the result colour key in the
   map's date panel. Both layers can be searched and included in **My layers**.
   Open **Result layers** above the map library or in the analysis panel to
   choose saved regions, runs and backgrounds.
   The viewer finds completed terrain and local fog studies in the archive,
   including studies saved before this update. Each result keeps the grid
   and footprint it had when it was calculated. No rerun or import is needed.
   Expand **How to read** under the colour key for the selected map. The
   same guide follows the chosen terrain or fog view in the editor. Local
   relief compares ground with the neighbouring hillside. To check a blue
   hollow, trace its contributing area and check depression depth for an
   exit. Flow direction uses a compass with a separate outlet colour.
   Fog frequency counts favourable hours with usable input at each cell.
   A single-hour result instead shows which cells passed the test.
   Other calculated maps have reading notes in **Layer details**. On a
   time series, expand the guide below the plot for units and comparisons.
2. Select **Local terrain** or **Local fog**. The first activation fits the
   results. The eyes combine layers, and choosing a visible name brings it to
   the front. Under **Saved regions**, use each eye to show or hide a survey,
   **Fit** to zoom to one region, or **Fit visible** to frame the selected set.
   The newest run for each region is used by default. Choose a previous run
   in its row to inspect an earlier period or boundary.
3. Under **Reference map**, pick the aerial photo mosaic or another prepared
   background. This chooser also controls the normal raster reference switches.
   Move **Opacity** for the selected result. **Swipe** reveals the base on the
   left, **Base only** hides the results and **Results only** hides the background
   images. **Blend** restores both. Close side-by-side comparisons before using Swipe.
4. **Open analysis** reopens the focused study. **Show on map** returns to the
   saved layers with the selected fog mechanism or terrain display and scoring
   options. Those display settings apply across the selected layer. The browser
   remembers adjustments, active layers and run choices. Closing the analysis
   panel keeps the layers on the map. Turn both eyes off for the normal view.

Within one layer the focused region takes priority at each valid cell.
Missing cells reveal another overlapping survey or the underlying photograph.
A partial survey provides no information about features in the unmapped part.
Wall symbols represent candidates for inspection. Runoff paths show potential
flow over the surveyed terrain.

The fog preview and result layer share a colour setting for each fog type.
**0–100%** shows the full range of usable hours. **Local scale** stretches the
colours from the lowest to highest value in the focused result,
excluding missing cells. All visible regions in that layer use the same
limits. A constant result falls back to the standard range. With **Custom**,
drag either handle or enter exact limits. Values outside those limits keep
the end colours. This only changes the display. Each numeric terrain product
has its own scale too. Flow directions are categories and use fixed colours.
Use matching study dates and fixed limits to compare regions.
The map date and ordinary probes refer to the underlying layer. To read
individual terrain cells and follow drainage, reopen the terrain study.

### Local terrain and drainage at 0.5 m

Save a polygon in **Probes & Regions**. Under **01 Landscape, terrain & soils** open
**Terrain & hydrology → Analyse terrain · 0.5 m** or choose
**Open analysis → Landscape → Terrain · 0.5 m**. Select the region and check
the coverage before preparing it.

* For registered downloads, open **Map import → Data providers → CNIG → Connect account**.
  The separate Edge or Chrome window shows **Connecting to CNIG** while it
  waits for the website. The viewer retries a dropped initial connection once.
  Enter your credentials only on `centrodedescargas.cnig.es`. Close the window
  or use **Cancel sign-in** to stop. After sign-in the window closes and
  **Session saved** means this PC has a saved session.
  The viewer checks it on the next transfer. You can also connect directly
  from Local terrain when sheets are missing. Guest downloads are subject to
  [CNIG's guest limit](https://centrodedescargas.cnig.es/CentroDescargas/faqs).
* The Windows connector requires Node.js, the project's Playwright package
  (installed by `npm.cmd ci`) and Edge or Chrome. It uses a fresh browser context.
  Only CNIG cookies are retained, encrypted for the Windows user under
  `%LOCALAPPDATA%/Algarroba/CNIG`, outside the map archive. Credentials go
  directly to CNIG. **Disconnect** forgets the local sign-in and keeps the maps.
* Selecting a polygon checks local files against the
  [official sheet index](https://centrodedescargas.cnig.es/CentroDescargas/documentos/Informacion_Auxiliar_MDT50cm.zip).
  The viewer shows polygon and drainage margin coverage separately. Opening a
  study does not download any elevation sheets. **Download & analyse** fetches
  missing sheets one at a time, then checks coverage again and starts drainage
  analysis. The estimate allows about 110 MB per missing sheet. Actual sizes vary.
  For an existing study, open **Survey** to check for missing sheets.
* Completed downloads and their catalogue IDs, bounds, dates, versions and
  SHA-256 checksums stay under `regional/lidar/sources`. The worker checks grid
  spacing, projection, footprint and raster readability before accepting a file.
  A stopped transfer keeps completed sheets for the next run. If CNIG requires
  verification, choose **Reconnect** and retry. If the site cannot be used,
  download the exact filenames from the [CNIG MDT50cm catalogue](https://centrodedescargas.cnig.es/CentroDescargas/modelo-digital-terreno-mdt50cm)
  into Downloads or the sources folder. Choose **Recheck files**.
* **Prepare available area** explicitly runs with partial coverage. Missing cells
  can interrupt drainage paths. The viewer uses only native 0.5 m ground models
  from the third survey in EPSG 25830. It never substitutes coarser elevations.
  No fog, satellite or regional terrain preparation is required.
  Obra derivada de MDT50cm-cob3 2022-2025 CC-BY 4.0 scne.es.
* The bounding rectangle plus a 150 m margin on each side must fit 9 million
  cells and 2,048 m per side. The estimate includes the margin. Results and
  reviews persist under `regional/lidar/<study key>`. New sheets or an edited
  polygon create another study. **Survey** reopens earlier runs for the same
  region ID and provides GeoTIFFs with their full routing margin. Mask bit 0
  marks cells inside the polygon and bit 1 flags uncertain upstream area.
  Missing cells are 255. Direction codes 0–7 run clockwise from east, 8 is
  an outlet. Downloads include the source grid and a GeoJSON of unverified steps.
* Choose a probe to sort by distance. Select **Explore drainage** and click near
  a channel to trace its blue catchment and white downstream path. A click
  snaps within 3 m to a line at the selected threshold. **Exact cell** skips
  snapping. The threshold affects the display and snapping only. A candidate
  on a side slope may drain a much smaller area than the main channel. Use
  **Trace channel** where available to compare. A depression's volume is
  the sum of fill depth times 0.25 m² over the connected depression.
* The raw elevation map supplies the profiles and step measurements. Priority
  flood raises pits only in a routing copy. Each cell drains to one of eight
  neighbours, following the spill route across flats. Amber channels may have
  additional contributing area beyond the survey. These paths do not measure
  discharge, rainfall, soil infiltration or actual water storage. In 3D,
  **Enhanced · 0.5 m** uses the unfilled ground for the surface. Increasing
  vertical exaggeration up to 10× affects the entire view. Use **1×** to
  judge true slopes and profiles for measurements on the original grid.
* In **Open analysis → Result layers → Local terrain**, choose the saved
  run for a region, then **Open terrain viewer**. The link opens that exact
  survey in a new tab with local relief, flow lines and candidate steps. Bookmark
  it to return while the same local viewer is running. It opens saved data
  without starting a calculation or downloading survey files.
  Use **Start**, **Previous** and **Next** to inspect steps in score order.
  For more than 100 matches, choose a range to jump to its first step.
  Select a probe to review by distance or use **Scoring** to change the ranking.
* The detector tests five directions across drainage cells with at least 50 m²
  upstream. A candidate needs a 0.45 m drop over 1.5 m, an extra 0.22 m beyond
  the adjacent grade, a continuous span of 1.5 m and banks above 0.1 m.
  Detections within 2.5 m of a stronger face are suppressed. **Scoring** reweights
  the retained steps by excess drop, transverse width, banks, upstream grade
  and linked steps. Original weights are 35/25/15/15/10. Changing the weights
  changes only the current ranking. These are exploratory scores. Natural
  ledges, roads and terraces can look similar to walls. The drop includes
  natural slope. **Field review** stores a classification, note and optional
  compressed photograph on this computer separately from the computed score.

### AL20 reference layers

Prepare the AL20 reference layers and choose an initial satellite period. A
whole-history preparation reads thousands of source assets. Use a short
interval first to confirm transfer speed and estimate disk space for the
display tiles and analytical GeoTIFFs. The date range and data coverage shown
in the viewer come from the published archive.

```powershell
& '.\OpenMapViewer.cmd' al20 --basemap-only --terrain --aerial --soils --watercourses --land-cover
& '.\OpenMapViewer.cmd' al20 --refresh --append --start 2026-12-01 --through 2026-12-11
& '.\OpenMapViewer.cmd' al20 --resume --append --start 2017-01-01 --prioritize-years --publish-every 4 --continue-on-source-error
```

Use `--resume` after an interrupted preparation and pass the same date range.
`--prioritize-years` starts near early June in years still missing captures.
It publishes each new year as soon as its first capture is ready, then fills
the remaining twice-weekly windows.
With `--pause-file` in append mode, placing a file at that path lets the current
window finish and publishes its progress before releasing the archive.
Use `--satellite-layer ndvi` for a smaller first import focused on greenness.
The default prepares all three satellite layers.
The last published archive remains readable during preparation. Click
**Reload archive** after an update to see new dates and layers. Append mode
reuses previously rendered assets and publishes changes transactionally.
The archive accepts one preparation job at a time.
A complete regional capture can take around 180 MB for the three display layers
and analytical rasters, depending on coverage. The regional reference download
includes terrain, aerial imagery, soils, watercourses and six land-cover surveys.

## Weather inputs

For the original Andarax archive, open **Map import → By layer → ERA5-Land
rainfall and temperature**. Use **Preview weather download → Confirm weather
download** to save the daily inputs while an imagery import runs. After that
import finishes, **Check for updates → Load maps** publishes the three weather
layers together. On a new archive, **Import layer** also fetches the baseline.
The regional PTI-grid rainfall series has its own update in **Prepare analysis**.

The optional [EODC Orbit reader](https://eodc.eu/35-years-of-hourly-weather-over-land-one-datacube-era5-land-data-now-in-eodc-orbit/)
uses public Copernicus ERA5-Land data without a CDS account. Install it once
from the viewer directory with Python 3.12 or later and reopen the viewer.

```powershell
python -m venv .venv/orbit
& .venv/orbit/Scripts/python.exe -m pip install -r requirements-orbit.txt
```

The viewer derives all days from January 2017 on the same 0.1° grid. Daily
temperature extremes use the 24 hourly samples from 00 to 23 UTC. Rainfall
sums 24 one-hour amounts ending from 01 UTC to the next midnight. Blank
coastal cells stay blank. The first download checks the original rainfall
grid and compares 2021 temperatures with fully covered PTI-grid cells when
available. The older CSIC daily temperatures differed spatially from PTI-grid,
so those files are kept separately for comparison. Each refresh checks the
last month of final data and recomputes provisional days. A correction can
require republication even if the latest day is unchanged.

`OpenMapViewer.cmd weather-sources` downloads the public CSIC PTI-grid and
ERA5-Land subsets directly at their native grid spacings. The command prints
the paths of two manifests for the `--weather` arguments and uses each
provider's actual latest date. The public ERA5-Land aggregate ends in 2021.
For current data use `OpenMapViewer.cmd weather-cds` after setting up the local
CDS credentials, accepting the dataset terms and installing the optional
`requirements-cds.txt` in the repository virtual environment.

Pass one `--weather` manifest per provider. The input is a daily gridded CSV
covering the map bounds with columns `date,longitude,latitude,rain_mm,tmin_c,tmax_c`.
Use ISO dates, decimal degrees, millimetres and degrees Celsius. Blank values
represent missing cells. Supply the actual release and reporting-day convention
with the inputs. The official newer archives are available through the
providers' own credentials and download tools. [SARAI-data API](https://sarai-data.igme.es/guia-api) · [ERA5-Land download](https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land-timeseries?tab=download)

```json
{
  "provider": "pti",
  "path": "pti-daily.csv",
  "release": "Release identifier from the source export",
  "dayDefinition": "Reporting-day convention from the source export"
}
```

Use `era5-land` for the ERA5-Land input. Prepare its daily precipitation from
hourly increments and the daily temperature minimum and maximum from a
complete day of samples. Climate Data Store increments describe the hour
ending at the timestamp, so a UTC rainfall day uses hours 01:00 through the
following 00:00. [ERA5-Land data conventions](https://confluence.ecmwf.int/x/Dg32Hw)

```powershell
& '.\OpenMapViewer.cmd' al20 --refresh --append --basemap-only --weather pti.json --weather era5-land.json
```

## Analysis and playback

Set playback above 12 fps to prepare the selected dates for the current
view, with a maximum of 25 fps. The viewer caches the visible raster for
each capture and decodes upcoming maps ahead of playback. The overview
uses smaller images. At higher zoom, the viewer reads more detailed tiles
for the visible area. The prepared maps are reused when replaying the
same view. Pan or zoom to pause playback and prepare the new view.

### Choose a greenness layer

Alpujarra–Andarax has three NDVI layers. Choose the one that matches the
question you want to answer.

| Layer | What you see | When to use it |
| --- | --- | --- |
| **Greenness · NDVI** | Individual Sentinel-2 captures at 10 m from 2017, including extra clear dates | Inspect detail and see where a specific image has data |
| **Greenness · 3-day NDVI (HLS)** | Three-day windows at 30 m from 2017 with Earthdata access, or from 2020 via the public mirror | Follow short-term changes and inspect gaps between clear observations |
| **Greenness · Monthly NDVI since 2008** | One 30 m map per completed month, combining Landsat, Sentinel-2 and HLS | Compare the same season across years and track longer-term recovery |

Monthly NDVI opens by default when published. For a fire, use **Browse fires**
for observed before/after pairs and the monthly timeline for the longer trend.
The two regular timelines share daily HLS observations. Each has its own build
and validation report. Updating one leaves the other timeline unchanged.

The former **Gap-filled NDVI** layer, its preview and the three-day timeline
built from saved Sentinel-2 captures are retired. They no longer appear as
fallback layers or import actions. The original observation archive remains
the source for individual Sentinel-2 dates.

### Archive housekeeping

After a verified update, the viewer removes superseded tiles and versioned
analysis rasters from the updated HLS, monthly, Landsat history or wildfire
comparison database. It keeps all published views, active restart checkpoints
and current validation reports, including the separate monthly pilot report.
A completed fire update can release older comparison checkpoints. Original
satellite observations, shared daily crops, probes, regions and camera positions
are outside this cleanup. Large amounts of unused database space are compacted
when enough working space is available. If validation or free space is
insufficient, the viewer logs the deferral and retries on a later update.

Early 2017 observations recovered from the retired gap-filled layer live in
`sources/andarax/ndvi-recovered-2017` inside the map data directory. Its
`manifest.json` records dates, original scene IDs, pixel counts and file
checksums. These are partial observations, so the viewer keeps them separate
from the regular 10 m timeline. The original seed rasters are preserved there
as well. The recovery utility in `preserve_seeds.py` verifies the saved copies
on repeat runs.

### Monthly NDVI since 2008

Open **Map import → By layer → Monthly NDVI since 2008** or the layer
menu. Choose **Build monthly NDVI** for the first run, or **Update monthly
NDVI** to incorporate new observations. No separate satellite import or
three-day map build is required. If a three-day HLS import is running, choose **View HLS progress**
and let it finish first. The two jobs share daily observations and run one
at a time. Choose **Resume monthly NDVI** after a pause. The viewer checks
saved inputs again and reuses completed work. Choose **Load monthly NDVI**
when validation and rendering finish.

The **Reuse and download plan** appears as the build progresses.

1. Reuse compatible daily NASA HLS crops, including those from three-day
   playback. Fetch missing HLS back to April 2013. Use USGS Landsat 5 and 7
   through 2016 for the early years and the overlap with HLS. Reuse local
   Landsat crops, Sentinel-2 observations and repairs on the approved grid.
2. Count clear dates in each month before filling gaps. Check extra originals
   if at least 1% of the region or 1% of former cutouts has no clear date,
   or at least 10% of the region has fewer than two clear dates.
3. For sparse months, try up to two extra dates per sensor family. Native
   Sentinel-2 checks start in 2017. For sensor calibration, aim for three
   paired dates per season per modern sensor family across the archive,
   using local pairs first. These limits guide downloads only. The plan
   records selected and skipped checks in `sources/andarax/ndvi-series/monthly-download-plan.json`.
4. Check sensor continuity, combine observations and test gap estimates on
   withheld measurements. Daily HLS takes priority at each pixel. A clear
   original can supply missing cells for the same day. Each day counts once.

Save your [Earthdata Login user token](https://urs.earthdata.nasa.gov/documentation/for_users/user_token)
on one line in `%LOCALAPPDATA%\Algarroba\earthdata-token.txt`. This file lives
outside the repository and the map archives. Each build reads it when it starts.
The `EARTHDATA_TOKEN` environment variable is an alternative when the file has
no usable token. The monthly release uses NASA Earthdata (LP DAAC) for HLS.
Microsoft Planetary Computer supplies USGS Landsat and Element 84 Earth Search
supplies Copernicus Sentinel-2. **Map import**
shows any remaining backfill blockers.
[HLS access and providers](https://hls.gsfc.nasa.gov/data-access-and-tools/)

```powershell
& '.\OpenMapViewer.cmd' andarax-ndvi-series --source monthly
& '.\OpenMapViewer.cmd' andarax-ndvi-series --source monthly --local-only
& '.\OpenMapViewer.cmd' andarax-ndvi-series --source monthly --restore-cutouts
```

The second command builds a standalone pilot from saved data for inspecting
coverage and validation. Its archive is
`andarax.ndvi-monthly-fused.pilot.sqlite`. The third command checks and recovers
original Sentinel-2 cutouts independently of Earthdata access. It can resume
from the saved observations and accepts `--start` and `--through` to check a
subset of dates. Only a full build publishes a monthly timeline. Pilot
results stay separate from the release displayed in the viewer.

The layer has one frame per completed calendar month on the 30 m grid.
Each pixel first uses a median of its clear, sensor-calibrated observations
across distinct dates. A missing pixel can be estimated from short brackets
where local validation supports the method. **Monthly NDVI view** switches
between the fused map, **Observed only**, **Evidence**, and **Seasonal
difference**. The last view compares each pixel to its usual NDVI for the
same calendar month in the fixed 2017–2025 reference period.

The monthly analysis GeoTIFF includes the NDVI, evidence class, contributing
date range, number of observed dates, source families, estimated error where
validated, and seasonal difference. **Download NDVI validation report** gives
the outcomes of the source recovery, sensor comparisons, and fill checks.

### Vegetation indicators and fire recovery

In **03 → Vegetation dynamics**, **Annual greenness** is the median of calibrated, observed
monthly NDVI values on the shared 30 m grid. A valid year needs at least
nine observations, including two in July–September and two from the preceding
December through February. **Seasonal fluctuation** is the 90th minus 10th
percentile. **Seasonal contrast** subtracts summer from winter greenness.
**Observation quality** shows the observed fraction of all twelve months.
For example, 75% means nine months with direct calibrated observations.
A pixel with zero such months shows 0%. A blank area has no published result.
Winter uses the year in which February falls. When the preceding December
is missing, both January and February must be observed.
**Gap sensitivity** subtracts the observed-only annual median from the median
including supported monthly estimates. Blank cells lack one or both results.

Three-year maps use the median and standard deviation of three consecutive
annual medians and exclude cells burned during the window. **Long-term trend**
uses the median of all pairwise slopes, in NDVI per decade, across at least
eight valid years. It includes disturbances.

All ten maps follow the monthly imports across the mainland. The viewer
prepares eligible years from saved files in the background. You can keep
using older results while each block is upgraded. Provisional blocks use
observations only. Gap sensitivity waits for the validated monthly release.
The tree models read the same three-year variability map shown here. Previously
prepared scores may need recalculation after an input changes.

Select a saved point or polygon in the
analysis panel for its history. Rainfall cells represent the coarser native
weather grid. Vegetation height averages use available vegetation returns only.

In **05 → Wildfires → Fire study**, select a perimeter to compare the burned area with its
seasonal history. The calculation drops the ignition month and repeated burns,
then takes the median for each calendar month in the preceding five years,
requiring three valid years per month. Raw histories retain the mapped area
inside the study boundary. For detailed fires the viewer pairs each eligible
30 m cell with a similar unburned cell 60 m to 2 km outside the fire. It uses
pre-fire greenness, elevation, slope, aspect and available pre-fire land use.
Several burned cells may share a reference cell. Check the matched counts.

Expected NDVI equals the burned cell’s baseline plus the reference cell’s
change from its own baseline that month. Without suitable references, the
viewer uses the burned area’s own baseline. Monthly percentages compare the
means on paired cells with expected NDVI of at least 0.1. The annual recovery
map shows each cell’s median monthly percentage. A greenness recovery year
requires two successive full years with a median of at least 90%, each with
at least 70% of the analyzed cells supported. This screening rule cannot
establish that a tree canopy has returned. Compare dated height and crown
observations separately.

### Rainfall, tree evidence and photo review

For the selected municipalities the rainfall archive starts in January 1961.
Use **Prepare missing data → Rainfall** to extend an older regional archive.
During a satellite import, choose **Prepare analysis → Rainfall only · all
approved municipalities → Refresh regional rainfall**. This uses the saved
municipal boundaries and an independent rainfall archive. It preserves any
custom comparison periods. Choose **Load results** and check the date on
**Monthly rainfall**. The regular rainfall checkbox under the original
Andarax products updates the smaller study only.
Partial years are available as complete days and months. Annual comparisons
stop at the last complete calendar year.

**Monthly rainfall** sums complete daily totals on the
[PTI-grid](https://sarai-data.igme.es/rejilla-pti) grid. A missing day
invalidates that cell's month. **Rainfall anomaly** subtracts the mean
for the same month of 2008–2025 with at least ten supported years. The
native grid is about 2.5 km across. A shared regional rainfall signal
cannot identify individual irrigation events or attribute causation.
Opposite hillsides can share the same rainfall measurement.

In **02 → Rainfall**, choose a rainfall layer. The **Rainfall map** menu switches
between monthly totals, anomalies, calendar or October–September years,
seasonal totals and the current change, trend and confidence maps. Use
**Months & years** to choose individual months, the start of the annual
cycle and the years to compare. For example, winter 2020 sums December 2019
through February 2020. A missing selected month makes that total unavailable.
In the regional viewer, valid changes immediately recalculate the maps from
saved monthly values without starting a download or changing the archive.
The map summary fits the area-weighted series over the supported parts of
the selected municipalities. The coverage percentage reports how much of
the selected area contributes. Use **Open analysis** for a filtered slope,
probe or polygon. The original non-regional archive retains the
**Calculate & view** workflow.

- **Rainfall change** subtracts the earlier period’s mean from the later
  period’s mean, in millimetres. Each cell needs every selected year in
  both periods. Inspect a cell to see both averages. **Climate normals**
  compares 1961–1990 with 1991–2020 using the
  [WMO reference periods](https://community.wmo.int/site/knowledge-hub/programmes-and-initiatives/climate-services/wmo-climatological-normals).
  **Recent years** compares 2008–2016 with 2017–2025. Both presets select
  calendar years. Change the months afterwards for a seasonal comparison.
- **Rainfall trend** uses the median of all pairwise slopes (Theil–Sen),
  expressed in millimetres per decade. It requires at least ten complete
  totals per cell. Brown means drier and blue means wetter. The fitted
  direction can change when a shorter interval starts with unusually wet years.
- **Relative rainfall trend** divides the slope by that cell’s mean over
  the fitted years and multiplies by 100. Values are percent per decade.
  A zero mean stays blank. Check the absolute trend for very dry seasons.
  On either trend map, **Dim uncertain** mutes cells whose 95% interval
  includes zero. **Inspect pixels** still shows the original slope, interval,
  period mean and number of years. Relative limits use the same scaling.
- **Trend confidence** marks a direction only where the 95% slope interval
  excludes zero. **Unresolved** means the data also support no change.
  Inspect the trend map for the interval and sample count. These intervals
  assume independent years and have no correction for testing many cells.
  Treat spatial patterns as exploratory.
- **Seasonal redistribution** divides mean seasonal rainfall by the mean
  annual total within each comparison period. Click a season to map the
  later share minus the earlier share in percentage points. The table also
  shows mean rainfall in mm, since a season can lose share even if it gets
  wetter. Here winter groups January, February and December of the same year
  so the four seasons partition each calendar year. Both annual means must
  be positive. Blue indicates a larger share and brown a smaller one.

**Tree cover estimate** uses [Su et al. (2025)](https://doi.org/10.1038/s41597-025-05021-9),
an annual model for 2017–2021 based on Sentinel-1, Sentinel-2 and GEDI.
It shares imagery with the vegetation indicators. Its native scale is 10 m.
A July marker represents the whole year and may combine observations from
both sides of a fire. The optional Copernicus Tree Cover Density import
uses a local Copernicus Data Space access token in
`%LOCALAPPDATA%\Algarroba\copernicus-token.txt` or `CDSE_ACCESS_TOKEN`.
A NASA Earthdata token belongs to the HLS workflow. Alternatively place
complete official 10 m pairs for E31N16 and E32N16 in
`sources/andarax/eco-structure/copernicus` inside the map data directory.
In **Prepare analysis**, select **Canopy and height surveys** and **Tree
evidence · 10 m**, then confirm and load results. Complete Copernicus pairs
after 2021 extend the Iberian series for the approved mainland. The overlapping
years keep their Iberian estimates, including the 2017 baseline. A jump across
the 2021 boundary can reflect a change in canopy model. The editor lists saved
survey years separately from years that have a calculated score. Greenness
alone never extends the score. The separate historical import keeps its own
Copernicus files in the history subfolder.

**Vegetation height** uses [IGN PNOA MDSnV](https://pnoa.ign.es/pnoa-lidar/modelo-digital-de-superficie-normalizado)
from December 2014–January 2015 and a [later lidar canopy surface](https://doi.org/10.5281/zenodo.13946862)
from July–October 2020. The earlier product retains the highest positive
2.5 m return in each 10 m cell and masks ambiguous zeros. The later
surface uses a different estimator. Direct subtraction can confound
growth, changing coverage and processing. The first survey postdates
the Alhama fire. **Orchard context** identifies mapped olive, citrus and
fruit cultivation in the 2007 REDIAM survey. It has no score weight.

After recalculation, each tree model tracks regional vegetation changes by
survey year. For example, new summer data from 2010 can affect the historical
30 m score but leaves the 10 m surveys unchanged. The check includes the two
preceding years when they contribute to three-year stability. Expand the input
status to see which years need a refresh. Older builds use a broader check
until the next recalculation.

**Tree model** produces an experimental ranking on a 10 m grid. At least
one selected structural measurement must exist in the year. A blank
indicates insufficient evidence. The score cannot be read as a calibrated
probability, tree count or percentage of crown cover.

| Indicator | Default weight | Input values for scores of 0 to 100 |
| --- | ---: | --- |
| Annual canopy | 45 | 0 to 100% |
| Vegetation height | 30 | 1 to 6 m |
| Summer persistence | 10 | NDVI 0.15 to 0.60 |
| Seasonal fluctuation | 10 | NDVI 0.50 down to 0 |
| Three-year variability | 5 | NDVI 0.10 down to 0 |

Scores interpolate linearly between these provisional anchors and clip
outside them. Missing weights are redistributed among present indicators.
Each 30 m greenness value is shared by nine 10 m cells. **Evidence quality**
multiplies the available fraction of selected weight by one minus the
weighted standard deviation of the normalized inputs, scaled to 100.
Hatching marks scores below 70 in this support measure. Compare years
with similar input availability. An added laser survey can change a score.
In **Edit model**, choose a year and a saved probe or move the cursor on the map.
Each row shows the raw measurement, its scaled score, the weight actually used
here and its contribution in points. Check **Require all selected inputs** for
a consistent set of inputs. This leaves missing cells blank and can remove
entire years. With all five inputs, only 2020 has both height and canopy.
Uncheck height to compare the five canopy years on equal terms where the
other inputs are present. Presets are exploratory examples.

The small north-up previews sample the map extent. **Compare with** places a
second configuration beside your draft. Both use the same local observations.
**Save** stores a named configuration in this browser. **Reset** returns to the
balanced preset. To publish at full resolution, choose **Recalculate map**,
check the proposed years and storage, then **Confirm and prepare** and
**Load results**. A build uses the inputs present when it starts.

The download row in the editor tracks the 2020 laser survey and annual
2017–2021 canopy strips for the 72 approved mainland municipalities. Expand
it to resume an interrupted canopy transfer. Alborán is outside the height survey.
New regional scores use saved canopy and height alongside available monthly
NDVI indicators. Regional exports cover the approved mainland even if fewer
municipalities are displayed. Check quality where NDVI is still arriving.
Recalculate after new observations arrive to include them.

**Extending the 2014 map.** The original 10 m laser survey covers the two
pilot fires and any previously requested sites. Clearing **Require all
selected inputs** redistributes weights. Every score still needs a selected
height or canopy measurement for that year. The 2014 map has no 10 m
canopy source. Use the links beside the coverage readout to see the 2014
historical estimate at 30 m or the 2020 surveys at 10 m.

1. Open **Prepare analysis**, select **Download 2014–15 mainland heights
   only**, check the storage estimate and choose **Confirm height download**.
   The viewer validates saved 3 km tiles before requesting missing ones.
   If interrupted, repeat this step to reuse the tiles. The previous map
   stays available while a new mosaic is being built.
2. Choose **Review 10 m recalculation**. Enable vegetation height and allow
   missing inputs if you want to include 2014. Confirm and load the results.
   In **03 → Tree evidence**, choose **Tree evidence score** and select 2014.
3. Open **Historical tree evidence · 30 m → Edit model → Recalculate map**,
   review its independent settings, confirm and load the results to refresh
   the historical product. Check **Evidence quality** alongside each score.

The [IGN flight index](https://pnoa.ign.es/pnoa-lidar/primera-cobertura)
dates the southeastern Andalucía survey to December 2014–January 2015.
The viewer assigns it to 2014 and clips it to that flight boundary and the
approved mainland. The download counter tracks source tiles. The coverage
percentage counts cells with positive vegetation heights or a calculated
score, as labelled. Even a complete download can leave blank cells.
The 30 m historical model can fill some of these locations using independent
same-year structural estimates. The 10 m model never copies these estimates.

For a new archive, run `python-qgis-ltr.bat -B regional_tree_sources.py both`
after preparing municipal boundaries. Use `height` or `canopy` in place of
`both` for one source. This resumable command caches local subsets under
`regional/structure/shared` and runs independently of the monthly importer.
The source stores canopy in compressed Iberian rows, so transfers can be
much larger than the saved strips.

### Historical tree evidence from 2008

Open **03 → Tree evidence → Historical tree evidence · 30 m**. The historical score and
its quality map have their own annual timeline, editor settings and archive
(`andarax.eco-history.sqlite`). Editing, saving and recalculating here leaves
the 10 m score, its settings and review samples alone. Both models start with
the same five scales and weights. Check **Edit model** to compare presets or
inspect a saved probe. The preview uses the latest saved inputs. Use
**Recalculate map → Confirm and prepare → Load results** after acquiring new
inputs or extending regional greenness. Unchanged years are reused.

The map uses the 30 m ETRS89 / UTM zone 30N grid across all approved mainland
municipalities. The island of Alborán is outside the survey. Each year uses
at most one cover and one height value per cell, in this order.

1. [CSIC forest maps](https://bosques.csic.es/) provide modelled canopy
   cover and mean height over part of Andalucía. The initial local catalogue
   covers 2008–2011 and 2014–2023. [Tanase and colleagues](https://doi.org/10.1016/j.rse.2025.115196)
   describe the Landsat and airborne laser modelling approach.
2. Saved Iberian canopy and local laser observations supplement gaps. A 30 m
   average requires at least five valid 10 m cells out of nine. The 2014
   laser survey extends into January 2015 and postdates the Alhama fire.
3. [European GLAD height](https://doi.org/10.1016/j.rse.2023.113797)
   supplies annual canopy estimates through 2021. Modelled zero height
   does not establish that a site is treeless. For missing cover, use
   [Copernicus Tree Cover Density](https://land.copernicus.eu/en/products/high-resolution-layer-forests-and-tree-cover)
   if available, then [NASA GFCC](https://doi.org/10.5067/MEaSUREs/GFCC/GFCC30TC.003).
   The NASA 2010 composite is split by source date into 2009–2011. The 2015
   reference product lacks those dates. A multi-year reference period can
   span a fire. No earlier or later score is copied into a gap.
4. Only when both tree-specific inputs are absent, [Global Pasture Watch](https://doi.org/10.1038/s41597-025-05739-6)
   contributes estimated median vegetation height through 2022. Shrubs can
   raise this measure. The layer shows the share of the mainland using it.

Greenness uses the saved annual summer and fluctuation maps and three-year
stability, with the same wildfire exclusions as the detailed layer. At least
one selected structural input must be available. Weights rescale locally.
The experimental score ranks evidence for trees. The quality layer describes
input availability and agreement. Neither is a probability. Several sources
use Landsat and may share errors. Check the coverage breakdown for each year.
Missing Landsat scan lines, changes in the sources and a growing monthly
archive can affect comparisons. The **Structure only** preset removes the
additional greenness indicators. **Require all selected inputs** with all five
selected excludes median-height fallback and any cell missing an indicator.

After preparing municipal boundaries, open **Prepare analysis → Historical
tree inputs only · 30 m mainland → Check and download tree inputs**.
The viewer checks CSIC forest cover and height, GLAD and Global Pasture Watch
heights, NASA tree cover and any locally staged Copernicus tiles. It reuses
saved files. NASA uses the existing Earthdata token for missing observations.
Review any reported gaps and retry the check if necessary. Choose **Review
30 m recalculation → Use saved inputs only → Confirm and prepare → Load
results** to update the historical score and its quality layer. This keeps
the current weights and the separate 10 m model intact.

Regional vegetation maps update as complete years arrive. Tree scores use
the inputs available when each model was last recalculated. Once vegetation
preparation settles, open each score in **03 → Tree evidence → Edit model**, review
the saved settings and choose **Recalculate map**. The viewer rechecks
source files and reuses years with unchanged inputs.

For command-line preparation, run these resumable commands from the viewer
directory using QGIS Python and the same map data directory as the viewer.

```powershell
python-qgis-ltr.bat -B historical_tree_sources.py
python-qgis-ltr.bat -B historical_tree_epochs.py
```

Regional inputs are kept in `regional/structure/historical`. The first
command accepts `--source csic` or `--source gpw`. The second accepts
`--source glad`, `--source gfcc` or `--source clms`. The last option imports
official unzipped European equal-area Tree Cover Density GeoTIFFs from
`sources/andarax/eco-structure/copernicus` in the map archive. Use the
20 m E30N10 product for 2012 and 2015, or both 10 m E31N16 and E32N16 tiles
for annual products from 2018. Unclassified cells remain blank.

For a direct annual Copernicus download, save a current Copernicus Data Space
access token on one line in `%LOCALAPPDATA%\Algarroba\copernicus-token.txt`.
In the 30 m editor choose **Recalculate map → Tree cover sources → Also
download Copernicus cover from 2018**. Confirm the preview. This reuses
existing files and keeps new tiles in the separate `copernicus/history`
subfolder. The default **Use saved inputs only** makes no network requests.

For developers, `src/calculated-layer-specs.json` defines the shared input
scales, eligibility, weights and palettes. `calculated_layers.WeightedLayer`
applies them to numerical grids. Register each product adapter in
`src/calculated-layers.js` with its local preview endpoint and preparation job.
The editor supplies controls, persistence, point readouts and map comparisons.
Test a new product's sparse preview against full-resolution cells.

**Review samples** uses up to 300 fixed 2019 locations across five score
bands and two burn histories, excluding ignition-year burns. The viewer
loads a year-matched PNOA aerial crop on demand. Classify its centre and
save the confidence. Review labels remain in the local analysis folder.
A spatial block split reserves some locations for evaluation. Only medium
and high confidence, unambiguous labels from reserved blocks enter the
matrix. Trees and orchards count as positive. The comparison uses a
default score threshold of 50 even when an experiment is displayed.
Scores and sampling are exploratory. The balanced samples cannot estimate
prevalence or accuracy across the whole region.

**Greenness–canopy gap** subtracts canopy recovery from greenness recovery
in percentage points. Canopy recovery divides the current annual estimate
by the last suitable cover in the three years before ignition. The map
requires at least 10% prior crown cover and all nine underlying cells.
Greenness uses its separate seasonally adjusted baseline. A positive gap
suggests investigating shrubs, grasses and other explanations. No gap
map is inferred without a pre-fire canopy baseline.

### Three-day HLS NDVI

In **Map import → By layer → Regular NDVI timelines**, find **NASA HLS ·
three-day NDVI** and choose **Import and build HLS**. Use **Load HLS maps**
after preparation. If the monthly build is running, choose **View monthly
progress** and wait for it to finish. Both builds reuse the same compatible
daily crops.

The HLS series uses masked red and narrow near-infrared reflectance from
Harmonized Landsat and Sentinel-2 (HLS) v2.0. It combines all intersecting
S30 and L30 acquisitions. Its public Planetary Computer source starts in 2020.
To fetch HLS from NASA Earthdata (LP DAAC) starting in 2017, use the same local
token file as the monthly build. The viewer keeps downloaded crops in the selected
map data directory for reuse.
[HLS access and providers](https://hls.gsfc.nasa.gov/data-access-and-tools/)
· [HLS quality flags](https://lpdaac.usgs.gov/documents/1698/HLS_User_Guide_V2.pdf#page=22)

```powershell
& '.\OpenMapViewer.cmd' andarax-ndvi-series --source hls
```

Each three-day frame takes the median of clear daily values on the fixed 30 m
grid. A cell with no clear value in the window uses the nearest clear dates on
both sides of the window, with a provisional maximum span of 28 days. The
window remains in the timeline if there are no supported values. Use
**Same time each year** in the timeline and choose a calendar day for a
one-frame-per-year comparison on the same color scale. **Compare dates**
keeps a second year on screen at the same pan and zoom.

The analysis GeoTIFF contains NDVI, an evidence class, the earliest and
latest contributing dates, the number of clear dates in the window and a
seasonal mean absolute error estimate for interpolated pixels where the
calibration supports it. Dates use days since 1 January 2017. **Download
NDVI validation report** includes the contributing acquisitions, together
with 7-day and 15-day withheld-observation checks against carry-forward.
Some years supply the independent temporal check. The HLS report also records
the NDVI differences where both sensors have clear observations on the same
day and elevation strata where a prepared elevation map covers the sampled cells.
The 28-day limit should be revisited for a specific trend analysis using
the errors at the scales and seasons of interest.

### Sierra de Gádor planting and recovery records

In Alpujarra–Andarax open **04 → Planting history** for historical
plantations and planting projects. **Post-fire restoration** is under
**04 → Post-fire work**. Each switch is independent and starts off.
Click a line or point with the hand tool or inspect the layer to browse
records, including those without coordinates. **Follow map date** applies
to all three overlays. The viewer remembers these settings locally.

* **Historical plantations** uses turquoise dashes for a reconstruction
  from Spain's [MFE50 forest inventory for Almería](https://www.miteco.gob.es/es/biodiversidad/servicios/banco-datos-naturaleza/informacion-disponible/mfe50_descargas_andalucia.html).
  Its 2001–02 photographs and 2005 field checks describe stands at the
  time of the survey. The map groups 220 plantation polygons
  (`TIPESTR = 2`) by forest type and clips them to the
  [Sierras de Gádor y Enix protected site](https://www.miteco.gob.es/es/biodiversidad/servicios/banco-datos-naturaleza/informacion-disponible/rednatura_2000_desc.html)
  (ES6110008, December 2025 edition). These five groups cover about
  7,664 hectares. The inventory cannot establish the date of planting,
  the original project limits or survival today. This first inventory
  overlay covers the protected site within the range.
* **Planting projects** uses violet dots at Castala and the Aljibe del
  Marqués landmark, and the organisers' own pins for [Cerro Milano–Umbrión](https://barjali-gea.blogspot.com/2023/02/reforestacion-en-sierra-de-gador-cerro.html)
  and [Gatuna–El Chaparral](https://barjali-gea.blogspot.com/2023/02/reforestacion-en-sierra-de-gador-gatuna.html).
  Three further records have no confirmed position. The 1996 contract
  and regional total may overlap. Never add their areas or draw circles
  from the reported hectares. The park and cistern coordinates come from
  CartoCiudad © IGN, CC BY 4.0.
* **Post-fire restoration** uses a gold point for Cerro de Sacromonte,
  where [erosion control was reported in 2016](https://novapolis.es/comienza-la-restauracion-del-pinar-de-alhama-arrasado-por-el-fuego/)
  after the 2014 fire. The [summit](https://www.openstreetmap.org/node/1242368422)
  comes from [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
  Gold dots outline the overlap of the 2019 Terque burn (Copernicus EMS,
  EMSR370) with three [public forests](https://www.juntadeandalucia.es/datosabiertos/portal/dataset/catalogo-de-montes-publicos-de-andalucia-informacion-actualizada)
  (REDIAM, CC BY 4.0) named in the [restoration plan](https://ws040.juntadeandalucia.es/webconsejos/cgobierno/transparencia/220111/documentos/8Acuerdo.pdf#page=2).
  The overlap measures 702.5 hectares. The [2024 report](https://www.parlamentodeandalucia.es/webdinamica/portal-web-parlamento/pdf.do?id=186696&tipodoc=diario#page=32)
  describes the work. Neither source identifies exactly where crews
  planted trees or built erosion barriers.

**Solid outlines are reserved for documented project boundaries.** No
verified project perimeter is included in this edition. Only the portions
within your selected municipalities appear. Hectares in the record always
refer to the full source or reconstruction. The overlays are visual
references and have no effect on vegetation scores or fire recovery data.

**Follow map date** is on by default. Each pane shows records from the
first survey, reported activity or announced planting date onward.
Rewinding hides later records. Turn it off to see all dates together.
For example, the Terque fire appears in 2019 but its recovery overlay
first appears in April 2022, when work began. An all-dates reminder
appears on the map when the date filter is off.

The three small GeoJSON files ship with the viewer and work offline.
To reproduce them with the QGIS Python environment, prepare the regional
wildfire catalogue first. The scripts cache the originals under
`sources/andarax/gador` in the map archive. Omit `--offline` when first
acquiring them. Review changed source editions before publishing.

```text
python-qgis-ltr.bat -B gador_plantations.py --offline
python-qgis-ltr.bat -B gador_projects.py --offline
python-qgis-ltr.bat -B gador_postfire.py --offline
npm run build
node tests/gador-browser.mjs
```

### Wildfires and the Landsat history

Use **Map import → By layer → Update wildfire history** to update the
original Andarax records, then **Prepare missing data → Wildfire catalogue**
for the approved municipalities. Let any regional monthly build finish
before refreshing the regional catalogue.

To check all dated perimeters in the current regional catalogue, open
**Prepare analysis → Wildfire comparisons only · all approved municipalities**
and choose **Confirm fire comparisons**. This uses all approved municipalities,
including inactive ones. It can run alongside monthly NDVI. Each comparison
is saved separately. An original comparison counts only if it matches the
regional perimeter and event revision. The viewer can reuse original Landsat
bands from the municipal archive on the same aligned grid.

Choose **Load results → Browse fires** to inspect the available dates.
**Missing comparisons and errors** explains which events lack usable pairs
or need a retry. Running the same batch again skips completed comparisons.
Reported points without a mapped perimeter are excluded.

In Andarax, **05 → Wildfires** is enabled by default when the
catalogue is available. Use the switch to hide the overlay. The recorded
footprint is highlighted in gold when the playhead overlaps the reported fire
dates. Crossing a start date during playback shows a timed flame marker and
keeps the gold highlight visible for the same interval. In 2D, fire labels use
open space around the study area or the edges of the view when zoomed in.
In 3D, the viewer positions each label 500 metres above the ground at the
fire’s mapped point, using the same vertical scale as the terrain. Labels
shift to stay on screen, leave room for the arrow and avoid other labels
and controls. The arrow tip tracks the fire as you move the map. Hover over
a label or focus it with the keyboard to highlight its arrow. In crowded
views, labels shorten to the name and date or a flame button.

Drag any wildfire label to move it. The arrow remains anchored to the fire.
The viewer saves each label’s distance and direction from its fire separately
for 2D and 3D in `andarax-wildfire-labels.json` in the local map directory.
Zooming or resizing can move a label temporarily to keep it on screen.
The saved placement returns as soon as space allows. Focus a label and use
the arrow keys to move it, **Shift** with an arrow for fine adjustments,
or **Home** to restore its automatic position in the current view.
**Browse fires → Reset positions** restores automatic placement for all
fire labels in both views.

The historical red outline starts on the mapping date or the best date
available in the source.
Rewinding or looping clears alerts from the previous pass. Each map shows
only fires that have started by the end of its displayed window. Outlines
from earlier years remain visible as history. Choosing a later event in
**Browse fires** advances to its first available map within the current
timeline. If the event is beyond the interval, its details remain accessible
and its marker stays hidden. Click a marker or footprint to
see the dates, source, full mapped area, area inside Andarax and overlap with
a saved region of interest. Solid outlines represent official perimeters.
Dashed outlines represent supplementary satellite records. Fire outlines thin
as you zoom out. Expand **Map symbols** in the sidebar for the boundary,
wildfire and map note symbols.
[REDIAM historical perimeters](https://www.ideandalucia.es/catalogo/inspire/srv/api/records/933fa6f2-1316-4e99-9baa-49c86d0cfc0c)
· [Copernicus EFFIS](https://forest-fire.emergency.copernicus.eu/applications/data-and-services)

In **Browse fires**, select a fire and use **Comparison** to choose the first
post-fire observation or a one-, three- or five-year follow-up where available.
**Before / after** opens linked maps at the same pan and zoom. **NDVI change**
shows after minus before on 30 m cells with clear observations on both dates
inside the footprint. Read the dates and paired coverage before interpreting
the difference. Seasonal conditions can also affect greenness. Expand
**Source acquisitions** for scene identifiers. The comparison controls
provide GeoTIFF downloads for the displayed maps.

These comparisons use individual Landsat or Sentinel-2 observations. The
monthly timeline offers a separate way to follow recovery across years.
Use **Observed only** and **Evidence** to check where estimates contribute.

Open **Map import → By layer → Wildfires and historical Landsat NDVI**.
Choose **Start wildfire import**, **Update wildfire history** or **Resume
wildfire import**, then **Load wildfire maps** when available. This job
prepares perimeters, comparison maps and 108 months of observed Landsat
history from January 2008 through December 2016. The history is kept as
a separate archive. Its clear observations can support the monthly build.
Each historical month uses a median of clear Landsat Collection 2 Level-2
dates at 30 m. Cloud, shadow, snow, saturated pixels and Landsat 7 scan-line
gaps are masked.
[Landsat 7 scan-line gaps](https://www.usgs.gov/landsat-missions/landsat-7)

Once the history is available, choose **Download Landsat overlap check**
on the wildfire import card. The 2017 check compares Landsat 8 with original
Sentinel-2 observations taken within three days. It reports differences on
clear paired 30 m cells without adjusting either source. It runs independently
of both regular timeline builds.
[USGS Landsat surface reflectance](https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products)

Landsat crops are saved under `sources/andarax/wildfires/landsat` in the
selected map data directory. Repeated preparation reuses those crops and
finished tiles. The settings file `map-viewer-settings.json` in the same data
directory can set `wildfireNoticeSeconds` to a positive number. The default is
four seconds. An optional `sources/andarax/wildfires/inputs/reported-locations.geojson`
can add documented point locations with GeoJSON Point geometry and the
properties `name`, `start`, `source` and `sourceUrl`. The start can be a
day, month or year. The viewer reports area only for mapped perimeters.
An annual REDIAM export named `rediam-YYYY.gpkg`, `.shp` or `.geojson`
in that inputs directory can also supply perimeters locally.

```powershell
& '.\OpenMapViewer.cmd' andarax-wildfires
```

### Individual captures and additional dates

**Greenness · NDVI** shows clear observations for each capture. Clouds,
shadows and incomplete scenes leave gaps. Use **Capture dates** to inspect
the images or **Twice weekly** to check the regular import windows.
**Download analysis data** provides the selected observation’s GeoTIFF.

Under **Map import**, **Additional NDVI captures** screens every available
Sentinel-2 Level-2A date in multi-capture windows over the approved Andarax
area. The 11 December 2026 inventory contains 1,382 acquisition dates in
961 occupied twice-weekly windows, leaving 421 additional dates to check.
The screen measures clear pixels from Sentinel-2's scene classification.
It reads the red and near-infrared bands where a date can add coverage to
that window and saves the observed NDVI and acquisition date on the 10 m
grid. The saved regular capture is the reference when available. Otherwise
the screen estimates that reference with scene classification. **Load NDVI
captures** opens the extra dates in the **Capture dates** timeline.
**Update monthly NDVI** can reuse the new observations. The three-day
HLS timeline uses its own harmonized source. To resume screening from
the command line, run `OpenMapViewer.cmd andarax-ndvi-extra`.

The Landsat comparison uses the Landsat 8 and 9 Collection 2 quality masks
from Microsoft Planetary Computer. It looks for clear 30 m cells where
Sentinel-2 still has a gap in the same window and records when the Sentinel-2
reference was estimated. Download the dated CSV and the four-band GeoTIFF
from **Additional NDVI captures**. The first pair of bands counts gap and
clear-fill windows overall. The second pair focuses on windows with a
Sentinel-2 acquisition. The reports use Landsat quality flags only.
[USGS Landsat quality flags](https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands)

If a Landsat quality file is unavailable, the comparison checks for a NASA
HLS L30 quality mask from the same Landsat acquisition. The CSV names
the mask used for each date. [NASA HLS quality masks](https://hls.gsfc.nasa.gov/data-products/)

The approved boundary includes the marked interior areas and the full IGN
municipal outline of Terque. Use the **Serbalillo** and **Terque** map
shortcuts to find the ravine south of Alhama and the village. The Serbalillo
ravine was already within the approved outline. To apply the outline and
shortcuts to an existing archive, run `OpenMapViewer.cmd andarax-boundary`.
It reuses same-date AL20 greenness for the newly added pixels. A three-day
HLS series prepared for a compatible earlier outline remains available with a
coverage note until refreshed. New imports use the expanded outline.
[IGN Serbalillo](https://api-features.ign.es/collections/namedplace/items/2421165?f=html)
· [IGN Terque outline](https://api-features.ign.es/collections/administrativeunit/items/1174618?f=html)

The map catalog is available at `/api/archives` and
`/api/archives/<area-id>` on the local server. GeoTIFF values and clipping
geometry retain coordinates, units, bands, NoData and source provenance.
The Alhama and regional GeoPackages retain the source vector attributes.
Each regional land-cover frame identifies its source survey field.
Weather observations retain their source grid in the CSV. A playback slot
links to an acquisition when imagery exists. Repeated slots reuse the
same asset, and later analysis can iterate the distinct captured dates.

Coverage gaps appear explicitly. For satellite playback, a slot picks the
same-day mosaic with the most valid regional pixels when it clears the 50%
threshold. Ties favour the newest date. Natural colour and NDVI use the 10 m
Sentinel grid and NDMI uses its 20 m bands. Rainfall totals and temperature
extremes cover a complete slot of daily observations. PTI-grid and ERA5-Land
retain distinct provenance and availability. [Earth Search processing documentation](https://github.com/Element84/earth-search/blob/main/docs/collections/sentinel-2-l2a.md) · [AL20 municipality list](https://www.juntadeandalucia.es/organismos/agriculturapescaaguaydesarrollorural/areas/desarrollo-rural/grupos-desarrollo-rural/paginas/gdr-almeria-sierranevada-2023-2027.html)

## Verification

Run `node tests/cnig-browser.mjs` to test the CNIG connector against an offline
portal fixture. With Andarax prepared and the viewer built, run
`node tests/terrain-download-browser.mjs` to check the account and terrain
controls with simulated transfers. Both tests avoid real sign-ins and downloads.

Run `npm.cmd test` and the Python suite with QGIS Python. With the
Andarax maps prepared and a fresh production build, `node tests/eco-browser.mjs`
checks chart exports, layer comparison, recovery charts, samples, saved
experiments and preparation previews without starting a download job.
With municipal rainfall available, `node tests/chart-navigation.mjs` checks
axis zoom, panning, linked charts and date picking in an isolated viewer.
Run `node tests/location-labels.mjs` to check same-named probes, regions
and municipalities in the location pickers and rainfall charts.
With regional rainfall prepared, run `node tests/layer-descriptions.mjs`
to check the hover and pin controls and all installed layer descriptions
in a read-only viewer.

With a local terrain study, a fog study and the aerial mosaic prepared,
run `node tests/result-layers-browser.mjs` to check regional overlap, switching
runs, opacity, swipe, portrait layouts and reopening saved studies. The
additional region exists only in the browser fixture.

Run `npm.cmd test` for the timeline rules and
`..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_archive.py`
for archive publication and the offline endpoints. The NDVI reconstruction tests
also run with the QGIS Python launcher.

```powershell
& 'C:/Program Files/QGIS_3.40.6/bin/python-qgis-ltr.bat' -m unittest discover -s tests -p test_ndvi_series.py
```

With the built app and the
Alhama archive installed, `npm.cmd run test:browser` checks Edge with external
requests blocked. MapLibre is bundled locally under its BSD-3-Clause license.
The map credits and source links are shown in the layer legend. Hover over
a layer or focus it with the keyboard for its sources, pre-processing,
viewer processing, intended use and comparison with related layers.

Switch on each needed map under **Reference maps** to overlay it on the
selected data layer. Open its details to adjust its own opacity. **IGN
topography · 1:25,000** is the single offline topographic reference for
Alpujarra–Andarax. It covers the mainland of all 72 approved municipalities
regardless of the current selection. The details panel identifies older
installations that still have the original Andarax extract.

To prepare or upgrade the map, run `OpenMapViewer.cmd andarax-mtn25`.
The command saves 4 m source sections, reuses them after an interrupted
download and checks coverage at each zoom before replacing the local map.
It releases temporary sections after publication. The older coarse background
remains internal to the observation archive and no longer appears in the viewer.
[IGN / CNIG Mapa Topográfico Nacional](https://centrodedescargas.cnig.es/CentroDescargas/mtn25-raster)

The **IGN topography · 1:25,000** opacity slider controls the full map.
For just place names and selected lines, use **OpenStreetMap** instead.
These overlays leave the original analysis values unchanged.

See [PLAN.md](PLAN.md) for the architecture and the scope of the first function.
