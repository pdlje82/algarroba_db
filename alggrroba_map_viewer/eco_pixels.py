"""Read the displayed observation at native resolution, independently of map rendering.

The viewer's lightweight Python server owns one lazy QGIS subprocess. Reusing the
process avoids a Python/GDAL startup per frame. Only published, versioned raster
paths are accepted. Returned arrays are row-major and use null for unknowns.
"""
import atexit
from functools import lru_cache, partial
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

from archive import TOKEN, published_layers, read_manifest
from ndvi_extras import ARCHIVE as EXTRA, PREFIX as EXTRA_PREFIX
from ndvi_series import archive_name, source_for_asset
from wildfire_data import archive_for_asset

MONTHLY = "ndvi-monthly-fused"
HLS = "ndvi-3day-hls"
EVIDENCE = {0: "Missing", 1: "Observed", 2: "Linear estimate", 3: "Seasonal estimate"}
CLASSES = {
    "eco-orchards": {0: "Other surveyed land", 1: "Orchards"},
    "eco-controls": {1: "Matched control", 2: "Fire perimeter"},
    "eco-hatch": {0: "No hatch", 1: "Low support"},
    "eco-rain-confidence": {-1: "Clear decline", 0: "Unresolved", 1: "Clear rise"},
}
# Unlabelled display bands, aerial colours and reference maps have no scalar value.
DISPLAY_ONLY = {"relief", "hillshade", "aerial", "al20-pnoa-current",
                "al20-ams-series-b", "rgb", "topography", "mtn25", "topography-wide"}


def _archive(root, area, asset):
    if area == "andarax":
        if asset.startswith("base-"):
            from regional_base import source_for
            return source_for(root, asset)
        from eco_api import asset_archive
        if name := asset_archive(asset):
            return root / name
        if asset.startswith(EXTRA_PREFIX):
            return root / EXTRA
        if source := source_for_asset(asset):
            return root / archive_name(source)
        if fire := archive_for_asset(asset):
            return root / fire[0]
    return root / (area + ".sqlite")


@lru_cache(maxsize=12)
def _frames(path, stamp):
    """Keep the minimal lookup table, not full manifests or open SQLite handles."""
    table = {}
    manifest = read_manifest(path)
    for entry in published_layers(manifest):
        layer = entry["id"]
        if layer in DISPLAY_ONLY:
            continue
        for frame in entry.get("frames", []):
            value = frame.get("values") or entry.get("values")
            if not value:
                continue
            weather = None
            if entry.get("kind") == "weather" and value["path"].endswith(".csv"):
                weather = (value, frame["start"], frame["days"])
            elif not value["path"].endswith(".tif"):
                continue
            dates = frame.get("sourceDates", []) if layer == "wildfire-ndvi" else []
            item = (layer, value["path"], frame.get("captured"), dates)
            table.setdefault(frame["asset"], []).append((*item, None, frame.get("interval"), weather))
            for view, variant in frame.get("monthlyViews", {}).items():
                table.setdefault(variant["asset"], []).append((*item, view, frame.get("interval"), None))
    return table


def _stamp(path):
    stat = path.stat()
    try:
        wal = Path(str(path) + "-wal").stat()
        return stat.st_mtime_ns, stat.st_size, wal.st_mtime_ns, wal.st_size
    except FileNotFoundError:
        return stat.st_mtime_ns, stat.st_size


def _period(frames, body):
    # The AL20 daily and interval maps can share an asset whenever the rendered
    # palette bins happen to match, even though their exact readings differ.
    if len(frames) == 1:
        return frames[0]
    matches = [f for f in frames if (not body.get("captured") or body["captured"] == f[2])
               and (not body.get("interval") or body["interval"] == f[5])]
    if not matches or (len(matches) > 1 and frames[0][-1]):
        raise ValueError("Choose the date and interval of the displayed observation.")
    return matches[0]


@lru_cache(maxsize=3)
def _day_offsets(path, stamp):
    """Index the byte ranges of published AL20 daily CSVs without loading all years."""
    import mmap
    ranges = {}
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data.readline().decode("utf-8-sig").strip() != "date,longitude,latitude,rain_mm,tmin_c,tmax_c":
            raise ValueError("The daily weather archive has an unsupported header.")
        previous, start = None, 0
        while True:
            pos = data.tell()
            line = data.readline()
            if line[:10] != previous:
                if previous:
                    ranges.setdefault(previous, []).append((start, pos - start))
                previous, start = line[:10], pos
            if not line:
                break
    return ranges


