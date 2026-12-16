"""Sample the published Andarax tree inputs for an editable, read-only preview.

The HTTP process validates a location, never a path. The pixel worker resolves
its own dated sources and projects the same list of cell centres for every map.
"""
from functools import lru_cache
import math
from pathlib import Path


def preview(root, body, *, historical=False):
    from eco_pixels import _request

    if type(body.get("year")) is not int or not (2008 if historical else 1900) <= body["year"] <= 2100:
        raise ValueError("Choose a tree observation year.")
    key = "point" if "point" in body else "bounds"
    coordinates = body.get(key)
    if (set(body) != {"year", key} or not isinstance(coordinates, list)
            or len(coordinates) != (2 if key == "point" else 4)
            or any(type(v) not in (int, float) or not -limit <= v <= limit
                   for v, limit in zip(coordinates, (180, 90, 180, 90)))
            or (key == "bounds" and (coordinates[0] >= coordinates[2] or coordinates[1] >= coordinates[3]))):
        raise ValueError("Select a single probe or a valid map extent.")
    return _request("history-preview" if historical else "tree-preview", str(Path(root).resolve()), body)


def _locations(body, bounds, projection):
    """Return preview metadata and a row-major vector of projected UTM points."""
    import numpy as np

    result = {"year": body["year"], "width": 1, "height": 1, "inputs": {}}
    west, south, east, north = bounds
    if "point" in body:
        lon, lat = body["point"]
        if not (west <= lon <= east and south <= lat <= north):
            return result, None
        return result, np.array([projection.TransformPoint(lon, lat)[:2]])

    left, bottom, right, top = body["bounds"]
    west, south, east, north = max(west, left), max(south, bottom), min(east, right), min(north, top)
    if west >= east or south >= north:
        return {**result, "bounds": body["bounds"]}, None
    dx = (east - west) * math.cos(math.radians((north + south) / 2))
    dy = north - south
    step = max(dx / 200, dy / 120, 10 / 111320)
    width, height = max(1, round(dx / step)), max(1, round(dy / step))
    result.update(bounds=[west, south, east, north], width=width, height=height)
    lon = west + (np.arange(width) + .5) * ((east - west) / width)
    lat = north - (np.arange(height) + .5) * ((north - south) / height)
    xx, yy = np.meshgrid(lon, lat)
    points = np.column_stack((xx.ravel(), yy.ravel()))
    return result, np.asarray(projection.TransformPoints(points.tolist()))[:, :2]


@lru_cache(maxsize=5)
def _index(root, year, editions):
    from regional_tree_inputs import source_list
    # The worker handles one message at a time. Keep only the most recent
    # reduced viewport per dated input index. Cursor reads never displace it.
    return source_list(root, year), {}


def sample(root, body, projection, stamp):
    """Run in the existing pixel worker, refreshing the index on publication."""
    import numpy as np
    from eco_api import PRODUCTS
    from eco_structure_crops import FOLDER
    from geodata import lonlat_bounds
    from regional_dynamics import read_status
    from regional_fire_data import REGIONAL_FIRES
    from regional_tree_inputs import SHARED, sample_points
    from tree_cover_catalog import additional_canopy

    root = Path(root)
    year = body["year"]
    watch = [root / f for f in ("andarax.sqlite", PRODUCTS["structure"], PRODUCTS["dynamics"],
                                REGIONAL_FIRES, "regional/municipalities.geojson")]
    watch.extend([root / SHARED / "canopy" / str(year), root / FOLDER / "su"])
    watch.extend(additional_canopy(root).get(year, ()))
    if year == 2014:
        from regional_survey_status import MOSAIC
        watch.append(root / MOSAIC)
    if year == 2020:
        merged = root / SHARED / "height-2020.tif"
        watch.extend([merged] if merged.is_file() else
                     [folder / FOLDER / "chm2020" for folder in (root, root / SHARED)])
    editions = tuple(stamp(path) if path.exists() else None for path in watch)
    sources, cache = _index(root, year, (editions, read_status(root)["revision"]))
    if "bounds" in body and body["bounds"] == cache.get("bounds"):
        return cache["result"]
    bounds = sources.get("extent") or lonlat_bounds(sources["bounds"])
    result, points = _locations(body, bounds, projection)
    result["scope"] = sources["scope"]
    if points is not None:
        for key, values in sample_points(sources, points).items():
            result["inputs"][key] = np.where(np.isfinite(values), values, None).tolist()
    if "bounds" in body:
        cache.update(bounds=body["bounds"], result=result)
    return result
