"""Import provider-labelled daily weather grids supplied as CSV."""

import csv
from datetime import date, timedelta
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil

import numpy as np
from osgeo import gdal, ogr

from alhama import GROUP_WATER, frame, layer
from geodata import (ANALYSIS_CRS, DISPLAY_CRS, NODATA, RAIN, TEMP, WORLD, IndexedRamp, crs,
                     encode_display_tiles, ramp_legend, transform_geometry)

SOURCES = {
    "pti": {
        "title": "PTI-grid", "step": .025, "resolution": "~2.5 km",
        "url": "https://sarai-data.igme.es/datos/meteorologia",
        "source": "CSIC PTI-grid · interpolated AEMET observations",
    },
    "era5-land": {
        "title": "ERA5-Land", "step": .1, "resolution": "~9 km",
        "url": "https://cds.climate.copernicus.eu/datasets/reanalysis-era5-land-timeseries",
        "source": "Copernicus Climate Change Service · ERA5-Land reanalysis",
    },
}
COLUMNS = ("date", "longitude", "latitude", "rain_mm", "tmin_c", "tmax_c")
ERA5_ZERO_ROUNDOFF_MM = 1e-10


def window_values(daily, first, last):
    grids = [daily.get(first + timedelta(days=day)) for day in range((last - first).days + 1)]
    if not grids or any(values is None for values in grids):
        return None
    samples = np.stack(grids)
    complete = np.all(samples != NODATA, axis=0)
    result = np.stack((samples[:, 0].sum(axis=0), samples[:, 1].min(axis=0), samples[:, 2].max(axis=0)))
    result[~complete] = NODATA
    return result


def display_slots(first, last):
    start = first
    day = start
    while day <= last:
        if day.weekday() in (0, 3):
            yield start, day
            start = day + timedelta(days=1)
        day += timedelta(days=1)


def read_daily(spec_path):
    spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    source_id = spec.get("provider")
    if source_id not in SOURCES:
        raise ValueError(f"{spec_path.name} must declare provider pti or era5-land.")
    source = SOURCES[source_id]
    input_path = (spec_path.parent / spec["path"]).resolve()
    if not spec.get("release") or not spec.get("dayDefinition"):
        raise ValueError("A weather input needs the data release and its definition of a day.")
    with input_path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or any(key not in reader.fieldnames for key in COLUMNS):
            raise ValueError(f"{input_path.name} needs columns {', '.join(COLUMNS)}.")
        rows = []
        roundoff = 0
        for line, row in enumerate(reader, 2):
            try:
                when = date.fromisoformat(row["date"])
                lon, lat = float(row["longitude"]), float(row["latitude"])
                values = [float(row[key]) if row[key].strip() else NODATA for key in COLUMNS[3:]]
                if not (-180 <= lon <= 180 and -90 <= lat <= 90) or not np.isfinite(values).all():
                    raise ValueError("coordinates or values are invalid")
                if values[0] < 0 and values[0] != NODATA:
                    if source_id != "era5-land" or values[0] < -ERA5_ZERO_ROUNDOFF_MM:
                        raise ValueError("rainfall is negative beyond the rounding tolerance")
                    values[0] = 0.0
                    roundoff += 1
                if NODATA not in values[1:] and values[1] > values[2]:
                    raise ValueError("minimum temperature exceeds maximum")
            except (TypeError, ValueError, AttributeError) as error:
                raise ValueError(f"{input_path.name} line {line}: {error}.") from error
            if when >= date(2017, 1, 1):
                rows.append((when, round(lon, 6), round(lat, 6), values))
    if not rows:
        raise ValueError(f"{input_path.name} has no weather readings from 2017 onward.")
    step = source["step"]
    west = min(row[1] for row in rows)
    east = max(row[1] for row in rows)
    south = min(row[2] for row in rows)
    north = max(row[2] for row in rows)
    width = round((east - west) / step) + 1
    height = round((north - south) / step) + 1
    if width * height > 10_000:
        raise ValueError("Clip weather input to a rectangle around AL20 before importing.")
    daily = {}
    seen = set()
    for when, lon, lat, readings in rows:
        x = round((lon - west) / step)
        y = round((north - lat) / step)
        if abs(west + x * step - lon) > 1e-5 or abs(north - y * step - lat) > 1e-5:
            raise ValueError(f"Location {lon}, {lat} is off the {source['title']} grid.")
        key = (when, x, y)
        if key in seen:
            raise ValueError(f"Duplicate weather cell on {when} at {lon}, {lat}.")
        seen.add(key)
        if when not in daily:
            daily[when] = np.full((3, height, width), NODATA, dtype=np.float32)
        daily[when][:, y, x] = readings
    footprint = (west - step / 2, south - step / 2, east + step / 2, north + step / 2)
    return {**spec, "rainfallRoundoffCount": roundoff}, input_path, daily, footprint


