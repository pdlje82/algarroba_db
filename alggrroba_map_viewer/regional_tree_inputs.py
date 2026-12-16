"""Shared source selection and aligned 10 m reads for the tree layer and its preview.

Use only published Andarax rasters, approved vegetation blocks with current
source fingerprints, and saved survey crops. Neither reader downloads maps.
"""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

import numpy as np
from osgeo import gdal

from archive import read_manifest
from eco_api import PRODUCTS
from eco_structure_crops import FOLDER, TREE_IDS
from geodata import ANALYSIS_CRS, raster_bounds
from regional_dynamics import read_status
from regional_fire_data import regional_fire_status
from regional_runtime import APPROVED, products
from regional_structure import ROOT
from regional_survey_status import MOSAIC
from regional_tree_mask import footprint, read_mask
from regional_vegetation import _published
from tree_cover_catalog import additional_canopy

SHARED = ROOT / "shared"
TCD_SOURCE = "Copernicus Tree Cover Density"


@dataclass(frozen=True)
class Patch:
    bounds: tuple
    cell: int
    files: tuple


class TreeCoverMosaic(Patch):
    """Two original European tiles, read as one aligned annual canopy band."""


def _stamp(path):
    try:
        info = path.stat()
        return info.st_mtime_ns, info.st_size
    except FileNotFoundError:
        return None


def _published_patch(folder, frame):
    spec = frame.get("values")
    if not spec:
        return None
    path = (folder / spec["path"]).resolve()
    if not path.is_relative_to(folder / "values") or path.suffix != ".tif":
        raise ValueError("Invalid tree input map.")
    if not path.is_file():
        return None
    x, size, rx, y, ry, dy = spec["transform"]
    rows, cols = spec["shape"]
    if size not in (10, 30) or rx or ry or dy != -size or x % 10 or y % 10:
        raise ValueError("Tree evidence input is on another grid.")
    return Patch((int(x), int(y + rows*dy), int(x + cols*size), int(y)), int(size), (path,))


@lru_cache(maxsize=1)
def _original(root, editions):
    base = read_manifest(root / "andarax.sqlite")
    years = defaultdict(dict)
    for job, keys in (("structure", ("canopy", "height")), ("dynamics", ("summer", "amplitude", "stability"))):
        path = root / PRODUCTS[job]
        if not path.is_file():
            continue
        record = read_manifest(path)
        if record["boundary"] != base["boundary"]:
            continue
        for layer in record["layers"]:
            key = layer["id"].removeprefix("eco-")
            if key in keys:
                for frame in layer["frames"]:
                    patch = _published_patch(root, frame)
                    if patch:
                        years[int(frame["captured"][:4])][key] = patch
    return base["bounds"], base["boundary"], years


@lru_cache(maxsize=2)
def _vegetation(root, revision, fire_revision, years=(2014, *TREE_IDS)):
    """Reuse the display's validity checks for every monthly-derived block."""
    catalog = defaultdict(lambda: defaultdict(list))
    medians = {}
    blocks = products(root, APPROVED)
    for key, _, frame, db, _, _ in _published(root, blocks, fire_revision):
        year = int(frame["captured"][:4])
        if key not in ("eco-summer", "eco-amplitude", "eco-annual", "eco-median"):
            continue
        if key == "eco-annual":
            if year + 2 < min(years) or year > max(years):
                continue
        elif year not in years:
            continue
        patch = _published_patch(db.parent, frame)
        if not patch:
            continue
        if key in ("eco-summer", "eco-amplitude"):
            catalog[year][key[4:]].append(patch)
        else:
            medians[db, year, key] = patch
    # The published three-year median supplies the same wildfire and missing
    # year exclusions used by the original three-year standard deviation.
    for (db, year, key), mask in medians.items():
        if key != "eco-median":
            continue
        annual = [medians.get((db, y, "eco-annual")) for y in range(year - 2, year + 1)]
        if all(a and a.bounds == mask.bounds and a.cell == mask.cell for a in annual):
            files = tuple(p.files[0] for p in [mask, *annual])
            catalog[year]["stability"].append(Patch(mask.bounds, mask.cell, files))
    return catalog


def _local_bounds(path):
    with gdal.Open(str(path), gdal.GA_ReadOnly) as ds:
        return tuple(round(v) for v in raster_bounds(ds))


