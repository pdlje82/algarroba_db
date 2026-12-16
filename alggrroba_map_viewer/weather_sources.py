"""Download regional daily weather subsets from the public CSIC THREDDS catalog."""

from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta, timezone
import json
from xml.etree import ElementTree

import numpy as np
from osgeo import gdal

from archive import read_manifest
from regional import fetch
from weather import COLUMNS

THREDDS = "https://thredds.climate.ifca.es/thredds/"
PTI_FILES = "pti-clima/files/OBSERVATIONS/PTI-grid/Iberia/day/"
ERA_FILE = "pti-clima/ncmls/REANALYSIS/ERA5-Land/Iberia/day/ERA5-Land_Iberia_day.ncml"
WEATHER_SOURCES = {
    "pti": {
        "variables": (
            (PTI_FILES + "pr_PTI-grid_Iberia_day.nc", "pr"),
            (PTI_FILES + "tasmin_PTI-grid_Iberia_day.nc", "tmin"),
            (PTI_FILES + "tasmax_PTI-grid_Iberia_day.nc", "tmax"),
        ),
        "release": "CSIC PTI-grid Iberia daily · public THREDDS edition",
        "url": "https://pti.climate.ifca.es/almacen-datos/PTI-grid",
        "day": "Dates follow the reporting day supplied by PTI-grid.",
        "step": .025,
    },
    "era5-land": {
        "variables": ((ERA_FILE, "pr"), (ERA_FILE, "tasmin"), (ERA_FILE, "tasmax")),
        "release": "CSIC PTI-Clima public ERA5-Land Iberia daily aggregation",
        "url": THREDDS + "catalog/pti-clima/ncmls/REANALYSIS/ERA5-Land/Iberia/day/catalog.html",
        "day": "Dates follow the UTC day supplied by the CSIC daily aggregation.",
        "step": .1,
    },
}


def source_end(path):
    service = THREDDS + "ncss/grid/" + path
    metadata = ElementTree.fromstring(fetch(service + "/dataset.xml", timeout=30))
    ends = [element.text for element in metadata.findall(".//{*}TimeSpan/{*}end") if element.text]
    if len(ends) != 1:
        raise ValueError(f"Unable to identify a single availability date for {path}.")
    return date.fromisoformat(ends[0][:10])


def ncss_file(field, folder, bounds, first, last):
    path, variable = field
    west, south, east, north = bounds
    file = folder / f"{variable}-{first}-{last}.nc"
    if file.is_file():
        return file
    params = {
        "var": variable, "west": west, "south": south, "east": east, "north": north,
        "time_start": f"{first}T00:00:00Z", "time_end": f"{last}T23:59:59Z", "accept": "netcdf",
    }
    contents = fetch(THREDDS + "ncss/grid/" + path, params, timeout=100)
    if not contents.startswith((b"CDF", b"\x89HDF")):
        raise ValueError(f"CSIC returned a non-NetCDF response for {variable}, {first} to {last}.")
    temporary = file.with_suffix(".tmp")
    temporary.write_bytes(contents)
    temporary.replace(file)
    return file


def read_subset(file, variable, first, last, field):
    dataset = gdal.OpenEx(str(file), gdal.OF_MULTIDIM_RASTER)
    root = dataset.GetRootGroup()
    array = root.OpenMDArray(variable)
    if array is None:
        raise ValueError(f"{file.name} does not contain {variable}.")
    dimensions = array.GetDimensions()
    names = [dimension.GetName() for dimension in dimensions]
    if len(names) != 3 or names[0] != "time" or names[1] not in ("latitude", "lat") or names[2] not in ("longitude", "lon"):
        raise ValueError(f"Unexpected axes in {file.name}: {names}.")
    time, latitude, longitude = [dimension.GetIndexingVariable() for dimension in dimensions]
    unit = time.GetUnit()
    if not unit.startswith("days since "):
        raise ValueError(f"Unexpected time units in {file.name}: {unit}.")
    origin = datetime.fromisoformat(unit.removeprefix("days since ").replace("Z", "+00:00"))
    dates = [(origin + timedelta(days=float(offset))).date() for offset in time.ReadAsArray()]
    wanted = [(index, day) for index, day in enumerate(dates) if first <= day <= last]
    expected = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    if [day for _, day in wanted] != expected:
        raise ValueError(f"Daily dates are incomplete or out of order in {file.name}.")
    values = array.ReadAsArray()[[index for index, _ in wanted]].astype(np.float64)
    nodata = array.GetNoDataValueAsDouble()
    if nodata is not None and np.isfinite(nodata):
        values[values == nodata] = np.nan
    values[~np.isfinite(values)] = np.nan
    units = array.GetUnit()
    if field == 0:
        if units == "m":
            values *= 1000
        elif units not in ("mm", "mm day-1"):
            raise ValueError(f"Unexpected precipitation units in {file.name}: {units}.")
    elif units == "K":
        values -= 273.15
    elif units not in ("C", "°C", "ºC", "degC"):
        raise ValueError(f"Unexpected temperature units in {file.name}: {units}.")
    latitudes = np.round(latitude.ReadAsArray().astype(np.float64), 5)
    longitudes = np.round(longitude.ReadAsArray().astype(np.float64), 5)
    iy, ix = np.argsort(latitudes)[::-1], np.argsort(longitudes)
    return expected, latitudes[iy], longitudes[ix], values[:, iy, :][:, :, ix]


