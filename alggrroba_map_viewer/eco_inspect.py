"""Sample actual observation rasters at points, regions and saved fire footprints."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from osgeo import ogr

import eco_terrain as terrain_grid
from analysis_progress import report
from archive import PreparationBusy, preparation_lock, read_manifest, read_record, write_record
from eco_api import DATA, geometry as validated_geometry, product
from geodata import ANALYSIS_CRS, NODATA, cutline_mask, raster_bounds, transform_geometry
from ndvi_monthly import UNCALIBRATED, approved_grid
from ndvi_observations import open_local, signature
from ndvi_series import archive_name


SERIES = {"eco-rain": "rain", "eco-canopy": "canopy", "eco-height": "height"}
SUMMARY_FILE = DATA / "summaries.json"


def _selection(geometry, grid):
    source = validated_geometry(geometry)
    typ, coords = source["type"], source["coordinates"]
    if typ != "Point":
        polygons = coords if typ == "MultiPolygon" else [coords]
        rings = [ring for polygon in polygons for ring in polygon]
        if sum(map(len, rings)) > 25000 or any(len(ring) < 4 or ring[0] != ring[-1] for ring in rings):
            raise ValueError("Provide closed polygons with a maximum of 25,000 vertices.")
    shape = ogr.CreateGeometryFromJson(json.dumps(source))
    if shape is None or shape.IsEmpty() or not shape.IsValid():
        raise ValueError("Select a valid area without crossing edges.")
    shape = transform_geometry(shape, 4326, ANALYSIS_CRS)
    point = None
    if typ == "Point":
        lon, lat = shape.GetX(), shape.GetY()
        west, south, east, north = grid["bounds"]
        point = ((north - lat) / (north - south), (lon - west) / (east - west))
        row, col = int(point[0] * grid["height"]), int(point[1] * grid["width"])
        if not (0 <= point[0] < 1 and 0 <= point[1] < 1 and grid["mask"][row, col]):
            raise ValueError("Select a point inside the study area.")
        return np.array([row * grid["width"] + col]), point
    mask = cutline_mask(shape, grid["bounds"], grid["width"], grid["height"])
    cells = np.flatnonzero(mask & grid["mask"])
    if not len(cells):
        raise ValueError("Select an area that includes a 30 m cell centre inside the study region.")
    return cells, point


class Samples:
    """Clip to the monthly analysis grid. Preserve the native cell at a clicked point."""
    def __init__(self, grid, cells, point=None):
        self.grid = grid
        self.cells = cells
        self.point = point
        self.windows = {}

    def window(self, height, width):
        shape = height, width
        if shape in self.windows:
            return self.windows[shape]
        h, w = self.grid["height"], self.grid["width"]
        if self.point:
            iy, ix = self.point
            rows = np.array([int(iy * height)])
            cols = np.array([int(ix * width)])
        else:
            rows, cols = np.divmod(self.cells, w)
            if height > h:
                # A 30 m polygon cell contributes all nine native 10 m values.
                scale = height // h
                if height != h * scale or width != w * scale or scale > 3:
                    raise ValueError("The fine analysis grid is not aligned with the study area.")
                rows = (rows.astype(np.int32)[:, None] * scale + np.repeat(np.arange(scale, dtype=np.int32), scale)).ravel()
                cols = (cols.astype(np.int32)[:, None] * scale + np.tile(np.arange(scale, dtype=np.int32), scale)).ravel()
            elif height != h or width != w:
                # Coarser rainfall cells contribute in proportion to the selected area.
                rows = ((rows + .5) * height / h).astype(int)
                cols = ((cols + .5) * width / w).astype(int)
        x, y = int(cols.min()), int(rows.min())
        result = ((x, y, int(cols.max()) - x + 1, int(rows.max()) - y + 1), rows - y, cols - x)
        self.windows[shape] = result
        return result


def _mean(values):
    good = np.isfinite(values)
    return round(float(np.mean(values[good], dtype=np.float64)), 5) if good.any() else None


def _ndvi_rows(bands, *, measured=False):
    ndvi, evidence, flags = bands
    valid = (ndvi >= -1) & (ndvi <= 1) & (flags >= 0) & ((flags.astype(np.int32) & UNCALIBRATED) == 0)
    observed = valid & (evidence == 1)
    if measured:
        return np.where(observed, ndvi, np.nan)
    return {"ndvi": _mean(ndvi[observed]), "includingEstimates": _mean(ndvi[valid & np.isin(evidence, [1, 2, 3])]),
            "coverage": round(100 * float(observed.mean()), 2)}


def _sample_frame(root, grid, samples, layer_id, frame):
    with open_local(root, frame["values"]) as ds:
        if (ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                or not np.allclose(raster_bounds(ds), grid["bounds"], atol=.001, rtol=0)):
            raise ValueError("The selected maps use different study grids. Rebuild the affected analysis.")
        native_shape = (ds.RasterYSize, ds.RasterXSize)
        windows = {key: sel.window(*native_shape) for key, sel in samples.items()}
        # Read a common window once for all directions, including paired references.
        left = min(w[0] for w, _, _ in windows.values())
        top = min(w[1] for w, _, _ in windows.values())
        right = max(w[0]+w[2] for w, _, _ in windows.values())
        bottom = max(w[1]+w[3] for w, _, _ in windows.values())
        region = (left, top, right-left, bottom-top)
        first = ds.GetRasterBand(1)
        nodata = first.GetNoDataValue()
        monthly = layer_id == "ndvi-monthly-fused"
        data = ds.ReadAsArray(*region, band_list=[1, 2, 6]) if monthly else first.ReadAsArray(*region)
        result = {}
        for key, (window, rows, cols) in windows.items():
            if window[0] != left:
                cols = cols + (window[0]-left)
            if window[1] != top:
                rows = rows + (window[1]-top)
            if monthly:
                result[key] = _ndvi_rows(data[:, rows, cols], measured=key == "pairs")
            else:
                subset = data[rows, cols]
                if nodata is not None:
                    subset = subset[subset != nodata]
                result[key] = _mean(subset[subset != NODATA])
        return layer_id, frame["captured"][:7], result


def _compatible(root, key, monthly):
    data = product(root, key)
    return data if data.get("boundary") == monthly["boundary"] else {}


def _read_mask(root, grid, event, fields=("burned",)):
    file = (root / event["masks"]).resolve()
    if not file.is_relative_to(root / DATA) or file.suffix != ".npz":
        raise ValueError("Invalid cached wildfire mask path.")
    with np.load(file, allow_pickle=False) as archive:
        arrays = [archive[k] for k in fields]
    mask = grid["mask"].ravel()
    for ids in arrays:
        if (ids.ndim != 1 or ids.dtype.kind not in "ui" or np.any((ids < 0) | (ids >= mask.size))
                or not mask[ids].all()):
            raise ValueError("Invalid cached wildfire coordinates.")
    return arrays


def _fire_samples(root, grid, dynamics):
    result = {}
    for key, event in dynamics["fires"].items():
        indices, = _read_mask(root, grid, event)
        if len(indices):
            result[key] = Samples(grid, indices)
    return result


def _fire_cells(root, grid, dynamics, fire_id):
    event = dynamics.get("fires", {}).get(fire_id)
    if not event:
        raise ValueError("Choose a wildfire with a prepared history.")
    cells, matched, controls = _read_mask(root, grid, event, ("burned", "matched", "control"))
    if len(controls) != len(matched) or not np.isin(matched, cells).all():
        raise ValueError("The cached fire references are inconsistent. Rebuild fire histories.")
    if not len(matched):
        # Apply the same repeat-burn exclusion as the unfiltered recovery model.
        counts = np.zeros(grid["mask"].size, np.uint16)
        for sample in _fire_samples(root, grid, dynamics).values():
            counts[sample.cells] += 1
        matched = cells[counts[cells] == 1]
    return event, cells, matched, controls


def _fire_history(study, event, pairs, selected, matched, controls):
    from eco_dynamics import recover
    # A reference follows its original burned pixel. Never rematch after looking at the response.
    use = np.isin(matched, selected)
    reference = controls[use] if len(controls) else controls
    notes = [note for note in event["notes"] if not ("repeat-burn" in note or "under 70%" in note)]
    study.update(start=event["start"], name=event["name"], pilot=event["pilot"], notes=notes,
                 matchedCells=len(reference), controlCells=len(np.unique(reference)), recoveredYear=None)
    if len(controls):
        notes.append("The terrain filter selects burned cells and keeps their original reference pairs.")
        if len(reference) < len(selected) * .7:
            notes.append("Matched cells cover under 70% of the selection. Interpret results for that subset only.")
    elif len(selected) > use.sum():
        notes.append(f"{len(selected) - use.sum():,} repeat-burn cells excluded from recovery.")
    if not len(selected):
        return
    ignition = event["start"][:7]
    keys = sorted(pairs)
    if use.any():
        indices = np.flatnonzero(use)
        actual = np.stack([pairs[d][indices] for d in keys])
        refs = np.stack([pairs[d][len(matched)+indices] for d in keys]) if len(controls) else None
        estimates, study["recoveredYear"] = recover(actual, refs, keys, ignition, None)
        monthly = {d: {**v, "matchedNDVI": _mean(actual[i])} for i, (d, v) in enumerate(zip(keys, estimates))}
    else:
        monthly = {}
        notes.append("No eligible cells for recovery in this selection.")
    for row in study["series"]:
        row.update(monthly.get(row["date"], {}))
        if row["date"] == ignition:
            row.update(ndvi=None, includingEstimates=None, matchedNDVI=None)


def _records(root, grid, sources, samples, pair_cells, fire_id):
    series, years = {k: {} for k in samples}, {k: {} for k in samples}
    pairs = {}
    monthly_samples = dict(samples)
    if len(pair_cells):
        monthly_samples["pairs"] = Samples(grid, pair_cells)
    tasks = []
    for manifest in sources.values():
        for layer in manifest.get("layers", []):
            key = layer["id"]
            if key in ("eco-controls", "eco-rain-anomaly", "eco-hatch"):
                continue
            for frame in layer["frames"]:
                if frame.get("values") and (not frame.get("fireId") or frame["fireId"] == fire_id):
                    tasks.append((key, frame))

    def read(entry):
        selected = monthly_samples if entry[0] == "ndvi-monthly-fused" else samples
        return _sample_frame(root, grid, selected, *entry)

    # Build index arrays once before sharing them with concurrent raster readers.
    h, w = grid["height"], grid["width"]
    for sel in samples.values():
        for shape in ((h, w), (3*h, 3*w), (h//8, w//8)):
            if min(shape):
                sel.window(*shape)
    if "pairs" in monthly_samples:
        monthly_samples["pairs"].window(h, w)
    report("Reading local observations", 0, len(tasks), "maps")
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, (key, date, results) in enumerate(pool.map(read, tasks), 1):
            report("Reading local observations", i, len(tasks), "maps")
            if "pairs" in results:
                pairs[date] = results.pop("pairs")
            for name, value in results.items():
                if key in SERIES or key == "ndvi-monthly-fused":
                    row = series[name].setdefault(date, {"date": date, "ndvi": None, "coverage": 0, "rain": None,
                                                         "canopy": None, "height": None})
                    if key == "ndvi-monthly-fused":
                        row.update(value)
                    else:
                        row[SERIES[key]] = value
                if key not in ("eco-rain", "ndvi-monthly-fused") and value is not None:
                    years[name].setdefault(int(date[:4]), {})[key] = value
    return series, years, pairs


def inspect(root, geometry=None, *, terrain=None, fire_id=None, compare=False):
    """Inspect one saved site, mapped fire or the entire region, optionally split by exposure."""
    report("Locating observations in the study area")
    root = Path(root).resolve()
    monthly = read_manifest(root / archive_name("monthly"))
    grid = approved_grid(monthly)
    sources = {"monthly": monthly}
    sources.update((key, _compatible(root, key, monthly)) for key in ("dynamics", "rain", "structure", "trees"))
    # Only calendar-based rainfall values belong in a dated history. A custom trend or
    # period comparison can change independently and should not invalidate the monthly scan.
    if sources["rain"]:
        rainfall = [l for l in sources["rain"]["layers"] if l["id"] in {
            "eco-rain", "eco-rain-annual", "eco-rain-hydro", "eco-rain-winter",
            "eco-rain-spring", "eco-rain-summer", "eco-rain-autumn"}]
        stamps = [(layer["id"], [(f["captured"], f.get("asset")) for f in layer["frames"]]) for layer in rainfall]
        sources["rain"] = {"layers": rainfall, "revision": signature(stamps)}
    event = point = None
    matched = controls = np.empty(0, dtype=np.int32)
    if fire_id is not None:
        if not isinstance(fire_id, str) or not fire_id:
            raise ValueError("Choose a mapped fire.")
        dynamics = sources["dynamics"]
        if dynamics.get("sourceRevision") != monthly["revision"]:
            raise ValueError("Update vegetation dynamics and fire histories for the current monthly observations.")
        event, cells, matched, controls = _fire_cells(root, grid, dynamics, fire_id)
    elif geometry is None:
        cells = np.flatnonzero(grid["mask"])
    else:
        cells, point = _selection(geometry, grid)
    if type(compare) is not bool:
        raise ValueError("Choose whether to compare north and south.")
    limits = terrain_grid.validate(terrain)
    if compare:
        limits["directions"] = list(range(9))
    terrain_revision = None
    meta = None
    triples = None
    if terrain is not None or compare or (root / terrain_grid.META).is_file():
        meta = terrain_grid.prepare(root)
        terrain_revision = meta["revision"]
        triples = terrain_grid.load(root, grid, meta)[cells]
    filtering = terrain is not None or compare
    masks = (terrain_grid.subsets(triples, limits, compare) if filtering
             else {"roi": np.ones(len(cells), dtype=bool)})
    # Keep one full-region cache and sixteen bounded slots for saved sites and filtered scans.
    cacheable = len(cells) >= 5000
    if cacheable:
        revision = [v.get("revision") for v in sources.values()]
        partial = bool(filtering and meta and meta["cells"] < meta["totalCells"])

        def cached(settings):
            key = signature(["terrain-inspect-v1", revision, terrain_revision, geometry, fire_id, settings, partial])
            whole = geometry is None and fire_id is None and settings == terrain_grid.DEFAULTS
            slot = "region" if whole else key[:1]
            path = root / DATA / f"inspection-{slot}.json"
            previous = read_record(path)
            return key, path, previous.get("study", {}) if previous.get("key") == key else {}

        key, cache, study = cached(limits)
        if study and (not compare or "comparison" in study):
            if not compare:
                study.pop("comparison", None)
            return study
        # The comparison also answers a north-only or south-only request for the same elevation and slope.
        direction = {(0, 1, 7): "north", (3, 4, 5): "south"}.get(tuple(limits["directions"]))
        if direction:
            _, _, parent = cached({**limits, "directions": list(range(9))})
            if direction in parent.get("comparison", {}):
                return parent["comparison"][direction]
    samples = {k: Samples(grid, cells[keep], point) for k, keep in masks.items() if keep.any()}
    series, years, pairs = {}, {}, {}
    if samples:
        series, years, pairs = _records(root, grid, sources, samples, np.concatenate((matched, controls)), fire_id)
    studies = {}
    for name, keep in masks.items():
        rows, annual = series.get(name, {}), years.get(name, {})
        study = {"cells": int(keep.sum()), "totalCells": len(cells),
                 "series": [rows[d] for d in sorted(rows)],
                 "years": [{"year": y, "values": annual[y]} for y in sorted(annual)],
                 "terrain": terrain_grid.summary(triples[keep]) if triples is not None else None}
        if event:
            _fire_history(study, event, pairs, cells[keep], matched, controls)
        studies[name] = study
    result = studies.pop("roi")
    if compare:
        result["comparison"] = studies
    if cacheable:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            with preparation_lock(cache):
                write_record(cache, {"key": key, "study": result})
        except (OSError, PreparationBusy):
            pass
    return result


def summarize(root, progress):
    root = Path(root).resolve()
    dynamics = product(root, "dynamics")
    if not dynamics:
        return {}
    grid = approved_grid(dynamics)
    products = {k: _compatible(root, k, dynamics) for k in ("structure", "rain")}
    revisions = {"dynamics": dynamics["revision"], **{k: p.get("revision") for k, p in products.items()}}
    path = root / SUMMARY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with preparation_lock(path):
        previous = read_record(path)
        if previous.get("revisions") == revisions:
            return previous
        samples = _fire_samples(root, grid, dynamics)
        fires = {key: {} for key in samples}
        tasks = [(layer["id"], f) for m in products.values() for layer in m.get("layers", [])
                 if layer["id"] in SERIES for f in layer["frames"]]
        for i, (layer_id, frame) in enumerate(tasks, 1):
            _, date, results = _sample_frame(root, grid, samples, layer_id, frame)
            for key, value in results.items():
                if value is not None:
                    fires[key].setdefault(date, {})[SERIES[layer_id]] = value
            if i == 1 or i % 12 == 0 or i == len(tasks):
                progress(stage="Summarizing rainfall and tree surveys", done=i, total=len(tasks), detail=date)
        report = {"revisions": revisions, "fires": fires}
        write_record(path, report)
        return report
