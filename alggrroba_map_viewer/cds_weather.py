"""Prepare the current Copernicus ERA5-Land archive as daily values on its native grid."""

import csv
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, is_zipfile

import numpy as np
from osgeo import gdal

from archive import read_manifest
from regional import fetch
from weather import COLUMNS
from weather_sources import write_daily_rows

ROOT = Path(__file__).resolve().parent
CATALOG = "https://cds.climate.copernicus.eu/api/catalogue/v1/collections/reanalysis-era5-land-timeseries"
PRODUCT = "https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land-timeseries"
PRODUCT_VARIABLES = ("2m_temperature", "total_precipitation")
TEMPERATURE_NAMES = {"t2m", "2m_temperature"}
RAIN_NAMES = {"tp", "total_precipitation"}


def cds_python():
    default = ROOT.parent / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = Path(os.environ.get("MAP_VIEWER_CDS_PYTHON", default))
    key_file = Path(os.environ.get("CDSAPI_RC", Path.home() / ".cdsapirc"))
    if not key_file.is_file() and not os.environ.get("CDSAPI_KEY"):
        raise ValueError(f"Configure a CDS API token in {key_file} before requesting current ERA5-Land.")
    if not python.is_file():
        raise ValueError(f"Prepare the CDS Python environment at {python} with requirements-cds.txt.")
    return python


def available_through():
    info = json.loads(fetch(CATALOG, timeout=30))
    constraints_url = next(link["href"] for link in info["links"] if link["rel"] == "constraints")
    constraints = json.loads(fetch(constraints_url, timeout=30))
    end_dates = []
    for variable in PRODUCT_VARIABLES:
        end_dates.append(max(
            date.fromisoformat(interval.split("/")[-1])
            for group in constraints if variable in group.get("variable", ())
            for interval in group["date"]
        ))
    # The 00:00 precipitation sample for the next day completes a UTC rainfall day.
    return min(end_dates) - timedelta(days=1)


def archive_for(python, folder, area, start, end):
    raw = folder / f"era5-land-hourly-{start}-{end}.download"
    if raw.is_file():
        return raw
    request = {
        "variable": list(PRODUCT_VARIABLES),
        "area": area,
        "date": f"{start}/{end + timedelta(days=1)}",
        "data_format": "netcdf",
    }
    request_path = raw.with_suffix(".json")
    request_path.write_text(json.dumps(request), encoding="utf-8")
    staging = raw.with_suffix(".tmp")
    print(f"Requesting full ERA5-Land history for {start} to {end} from CDS", flush=True)
    try:
        subprocess.run([str(python), str(ROOT / "cds_fetch.py"), str(request_path), str(staging)], check=True)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"CDS download failed for {start} to {end}. Check the token and dataset terms.") from error
    if not staging.is_file() or staging.stat().st_size == 0:
        raise ValueError(f"CDS returned an empty ERA5-Land archive for {start} to {end}.")
    staging.replace(raw)
    return raw


def decode_hourly(array):
    dimensions = array.GetDimensions()
    names = [item.GetName() for item in dimensions]
    if len(names) != 3 or names[0] not in ("time", "valid_time") or names[1] not in ("latitude", "lat") or names[2] not in ("longitude", "lon"):
        raise ValueError(f"Unexpected axes in CDS ERA5-Land file: {names}.")
    t, y, x = [dimension.GetIndexingVariable() for dimension in dimensions]
    unit, separator, epoch = t.GetUnit().partition(" since ")
    scale = {"seconds": 1, "hours": 3600, "days": 86400}.get(unit)
    if not separator or scale is None:
        raise ValueError(f"Unsupported ERA5-Land time coordinate {t.GetUnit()}.")
    origin = datetime.fromisoformat(epoch.replace("Z", "+00:00"))
    origin = origin.replace(tzinfo=timezone.utc) if origin.tzinfo is None else origin.astimezone(timezone.utc)
    times = [origin + timedelta(seconds=float(offset) * scale) for offset in t.ReadAsArray()]
    if len(set(times)) != len(times) or any(t.minute or t.second or t.microsecond for t in times):
        raise ValueError("CDS ERA5-Land contains duplicate or non-hourly timestamps.")
    latitude = np.round(y.ReadAsArray().astype(float), 5)
    longitude = np.round(x.ReadAsArray().astype(float), 5)
    iy, ix = np.argsort(latitude)[::-1], np.argsort(longitude)
    values = array.ReadAsArray().astype(np.float64)
    nodata = array.GetNoDataValueAsDouble()
    if nodata is not None and np.isfinite(nodata):
        values[values == nodata] = np.nan
    values[~np.isfinite(values)] = np.nan
    return times, latitude[iy], longitude[ix], values[:, iy, :][:, :, ix]