def _survey_files(root, year):
    if year == 2014 and (root / MOSAIC).is_file():
        yield "height", Patch(_local_bounds(root / MOSAIC), 10, (root / MOSAIC,))
    for path in sorted((root / FOLDER / "su").glob(f"{year}-*/cover.tif")):
        yield "canopy", Patch(_local_bounds(path), 10, (path,))
    for path in sorted((root / SHARED / "canopy" / str(year)).glob("*.tif")):
        if re.fullmatch(r"\d+-\d+-\d+-\d+", path.stem):
            yield "canopy", Patch(tuple(map(int, path.stem.split("-"))), 10, (path,))
    if year != 2020:
        return
    merged = root / SHARED / "height-2020.tif"
    if merged.is_file():
        yield "height", Patch(_local_bounds(merged), 10, (merged,))
        return
    for directory in (root, root / SHARED):
        for path in sorted((directory / FOLDER / "chm2020").glob("*.tif")):
            if re.fullmatch(r"\d+-\d+", path.stem):
                row, col = map(int, path.stem.split("-"))
                x, y = 100000 + col * 1280, 4290000 - row * 1280
                yield "height", Patch((x, y - 1280, x + 1280, y), 10, (path,))


def source_list(root, year, *, additional=None):
    """Resolve the same dated inputs for preview and full-resolution preparation."""
    root = Path(root).resolve()
    paths = [root / name for name in ("andarax.sqlite", PRODUCTS["structure"], PRODUCTS["dynamics"])]
    editions = tuple((_stamp(p), _stamp(Path(str(p) + "-wal"))) for p in paths)
    extent, boundary, years = _original(root, editions)
    inputs = defaultdict(list)
    for key, patch in years.get(year, {}).items():
        inputs[key].append(patch)
    if additional is None:
        additional = additional_canopy(root)
    regional = year in TREE_IDS or year in additional or (year == 2014 and (root / MOSAIC).is_file())
    if not regional or not (root / "regional/municipalities.geojson").is_file() or not (root / SHARED).is_dir():
        from ndvi_monthly import approved_grid
        grid = approved_grid({"boundary": boundary})
        return dict(scope="original", bounds=grid["bounds"], extent=extent, mask=grid["mask"], inputs=dict(inputs))
    bounds, geometry = footprint(root)
    for key, patch in _survey_files(root, year):
        inputs[key].append(patch)
    if year in additional:
        # Use the same raw pair and transformation throughout the mainland, even
        # where an older Andarax-only canopy crop exists. Keep historical inputs separate.
        from eco_structure import _validate_tcd
        paths = tuple(additional[year])
        _validate_tcd(paths)
        inputs["canopy"] = [TreeCoverMosaic(bounds, 10, paths)]
    years = (2014, *TREE_IDS, *sorted(additional))
    dynamics = _vegetation(root, read_status(root)["revision"], regional_fire_status(root).get("revision"), years)
    for key, patches in dynamics.get(year, {}).items():
        inputs[key].extend(patches)

    digest = sha256(str((year, bounds, _stamp(root / "regional/municipalities.geojson"))).encode())
    for key in sorted(inputs):
        for patch in inputs[key]:
            for path in patch.files:
                if not path.resolve().is_relative_to(root):
                    raise ValueError("Invalid regional input path.")
                digest.update(str((key, path.relative_to(root), _stamp(path))).encode())
    return dict(scope="regional", bounds=bounds, geometry=geometry, inputs=dict(inputs), revision=digest.hexdigest()[:24],
                canopySource=TCD_SOURCE if year in additional else None,
                maskKey=(root, _stamp(root / "regional/municipalities.geojson")))


@contextmanager
def _dataset(patch, path):
    if not isinstance(patch, TreeCoverMosaic):
        with gdal.Open(str(path), gdal.GA_ReadOnly) as ds:
            yield ds
        return
    # Both virtual datasets stay alive while GDAL reads only the needed pixels.
    # An exact transform keeps point samples independent of window boundaries.
    west, south, east, north = patch.bounds
    with gdal.BuildVRT("", list(map(str, patch.files)), strict=True, srcNodata=255, VRTNodata=255) as mosaic:
        with gdal.Warp("", mosaic, format="VRT", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=patch.bounds,
                       width=(east-west)//10, height=(north-south)//10, resampleAlg="near",
                       errorThreshold=0, dstNodata=255) as aligned:
            yield aligned