class WeatherTileGrid:
    """Map display pixels to their native weather cell and clip the AL20 boundary once."""

    def __init__(self, footprint, height, width, cutline):
        self.footprint = footprint
        self.height = height
        self.width = width
        self.offsets = {}
        self.spatial_ref = crs(DISPLAY_CRS)
        self.vectors = ogr.GetDriverByName("Memory").CreateDataSource("")
        self.layer = self.vectors.CreateLayer("clip", srs=self.spatial_ref)
        feature = ogr.Feature(self.layer.GetLayerDefn())
        feature.SetGeometry(transform_geometry(cutline, ANALYSIS_CRS, DISPLAY_CRS))
        self.layer.CreateFeature(feature)

    def sampling(self, extent, width, height):
        key = (tuple(extent), width, height)
        if key in self.offsets:
            return self.offsets[key]
        west, south, east, north = extent
        dx, dy = (east - west) / width, (north - south) / height
        x = west + (np.arange(width) + .5) * dx
        y = north - (np.arange(height) + .5) * dy
        longitudes = x * 180 / WORLD
        latitudes = np.rad2deg(np.arctan(np.sinh(y * np.pi / WORLD)))
        left, bottom, right, top = self.footprint
        cols = np.floor((longitudes - left) * self.width / (right - left)).astype(np.int32)
        rows = np.floor((top - latitudes) * self.height / (top - bottom)).astype(np.int32)
        valid_cols = (cols >= 0) & (cols < self.width)
        valid_rows = (rows >= 0) & (rows < self.height)
        mask = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
        mask.SetGeoTransform((west, dx, 0, north, 0, -dy))
        mask.SetProjection(self.spatial_ref.ExportToWkt())
        gdal.RasterizeLayer(mask, [1], self.layer, burn_values=[1])
        valid = mask.ReadAsArray().astype(bool) & valid_rows[:, None] & valid_cols[None, :]
        result = (np.clip(rows, 0, self.height - 1), np.clip(cols, 0, self.width - 1), valid)
        self.offsets[key] = result
        return result

    def painter(self, bins, ramp):
        def paint(extent, width, height):
            rows, cols, valid = self.sampling(extent, width, height)
            pixels = bins[rows[:, None], cols[None, :]]
            pixels[~valid] = 0
            return ramp.image(pixels)
        return paint



def weather_layers(writer, inputs, region, through):
    result = []
    used = set()
    for input_file in inputs:
        spec, csv_path, daily, footprint = read_daily(input_file)
        provider = spec["provider"]
        if provider in used:
            raise ValueError(f"Provide one daily weather input per provider. Duplicate {provider}.")
        used.add(provider)
        source = SOURCES[provider]
        daily = {when: values for when, values in daily.items() if when <= through}
        if not daily:
            raise ValueError(f"{provider} has no daily readings through {through}.")
        if not all((footprint[0] <= region["bounds"][0], footprint[1] <= region["bounds"][1],
                    footprint[2] >= region["bounds"][2], footprint[3] >= region["bounds"][3])):
            raise ValueError(f"{provider} grid footprint must cover the study area. Add surrounding cells.")
        latest = max(daily)
        roundoff = spec["rainfallRoundoffCount"]
        if roundoff:
            print(f"{provider}: treating {roundoff:,} negative rainfall roundoff values within {ERA5_ZERO_ROUNDOFF_MM:g} mm as zero for maps.", flush=True)
        with csv_path.open("rb") as file:
            digest = file_digest(file, "sha256").hexdigest()
        relative = Path("values") / writer.target.stem / f"weather-{provider}-{digest[:16]}.csv"
        target = writer.target.parent / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file():
            pending = target.with_suffix(".tmp")
            shutil.copyfile(csv_path, pending)
            pending.replace(target)
        numeric = {"path": relative.as_posix(), "crs": "4326", "fields": list(COLUMNS), "sourceRelease": spec["release"],
                   "dayDefinition": spec["dayDefinition"], "gridSpacing": source["step"], "bounds": list(footprint)}
        if roundoff:
            numeric["rainfallDisplayRoundoff"] = {"count": roundoff, "toleranceMm": ERA5_ZERO_ROUNDOFF_MM, "displayAs": 0}
        _, height, width = next(iter(daily.values())).shape
        tile_grid = WeatherTileGrid(footprint, height, width, region["cutline"])
        all_frames = [("daily", when, when, values) for when, values in sorted(daily.items())]
        for first, last in display_slots(date(2017, 1, 1), latest):
            values = window_values(daily, first, last)
            if values is not None:
                all_frames.append(("slot", first, last, values))
        for index, key, title, unit, palette in (
            (0, "rain", "Rainfall", "mm", RAIN), (1, "tmin", "Minimum temperature", "°C", TEMP),
            (2, "tmax", "Maximum temperature", "°C", TEMP),
        ):
            frames = []
            ramp = IndexedRamp(palette)
            signature = repr((footprint, palette, region["bounds"], region["cutline"].ExportToWkb())).encode()
            for interval, first, last, data in all_frames:
                values = data[index]
                if not np.any(values != NODATA):
                    continue
                bins = ramp.bins(values)
                identity = sha256(signature + bins.tobytes()).hexdigest()[:20]
                asset = f"weather2-{provider}-{key}-{identity}"
                metadata = frame(str(last), str(last), interval=interval, start=str(first), days=(last - first).days + 1)
                tile_meta = encode_display_tiles(writer, asset, {}, region["bounds"], 10, tile_grid.painter(bins, ramp))
                frames.append({**tile_meta, **metadata})
            if frames:
                result.append(layer(
                    f"{provider}-{key}", f"{title} · {source['title']}", GROUP_WATER, "weather",
                    frames, source["source"], spec.get("sourceUrl", source["url"]), legend=ramp_legend(palette, unit), values=numeric,
                    resolution=source["resolution"],
                    note=f"Daily source coverage through {latest}. {spec['dayDefinition']}" +
                    (f" Negative rainfall roundoff within {ERA5_ZERO_ROUNDOFF_MM:g} mm is shown as zero." if roundoff and index == 0 else ""),
                ))
        print(f"Prepared {source['title']} weather through {latest}", flush=True)
    return result
