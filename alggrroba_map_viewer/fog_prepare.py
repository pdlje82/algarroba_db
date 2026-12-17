"""One terrain grid from local IGN heights. The hourly weather stays on its native grid."""
import json
from statistics import mean

import numpy as np
from osgeo import gdal, ogr, osr

from archive import read_record, write_record
from regional_terrain import current

# One pixel at zoom 8 is about 488 m on the ground here.
WORLD = 65536
METRES = 40075016.68557849 / WORLD


def _context(height):
    """Cold pooling from local relief, shelter from the eight surrounding horizons."""
    valid = np.isfinite(height)
    padded = np.pad(height, 4, constant_values=np.nan)
    h, w = height.shape
    relief = np.zeros_like(height)
    count = np.zeros_like(height)
    barriers = np.zeros_like(height)
    sectors = np.zeros_like(height)
    for dx, dy in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)):
        diagonal = bool(dx and dy)
        horizon = np.full_like(height, np.nan)
        for radius in range(1, 4 if diagonal else 5):
            x, y = 4 + dx * radius, 4 + dy * radius
            diff = padded[y:y+h, x:x+w] - height
            relief += np.nan_to_num(diff)
            count += np.isfinite(diff)
            horizon = np.fmax(horizon, diff / (radius * 488 * np.hypot(dx, dy)))
        barriers += np.nan_to_num(np.clip(horizon / .35, 0, 1))
        sectors += np.isfinite(horizon)
    cold = np.clip(relief / np.maximum(count, 1) / 150, 0, 1)
    exposure = 1 - barriers / np.maximum(sectors, 1)
    return cold[valid], exposure[valid]


def terrain(root, stage):
    folder = current(root)
    if not folder or not (folder / "terrain.bin").is_file():
        raise ValueError("Prepare regional terrain first. Fog uses the saved IGN elevations.")
    stage("Averaging terrain across the mainland", 0, 2)
    meta = read_record(folder / "terrain.json")
    west, south, east, north = meta["bounds"]
    cols, rows = meta["width"], meta["height"]
    data = np.memmap(folder / "terrain.bin", mode="r", dtype="<u2", shape=(rows, cols, 3))
    projection = osr.SpatialReference()
    projection.ImportFromEPSG(meta["epsg"])
    target = osr.SpatialReference()
    target.ImportFromEPSG(3857)
    convert = osr.CoordinateTransformation(projection, target)
    corners = [convert.TransformPoint(x, y)[:2] for x in (west, east) for y in (south, north)]
    x0 = int(np.floor(min(x for x, _ in corners) / METRES))
    y0 = int(np.ceil(max(y for _, y in corners) / METRES))
    width = int(np.ceil(max(x for x, _ in corners) / METRES)) - x0
    height = y0 - int(np.floor(min(y for _, y in corners) / METRES))
    dst = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Float32)
    dst.SetGeoTransform((x0 * METRES, METRES, 0, y0 * METRES, 0, -METRES))
    dst.SetProjection(target.ExportToWkt())
    src = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Float32)
    src.SetGeoTransform((west, 30, 0, north, 0, -30))
    src.SetProjection(projection.ExportToWkt())
    band = src.GetRasterBand(1)
    band.SetNoDataValue(-9999)

    def average(values):
        band.WriteArray(np.where(data[:, :, 0] == meta["missing"], -9999, values))
        dst.GetRasterBand(1).Fill(-9999)
        gdal.ReprojectImage(src, dst, None, None, gdal.GRA_Average)
        a = dst.ReadAsArray()
        return np.where(a == -9999, np.nan, a)

    z = average(data[:, :, 0])
    # Vector average prevents opposing hillsides from turning into a fictitious steep slope.
    gradient = np.tan(np.radians(data[:, :, 1].astype("f") / 10))
    angle = np.radians(data[:, :, 2].astype("f") / 10)
    eastward = average(gradient * np.sin(angle))
    northward = average(gradient * np.cos(angle))
    stage("Finding valley bottoms and exposed slopes", 1, 2)
    geo = osr.SpatialReference()
    geo.ImportFromEPSG(4326)
    geo.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    project = osr.CoordinateTransformation(geo, target)
    shapes = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = shapes.CreateLayer("towns", target)
    layer.CreateField(ogr.FieldDefn("town", ogr.OFTInteger))
    codes = [""]
    for item in read_record(root / "regional/municipalities.geojson")["features"]:
        if not item["properties"]["proposed"]:
            continue
        shape = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
        shape.Transform(project)
        f = ogr.Feature(layer.GetLayerDefn())
        f.SetField("town", len(codes))
        f.SetGeometry(shape)
        layer.CreateFeature(f)
        codes.append(item["properties"]["id"])
    dst.GetRasterBand(1).Fill(0)
    gdal.RasterizeLayer(dst, [1], layer, options=["ATTRIBUTE=town"])
    town = dst.ReadAsArray().astype(int)
    yy, xx = np.indices(z.shape)
    x = xx + x0 + WORLD // 2
    y = yy - y0 + WORLD // 2
    lon = (x + .5) * 360 / WORLD - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + .5) / WORLD))))
    z[(town == 0) | (lat < 36.5)] = np.nan
    ok = np.isfinite(z)
    if not ok.any():
        raise ValueError("No matching regional terrain. Rebuild the regional terrain first.")
    cold, exposure = _context(z)
    dest = root / "regional/fog"
    dest.mkdir(parents=True, exist_ok=True)
    with (dest / "terrain.part").open("wb") as stream:
        np.savez_compressed(stream, height=z[ok], x=x[ok], y=y[ok], town=np.asarray(codes)[town[ok]],
                            lon=lon[ok], lat=lat[ok], cold=cold, exposure=exposure,
                            slope=np.degrees(np.arctan(np.hypot(eastward[ok], northward[ok]))),
                            aspect=np.degrees(np.arctan2(eastward[ok], northward[ok])) % 360)
    (dest / "terrain.part").replace(dest / "terrain.npz")
    return {"cells": int(ok.sum()), "towns": len(np.unique(town[ok])), "source": meta["revision"]}


