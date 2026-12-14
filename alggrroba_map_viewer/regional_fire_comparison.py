"""Build observed fire comparisons on demand, separate from the legacy footprint."""
from datetime import date
from functools import lru_cache
import json
from pathlib import Path

import numpy as np
from osgeo import ogr

from archive import preparation_lock, read_manifest, read_record
from geodata import geometry_bounds
from landsat_history import (BANDS, VERSION as CROP_VERSION, andarax_grid, archive_writer,
                             catalog, scene_ndvi, surface_ndvi)
from ndvi_extras import with_extra_observations
from ndvi_fill import observations
from ndvi_observations import from_saved, signature
from regional_fire_data import EVENTS, REGIONAL_FIRES, event_key
from wildfire_comparisons import Observations, build_maps, choose_pair, recovery_dates
from wildfire_data import COMPARISON_LAYER, DIRECTORY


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
        if not self.original_grid:
            return None
        key = signature([CROP_VERSION, scene["id"], scene["assets"]])
        original = self.root / DIRECTORY / "landsat" / signature(self.original["boundary"]) / f"{key}.npz"
        if not original.is_file():
            return None
        west, _, _, north = self.original_grid["bounds"]
        x = round((clip["bounds"][0] - west) / 30)
        y = round((north - clip["bounds"][3]) / 30)
        if x < 0 or y < 0 or x + clip["width"] > self.original_grid["width"] or y + clip["height"] > self.original_grid["height"]:
            return None
        with np.load(original) as bands:
            data = [bands[b][y:y + clip["height"], x:x + clip["width"]] for b in BANDS]
        # Older Landsat crops retain rectangular source bands even outside
        # the cutline, unless the original QA pass skipped all reflectance.
        if not self.inside and np.all(data[2] == 65535):
            return None
        return surface_ndvi(data, clip["mask"])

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
