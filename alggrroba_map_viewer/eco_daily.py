"""Daily PTI-grid means for the same spatial selection as the rainfall chart."""
from datetime import date
from pathlib import Path

import numpy as np
from osgeo import gdal

import eco_terrain
from analysis_progress import report
from archive import read_manifest
from eco_inspect import Samples, _compatible, _read_mask, _selection
from geodata import NODATA, make_raster
from ndvi_monthly import approved_grid
from weather_sources import read_subset


START = date(2008, 1, 1)
NO_DAILY = "No usable local daily PTI-grid files. Prepare rainfall in the analysis panel first."


def _local_years(root, bounds):
    """Use a single complete local subset per year, preferring the longest available."""
    weather = root / "sources/weather"
    candidates = {}
    for folder in (weather / "pti/netcdf", weather / "andarax/pti/netcdf"):
        for path in folder.glob("pr-????-01-01-????-??-??.nc"):
            try:
                first = date.fromisoformat(path.stem[3:13])
                last = date.fromisoformat(path.stem[14:])
                if (not START <= first <= last or first.year != last.year or last.year > date.today().year
                        or path.resolve() != path or not path.is_file() or not 0 < path.stat().st_size <= 32*1024**2):
                    continue
            except (OSError, ValueError):
                continue
            candidates.setdefault(first, []).append((last, path))
    west, south, east, north = bounds
    for i, first in enumerate(sorted(candidates)):
        report("Checking daily rainfall", i, len(candidates), "years")
        for last, path in sorted(candidates[first], key=lambda pair: pair[0], reverse=True):
            try:
                days, y, x, data = read_subset(path, "pr", first, last, 0)
            except (OSError, ValueError, RuntimeError, AttributeError):
                # Skip corrupt or incomplete files. A second cached subset may cover this year.
                continue
            if (not len(x) or not len(y) or len(days) != (last-first).days + 1
                    or data.shape != (len(days), len(y), len(x))
                    or not (x[0] <= west and x[-1] >= east and y[-1] <= south and y[0] >= north)
                    or not np.allclose(np.diff(x), .025) or not np.allclose(np.diff(y), -.025)):
                continue
            yield first, last, y, x, data
            break
    report("Checking daily rainfall", len(candidates), len(candidates), "years")


def _counts(grid, cells, point):
    """Count selected 30 m cells per displayed 240 m rainfall pixel."""
    mask = grid["mask"][4::8, 4::8]
    if not len(cells):
        return np.zeros(mask.shape, dtype=np.int64)
    (x, y, _, _), rows, cols = Samples(grid, cells, point).window(*mask.shape)
    pixels = (rows+y)*mask.shape[1] + cols+x
    counts = np.bincount(pixels, minlength=mask.size).reshape(mask.shape)
    counts[~mask] = 0
    return counts


def _weights(grid, y, x, counts):
    # Warp cell IDs once with precisely the projection and sampling used by
    # eco_rain. Reusing the indices avoids reprojecting thousands of daily maps.
    ids = np.arange(len(y)*len(x), dtype=np.int32).reshape(len(y), len(x))
    extent = (x[0]-.0125, y[-1]-.0125, x[-1]+.0125, y[0]+.0125)
    src = make_raster(extent, ids, 4326)
    with gdal.Warp("", src, format="MEM", dstSRS="EPSG:25830", outputBounds=grid["bounds"],
                   width=grid["width"]//8, height=grid["height"]//8, dstNodata=NODATA,
                   resampleAlg="near") as target:
        lookup = target.ReadAsArray()
    weights = {}
    for key, population in counts.items():
        valid = population > 0
        if (lookup[valid] < 0).any():
            raise ValueError("The daily rainfall grid does not cover the selection. Refresh PTI-grid rainfall.")
        indices, inverse = np.unique(lookup[valid], return_inverse=True)
        weights[key] = indices, np.bincount(inverse.ravel(), weights=population[valid])
    return weights


def _means(data, indices, weights):
    if not len(indices):
        return [None] * len(data)
    values = data.reshape(len(data), -1)[:, indices]
    # Keep a fixed footprint. Missing observations must never look like dry days.
    complete = (np.isfinite(values) & (values >= 0)).all(axis=1)
    means = (values[complete] * weights).sum(axis=1, dtype=np.float64) / weights.sum()
    result = np.full(len(data), None, dtype=object)
    result[complete] = means
    return result.tolist()


def daily_history(root, geometry=None, *, terrain=None, fire_id=None, compare=False):
    """Return one daily series per selected exposure. Missing dates have explicit nulls."""
    root = Path(root).resolve()
    base = read_manifest(root / "andarax.sqlite")
    grid = approved_grid(base)
    point = None
    if fire_id is not None:
        event = _compatible(root, "dynamics", base).get("fires", {}).get(fire_id)
        if not event:
            raise ValueError("Choose a wildfire with a prepared history.")
        cells, = _read_mask(root, grid, event)
    elif geometry is None:
        cells = np.flatnonzero(grid["mask"])
    else:
        cells, point = _selection(geometry, grid)
    if type(compare) is not bool:
        raise ValueError("Choose whether to compare north and south.")
    groups = {"selected": cells}
    if terrain is not None or compare:
        limits = eco_terrain.validate(terrain)
        masks = eco_terrain.subsets(eco_terrain.load(root, grid)[cells], limits, compare)
        groups = ({key: cells[masks[key]] for key in ("north", "south")} if compare
                  else {"selected": cells[masks["roi"]]})
    counts = {key: _counts(grid, ids, point) for key, ids in groups.items()}
    if not any(count.any() for count in counts.values()):
        raise ValueError("No mapped rainfall cells in this selection. Try another location or wider terrain limits.")

    series = {key: [] for key in counts}
    axes = end = None
    for first, last, y, x, data in _local_years(root, base["bounds"]):
        current = (tuple(y), tuple(x))
        if current != axes:
            weights = _weights(grid, y, x, counts)
            axes = current
        for key, history in series.items():
            history.extend([None] * ((first - START).days - len(history)))
            history.extend(_means(data, *weights[key]))
        end = last
    if end is None:
        raise ValueError(NO_DAILY)
    return {"start": str(START), "end": str(end), "series": series}
