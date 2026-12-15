"""Cell-weighted monthly NDVI on the original grid and its non-overlapping extensions."""
from collections import defaultdict
from functools import lru_cache
import json
import threading

from archive import read_manifest, read_record
from analysis_progress import report as progress
from ndvi_series import archive_name
from regional_runtime import ITEMS, checked, products

_scan = threading.Lock()


def common(table):
    return set.intersection(*(set(rows) for rows in table)) if table else set()


def history(root, ids, geometry=None, *, terrain=None, compare=False, daily=False, rain_only=False):
    ids = checked(ids)
    primary = root / archive_name("monthly")
    empty = dict(series=[], municipalities={}, missing=ids)
    filtered = terrain is not None or compare
    available = primary.is_file() and (root / "regional/municipalities.geojson").exists()
    if not available and not filtered:
        return empty
    blocks = products(root, ids) if available and not daily and not rain_only else []
    missing = [] if available else ids
    if geometry is None and available and not daily and not rain_only:
        # Never turn the old footprint into a regional mean. The individual
        # selectors can still query covered places while other areas are pending.
        missing = [i for i in ids if ITEMS[i]["overlap"] < ITEMS[i]["area"] and
                   not any(b["id"] == i and b["blockCount"] == sum(c["id"] == i for c in blocks) for b in blocks)]
        if missing and not filtered:
            return dict(empty, missing=missing)
    version = (primary.stat().st_mtime_ns if available and not (daily or rain_only) else None,
               tuple(str(b["manifest"]["revision"]) for b in blocks))
    options = dict(geometry=geometry)
    if filtered:
        from regional_terrain import INDEX
        from regional_rain import status
        version += (read_record(root / INDEX).get("revision"), status(root)["revision"])
        options.update(terrain=terrain, compare=compare, daily=daily, rain_only=rain_only, missing=missing)
    progress("Waiting for regional analysis")
    with _scan:
        return _cached(root, tuple(ids), json.dumps(options, sort_keys=True), version)


@lru_cache(maxsize=12)
def _cached(root, ids, options, version):
    from eco_api import worker
    return worker(root, "regional-history", dict(ids=list(ids), **json.loads(options)))


def summarize(totals, date):
    if not totals:
        return dict(date=date, ndvi=None, includingEstimates=None, coverage=0, cells=0)
    measured, count, supported, n, cells = map(sum, zip(*totals))
    return dict(date=date, ndvi=round(measured/count, 5) if count else None,
                includingEstimates=round(supported/n, 5) if n else None,
                coverage=round(count * 100 / cells, 2), cells=cells)


def aggregate(root, ids, geometry=None, *, terrain=None, compare=False, daily=False, rain_only=False, missing=None):
    if terrain is None and not compare:
        return _vegetation(root, ids, geometry)
    from eco_terrain import validate
    from regional_terrain_stats import climate
    from regional_runtime import _merge_months
    limits = validate(terrain)
    if compare:
        limits["directions"] = list(range(9))
    result = climate(root, ids, geometry, limits, compare, daily)
    if daily or rain_only:
        return result
    if missing:
        result["missing"] = missing
        return result
    vegetation = _vegetation(root, ids, geometry, limits, compare)
    result["missing"] = vegetation["missing"]
    for name, region in [("roi", result), *result.get("comparison", {}).items()]:
        greenness = vegetation if name == "roi" else vegetation.get("comparison", {}).get(name, {})
        region["series"] = _merge_months(greenness.get("series", []), region["series"])
        for code, rows in greenness.get("municipalities", {}).items():
            region["municipalities"][code] = _merge_months(rows, region["municipalities"].get(code, []))
    return result


