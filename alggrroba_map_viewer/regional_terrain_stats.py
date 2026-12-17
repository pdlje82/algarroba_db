"""Use the 30 m terrain selection as weights, keeping rain at its original resolution."""
from contextlib import closing
import json
import zlib

import numpy as np
from osgeo import ogr
from pyproj import Transformer
from shapely import from_wkb, to_wkb

from archive import readonly
from analysis_progress import report
from eco_terrain import subsets, summary
from geodata import ANALYSIS_CRS, transform_geometry
from regional import grid_for
from regional_base_weather import mainland_towns
import regional_rain
import regional_terrain
from study_boundaries import project


def _grids(root, ids, geometry):
    selection = None
    if geometry is not None:
        obj = ogr.CreateGeometryFromJson(json.dumps(geometry))
        if not obj or obj.IsEmpty() or not obj.IsValid():
            raise ValueError("Choose a valid point or region.")
        selection = from_wkb(bytes(transform_geometry(obj, 4326, ANALYSIS_CRS).ExportToWkb()))
    # Share the weather archive's mainland cutline. In particular, Almería's
    # offshore island must not enlarge the terrain grid or its denominator.
    for code, town in mainland_towns(root, ids).items():
        shape = project(town.__geo_interface__)
        if selection is not None:
            shape = shape.intersection(selection)
        if shape.is_empty:
            continue
        if selection is not None and selection.geom_type == "Point":
            # Use the same half-open cell as the point sampler, even on a grid line.
            west = int(shape.x // 30) * 30
            north = -int(-shape.y // 30) * 30
            yield code, dict(width=1, height=1, bounds=(west, north-30, west+30, north),
                             mask=np.ones((1, 1), dtype=bool))
            return
        if shape.area > 0:
            yield code, grid_for({"utm": shape.bounds, "cutline": ogr.CreateGeometryFromWkb(to_wkb(shape))}, 30)


def _indices(transformer, grid, rows, cols, rain):
    west, _, _, north = grid["bounds"]
    easting, northing = west + 30 * (cols + .5), north - 30 * (rows + .5)
    if rows.size == 1:
        lon, lat = np.asarray(transformer.transform(easting.item(), northing.item())).reshape(2, 1)
    else:
        lon, lat = transformer.transform(easting, northing)
    x = np.floor((lon - rain["west"]) / rain["step"]).astype(int)
    y = np.floor((rain["north"] - lat) / rain["step"]).astype(int)
    valid = (x >= 0) & (x < rain["width"]) & (y >= 0) & (y < rain["height"])
    return np.where(valid, x + rain["width"] * y, -1)


def _read(root, cadence, weights, output):
    """Only supported cells contribute. A missing day on supported land stays missing."""
    with closing(readonly(root / regional_rain.ARCHIVE)) as db:
        support = np.frombuffer(db.execute("SELECT mask FROM support").fetchone()[0], dtype=bool)
        groups = {}
        for key, counts in weights.items():
            active = support & (counts > 0)
            n = int(counts[active].sum())
            output[key]["rainCoverage"] = round(100 * n / max(1, output[key]["cells"]), 3)
            groups[key] = (np.flatnonzero(active), counts[active] / max(1, n))
        total, = db.execute("SELECT count(*) FROM frames WHERE cadence=?", (cadence,)).fetchone()
        rows = db.execute("SELECT day, amounts FROM frames WHERE cadence=? ORDER BY day", (cadence,))
        for i, (day, encoded) in enumerate(rows):
            if i % 64 == 0:
                report("Reading rainfall by terrain", i, total, "days" if cadence == "daily" else "months")
            values = np.frombuffer(zlib.decompress(encoded), dtype="<f4")
            for key, (cells, fraction) in groups.items():
                value = np.dot(values[cells], fraction) if len(cells) else np.nan
                valid = bool(np.isfinite(value))
                output[key]["series"].append(dict(date=day, rain=round(float(value), 6) if valid else None,
                                                  rainCoverage=output[key]["rainCoverage"] if valid else 0))


def climate(root, ids, geometry, limits, compare, daily):
    """Independent of satellite availability. Cover each selected 30 m centre only once."""
    if not regional_terrain.current(root):
        raise ValueError("Prepare regional terrain to compare slopes across municipalities.")
    names = ("roi", "north", "south") if compare else ("roi",)
    rain = regional_rain.status(root)
    missing = sorted(set(ids) - set(rain["ids"]))
    if daily and missing:
        raise ValueError("Prepare rainfall for the chosen municipalities before viewing dry spells.")
    transformer = Transformer.from_crs(ANALYSIS_CRS, 4326, always_xy=True)
    terrain = {name: [] for name in names}
    weights = {}
    if not missing:
        count = rain["grid"]["width"] * rain["grid"]["height"]
        weights = {name: np.zeros(count, dtype=np.int64) for name in names}
    total = 0
    individual = {}
    report("Selecting terrain")
    for i, (code, grid) in enumerate(_grids(root, ids, geometry)):
        if geometry is None:
            report("Selecting terrain", i, len(ids), "municipalities")
        rows, cols = np.nonzero(grid["mask"])
        if not rows.size:
            continue
        total += len(rows)
        samples = regional_terrain.sample(root, grid)[rows, cols]
        if weights:
            if geometry and geometry["type"] == "Point":
                # The terrain cell decides eligibility. Its centre may lie
                # across a rainfall boundary from the actual probe.
                version = regional_rain._version(root / regional_rain.ARCHIVE)
                point = regional_rain._point_index(version, ids, *geometry["coordinates"])
                indices = np.full(rows.shape, -1 if point is None else point, dtype=int)
            else:
                indices = _indices(transformer, grid, rows, cols, rain["grid"])
        for name, mask in subsets(samples, limits, compare).items():
            terrain[name].append(samples[mask])
            if weights:
                counts = np.bincount(indices[mask & (indices >= 0)], minlength=count)
                weights[name] += counts
                if not daily and geometry is None:
                    weights[name, code] = counts
                    individual[name, code] = {"series": [], "cells": int(mask.sum())}
    if not total:
        raise ValueError("Select an area that includes a 30 m cell centre within the active municipalities.")
    output = {}
    for name in names:
        details = summary(np.concatenate(terrain.pop(name)))
        output[name] = dict(series=[], terrain=details, totalCells=total, cells=details["cells"],
                            municipalities={}, missing=[], rainCoverage=0, rainMissing=missing)
    if weights:
        _read(root, "daily" if daily else "monthly", weights, {**output, **individual})
        for (name, code), data in individual.items():
            output[name]["municipalities"][code] = data["series"]
    result = output.pop("roi")
    if daily:
        groups = output if compare else {"selected": result}
        return dict(start=rain["start"], end=rain["end"], rainCoverage=result["rainCoverage"],
                    series={key: [row["rain"] for row in group["series"]] for key, group in groups.items()})
    if compare:
        result["comparison"] = output
    result["notes"] = (["Nearby slopes can share one native rainfall cell. Averages weight rainfall by the "
                        "number of selected 30 m cell centres in each climate cell."] if weights else
                       ["Prepare regional rainfall to view climate histories for this terrain."])
    return result
