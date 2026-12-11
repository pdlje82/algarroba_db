# Offline restoration map viewer

The viewer lives in this folder and opens locally in a Windows browser. React and
MapLibre handle the interface and rendering. Python/GDAL prepares and clips source
data. A loopback server reads prepared tiles from SQLite. The Windows launcher and the
browser build stay with the feature.

- Use the 32 AL20 municipalities as the regional cutline. Keep the existing Alhama
  field-map archive available as an independently labelled 8 × 8 km view.
- Prepare Sentinel-2 natural colour and greenness on a 10 m analytical grid and
  vegetation moisture on a 20 m grid. Use Monday and Thursday playback slots from
  2017, rank captures by valid regional area and reuse the previous usable capture
  when needed. Show actual capture dates, coverage and age. Mark intervals that
  have yet to be processed. During backfill, look near the same time of year
  for the first capture in each missing year. Open the timeline on the
  available capture dates while the archive is incomplete.
- Bring terrain, soils, watercourses, modelled runoff, aerial and land-cover views
  across from the field-map package. Prepare independently dated PTI-grid and
  ERA5-Land rainfall and temperature. Make daily maps and three- or four-day totals
  and temperature extremes available.
- Keep a linked two-date comparison and a month or season filter across years.
  Preload the next frame and update its date together with the visible tiles.
  Provide play, pause, stepping, loop and an adjustable 1–12 fps range.
- Retain numerical layers and source-band values in lossless, georeferenced GeoTIFFs
  and retain feature attributes in GeoPackage or GeoJSON. Record timestamps, source
  IDs, units, bands, grid transforms and NoData in the archive catalog. Keep display
  slots separate from observations so future area, time-series and change analysis
  can work directly with the measurements. The time-lapse is the first consumer of
  this archive.
- Start or resume preparation from the viewer or the local command. Show
  checked windows, current activity and published captures. Report measured
  image transfers and provide a recent log for troubleshooting. Use the local data
  drive for large archives and publish completed windows transactionally in
  batches. Keep dated observation metadata separate from display tiles, and
  preserve source values with lossless compression. Report source-specific
  coverage, download failures and measured offline playback.
