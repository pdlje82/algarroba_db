"""Read native daily PTI cells and their spatial weights for local wet-spell analysis."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import zlib

import numpy as np
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import unary_union

from archive import read_manifest, readonly
from eco_inspect import _compatible, _read_mask, _selection
from eco_terrain import subsets, validate
from analysis_progress import report
from geodata import ANALYSIS_CRS
from ndvi_monthly import approved_grid
from rain_events import event_rows
import regional_rain
from regional_rain_build import _weights
import regional_terrain
from regional_terrain_stats import _grids, _indices


def _overlap(db, grid, ids, geometry):
    """Measure each native cell's intersection with the requested municipal land."""
    shapes = {code: shape(json.loads(raw)) for code, raw in db.execute("SELECT id, polygons FROM geography")
              if code in ids}
    if set(shapes) != set(ids):
        raise ValueError("Prepare rainfall for all selected municipalities.")
    if geometry is not None:
        roi = shape(geometry)
        if roi.geom_type not in ("Polygon", "MultiPolygon") or roi.is_empty or not roi.is_valid:
            raise ValueError("Select a valid region or wildfire perimeter.")
        roi = roi.intersection(unary_union([item for item in shapes.values() if item.intersects(roi)]))
        if not roi.area:
            raise ValueError("The chosen region does not intersect the active municipalities.")
        shapes = {"selected": roi}
    x = grid["west"] + (np.arange(grid["width"]) + .5) * grid["step"]
    y = grid["north"] - (np.arange(grid["height"]) + .5) * grid["step"]
    weights = sum(_weights(shapes, y, x).values())
    # Coincident cell edges can leave sub-millimetre projection slivers.
    # A missing observation there must not veto an entire neighbour's season.
    weights[weights < 1e-5] = 0  # square metres
    return weights


def _original_grid(root, body):
    """Use exactly the original 30 m study mask, including its prepared fire footprints."""
    base = read_manifest(root / "andarax.sqlite")
    grid = approved_grid(base)
    if "fireId" in body:
        event = _compatible(root, "dynamics", base).get("fires", {}).get(body["fireId"])
        if not event:
            raise ValueError("Choose a wildfire with a prepared history.")
        cells, = _read_mask(root, grid, event)
    elif body.get("geometry"):
        cells, _ = _selection(body["geometry"], grid)
    elif body.get("whole") is True:
        return grid
    else:
        raise ValueError("Select an area for rainfall events.")
    grid["mask"] = np.zeros_like(grid["mask"])
    grid["mask"].flat[cells] = True
    return grid


def _populations(root, body, rain, point):
    """Count selected 30 m centres per native cell for terrain or original-grid requests."""
    compare = body.get("compare", False)
    filtered = compare or body.get("terrain") is not None
    if filtered and not regional_terrain.current(root):
        raise ValueError("Prepare regional terrain to filter rainfall events by slope or elevation.")
    limits = validate(body.get("terrain"))
    names = ("north", "south") if compare else ("selected",)
    count = rain["width"] * rain["height"]
    weights = {name: np.zeros(count, dtype=np.int64) for name in names}
    totals = dict.fromkeys(names, 0)
    transformer = Transformer.from_crs(ANALYSIS_CRS, 4326, always_xy=True)
    if "municipalities" in body:
        grids = (grid for _, grid in _grids(root, body["municipalities"], body.get("geometry")))
    else:
        grids = [_original_grid(root, body)]
    report("Selecting terrain for rainfall events")
    for i, grid in enumerate(grids):
        if "municipalities" in body and not body.get("geometry"):
            report("Selecting terrain for rainfall events", i, len(body["municipalities"]), "municipalities")
        rows, cols = np.nonzero(grid["mask"])
        if not rows.size:
            continue
        indices = (_indices(transformer, grid, rows, cols, rain) if point is None
                   else np.full(rows.shape, point, dtype=int))
        if filtered:
            masks = subsets(regional_terrain.sample(root, grid)[rows, cols], limits, compare)
        for key in names:
            selected = indices[masks["roi" if key == "selected" else key]] if filtered else indices
            weights[key] += np.bincount(selected[selected >= 0], minlength=count)
            totals[key] += selected.size
    return {key: (weights[key], totals[key]) for key in names}


def _groups(root, body, db, version, meta):
    ids = body.get("municipalities")
    if ids is not None and (not ids or not set(ids).issubset(meta["ids"])):
        raise ValueError("Prepare rainfall for all selected municipalities.")
    grid = meta["grid"]
    geometry = body.get("geometry")
    point = None
    if geometry and geometry["type"] == "Point":
        point = regional_rain._point_index(version, ids or meta["ids"], *geometry["coordinates"])
        if point is None:
            raise ValueError("Choose a point in the study area with prepared rainfall.")
    if ids is None or body.get("compare") or body.get("terrain") is not None:
        return _populations(root, body, grid, point)
    if point is not None:
        weights = np.zeros(grid["width"] * grid["height"])
        weights[point] = 1
    else:
        weights = _overlap(db, grid, ids, geometry)
    return {"selected": (weights, weights.sum())}


def _read(db, start, end, size, cells, months):
    """Preserve calendar offsets. Missing samples and absent dates remain unknown."""
    data = np.full(((end - start).days + 1, len(cells)), np.nan, np.float32)
    wanted = {f"{month:02d}" for month in months}
    for i, (day, encoded) in enumerate(db.execute("SELECT day, amounts FROM frames WHERE cadence='daily' ORDER BY day")):
        if i % 128 == 0:
            report("Checking daily rainfall", i, len(data), "dates")
        if day[5:7] not in wanted:
            continue
        index = (date.fromisoformat(day) - start).days
        values = np.frombuffer(zlib.decompress(encoded), dtype="<f4")
        if not 0 <= index < len(data) or values.size != size:
            raise ValueError("Check the daily PTI-grid archive. A frame has an unexpected date or size.")
        data[index] = values[cells]
    return data


def analyze(root, body):
    """Report one event history for a location, or two histories for opposite exposures."""
    root = Path(root).resolve()
    path = root / regional_rain.ARCHIVE
    if not path.is_file():
        raise ValueError("Prepare regional daily rainfall before viewing rainfall events.")
    version = regional_rain._version(path)
    meta = regional_rain._metadata(version)
    if "daily" not in meta["periods"]:
        raise ValueError("Prepare regional daily rainfall before viewing rainfall events.")
    start, end = date.fromisoformat(meta["start"]), date.fromisoformat(meta["end"])
    settings = body["settings"]
    series = {}
    with closing(readonly(path)) as db:
        support = np.frombuffer(db.execute("SELECT mask FROM support").fetchone()[0], dtype=bool)
        groups = _groups(root, body, db, version, meta)
        # Read both exposures together. Each group only counts positive weights,
        # so a missing reading exclusive to one slope cannot invalidate the other.
        cells = np.flatnonzero(support & np.logical_or.reduce([w > 0 for w, _ in groups.values()]))
        if not len(cells):
            raise ValueError("No supported rainfall cells in this selection. Try another location or wider terrain limits.")
        daily = _read(db, start, end, len(support), cells, settings["months"])
    report("Counting wet spells")
    for name, (weights, total) in groups.items():
        selected = weights[cells]
        count = int(np.count_nonzero(selected))
        coverage = float(100 * selected.sum() / total) if count else 0
        rows = event_rows(start, daily, selected, **settings) if count else []
        series[name] = dict(rows=rows, coverage=round(coverage, 3), cells=count)
    return dict(start=str(start), end=str(end), series=series)
