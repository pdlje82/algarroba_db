"""Publish a reusable OSM archive for the approved municipalities and their 20 km ring."""
from pathlib import Path
import re

from andarax_boundary import boundary_key
from archive import preparation_lock, read_record, write_record
from regional_terrain import ROOT

INDEX = ROOT / "osm-current.json"


def current(root):
    key = read_record(root / INDEX).get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{20}", key):
        return None
    folder = root / ROOT / key
    return folder if (folder / "osm.json").is_file() else None


def _municipalities(root, ids):
    from shapely.geometry import shape
    from shapely import make_valid

    areas = {}
    for item in read_record(root / ROOT.parent / "municipalities.geojson")["features"]:
        code = item["properties"]["id"]
        if code not in ids:
            continue
        area = shape(item["geometry"])
        areas[code] = area if area.is_valid else make_valid(area)
    if not ids or sorted(areas) != ids:
        raise ValueError("Check the full municipal outlines before preparing OpenStreetMap.")
    return areas


def build(root, progress, refresh=False):
    """Keep the original overlay intact, including when a regional refresh fails."""
    from regional_terrain import _boundary
    from terrain import publish, published
    from terrain_osm import build_osm

    root = Path(root).resolve()
    boundary, ids = _boundary(root)
    key = boundary_key(boundary)
    folder = root / ROOT / key
    folder.mkdir(parents=True, exist_ok=True)

    def report(stage, done=0, total=0, detail=""):
        progress(stage=stage, done=done, total=total, detail=detail)

    with preparation_lock(folder / "osm-worker"):
        record = published(folder, "osm")
        reusable = record and record.get("municipal") and record.get("ids") == ids
        if refresh or not reusable:
            report("Preparing regional OpenStreetMap", detail=f"{len(ids)} municipalities")
            areas = _municipalities(root, ids)
            meta = build_osm(root, folder, boundary, report, refresh=refresh, municipalities=areas,
                             current_extract=record.get("extract") if reusable else None)
            if meta is not None:
                report("Verifying regional OpenStreetMap tiles")
                publish(folder, "osm", {**meta, "regional": True, "municipal": True, "ids": ids})
                record = published(folder, "osm")
        write_record(root / INDEX, {"key": key, "revision": record["revision"]})
        report("Regional OpenStreetMap ready", 1, 1, f"{len(ids)} municipalities · {record['tileCount']:,} tiles")
        return record
