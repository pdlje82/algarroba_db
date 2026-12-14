"""Independently publish regional elevation, 3D tiles and 30 m slope filters.

The web server imports only standard-library dependencies. The optional QGIS
job reads the original IGN checkpoints and writes exclusively under regional/.
"""
from pathlib import Path
import re

from archive import preparation_lock, read_record, write_record

ROOT = Path("regional/terrain")
INDEX = ROOT / "current.json"


def current(root):
    key = read_record(root / INDEX).get("key")
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{20}", key):
        return None
    folder = root / ROOT / key
    return folder if (folder / "dem.json").is_file() else None


def surface_directory(root, query):
    """Match only known versioned outputs. The caller verifies size and revision."""
    from eco_api import DATA
    folder = current(root)
    if folder:
        for directory in (folder, folder / "selected"):
            revision = read_record(directory / "terrain.json").get("revision")
            if revision and query == "v=" + revision:
                return directory
    return root / DATA


def _boundary(root, ids=None):
    import json
    from osgeo import ogr
    from geodata import ANALYSIS_CRS, transform_geometry

    record = read_record(root / ROOT.parent / "municipalities.geojson")
    regions = ogr.Geometry(ogr.wkbMultiPolygon)
    included = []
    for item in record.get("features", []):
        fields = item["properties"]
        if not fields["proposed"] or (ids is not None and fields["id"] not in ids):
            continue
        shape = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
        shape = transform_geometry(shape, 4326, ANALYSIS_CRS)
        if not shape.IsValid():
            shape = shape.MakeValid()
        if shape.GetGeometryName() == "POLYGON":
            regions.AddGeometry(shape)
        else:
            for part in shape:
                if part.GetGeometryName() == "POLYGON":
                    regions.AddGeometry(part)
        included.append(fields["id"])
    if not included:
        raise ValueError("Select an approved municipality to use regional terrain.")
    boundary = transform_geometry(regions.UnionCascaded(), ANALYSIS_CRS, 4326)
    return json.loads(boundary.ExportToJson()), sorted(included)


def build(root, progress):
    from andarax_boundary import boundary_key
    from eco_terrain import prepare
    from terrain import area, publish, published
    from terrain_dem import build_dem

    root = Path(root).resolve()
    boundary, ids = _boundary(root)
    key = boundary_key(boundary)
    folder = root / ROOT / key
    folder.mkdir(parents=True, exist_ok=True)
    with preparation_lock(folder / "worker"):
        def report(stage, done=0, total=0, detail=""):
            progress(stage=stage, done=done, total=total, detail=detail)

        if not published(folder, "dem"):
            original = area(root)[1] / "heights" if (root / "andarax.sqlite").is_file() else None
            meta = build_dem(root, folder, boundary, report, reuse=original)
            report("Checking regional terrain tiles")
            publish(folder, "dem", {**meta, "regional": True, "ids": ids})
        report("Deriving 30 m slope, aspect and elevation")
        surface = prepare(root, study=(boundary, folder), product=folder)
        write_record(root / INDEX, {"key": key, "ids": ids, "revision": surface["revision"]})
        report("Regional terrain ready", 1, 1, f"{len(ids)} municipalities · {surface['cells']:,} terrain cells")
        return surface


def prepare_surface(root):
    """Materialize one replaceable selection, keeping the complete surface intact."""
    from eco_terrain import prepare
    from regional_runtime import active

    folder = current(root)
    if not folder:
        return prepare(root)
    ids = set(active(root))
    complete = set(read_record(root / INDEX)["ids"])
    if ids >= complete:
        meta = read_record(folder / "terrain.json")
        source = folder / "terrain.bin"
        if source.is_file() and source.stat().st_size == meta.get("bytes"):
            return meta
    boundary, _ = _boundary(root, ids)
    target = folder if ids >= complete else folder / "selected"
    return prepare(root, study=(boundary, folder), product=target)


def sample(root, grid):
    """Read an aligned 30 m analysis window with missing samples outside the region."""
    import numpy as np
    from eco_terrain import MISSING

    folder = current(root)
    if not folder:
        return None
    meta = read_record(folder / "terrain.json")
    west, _, _, north = meta["bounds"]
    w, s, e, n = grid["bounds"]
    x, y = round((w - west) / 30), round((north - n) / 30)
    width, height = grid["width"], grid["height"]
    if not np.allclose([w, s, e, n], [west + x*30, north - (y+height)*30, west + (x+width)*30, north - y*30],
                       rtol=0, atol=.001):
        raise ValueError("Expected an aligned 30 m terrain grid.")
    a, b = max(0, -x), min(width, meta["width"] - x)
    c, d = max(0, -y), min(height, meta["height"] - y)
    result = np.full((height, width, 3), MISSING, dtype="<u2")
    if a < b and c < d:
        data = np.memmap(folder / "terrain.bin", mode="r", dtype="<u2", shape=(meta["height"], meta["width"], 3))
        result[c:d, a:b] = data[y+c:y+d, x+a:x+b]
    if "mask" in grid:
        result[~grid["mask"]] = MISSING
    return result