@lru_cache(maxsize=48)
def _weather_values(path, stamp, layer, bounds, step, start, days):
    import csv
    from datetime import date, timedelta
    ranges = _day_offsets(path, stamp)
    west, south, east, north = bounds
    width, height = round((east-west) / step), round((north-south) / step)
    if not (1 <= width*height <= 10000 and 1 <= days <= 7):
        raise ValueError("Invalid daily weather grid.")
    metric = layer.rsplit("-", 1)[-1]
    field, combine = {"rain": (3, sum), "tmin": (4, min), "tmax": (5, max)}[metric]
    grids = []
    with path.open("rb") as data:
        for i in range(days):
            key = (date.fromisoformat(start) + timedelta(days=i)).isoformat().encode()
            grid = [None] * (width * height)
            for pos, length in ranges.get(key, ()):
                data.seek(pos)
                for row in csv.reader(data.read(length).decode("utf-8").splitlines()):
                    if not row[field]:
                        continue
                    v = float(row[field])
                    if v == -9999 or not math.isfinite(v):
                        continue
                    col = math.floor((float(row[1]) - west) / step)
                    line = math.floor((north - float(row[2])) / step)
                    if 0 <= col < width and 0 <= line < height:
                        grid[line * width + col] = max(v, 0.) if metric == "rain" else v
            grids.append(grid)
    # Mirror weather.window_values. Every day must support the requested metric.
    values = [combine(cells) if None not in cells else None for cells in zip(*grids)]
    return values, width, height


def _weather(file, layer, info, lon, lat, single=False):
    spec, start, days = info
    bounds = tuple(spec["bounds"])
    step = spec["gridSpacing"]
    values, w, h = _weather_values(file, file.stat().st_mtime_ns, layer, bounds, step, start, days)
    name = {"rain": "Rainfall", "tmin": "Minimum temperature", "tmax": "Maximum temperature"}[layer.rsplit("-", 1)[-1]]
    x, y = (lon-bounds[0])/step, (bounds[3]-lat)/step
    if single:
        col, row = math.floor(x), math.floor(y)
        values = [values[row*w + col] if 0 <= col < w and 0 <= row < h else None]
        x, y, w, h = x - col, y - row, 1, 1
    return {"values": values, "width": w, "height": h, "name": name, "labels": {},
            "unit": "mm" if layer.endswith("-rain") else "°C", "crs": "4326",
            "x": [x, 1/step, 0., 0., 0., 0.],
            "y": [y, 0., -1/step, 0., 0., 0.],
            "resolution": step, "resolutionUnit": "°"}


def block(root, body):
    """Keep single and batched probes on the same published frame and selection."""
    asset = body.get("asset")
    if not isinstance(asset, str) or not asset:
        raise ValueError("Choose a map frame.")
    if "points" not in body:
        return _point(root, body)

    points = body["points"]
    if not isinstance(points, list) or not 1 <= len(points) <= 64 or "lon" in body or "lat" in body:
        raise ValueError("Provide 1 to 64 probe locations in points.")
    frame = {k: v for k, v in body.items() if k != "points"}
    readings = []
    rasters = {}

    def defer(file, stamp, layer, mode, lon, lat, compact):
        # A regional mosaic may use different source files for different points.
        # Resolve all files and dates first. Group only within the same revision.
        rasters.setdefault((file, stamp, layer, mode), []).append((len(readings), (lon, lat)))
        return {}

    for point in points:
        if (not isinstance(point, dict) or point.keys() != {"lon", "lat"}
                or any(type(v) not in (int, float) for v in point.values())
                or not -180 <= point["lon"] <= 180 or not -90 <= point["lat"] <= 90):
            readings.append({"available": False, "error": "Choose a valid probe location."})
            continue
        try:
            readings.append(_point(root, dict(frame, **point, compact=True), defer))
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            readings.append({"available": False, "error": "No numerical map at this location."})

    for args, locations in rasters.items():
        coordinates = tuple(dict.fromkeys(point for _, point in locations))
        try:
            if len(coordinates) == 1:
                results = [_single(*args, *coordinates[0], True)]
            else:
                results = _many(*args, coordinates)
            cells = dict(zip(coordinates, results, strict=True))
            for index, point in locations:
                cell = cells[point]
                readings[index].update(cell)
                if "error" in cell:
                    readings[index]["available"] = False
        except (ValueError, OSError):
            for index, _ in locations:
                readings[index].update(available=False, error="Could not read the numerical map.")
    return {"readings": readings}


