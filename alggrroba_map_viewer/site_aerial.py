"""Small, offline IGN photographs of a saved probe or region.

Each survey and cutline is independent of the mainland queue and municipal
selection. Archive tiles are published atomically. Only the build needs QGIS.
"""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sqlite3
import threading

from archive import (ArchiveWriter, PreparationBusy, preparation_active, preparation_lock,
                     read_manifest, read_record, readonly, write_record)
from map_notes import read_notes

FOLDER = Path("regional/site-aerial")
ASSET = re.compile(r"site-aerial-[0-9a-f]{16}")
SURVEYS = {"1956": "historic", "current": "aerial"}
SOURCE_PAGES = {
    "1956": "https://pnoa.ign.es/pnoa-imagen/fotogramas-y-ortofotos-historicas",
    "current": "https://pnoa.ign.es/pnoa-imagen/ortofotos-pnoa-maxima-actualidad",
}
RADII = (250, 500, 1000, 2000)
LIMIT = 25_000_000  # 1 metre cells in the projected bounding box
MAX_SIDE = 12_500
MAX_ZOOM = 17
_guard = threading.Lock()


def _asset(geometry, period, radius):
    key = json.dumps([1, geometry, period, radius], sort_keys=True).encode()
    return "site-aerial-" + sha256(key).hexdigest()[:16]


def _catalog(root):
    folder = root / FOLDER
    notes = read_notes(root)["features"]
    maps = []
    for path in folder.glob("site-aerial-*.sqlite"):
        if not ASSET.fullmatch(path.stem):
            continue
        try:
            item = read_manifest(path)["site"]
            if path.stem != item["asset"]:
                continue
        except (ValueError, KeyError, sqlite3.Error):
            continue
        # A renamed note keeps its photograph. Never move a saved photo to
        # another location when someone edits a probe or redraws its polygon.
        matches = [f for f in notes if _asset(f["geometry"], item["period"], item["radius"]) == path.stem]
        note = next((f for f in matches if f["id"] == item["id"]), matches[0] if matches else None)
        maps.append(dict(item, id=note["id"] if note else None,
                         label=note["properties"]["name"] if note else item["label"]))
    return sorted(maps, key=lambda item: item["savedAt"], reverse=True)


def _selection(root, body):
    note = next((f for f in read_notes(root)["features"] if f["id"] == body.get("id")), None)
    if not note:
        raise ValueError("Choose a saved probe or region in Probes & Regions.")
    period = body.get("period")
    if not isinstance(period, str) or period not in SURVEYS:
        raise ValueError("Choose the 1956–57 survey or the current mosaic.")
    geometry = note["geometry"]
    radius = 0
    if geometry["type"] == "Point":
        radius = body.get("radius", 500)
        if type(radius) is not int or radius not in RADII:
            raise ValueError("Choose a probe radius of 250, 500, 1,000 or 2,000 metres.")
    asset = _asset(geometry, period, radius)
    return note, dict(id=note["id"], period=period, radius=radius, asset=asset)


def _check_size(width, height):
    if max(width, height) > MAX_SIDE or width * height > LIMIT:
        return "Choose a smaller site. The bounding box can cover up to 25 km² and span up to 12.5 km."
    return None


def _plan(note, task, maps):
    # Fast local estimate for the viewer. The GIS worker checks the actual
    # ETRS89 / UTM 30N pixel footprint again before allocating or downloading.
    geometry, radius = note["geometry"], task["radius"]
    coords = [geometry["coordinates"]] if radius else geometry["coordinates"][0]
    x, y = coords[0]
    if radius:
        width = height = 2 * radius
        area = math.pi * radius ** 2
    else:
        points = [((a - x) * 111320 * math.cos(math.radians(y)), (b - y) * 111000) for a, b in coords]
        width, height = (max(v) - min(v) for v in zip(*points))
        area = abs(sum(u*b - v*a for (u, v), (a, b) in zip(points, points[1:]))) / 2
    blocked = _check_size(width, height)
    if any(not (-6 <= lon <= 0 and 35 <= lat <= 44) for lon, lat in coords):
        blocked = "Choose a site in the viewer’s mainland survey area."
    ready = any(m["asset"] == task["asset"] for m in maps)
    return dict(asset=task["asset"], ready=ready, areaKm2=area / 1e6, resolution=1,
                bytes=0 if ready else _allowance(width * height), blocked=blocked)


def _allowance(size):
    # Temporary PNGs, retained RGBA, display pyramid, SQLite staging.
    return 2_000_000 + math.ceil(size * 22)


def _job(folder):
    record = read_record(folder / "job.json") or dict(state="idle", stage="", done=0, total=0)
    if record["state"] == "running" and not preparation_active(folder / "worker"):
        # The worker may have finished between the read and the lock check.
        record = read_record(folder / "job.json")
        if record["state"] == "running":
            record.update(state="failed", error="Preparation stopped. Try again to reuse the saved blocks.")
    return record


