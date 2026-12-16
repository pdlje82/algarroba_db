"""Build observed fire comparisons on demand, separate from the legacy footprint."""
from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import sqlite3
from zipfile import BadZipFile
from zlib import error as CompressionError

import numpy as np
from osgeo import ogr

from archive import preparation_lock, read_manifest, read_record
from geodata import ANALYSIS_CRS, geometry_bounds
from landsat_history import (BANDS, VERSION as CROP_VERSION, andarax_grid, archive_writer,
                             catalog, scene_ndvi, surface_ndvi)
from ndvi_extras import with_extra_observations
from ndvi_fill import observations
from ndvi_monthly import METHOD as MONTHLY_METHOD
from ndvi_observations import from_saved, signature
from ndvi_reconstruction import valid
from ndvi_series import MONTHLY_LAYER, archive_name
from regional_fire_data import EVENTS, REGIONAL_FIRES, event_key
from regional_ndvi import BLOCK, CODE, FOLDER
from wildfire_comparisons import Observations, build_maps, choose_pair, recovery_dates
from wildfire_data import COMPARISON_LAYER, DIRECTORY


def _window(bounds, clip):
    """Only slice whole, coincident 30 m pixels. Never round a shift away."""
    west, south, east, north = bounds
    left, bottom, right, top = clip
    if not (west <= left < right <= east and south <= bottom < top <= north):
        return None
    if any(v % 30 for v in (*bounds, *clip)):
        return None
    shape = (int((north - south) / 30), int((east - west) / 30))
    rows = slice(int((north - top) / 30), int((north - bottom) / 30))
    cols = slice(int((left - west) / 30), int((right - west) / 30))
    return shape, (rows, cols)


@lru_cache(maxsize=256)
def _monthly_grid(path, revision, stamp):
    """Keep only the verified grid and folder across fires in a batch."""
    entry = read_manifest(path)
    if entry.get("regionalKey") != revision or entry["base"] != MONTHLY_LAYER:
        return None
    spec = entry["layers"][0]["frames"][0]["values"]
    height, width = spec["shape"]
    x, dx, rx, y, ry, dy = spec["transform"]
    if spec["crs"] != str(ANALYSIS_CRS) or (dx, rx, ry, dy) != (30, 0, 0, -30):
        return None
    bounds = (x, y - 30 * height, x + 30 * width, y)
    # This is the grid identity written by regional_ndvi_worker.blocks.
    if signature([MONTHLY_METHOD, entry["boundary"], list(map(int, bounds))]) != revision:
        return None
    return path.parent / DIRECTORY / "landsat" / signature(entry["boundary"]), bounds


def _municipal_crops(root, clip):
    """Locate monthly raw-band folders once per fire, without opening computed rasters."""
    for index in sorted((root / FOLDER).glob("*/blocks.json")):
        if not CODE.fullmatch(index.parent.name):
            continue
        try:
            blocks = read_record(index)["blocks"]
        except (OSError, KeyError, ValueError, TypeError):
            continue
        if not isinstance(blocks, dict):
            continue
        for key, revision in blocks.items():
            if not BLOCK.fullmatch(key):
                continue
            path = index.parent / key / archive_name("monthly")
            try:
                grid = _monthly_grid(path, revision, path.stat().st_mtime_ns)
                if grid and (window := _window(grid[1], clip)):
                    yield grid[0], window
            except (OSError, sqlite3.Error, IndexError, KeyError, ValueError, TypeError, OverflowError):
                # A missing or unreadable monthly release cannot certify the raw grid.
                continue


def _saved_bands(path, window):
    shape, slices = window
    try:
        if not path.is_file():
            return None
        with np.load(path, allow_pickle=False) as archive:
            data = [archive[name] for name in BANDS]
        if any(band.shape != shape or band.dtype != np.uint16 for band in data):
            return None
        return [band[slices] for band in data]
    except (OSError, KeyError, TypeError, ValueError, EOFError, BadZipFile, CompressionError):
        return None