def _point(root, body, read_cell=None):
    """Validate a pointer request and return a reusable native grid, or a single cell."""
    asset = body["asset"]
    if asset.startswith("fog-"):
        from fog import pixel
        return pixel(root, body)
    if asset.startswith("rg-"):
        if "-rain" in asset:
            from regional_runtime import rain_pixel
            return rain_pixel(root, body)
        from regional_pixels import block as regional_block
        return regional_block(root, body, read_cell)
    root = Path(root).resolve()
    area = body.get("archive", "andarax")
    layer = body.get("layer", "")
    lon, lat = body.get("lon"), body.get("lat")
    if (not all(isinstance(s, str) and TOKEN.fullmatch(s) for s in (area, asset))
            or not isinstance(layer, str) or (layer and not TOKEN.fullmatch(layer))
            or any(type(v) not in (int, float) for v in (lon, lat))
            or not -5 < lon < -1 or not 35 < lat < 39):
        raise ValueError("Choose a map frame and a point in the study region.")
    if asset.startswith("base-"):
        from regional_base import location, product_for
        ids = location(root, body)
        if not ids:
            return {"available": False, "asset": asset}
        if product_for(asset) in ("pti","era5"):
            from regional_base_weather import pixel
            return pixel(root, body, list(ids))
    path = _archive(root, area, asset)
    if not path.is_file() or path.resolve().parent != root:
        raise ValueError("The selected archive is unavailable.")
    entry = _frames(path, _stamp(path)).get(asset)
    if not entry:
        return {"available": False, "asset": asset, "mode": body.get("mode", "ndvi")}
    key, relative, captured, dates, view, interval, weather = _period(entry, body)
    if key != layer and layer and key not in ("wildfire-ndvi", "ndvi-history"):
        raise ValueError("The selected frame belongs to another layer.")
    file = (root / relative).resolve()
    if not file.is_relative_to(root / "values") or file.suffix != (".csv" if weather else ".tif") or not file.is_file():
        raise ValueError("The numerical map for this frame is unavailable.")
    mode = view or body.get("mode") or "ndvi"
    if key == "ndmi" and mode in ("ndvi", "ndmi"):
        # Older clients sent the general-purpose default for all observations.
        mode = "ndmi"
    elif mode not in ("ndvi", "difference", "observed", "evidence", "filled"):
        raise ValueError("Unknown observation view.")
    compact = body.get("compact") is True
    args = (str(file), file.stat().st_mtime_ns, key, mode, lon, lat, compact or asset.startswith("base-"))
    if weather:
        result = _weather(file, key, weather, lon, lat, single=read_cell is not None)
    else:
        read = read_cell or (_single if compact else _request)
        result = read(*args)
    return {"available": True, **result, "asset": asset, "layer": key, "captured": captured,
            "sourceDates": dates, "mode": mode, "interval": interval, "lon": lon, "lat": lat}


_worker = None
_lock = threading.Lock()


def _stop():
    global _worker
    child, _worker = _worker, None
    if child is None:
        return
    try:
        child.stdin.close()  # EOF also closes the reader if the host process exits.
        child.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        child.kill()
    finally:
        child.stdout.close()


atexit.register(_stop)