def _vegetation(root, ids, geometry, terrain=None, compare=False):
    import numpy as np
    from osgeo import ogr
    from shapely import from_wkb, to_wkb
    from geodata import ANALYSIS_CRS, cutline_mask, transform_geometry
    from ndvi_monthly import UNCALIBRATED, approved_grid
    from ndvi_observations import open_local
    from study_boundaries import project
    from regional_ndvi_worker import blocks
    from regional_terrain import sample
    from eco_terrain import subsets

    ids = checked(ids)
    source = read_manifest(root / archive_name("monthly"))
    base = project(source["boundary"])
    selection = None
    if geometry:
        obj = ogr.CreateGeometryFromJson(json.dumps(geometry))
        if not obj or obj.IsEmpty() or not obj.IsValid():
            raise ValueError("Choose a valid point or region.")
        selection = from_wkb(bytes(transform_geometry(obj, 4326, ANALYSIS_CRS).ExportToWkb()))
    native = approved_grid(source)
    parts = {(p["id"], p["key"]): p for p in products(root, ids)}
    jobs = {}
    required = defaultdict(set)
    dates = {}
    missing = set()
    names = ("roi", "north", "south") if compare else ("roi",)
    base_surface = sample(root, native) if terrain is not None else None

    def include(code, key, shape, grid, folder, archive):
        if shape.is_empty:
            return
        west, south, east, north = grid["bounds"]
        if shape.geom_type == "Point":
            x = int((shape.x - west) // 30)
            y = int((north - shape.y) // 30)
            if not (0 <= x < grid["width"] and 0 <= y < grid["height"] and grid["mask"][y, x]):
                return
            rows, cols = np.array([y]), np.array([x])
        else:
            if not shape.area:
                return
            mask = cutline_mask(ogr.CreateGeometryFromWkb(to_wkb(shape)), grid["bounds"], grid["width"], grid["height"])
            rows, cols = np.nonzero(grid["mask"] & mask)
            if not rows.size:
                return
        required[code].add(key)
        if archive is None:
            missing.add(code)
            return
        if key not in jobs:
            frames = {f["captured"][:7]+"-01": f for f in archive["layers"][0]["frames"]}
            jobs[key] = (folder, frames, {})
            dates[key] = frames.keys()
        keep = {"roi": slice(None)}
        if terrain is not None:
            surface = base_surface if key == "base" else sample(root, grid)
            if surface is None:
                raise ValueError("Prepare regional terrain before filtering by slope.")
            keep = subsets(surface[rows, cols], terrain, compare)
        jobs[key][2][code] = (rows, cols, keep)

    checked_count = 0
    for feature in read_record(root / "regional/municipalities.geojson")["features"]:
        code = feature["properties"]["id"]
        if code not in ids:
            continue
        progress("Checking greenness coverage", checked_count, len(ids), "municipalities")
        checked_count += 1
        shape = project(feature["geometry"])
        if selection is not None:
            shape = shape.intersection(selection)
        if shape.is_empty:
            continue
        include(code, "base", shape, native, root, source)
        for name, spec, grid in blocks(feature, base):
            part = parts.get((code, name))
            include(code, (code, name), shape, grid, part and part["path"].parent, part and part["manifest"])
    if not required:
        raise ValueError("No 30 m cells in the selected municipalities intersect this location.")
    if missing:
        return dict(series=[], municipalities={}, missing=sorted(missing))
    calendar = {i: common([dates[k] for k in keys]) for i, keys in required.items()}
    totals = {name: defaultdict(lambda: defaultdict(list)) for name in names}
    total = sum(len(frames) for _, frames, _ in jobs.values())
    done = 0
    for folder, frames, masks in jobs.values():
        top = min(int(y.min()) for y, x, _ in masks.values())
        left = min(int(x.min()) for y, x, _ in masks.values())
        width = max(int(x.max()) for y, x, _ in masks.values()) - left + 1
        height = max(int(y.max()) for y, x, _ in masks.values()) - top + 1
        indexes = {i: (y-top, x-left, keep) for i, (y, x, keep) in masks.items()}
        for date, frame in frames.items():
            progress("Reading monthly greenness", done, total, "maps")
            done += 1
            wanted = [i for i in masks if date in calendar[i]]
            if not wanted:
                continue
            with open_local(folder, frame["values"]) as ds:
                evidence = ds.ReadAsArray(left, top, width, height, band_list=[1, 2, 6])
            for i in wanted:
                y, x, groups = indexes[i]
                values, source_type, flags = evidence[:, y, x]
                ok = ((values >= -1) & (values <= 1) & (flags >= 0)
                      & ((flags.astype(np.int32) & UNCALIBRATED) == 0))
                observed = ok & (source_type == 1)
                supported = ok & np.isin(source_type, [1, 2, 3])
                for name, keep in groups.items():
                    chosen = values[keep]
                    if not chosen.size:
                        continue
                    measured, valid = chosen[observed[keep]], chosen[supported[keep]]
                    totals[name][i][date].append((float(measured.sum(dtype=np.float64)), int(measured.size),
                                                  float(valid.sum(dtype=np.float64)), int(valid.size), int(chosen.size)))
    progress("Summarising greenness", done, total, "maps")

    def report(group):
        individual = {i: [summarize(group[i][day], day) for day in sorted(days)] for i, days in calendar.items()}
        series = [summarize([value for i in required for value in group[i][day]], day)
                  for day in sorted(common(list(calendar.values())))]
        return dict(series=series, municipalities=individual, missing=[])
    result = report(totals["roi"])
    if compare:
        result["comparison"] = {name: report(totals[name]) for name in ("north", "south")}
    return result