def _launch(root, task):
    from eco_api import worker
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    started = threading.Event()

    def run():
        try:
            with preparation_lock(folder / "worker"):
                info = dict(asset=task["asset"], state="running", stage="Opening the saved site", done=0, total=1)
                write_record(folder / "job.json", info)
                started.set()
                try:
                    worker(root, "site-aerial-build", task)
                    if not (folder / (task["asset"] + ".sqlite")).is_file():
                        raise ValueError("The photograph was not saved. Retry preparation.")
                    info.update(state="complete", stage="Photograph saved", done=1)
                except Exception as error:
                    info.update(state="failed", stage="Photo preparation stopped", error=str(error)[:350])
                write_record(folder / "job.json", info)
        except PreparationBusy:
            pass
        finally:
            started.set()

    with _guard:
        if preparation_active(folder / "worker"):
            raise ValueError("A site photograph is already being prepared.")
        threading.Thread(target=run, daemon=True).start()
        started.wait(1)


def request(root, action, body):
    if not isinstance(body, dict) or action not in ("site-aerial-status", "site-aerial-plan", "site-aerial-start"):
        raise ValueError("Choose a site photograph action.")
    # Read progress before the inventory. A finished job must never be shown
    # without its published photo, even when it finishes mid-poll.
    result = dict(job=_job(root / FOLDER), maps=_catalog(root))
    if action != "site-aerial-status":
        note, task = _selection(root, body)
        plan = result["plan"] = _plan(note, task, result["maps"])
        if action == "site-aerial-start":
            if body.get("asset") != task["asset"]:
                raise ValueError("The site changed. Review the new estimate before downloading.")
            if plan["blocked"]:
                raise ValueError(plan["blocked"])
            if not plan["ready"]:
                _launch(root, task)
                result["job"] = _job(root / FOLDER)
                if result["job"]["state"] == "complete":
                    result["maps"] = _catalog(root)
                    result["plan"] = _plan(note, task, result["maps"])
    return result


def tile(root, asset, zoom, x, y):
    if not ASSET.fullmatch(asset):
        raise ValueError("Unknown site photograph.")
    path = root / FOLDER / (asset + ".sqlite")
    if not path.is_file():
        return None
    try:
        with closing(readonly(path)) as db:
            row = db.execute("SELECT data FROM tiles WHERE asset=? AND z=? AND x=? AND y=?",
                             (asset, zoom, x, y)).fetchone()
            return row[0] if row else None
    except sqlite3.Error as error:
        raise ValueError("The saved photograph could not be read.") from error


def _reuse(root, maps, period, extent, pixels, mask):
    """Reuse overlapping full-resolution pixels only, never enlarge a 10 m mosaic."""
    import numpy as np
    from osgeo import gdal
    from geodata import raster_bounds
    folder = root / FOLDER
    west, south, east, north = extent
    for item in maps:
        if item["period"] != period:
            continue
        key = item["asset"]
        record = read_manifest(folder / (key + ".sqlite"))["layers"][0]["frames"][0]["values"]
        path = (folder / record["path"]).resolve()
        if not path.is_relative_to((folder / "values" / key).resolve()) or not path.is_file():
            continue
        try:
            with gdal.Open(str(path)) as dataset:
                _, dx, a, _, b, dy = dataset.GetGeoTransform()
                if dataset.RasterCount != 4 or (dx, a, b, dy) != (1, 0, 0, -1):
                    continue
                x, y, u, v = map(int, raster_bounds(dataset))
                left, right = max(west, x), min(east, u)
                bottom, top = max(south, y), min(north, v)
                if right <= left or top <= bottom:
                    continue
                dest = pixels[:, north-top:north-bottom, left-west:right-west]
                missing = mask[north-top:north-bottom, left-west:right-west] & (dest[3] == 0)
                if missing.any():
                    patch = dataset.ReadAsArray(left - x, v - top, right - left, top - bottom)
                    np.copyto(dest, patch, where=missing & (patch[3] > 0))
        except RuntimeError:
            continue


