# Algarroba landscape time-lapse

Open **Open Map Viewer.cmd** from this folder. It serves the app on
[127.0.0.1:8770](http://127.0.0.1:8770/) and opens the default browser. Keep the
launcher running while you use the viewer. For a fresh checkout, run these once
from this folder.

```powershell
npm.cmd ci
npm.cmd run build
```

Choose the map area and a layer, then play, step or drag the timeline. During
a satellite import, **Capture dates** plays the available observations across
years. Choose **Twice weekly** to inspect individual calendar slots. Use
**Compare dates** to keep a reference date at the same pan and zoom. Select a
month or season to compare actual acquisitions across years. Use **Download
analysis data** to get the georeferenced values associated with the selection.

## Prepare and update the maps

Select **Alpujarra–Andarax boundary draft** to review the proposed area on IGN
topography. The solid boundary shows the proposal, the dashed boundary shows
the original AL20 area, and the orange shading marks provisional upper Gádor
slopes. `Prepare Maps.cmd andarax-draft` prepares this view. The AL20 satellite
import is paused during the boundary review.

Open **Map import** in the viewer toolbar and tick the products under **Layers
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
Use `Prepare Maps.cmd relocate D:\Algarroba\MapViewer` to copy and verify the
existing archives and select a larger local data directory for both launchers.
`--data-dir` overrides the selected location for one invocation.

Import the already clipped Alhama QField project by passing its extracted folder
containing `Seasonal_scenes.csv`, the QGIS project and `data`.

```powershell
& '.\Prepare Maps.cmd' alhama 'path-to\Algarroba_Alhama_Seasonal'
```

Prepare the AL20 reference layers and choose an initial satellite period. A
whole-history preparation reads thousands of source assets. Use a short
interval first to confirm transfer speed and estimate disk space for the
display tiles and analytical GeoTIFFs. The date range and data coverage shown
in the viewer come from the published archive.

```powershell
& '.\Prepare Maps.cmd' al20 --basemap-only --terrain --aerial --soils --watercourses --land-cover
& '.\Prepare Maps.cmd' al20 --refresh --append --start 2026-12-01 --through 2026-12-11
& '.\Prepare Maps.cmd' al20 --resume --append --start 2017-01-01 --prioritize-years --publish-every 4 --continue-on-source-error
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

`Prepare Maps.cmd weather-sources` downloads the public CSIC PTI-grid and
ERA5-Land subsets directly at their native grid spacings. The command prints
the paths of two manifests for the `--weather` arguments and uses each
provider's actual latest date. The public ERA5-Land aggregate ends in 2021.
For current data use `Prepare Maps.cmd weather-cds` after setting up the local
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
& '.\Prepare Maps.cmd' al20 --refresh --append --basemap-only --weather pti.json --weather era5-land.json
```

## Analysis and playback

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

Run `npm.cmd test` for the timeline rules and
`..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_archive.py`
for archive publication and the offline endpoints. With the built app and the
Alhama archive installed, `npm.cmd run test:browser` checks Edge with external
requests blocked. MapLibre is bundled locally under its BSD-3-Clause license.
The map credits and source links are shown in the layer legend.

See [PLAN.md](PLAN.md) for the architecture and the scope of the first function.