def prepare(root):
    from fog_weather import prepare as weather
    folder = root / "regional/fog"
    def stage(message, done=0, total=0):
        write_record(folder / "progress.json", dict(message=message, done=done, total=total))
    details = terrain(root, stage)
    weather(root, stage)
    return details


def ecology(root, body):
    """Match complete summers at the same point, without silently filling missing months."""
    first, last = body["first"], body["last"]
    years = [y for y in range(2021, 2026) if first <= f"{y}-06-01" and f"{y}-08-31" <= last]
    months = [f"{y}-0{m}" for y in years for m in (6, 7, 8)]
    data = point_months(root, (body["lon"], body["lat"]), months)
    rows = []
    for i, year in enumerate(years):
        row = dict(year=year)
        for key in ("rain", "ndvi", "ndmi"):
            values = [m[key] for m in data[i*3:i*3+3]]
            row[key] = None if None in values else (sum if key == "rain" else mean)(values)
        rows.append(row)
    return {"years": rows}


def point_months(root, point, months):
    """Keep the original point and average only the available satellite dates per month."""
    from eco_pixels import _inspect, _stamp, MONTHLY
    from regional_pixels import _archives, _dates, _town, contains
    from regional_runtime import selection_key, active
    from regional_rain import sample

    root = root.resolve()

    ids = active(root)
    path = root / "regional/municipalities.geojson"
    town = _town(path, _stamp(path), selection_key(ids), point)
    if not town:
        raise ValueError("Choose a point in an active municipality.")
    rows = {month: dict(date=month, rain=None, ndvi=None, ndmi=None) for month in months}
    for month in months:
        try:
            rows[month]["rain"] = sample(root, ids, month+"-01", "monthly", *point)
        except (ValueError, OSError):
            pass
    for layer, mode in ((MONTHLY, "ndvi"), ("ndmi", "ndmi")):
        observations = {}
        for archive, revision in _archives(root, town, layer):
            if not archive.is_file():
                continue
            boundary, key, dates, _ = _dates(archive, _stamp(archive), layer)
            if revision != key or not contains(boundary, point):
                continue
            for day, (relative, captured, *_) in dates.items():
                if not isinstance(day, str) or captured in observations:
                    continue
                if captured[:7] not in rows:
                    continue
                file = (archive.parent / relative).resolve()
                if not file.is_relative_to(archive.parent / "values") or file.suffix != ".tif" or not file.is_file():
                    continue
                try:
                    value = _inspect(str(file), file.stat().st_mtime_ns, layer, mode, *point, True)["values"][0]
                except (ValueError, OSError, RuntimeError):
                    continue
                if value is not None:
                    observations[captured] = value
        for month in months:
            values = [v for day, v in observations.items() if day.startswith(month)]
            if values:
                rows[month][mode] = mean(values)
    return list(rows.values())