def _read(patch, x, y):
    """Read the original observed band at 10 m cell addresses, never its colour."""
    west, south, east, north = patch.bounds
    cols, rows = (x - west) // patch.cell, (north - y) // patch.cell
    left, top = int(cols.min()), int(rows.min())
    width, height = int(cols.max()) - left + 1, int(rows.max()) - top + 1

    def read(path):
        with _dataset(patch, path) as ds:
            if (ds.RasterXSize * patch.cell != east - west or ds.RasterYSize * patch.cell != north - south
                    or ds.GetSpatialRef().GetAuthorityCode(None) != "25830"
                    or ds.GetGeoTransform() != (west, patch.cell, 0, north, 0, -patch.cell)):
                raise ValueError("Tree evidence input is on another grid.")
            band = ds.GetRasterBand(1)
            if rows.ndim == 1 and height * width > 4_000_000:
                # A whole-region preview must not read a full ~350 MB raster.
                values = np.empty(len(rows), dtype=np.float32)
                strips = rows // 256
                for strip in np.unique(strips):
                    use = strips == strip
                    x0, y0 = int(cols[use].min()), int(rows[use].min())
                    dx, dy = int(cols[use].max()) - x0 + 1, int(rows[use].max()) - y0 + 1
                    raw = band.ReadAsArray(x0, y0, dx, dy)
                    values[use] = raw[rows[use] - y0, cols[use] - x0]
            else:
                raw = band.ReadAsArray(left, top, width, height)
                values = raw[rows - top, cols - left].astype(np.float32, copy=False)
            missing = band.GetNoDataValue()
            if missing is not None:
                values[values == missing] = np.nan
            values[~np.isfinite(values)] = np.nan
            return values

    first = read(patch.files[0])
    if isinstance(patch, TreeCoverMosaic):
        first[(first < 0) | (first > 100)] = np.nan  # 254 unclassified, 255 missing. Zero is observed.
        return first
    if len(patch.files) == 1:
        return first
    annual = np.stack([read(path) for path in patch.files[1:]])
    return np.where(np.isfinite(first), annual.std(axis=0), np.nan)


def read_window(sources, bounds, mask=None, *, cell=10):
    """Read aligned 10 m or 30 m cells, preferring published values."""
    west, south, east, north = map(int, bounds)
    if mask is None:
        if cell != 10:
            raise ValueError("Supply the study mask for the requested grid.")
        mask = read_mask(sources["geometry"], bounds)
    output = {}
    for key, patches in sources["inputs"].items():
        values = np.full(mask.shape, np.nan, np.float32)
        for patch in patches:
            w, s, e, n = patch.bounds
            left, top = max(w, west), min(n, north)
            right, bottom = min(e, east), max(s, south)
            if right <= left or top <= bottom:
                continue
            region = np.s_[(north-top)//cell:(north-bottom)//cell, (left-west)//cell:(right-west)//cell]
            use = mask[region] & ~np.isfinite(values[region])
            if use.any():
                x = np.arange(left, right, cell)
                y = np.arange(top, bottom, -cell)[:, None]
                np.copyto(values[region], _read(patch, x, y), where=use)
        output[key] = values
    return output


@lru_cache(maxsize=1)
def _packed_mask(root, edition):
    """Cache ~11 MB of approved 10 m cell membership, including boundary holes."""
    (west, south, east, north), geometry = footprint(root)
    blocks = (read_mask(geometry, (west, max(south, top - 5120), east, top))
              for top in range(int(north), int(south), -5120))
    return np.vstack([np.packbits(block, axis=1, bitorder="little") for block in blocks])


def sample_points(sources, points):
    """Sparse preview of exactly the input cells a full build would use."""
    west, south, east, north = map(int, sources["bounds"])
    x = np.floor(points[:, 0] / 10).astype(int) * 10
    y = np.ceil(points[:, 1] / 10).astype(int) * 10
    keep = (x >= west) & (x < east) & (y > south) & (y <= north)
    rows, cols = (north - y[keep]) // 10, (x[keep] - west) // 10
    if sources["scope"] == "original":
        keep[keep] = sources["mask"][rows // 3, cols // 3]
    else:
        mask = _packed_mask(*sources["maskKey"])
        keep[keep] = (mask[rows, cols // 8] >> (cols % 8)) & 1
    output = {}
    for key, patches in sources["inputs"].items():
        values = np.full(len(points), np.nan, np.float32)
        for patch in patches:
            w, s, e, n = patch.bounds
            use = keep & (x >= w) & (x < e) & (y > s) & (y <= n) & ~np.isfinite(values)
            if use.any():
                values[use] = _read(patch, x[use], y[use])
        output[key] = values
    return output