class FireObservations(Observations):
    """Reuse complete existing scene windows or read just the original bands at the fire."""

    def __init__(self, root, work, area, progress):
        archive = root / "andarax.sqlite"
        original = read_manifest(archive) if archive.is_file() else {}
        self.work, self.area, self.progress = work, area, progress
        self.original = original
        self.original_grid = andarax_grid(original) if original else None
        self.signer = None
        self.inside = bool(original) and ogr.CreateGeometryFromJson(json.dumps(original["boundary"])).Buffer(0).Contains(
            ogr.CreateGeometryFromJson(json.dumps(area["boundary"])))
        self.saved = []
        self.saved_by_asset = {}
        self.root = root
        # Do not let a small sliver inside the old 10 m archive stand in for
        # the expanded perimeter. Only use it when the whole fire is covered.
        if self.inside:
            self.saved = observations(with_extra_observations(root, original))
            self.saved_by_asset = {item["asset"]: item for item in self.saved}
        self.cached_catalog = lru_cache(maxsize=10)(self.year_catalog)
        self.municipal_crops = lru_cache(maxsize=1)(lambda bounds: tuple(_municipal_crops(root, bounds)))
        self.folder = work / "landsat" / signature(area["boundary"])
        self.folder.mkdir(parents=True, exist_ok=True)
        self.count = 0

    def year_catalog(self, year):
        first, last = date(year, 1, 1), min(date(year, 12, 31), date.today())
        path = self.root / DIRECTORY / "landsat" / f"catalog-{first}-{last}.json"
        if self.inside and read_record(path).get("boundary") == self.original["boundary"]:
            return catalog(self.root, self.original, first, last)
        return catalog(self.work, self.area, first, last)

    def saved_landsat(self, scene, clip):
        bounds = tuple(clip["bounds"])
        if (bounds[2] - bounds[0], bounds[3] - bounds[1]) != (30 * clip["width"], 30 * clip["height"]):
            return None
        key = signature([CROP_VERSION, scene["id"], scene["assets"]])
        if self.original_grid and (window := _window(self.original_grid["bounds"], bounds)):
            original = self.root / DIRECTORY / "landsat" / signature(self.original["boundary"])
            data = _saved_bands(original / f"{key}.npz", window)
            if data is not None and (self.inside or not np.all(data[2] == 65535)):
                return surface_ndvi(data, clip["mask"])
        for folder, window in self.municipal_crops(bounds):
            data = _saved_bands(folder / f"{key}.npz", window)
            # QA may have skipped every reflectance band for the municipal
            # mask. It cannot then tell us what happened outside that mask.
            if data is not None:
                values = surface_ndvi(data, clip["mask"])
                if valid(values).any():
                    return values
        return None

    def read(self, scene, clip):
        self.count += 1
        self.progress(stage="Checking observed fire imagery", done=0, total=1,
                      detail=f"Scene {self.count} · {scene['date']} · {scene['platform']}")
        if scene["source"] == "sentinel":
            return from_saved(self.root, self.saved_by_asset[scene["id"]], clip)
        local = self.saved_landsat(scene, clip)
        if local is not None:
            return local
        if self.signer is None:
            from landsat_gap_screen import PublicAssetSigner
            self.signer = PublicAssetSigner()
        return scene_ndvi(scene, folder=self.folder, grid=clip, signer=self.signer)


def build(root, id, progress):
    root = Path(root)
    event = next((e for e in read_record(root / REGIONAL_FIRES).get("features", []) if e["id"] == id), None)
    if not event or event["geometry"]["type"] == "Point" or not event["properties"].get("start"):
        raise ValueError("Choose a mapped perimeter with a known observation date.")
    key = event_key(id)
    props = event["properties"]
    work = root / EVENTS / key
    work.mkdir(parents=True, exist_ok=True)
    target = work / "pair.sqlite"
    with preparation_lock(target):
        if target.is_file():
            previous = read_manifest(target)["comparisons"].get(id, {})
            if previous.get("eventRevision") == props["eventRevision"] and previous.get("options"):
                if previous.get("checkedYear") == date.today().year:
                    progress(stage="Reused regional fire comparison", done=1, total=1, detail=props["name"])
                    return previous
        shape = ogr.CreateGeometryFromJson(json.dumps(event["geometry"]))
        base = {"boundary": event["geometry"], "bounds": list(geometry_bounds(shape))}
        grid = andarax_grid(base)
        if not grid["mask"].any():
            raise ValueError("This perimeter contains no 30 m pixel centres.")
        progress(stage="Finding clear imagery around the fire", done=0, total=1, detail=props["name"])
        source = FireObservations(root, work, base, progress)
        pair = choose_pair(source, props, grid)
        if not pair:
            raise ValueError("No matching clear observations within 45 days of this fire. Try again when more imagery is available.")
        before, after, requested = pair
        options = []
        with archive_writer(target) as writer:
            def publish(label, observed):
                item = build_maps(writer, props, grid, before, observed, label, asset_prefix=f"regional-fire-{key}")
                options.append({**item, "regional": True})
            publish("First post-fire comparison", after)
            for label, later in recovery_dates(source, before, after, grid):
                publish(label, later)
            frames = [frame for option in options for frame in option["frames"].values()]
            result = {"options": options, "eventRevision": props["eventRevision"], "requestedPilotDates": requested,
                      "checkedYear": date.today().year, "complete": True}
            writer.publish({**base, "base": COMPARISON_LAYER, "title": props["name"],
                            "layers": [{"id": COMPARISON_LAYER, "frames": frames}],
                            "start": min(frame["captured"] for frame in frames),
                            "end": max(frame["captured"] for frame in frames),
                            "coverage": [], "comparisons": {id: result}, "revision": signature(result)})
        progress(stage="Fire comparison ready", done=1, total=1, detail=f"{len(options)} observed pairs")
        return result