def _fill(root, maps, task, endpoint, layer, extent, mask, progress):
    import numpy as np
    from reference_maps import blocks
    from regional_base_raster import _request, _windows

    pixels = np.zeros((4, *mask.shape), dtype=np.uint8)
    _reuse(root, maps, task["period"], extent, pixels, mask)
    reused = int(np.count_nonzero(pixels[3]))
    missing = mask & (pixels[3] == 0)
    windows = []
    for row, col, width, height, _ in blocks(extent, 1, 1200):
        windows.extend(_windows(missing[row:row+height, col:col+width], col, row))
    work = root / FOLDER / "work" / task["asset"]
    for i, (x, y, width, height) in enumerate(windows):
        progress(f"Reading IGN block {i+1} of {len(windows)}", i, len(windows)+1)
        west, north = extent[0] + x, extent[3] - y
        bounds = (west, north - height, west + width, north)
        path = work / ("-".join(map(str, bounds)) + ".png")
        inside = missing[y:y+height, x:x+width]
        # A published site is immutable. Recheck a wholly blank WMS rectangle
        # once before publishing a permanent gap alongside valid neighbours.
        for attempt in range(2):
            if attempt:
                progress(f"Rechecking blank IGN block {i+1} of {len(windows)}", i, len(windows)+1)
            patch = _request(path, endpoint, layer, bounds, width, height)
            if patch[3][inside].any():
                np.copyto(pixels[:, y:y+height, x:x+width], patch, where=inside)
                break
            # Evict only this blank checkpoint. Persistent gaps stay transparent.
            path.unlink(missing_ok=True)
    if not pixels[3].any():
        raise ValueError("IGN returned no imagery for this site and survey. Check coverage or retry later.")
    progress("Rendering local map tiles", len(windows), len(windows)+1)
    return pixels, reused


def build(root, body):
    """Worker entry. Re-resolve the saved geometry before any network request."""
    import numpy as np
    from osgeo import gdal, ogr
    from geodata import (ANALYSIS_CRS, MIN_ZOOM, cutline_mask, display_tiles, geometry_bounds,
                         keep_values, lonlat_bounds, make_raster, normalized_bounds,
                         raster_painter, transform_geometry)
    from regional_base_raster import AERIAL
    from regional_jobs import space

    note, task = _selection(root, body)
    if body.get("asset") != task["asset"]:
        raise ValueError("The site changed. Review the new estimate before downloading.")
    maps = _catalog(root)
    plan = _plan(note, task, maps)
    if plan["blocked"]:
        raise ValueError(plan["blocked"])
    if plan["ready"]:
        return task
    geometry = ogr.CreateGeometryFromJson(json.dumps(note["geometry"]))
    projected = transform_geometry(geometry, 4326, ANALYSIS_CRS)
    if task["radius"]:
        projected = projected.Buffer(task["radius"], 64)
    extent = normalized_bounds(geometry_bounds(projected), 1)
    width, height = extent[2] - extent[0], extent[3] - extent[1]
    blocked = _check_size(width, height) or space(root, _allowance(width * height))["blocked"]
    if blocked:
        raise ValueError(blocked)
    mask = cutline_mask(projected, extent, width, height)
    if not mask.any():
        raise ValueError("Draw a larger region covering at least one 1 m pixel.")
    asset = task["asset"]
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)

    def progress(stage, done=0, total=1):
        write_record(folder / "job.json", dict(asset=asset, state="running", stage=stage, done=done, total=total))

    _, title, endpoint, survey, captured, _, _ = AERIAL[SURVEYS[task["period"]]]
    progress("Checking saved 1 m photographs")
    bounds = lonlat_bounds(extent)
    with ArchiveWriter(folder / (asset + ".sqlite"), resume=True) as db:
        spec = db.asset(asset)
        if not spec:
            pixels, reused = _fill(root, maps, task, endpoint, survey, extent, mask, progress)
            image = make_raster(extent, pixels, nodata=None)
            image.GetRasterBand(4).SetColorInterpretation(gdal.GCI_AlphaBand)
            spec = dict(asset=asset, minZoom=MIN_ZOOM, maxZoom=MAX_ZOOM,
                        values=keep_values(db.target, asset, image), reusedCells=reused,
                        coverage=100 * int(np.count_nonzero(pixels[3])) / int(mask.sum()))
            with db.write_asset(asset, spec) as write:
                paint = raster_painter(image, None, rgb=True)
                write(display_tiles(bounds, MAX_ZOOM, paint, strip_rows=3))
        site = dict(task, label=note["properties"]["name"], bounds=bounds, resolution=1,
                    minZoom=MIN_ZOOM, maxZoom=MAX_ZOOM, credit="IGN / CNIG · PNOA",
                    sourceUrl=SOURCE_PAGES[task["period"]], serviceUrl=endpoint,
                    survey=survey, coverage=spec["coverage"],
                    savedAt=datetime.now(timezone.utc).isoformat())
        db.publish(dict(title=title, bounds=bounds, boundary=note["geometry"], start=captured, end="",
                        base=asset, layers=[dict(id=asset, frames=[spec])], coverage=site["coverage"],
                        revision=asset, site=site))
    for path in (folder / "work" / asset).glob("*.png"):
        path.unlink(missing_ok=True)
    return task