def _launch():
    launcher = os.environ.get("QGIS_PYTHON") or next((str(path) for path in
        (Path("C:/Program Files/QGIS_3.40.6/bin/python-qgis-ltr.bat"),
         Path("C:/Program Files/QGIS/bin/python-qgis-ltr.bat")) if path.is_file()), None)
    if not launcher:
        raise ValueError("Set QGIS_PYTHON to the installed QGIS Python launcher.")
    return subprocess.Popen([launcher, "-B", "-u", "eco_pixels.py"], cwd=Path(__file__).parent,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _request(*args):
    global _worker
    with _lock:
        try:
            if _worker is None or _worker.poll() is not None:
                _stop()
                _worker = _launch()
            _worker.stdin.write(json.dumps(args, allow_nan=False).encode("ascii") + b"\n")
            _worker.stdin.flush()
            for line in _worker.stdout:
                if line.startswith(b"GRID "):
                    result = json.loads(line[5:])
                    if "error" in result:
                        raise ValueError(result["error"])
                    return result
        except (OSError, json.JSONDecodeError):
            pass
        _stop()
        raise ValueError("The local map reader stopped. Try again.")


@lru_cache(maxsize=512)
def _single(*args):
    return _request(*args)


@lru_cache(maxsize=32)
def _many(*args):
    return _request(*args)["readings"]


@lru_cache(maxsize=4)
def _projection(epsg):
    from osgeo import osr
    source, target = osr.SpatialReference(), osr.SpatialReference()
    source.ImportFromEPSG(4326)
    target.ImportFromEPSG(epsg)
    for crs in source, target:
        crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return osr.CoordinateTransformation(source, target)


@lru_cache(maxsize=64)
def _coordinates(epsg, transform, lon, lat):
    """Exact centre and quadratic approximation to native pixel coordinates locally.

    For a nearby pointer use (1, dLon, dLat, dLon², dLon*dLat, dLat²)
    dotted with each returned vector. Floor both results to obtain the cell.
    """
    west, dx, rx, north, ry, dy = transform
    if rx or ry or dx <= 0 or dy >= 0:
        raise ValueError("This numerical grid is not north-up.")
    h = .001
    positions = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]
    points = _projection(epsg).TransformPoints([(lon+i*h, lat+j*h) for i, j in positions])

    def coefficients(a, b, c, d, e, f, g, i, j):
        return [a, (b-c)/(2*h), (d-e)/(2*h), (b+c-2*a)/(2*h*h),
                (f-g-i+j)/(4*h*h), (d+e-2*a)/(2*h*h)]

    return (coefficients(*[(p[0]-west)/dx for p in points]),
            coefficients(*[(p[1]-north)/dy for p in points]))


def _numbers(array, integers=False):
    import numpy as np
    data = array.ravel()
    result = np.rint(data).astype(object) if integers else data.round(7).astype(object)
    result[~np.isfinite(data)] = None
    if integers:
        return [int(v) if v is not None else None for v in result]
    return result.tolist()


@lru_cache(maxsize=16)
def _read(file, stamp, layer, mode, left, top, size):
    from osgeo import gdal
    with gdal.Open(file, gdal.GA_ReadOnly) as ds:
        return _reader(ds, layer, mode)(left, top, size)