def write_daily_rows(writer, dates, latitude, longitude, values):
    for i, day in enumerate(dates):
        for row, lat in enumerate(latitude):
            for col, lon in enumerate(longitude):
                record = [column[i, row, col] for column in values]
                writer.writerow([day, lon, lat, *[
                    format(value, ".9g") if np.isfinite(value) else "" for value in record
                ]])


def download_weather(data_directory, provider, requested_end=None, *, area="al20", stage=print):
    if area == "andarax" and provider == "era5-land":
        import orbit_weather
        through = requested_end or date.today()
        if through > orbit_weather.BASE_END and orbit_weather.READER.is_file():
            if not (data_directory / orbit_weather.BASE).is_file():
                _download_csic(data_directory, provider, orbit_weather.BASE_END, area=area, stage=stage)
            return orbit_weather.prepare(data_directory, through,
                lambda **info: stage(info["stage"] + " · " + info["detail"]))
        if through > orbit_weather.BASE_END and (data_directory / orbit_weather.STAGED).exists():
            raise ValueError("Restore the optional EODC reader before updating ERA5-Land. Existing maps kept.")
    return _download_csic(data_directory, provider, requested_end, area=area, stage=stage)


def _download_csic(data_directory, provider, requested_end, *, area, stage):
    info = WEATHER_SOURCES[provider]
    bounds = read_manifest(data_directory / f"{area}.sqlite")["bounds"]
    west, south, east, north = bounds
    spacing = info["step"]
    padded = [west - spacing, south - spacing, east + spacing, north + spacing]
    with ThreadPoolExecutor(max_workers=3) as executor:
        latest = min(executor.map(source_end, {path for path, _ in info["variables"]}))
    end = min(latest, requested_end or datetime.now(timezone.utc).date())
    first = date(2017, 1, 1)
    if end < first:
        raise ValueError(f"{provider} contains no data for the requested period.")
    directory = data_directory / "sources" / "weather"
    folder = (directory if area == "al20" else directory / area) / provider
    raw = folder / "netcdf"
    raw.mkdir(parents=True, exist_ok=True)
    label = f"{provider}-2017-01-01-{end}"
    dest = folder / (label + ".csv")
    manifest = folder / (label + ".json")
    if manifest.is_file() and dest.is_file():
        print(f"Using the prepared {provider} data through {end}: {manifest}", flush=True)
        return manifest

    temporary = dest.with_suffix(".tmp")
    with temporary.open("w", newline="", encoding="utf-8") as file, ThreadPoolExecutor(max_workers=3) as executor:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for year in range(first.year, end.year + 1):
            stage(f"Reading {provider} daily rainfall and temperature · {year} ({year-first.year+1} of {end.year-first.year+1} years)")
            start = date(year, 1, 1)
            stop = min(end, date(year, 12, 31))
            downloads = [executor.submit(ncss_file, field, raw, padded, start, stop) for field in info["variables"]]
            datasets = [
                read_subset(job.result(), field[1], start, stop, index)
                for index, (job, field) in enumerate(zip(downloads, info["variables"]))
            ]
            days, y, x, _ = datasets[0]
            if any(not (np.array_equal(y, item[1]) and np.array_equal(x, item[2])) for item in datasets):
                raise ValueError(f"Variable grids do not align for {provider} in {year}.")
            write_daily_rows(writer, days, y, x, [item[3] for item in datasets])
            print(f"Downloaded {provider} through {stop} · {len(y)} × {len(x)} native cells", flush=True)
    temporary.replace(dest)
    pending = manifest.with_suffix(".tmp")
    pending.write_text(json.dumps({
        "provider": provider, "path": dest.name, "release": f"{info['release']} through {end}",
        "sourceUrl": info["url"], "dayDefinition": info["day"],
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    pending.replace(manifest)
    print(f"Prepared weather input {manifest}", flush=True)
    return manifest
