"""Summer ecology for a saved polygon, using the published native map grids."""

from math import ceil, floor
from statistics import mean

import numpy as np
from osgeo import gdal, ogr
from shapely import area, box, get_parts, intersection, to_wkb, union_all
from shapely.geometry import shape

from eco_pixels import MONTHLY, _stamp
from geodata import ANALYSIS_CRS, crs
from map_notes import read_notes
from regional_base_weather import mainland_towns
from regional_pixels import _archives, _dates
from regional_rain import ARCHIVE
from regional_rain_build import spatial_history
from regional_runtime import active
from study_boundaries import project


def _region(root, region_id):
    note = next((f for f in read_notes(root)["features"] if f["id"] == region_id), None)
    if not note or note["geometry"]["type"] != "Polygon":
        raise ValueError("Choose a saved region for the summer comparison.")
    polygon = shape(note["geometry"])
    if not polygon.is_valid or polygon.is_empty:
        raise ValueError("Choose a valid saved region.")
    towns = mainland_towns(root, active(root))
    pieces = {code: town.intersection(polygon) for code, town in towns.items() if town.intersects(polygon)}
    codes = [code for code, piece in pieces.items() if piece.area > 0]
    if not codes:
        raise ValueError("Choose a region inside the active mainland municipalities.")
    clipped = union_all([p for code in codes for p in get_parts(pieces[code]) if p.area])
    return codes, clipped.__geo_interface__


def _window(polygon, transform, width, height):
    """Native cell areas inside the region, including fractions along edges and holes."""
    x0, dx, rx, y0, ry, dy = transform
    if rx or ry or dx <= 0 or dy >= 0:
        raise ValueError("Expected a north-up vegetation map.")
    west, south, east, north = polygon.bounds
    left, top = max(0, floor((west - x0) / dx)), max(0, floor((north - y0) / dy))
    right, bottom = min(width, ceil((east - x0) / dx)), min(height, ceil((south - y0) / dy))
    if left >= right or top >= bottom:
        return None
    cols, rows = right - left, bottom - top
    west, north = x0 + left * dx, y0 + top * dy
    raster = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    raster.SetGeoTransform((west, dx, 0, north, 0, dy))
    projection = crs(ANALYSIS_CRS)
    raster.SetProjection(projection.ExportToWkt())
    source = ogr.GetDriverByName("Memory").CreateDataSource("")
    # Fast full cells. Only intersect individual squares along the polygon boundary.
    for value, geometry in ((1, polygon), (2, polygon.boundary)):
        layer = source.CreateLayer(str(value), srs=projection, geom_type=ogr.wkbUnknown)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkb(to_wkb(geometry)))
        layer.CreateFeature(feature)
        options = ["ALL_TOUCHED=TRUE"] if value == 2 else []
        if gdal.RasterizeLayer(raster, [1], layer, burn_values=[value], options=options):
            raise ValueError("Could not calculate the region's overlap with vegetation cells.")
    mask = raster.ReadAsArray()
    weights = (mask == 1).astype(np.float64) * (-dx * dy)
    r, c = np.nonzero(mask == 2)
    x, y = west + c * dx, north + r * dy
    weights[r, c] = area(intersection(box(x, y + dy, x + dx, y), polygon))
    return (left, top, cols, rows), weights


def _sample(path, polygon, windows):
    ds = gdal.Open(str(path), gdal.GA_ReadOnly)
    if ds is None or not ds.GetSpatialRef() or ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS):
        return 0., 0.
    key = ds.GetGeoTransform(), ds.RasterXSize, ds.RasterYSize
    if key not in windows:
        windows[key] = _window(polygon, *key)
    if windows[key] is None:
        return 0., 0.
    window, weights = windows[key]
    band = ds.GetRasterBand(1)
    raw = band.ReadAsArray(*window)
    if raw is None:
        return 0., 0.
    nodata = band.GetNoDataValue()
    data = raw.astype(np.float64) * (band.GetScale() or 1) + (band.GetOffset() or 0)
    valid = (weights > 0) & (data >= -1) & (data <= 1)
    if nodata is not None:
        valid &= raw != nodata
    supported = weights[valid]
    return float(np.sum(data[valid] * supported)), float(supported.sum())


def _vegetation(root, codes, polygon, layer, months):
    # All towns share the original archive. Regional blocks cover the remainder.
    archives = dict.fromkeys(item for code in codes for item in _archives(root, code, layer))
    sums = {month: [0., 0., set()] for month in months}
    for archive, revision in archives:
        if not archive.is_file():
            continue
        boundary, key, dates, _ = _dates(archive, _stamp(archive), layer)
        if revision != key:
            continue
        part = polygon.intersection(project(boundary))
        if not part.area:
            continue
        if part.geom_type == "GeometryCollection":
            part = union_all([p for p in get_parts(part) if p.area])
        windows = {}
        for day, (relative, captured, *_) in dates.items():
            month = captured[:7]
            # NDMI manifests also have a (date, asset) alias for each capture.
            if not isinstance(day, str) or month not in sums:
                continue
            sums[month][2].add(captured)
            path = (archive.parent / relative).resolve()
            if not path.is_relative_to(archive.parent / "values") or path.suffix != ".tif" or not path.is_file():
                continue
            try:
                value, size = _sample(path, part, windows)
            except (OSError, RuntimeError):
                continue
            sums[month][0] += value
            sums[month][1] += size
    return {month: (value / size, min(100., 100 * size / (polygon.area * len(days))))
            for month, (value, size, days) in sums.items() if size}


def region_months(root, region, months):
    codes, geometry = _region(root, region)
    return _series(root, codes, geometry, project(geometry), months)


def _series(root, codes, geometry, polygon, months):
    rain = {}
    if (root / ARCHIVE).is_file():
        history = spatial_history(root, codes, geometry, "monthly")
        rain = {row["date"][:7]: (row["rain"], row["coverage"]) for row in history["series"]
                if row["rain"] is not None}
    return {"rain": rain, "ndvi": _vegetation(root, codes, polygon, MONTHLY, months),
            "ndmi": _vegetation(root, codes, polygon, "ndmi", months)}


def ecology(root, body):
    """Total June–August rain and equally weighted monthly NDVI and NDMI means.

    Within a month each valid vegetation observation contributes its overlap
    area. Coverage is the lowest monthly fraction of the active region, averaged
    over capture dates within a month. Never extrapolate over a missing month.
    """
    root = root.resolve()
    codes, geometry = _region(root, body["region"])
    polygon = project(geometry)
    years = {y: [f"{y}-0{m}" for m in (6, 7, 8)] for y in range(2021, 2026)
             if body["first"] <= f"{y}-06-01" and f"{y}-08-31" <= body["last"]}
    months = {m for group in years.values() for m in group}
    result = {"years": [], "areaKm2": polygon.area / 1e6}
    if not months:
        return result
    series = _series(root, codes, geometry, polygon, months)
    for year, group in years.items():
        row = {"year": year, "coverage": {}}
        for key, observations in series.items():
            values = [observations[m][0] for m in group if m in observations]
            aggregate = sum if key == "rain" else mean
            row[key] = aggregate(values) if len(values) == 3 else None
            row["coverage"][key] = round(min(observations.get(m, (None, 0))[1] for m in group), 3)
        result["years"].append(row)
    return result