def _reader(ds, layer, mode):
    """Capture one open dataset for the lifetime of a single query."""
    import numpy as np

    def window(left, top, size):
        x, y = max(left, 0), max(top, 0)
        width = min(ds.RasterXSize, left + size) - x
        height = min(ds.RasterYSize, top + size) - y

        def band(index):
            data = np.full((size, size), np.nan, np.float64)
            if width <= 0 or height <= 0:
                return data
            b = ds.GetRasterBand(index)
            raw = b.ReadAsArray(x, y, width, height).astype(np.float64)
            nodata = b.GetNoDataValue()
            if nodata is not None:
                raw[raw == nodata] = np.nan
            raw[~np.isfinite(raw)] = np.nan
            scale, offset = b.GetScale(), b.GetOffset()
            data[y-top:y-top+height, x-left:x-left+width] = raw * (1 if scale is None else scale) + (offset or 0)
            return data

        index = 1
        if layer == MONTHLY:
            index = {"difference": 8, "evidence": 2}.get(mode, 1)
        elif layer.startswith("eco-") and mode == "filled" and ds.RasterCount == 2:
            index = 2
        primary = ds.GetRasterBand(index)
        values = band(index)
        name = primary.GetDescription() or layer
        unit = primary.GetUnitType()
        if unit in ("dimensionless", "") and layer in ("ndvi", "ndmi", HLS):
            unit = "NDMI" if layer == "ndmi" else "NDVI"
        out = {"name": name, "unit": unit, "labels": CLASSES.get(layer, {})}
        if layer == "eco-rain-trend" and ds.RasterCount >= 4:
            out.update(lower=_numbers(band(2)), upper=_numbers(band(3)), years=_numbers(band(4), True))
        elif layer == "eco-rain-difference" and ds.RasterCount >= 3:
            out.update(earlier=_numbers(band(2)), later=_numbers(band(3)))
        if layer in (MONTHLY, HLS):
            evidence = values if index == 2 else band(2)
            if layer == MONTHLY and mode == "observed":
                values[evidence != 1] = np.nan
            labels = EVIDENCE if layer == MONTHLY else {0: "Missing", 1: "Observed", 2: "Interpolated"}
            if index == 2:
                out["labels"] = labels
            out.update(evidence=_numbers(evidence, True), evidenceLabels=labels,
                       epoch=ds.GetRasterBand(3).GetUnitType().removeprefix("days since "),
                       firstDay=_numbers(band(3), True), lastDay=_numbers(band(4), True),
                       counts=_numbers(band(5), True))
        elif layer in ("ndvi", "ndmi", "ndvi-history", "wildfire-ndvi"):
            out.update(evidence=np.isfinite(values).astype(np.uint8).ravel().tolist(),
                       evidenceLabels={0: "Missing", 1: "Observed"})
            if layer == "ndvi-history" and ds.RasterCount >= 4:
                out.update(epoch=ds.GetRasterBand(3).GetUnitType().removeprefix("days since "),
                           firstDay=_numbers(band(3), True), lastDay=_numbers(band(4), True),
                           counts=_numbers(band(2), True))
        out["values"] = _numbers(values, bool(out["labels"]))
        return out
    return window


@lru_cache(maxsize=128)
def _grid(file, stamp):
    from osgeo import gdal
    with gdal.Open(file, gdal.GA_ReadOnly) as ds:
        return _grid_info(ds)


def _grid_info(ds):
    return int(ds.GetSpatialRef().GetAuthorityCode(None)), ds.GetGeoTransform()


def _inspect(file, stamp, layer, mode, lon, lat, compact):
    epsg, transform = _grid(file, stamp)
    return _cell(epsg, transform, partial(_read, file, stamp, layer, mode), lon, lat, 1 if compact else 128)


def _cell(epsg, transform, read, lon, lat, size):
    cx, cy = _coordinates(epsg, transform, lon, lat)
    left, top = math.floor(cx[0] / size) * size, math.floor(cy[0] / size) * size
    data = read(left, top, size)
    return {**data, "width": size, "height": size, "resolution": transform[1],
            "crs": str(epsg), "resolutionUnit": "°" if epsg == 4326 else "m",
            "x": [cx[0] - left, *cx[1:]], "y": [cy[0] - top, *cy[1:]]}


def _inspect_many(file, stamp, layer, mode, points):
    from osgeo import gdal
    readings = []
    with gdal.Open(file, gdal.GA_ReadOnly) as ds:
        epsg, transform = _grid_info(ds)
        read = lru_cache(maxsize=64)(_reader(ds, layer, mode))
        for lon, lat in points:
            try:
                readings.append(_cell(epsg, transform, read, lon, lat, 1))
            except (RuntimeError, ValueError, TypeError, IndexError, AttributeError, OSError):
                readings.append({"error": "Could not read this map cell."})
    return {"readings": readings}


if __name__ == "__main__":
    from osgeo import gdal

    gdal.UseExceptions()
    for message in sys.stdin.buffer:
        try:
            args = json.loads(message)
            if args[0] in ("tree-preview", "history-preview"):
                if args[0] == "history-preview":
                    from historical_tree import sample
                else:
                    from eco_tree_preview import sample
                result = sample(args[1], args[2], _projection(25830), _stamp)
            else:
                inspect = _inspect_many if len(args) == 5 else _inspect
                result = inspect(*args)
            response = json.dumps(result, allow_nan=False, separators=(",", ":"))
        except (RuntimeError, ValueError, TypeError, IndexError, AttributeError, OSError, KeyError, sqlite3.Error):
            response = '{"error":"The numerical grid could not be read for this observation."}'
        print("GRID " + response, flush=True)