def read_hourly(path, folder):
    cache = {}
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        output = Path(temp)
        if is_zipfile(path):
            with ZipFile(path) as archive:
                files = []
                for number, name in enumerate(archive.namelist()):
                    if name.lower().endswith(".nc") and not name.endswith("/"):
                        dest = output / f"source-{number}.nc"
                        with archive.open(name) as original, dest.open("wb") as file:
                            shutil.copyfileobj(original, file)
                        files.append(dest)
        else:
            dest = output / "source.nc"
            shutil.copyfile(path, dest)
            files = [dest]
        for file in files:
            dataset = gdal.OpenEx(str(file), gdal.OF_MULTIDIM_RASTER)
            root = dataset.GetRootGroup()
            for name in root.GetMDArrayNames():
                if name in TEMPERATURE_NAMES:
                    key, units = "temperature", "K"
                elif name in RAIN_NAMES:
                    key, units = "rain", "m"
                else:
                    continue
                array = root.OpenMDArray(name)
                if array.GetUnit() != units or key in cache:
                    raise ValueError(f"Unexpected units or duplicate variable for CDS ERA5-Land {name}.")
                cache[key] = decode_hourly(array)
            array = root = dataset = None
    if set(cache) != {"temperature", "rain"}:
        raise ValueError("The CDS archive must include hourly temperature and de-accumulated precipitation.")
    return cache


def daily_from_hourly(hourly, first, last):
    t_keys, y, x, temperature = hourly["temperature"]
    p_keys, py, px, rainfall = hourly["rain"]
    if not np.array_equal(y, py) or not np.array_equal(x, px):
        raise ValueError("CDS ERA5-Land temperature and rainfall grids differ.")
    ti, pi = ({key: i for i, key in enumerate(keys)} for keys in (t_keys, p_keys))
    dates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    values = np.full((len(dates), 3, len(y), len(x)), np.nan, dtype=np.float64)
    for i, day in enumerate(dates):
        origin = datetime.combine(day, time(), tzinfo=timezone.utc)
        try:
            t = temperature[[ti[origin + timedelta(hours=h)] for h in range(24)]]
            p = rainfall[[pi[origin + timedelta(hours=h)] for h in range(1, 25)]]
        except KeyError as error:
            raise ValueError(f"CDS ERA5-Land is missing the hour {error.args[0]} for daily aggregation.") from error
        values[i, 0] = p.sum(axis=0) * 1000
        values[i, 1] = t.min(axis=0) - 273.15
        values[i, 2] = t.max(axis=0) - 273.15
    return dates, y, x, [values[:, i] for i in range(3)]


def download_current_era5(data_dir, through=None):
    python = cds_python()
    bounds = read_manifest(data_dir / "al20.sqlite")["bounds"]
    west, south, east, north = bounds
    area = [(math.ceil(north * 10) + 1) / 10, (math.floor(west * 10) - 1) / 10,
            (math.floor(south * 10) - 1) / 10, (math.ceil(east * 10) + 1) / 10]
    end = min(available_through(), through or datetime.now(timezone.utc).date())
    if end < date(2017, 1, 1):
        raise ValueError("The current ERA5-Land source has no complete requested dates.")
    folder = data_dir / "sources" / "weather" / "era5-land-cds"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"era5-land-cds-2017-01-01-{end}.csv"
    manifest = target.with_suffix(".json")
    if manifest.is_file() and target.is_file():
        return manifest
    pending = target.with_suffix(".tmp")
    with pending.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        for year in range(2017, end.year + 1):
            first = date(year, 1, 1)
            last = min(date(year, 12, 31), end)
            archive = archive_for(python, folder, area, first, last)
            write_daily_rows(writer, *daily_from_hourly(read_hourly(archive, folder), first, last))
            print(f"Aggregated CDS ERA5-Land through {last}", flush=True)
    pending.replace(target)
    pending = manifest.with_suffix(".tmp")
    pending.write_text(json.dumps({
        "provider": "era5-land", "path": target.name, "release": f"Copernicus CDS ERA5-Land hourly time series through {end}",
        "sourceUrl": PRODUCT, "dayDefinition": "UTC daily temperature extremes and hourly rainfall ending from 01:00 to the next 00:00.",
    }, indent=2) + "\n", encoding="utf-8")
    pending.replace(manifest)
    print(f"Prepared weather input {manifest}", flush=True)
    return manifest
