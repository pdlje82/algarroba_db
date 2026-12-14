"""Study-grid terrain filters from the local IGN MDT05 elevation tiles."""
import math
from pathlib import Path

import numpy as np
from osgeo import gdal, osr

from archive import preparation_lock, read_record, write_record
from eco_api import DATA
from geodata import ANALYSIS_CRS, NODATA, crs
from ndvi_monthly import approved_grid
from ndvi_observations import signature
from terrain import area


META = DATA / "terrain.json"
BINARY = DATA / "terrain.bin"
MISSING = 65535
METHOD = "mdt05-30m-gradient-v1"
DEFAULTS = {"directions": list(range(9)), "minSlope": 0, "maxSlope": 90, "minElevation": 0, "maxElevation": 4000}


def validate(options):
    if options is None:
        options = {}
    if not isinstance(options, dict) or set(options) - DEFAULTS.keys():
        raise ValueError("Provide a terrain filter with directions, slope and elevation ranges.")
    limits = {**DEFAULTS, **options}
    directions = limits["directions"]
    if (not isinstance(directions, list) or len(directions) > 9
            or any(type(n) is not int or n not in range(9) for n in directions)):
        raise ValueError("Choose compass directions 0 through 7 or flat terrain (8).")
    for field in ("Slope", "Elevation"):
        low, high = limits["min"+field], limits["max"+field]
        if (any(type(n) not in (int, float) or not math.isfinite(n) for n in (low, high))
                or not 0 <= low <= high <= DEFAULTS["max"+field]):
            raise ValueError(f"Check the {field.lower()} range.")
    return {**limits, "directions": sorted(set(directions))}


def derive(heights, mask):
    """Derive downslope bearing clockwise from grid north using 30 m centred differences."""
    # The border is one cell wider than the study grid so artificial edges do not affect slopes.
    z = np.asarray(heights, dtype=np.float32)
    if z.shape != (mask.shape[0] + 2, mask.shape[1] + 2):
        raise ValueError("The terrain grid requires one cell of padding.")
    z = np.where((z >= 0) & (z <= 4000), z, np.nan)
    south = (z[2:, 1:-1] - z[:-2, 1:-1]) / 60
    east = (z[1:-1, 2:] - z[1:-1, :-2]) / 60
    centres = z[1:-1, 1:-1]
    slope = np.degrees(np.arctan(np.hypot(south, east)))
    aspect = np.degrees(np.arctan2(-east, south))
    ok = mask & np.isfinite(centres) & np.isfinite(slope)
    result = np.full((*mask.shape, 3), MISSING, dtype="<u2")
    result[ok, 0] = np.rint(centres[ok])
    result[ok, 1] = np.rint(slope[ok] * 10)
    result[ok, 2] = np.rint(aspect[ok] * 10) % 3600
    return result


def _elevation(paths, grid):
    west, south, east, north = grid["bounds"]
    with gdal.BuildVRT("", [str(p) for p in paths], srcNodata=NODATA, VRTNodata=NODATA) as tiles:
        with gdal.Warp("", tiles, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}",
                       outputBounds=(west-30, south-30, east+30, north+30),
                       width=grid["width"]+2, height=grid["height"]+2, outputType=gdal.GDT_Float32,
                       resampleAlg="average", dstNodata=NODATA) as raster:
            return raster.ReadAsArray()


def prepare(root, *, study=None, product=DATA):
    """Publish little-endian triples of elevation in metres and slope/aspect in tenths of degrees."""
    root = Path(root).resolve()
    boundary, folder = study or area(root)
    paths = sorted((folder / "heights").glob("5-*.tif"))
    if not paths:
        raise ValueError("Prepare local 5 m terrain for this area before filtering by slope or elevation.")
    revision = signature([METHOD, boundary, [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in paths]])
    destination = root / product / BINARY.name
    previous = read_record(root / product / META.name)
    if (previous.get("revision") == revision and destination.is_file()
            and destination.stat().st_size == previous.get("bytes")):
        return previous
    destination.parent.mkdir(parents=True, exist_ok=True)
    with preparation_lock(destination):
        grid = approved_grid({"boundary": boundary})
        elevations = _elevation(paths, grid)
        # Work in horizontal strips to bound intermediates for the 72-town
        # surface, keeping one row of elevation padding on either side.
        data = np.empty((*grid["mask"].shape, 3), dtype="<u2")
        for row in range(0, grid["height"], 512):
            data[row:row+512] = derive(elevations[row:row+514], grid["mask"][row:row+512])
        del elevations
        valid = data[:, :, 0] != MISSING
        if not valid.any():
            raise ValueError("No complete terrain cells found. Finish preparing the 5 m terrain tiles.")
        w, s, e, n = grid["bounds"]
        convert = osr.CoordinateTransformation(crs(ANALYSIS_CRS), crs(4326))
        corners = [list(convert.TransformPoint(x, y)[:2]) for x, y in ((w, n), (e, n), (e, s), (w, s))]
        meta = {"revision": revision, "corners": corners, "width": grid["width"], "height": grid["height"],
                "bounds": list(grid["bounds"]), "epsg": ANALYSIS_CRS, "resolution": 30,
                "cells": int(valid.sum()), "totalCells": int(grid["mask"].sum()),
                "source": "IGN MDT05", "bytes": data.nbytes, "missing": MISSING}
        temp = destination.with_suffix(".part")
        data.tofile(temp)
        temp.replace(destination)
        write_record(root / product / META.name, meta)
        return meta


def load(root, grid, meta=None):
    meta = meta or prepare(root)
    if (meta["width"] != grid["width"] or meta["height"] != grid["height"]
            or not np.allclose(meta["bounds"], grid["bounds"], rtol=0, atol=.001)):
        raise ValueError("Terrain and monthly observations use different study grids.")
    return np.fromfile(root / BINARY, dtype="<u2").reshape(-1, 3)


def sectors(triples):
    """North is sector 0, east 2, south 4 and west 6. Below 5 degrees counts as flat."""
    direction = ((triples[..., 2] + 225) // 450) % 8
    return np.where(triples[..., 0] == MISSING, -1, np.where(triples[..., 1] < 50, 8, direction)).astype(np.int8)


def subsets(triples, options, compare=False):
    limits = validate(options)
    elevation, slope = triples[..., 0], triples[..., 1]
    keep = ((elevation >= limits["minElevation"]) & (elevation <= limits["maxElevation"])
            & (slope >= limits["minSlope"] * 10) & (slope <= limits["maxSlope"] * 10))
    direction = sectors(triples)
    result = {"roi": keep & np.isin(direction, limits["directions"])}
    if compare:
        result.update(roi=keep, north=keep & np.isin(direction, [7, 0, 1]), south=keep & np.isin(direction, [3, 4, 5]))
    return result


def summary(triples):
    valid = triples[triples[:, 0] != MISSING]
    result = {"cells": len(valid), "elevation": None, "slope": None, "aspect": None}
    if not len(valid):
        return result
    result.update(elevation=round(float(valid[:, 0].mean()), 1), slope=round(float(valid[:, 1].mean()) / 10, 1))
    angles = np.radians(valid[valid[:, 1] >= 50, 2] / 10)
    if len(angles):
        east, north = np.sin(angles).mean(), np.cos(angles).mean()
        if math.hypot(east, north) > .001:
            result["aspect"] = round(math.degrees(math.atan2(east, north)), 1) % 360
    return result
