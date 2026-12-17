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

## Interpreting the weather inputs

The [ECMWF CERRA product guide](https://confluence.ecmwf.int/spaces/CKB/pages/272323672/Copernicus%2BEuropean%2BRegional%2BReAnalysis%2BCERRA%2Bproduct%2Buser%2Bguide) describes the two products in sections 5.1.1 and 5.1.2 and Tables 1 and 2. CERRA reconstructs atmospheric conditions using a model and observations. A terrain estimate of fog still requires local validation.

- Surface temperature and relative humidity at 2 m, wind at 10 m, cloud cover, profile temperature and profile humidity use analyses every three hours and forecasts one and two hours after each analysis. Wind components are positive east and north. Temperatures and dew points are in °C. Dew points use an approximate mixed water and ice saturation curve below freezing.
- Table 2 lists heights of 15, 30, 50, 75, 100, 150, 200, 250, 300, 400 and 500 m above model ground. The viewer samples **15, 50, 100, 200, 300 and 500 m**. It adds the model ground elevation to each height to obtain altitude above sea level. The profile does not resolve cloud layers above the highest sampled point.
- Specific cloud liquid water and surface solar energy come from forecasts at hours one, two and three. Liquid water is converted from kilograms per kilogram to grams per kilogram. To calculate mean solar power over the preceding hour, the reader differences accumulated energy within each forecast cycle and divides by 3,600 seconds. Each new forecast starts a new accumulation.
- The regional test included saturation values of 100.0015% and clear-air liquid water near −8 × 10⁻¹⁹ kg/kg. The reader limits humidity and cloud cover to 0–100% when the excursion is at most 0.01 percentage points and rounds liquid water between −10⁻¹² and zero kg/kg to zero. It accepts a wind bearing within 0.01° outside 0–360° as north. Larger excursions remain missing. This avoids selectively dropping saturated or clear cells during interpolation.
- Each month supplies UTC hours plus the preceding 23:00 UTC sample so the first hour has a previous value. Missing cells remain missing. The manifest records missing values per variable, byte counts and each month's checksum. A changed monthly checksum changes the weather revision used for dependent calculations.

Contains modified Copernicus Climate Change Service information, [CERRA single levels](https://doi.org/10.24381/cds.622a565a) and [CERRA height levels](https://doi.org/10.24381/cds.38b394e6), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
