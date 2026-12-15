"""Shared grid and mask for the full, approved mainland tree study."""

from functools import lru_cache
import json

from osgeo import ogr

from archive import read_record
from geodata import ANALYSIS_CRS, cutline_mask, geometry_bounds, normalized_bounds, rectangle, transform_geometry


def footprint(root):
    path = root / "regional/municipalities.geojson"
    return _footprint(path, path.stat().st_mtime_ns)


@lru_cache(maxsize=1)
def _footprint(path, stamp):
    # Clip Alborán outside the Andalucía height survey rather than placing
    # zeros there or allocating a second region's worth of empty ocean.
    shapes = ogr.Geometry(ogr.wkbMultiPolygon)
    for feature in read_record(path)["features"]:
        if not feature["properties"].get("proposed"):
            continue
        shape = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(feature["geometry"])), 4326, ANALYSIS_CRS)
        for part in ogr.ForceToMultiPolygon(shape):
            shapes.AddGeometry(part)
    if shapes.IsEmpty():
        raise ValueError("No approved municipalities for tree evidence.")
    whole = shapes.UnionCascaded().Intersection(rectangle((100000, 3986000, 622000, 4290000)))
    if whole.IsEmpty():
        raise ValueError("The study area lies outside the Andalucía height survey.")
    return normalized_bounds(geometry_bounds(whole), 30), whole


def read_mask(geometry, bounds):
    west, south, east, north = bounds
    return cutline_mask(geometry, bounds, round((east - west) / 10), round((north - south) / 10))
