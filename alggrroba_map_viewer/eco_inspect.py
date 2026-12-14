"""Sample actual observation rasters at points, regions and saved fire footprints."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from osgeo import ogr

from archive import preparation_lock, read_manifest, read_record, write_record
from eco_api import DATA, geometry as validated_geometry, product
from geodata import ANALYSIS_CRS, NODATA, cutline_mask, raster_bounds, transform_geometry
from ndvi_monthly import UNCALIBRATED, approved_grid
from ndvi_observations import open_local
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


def _ndvi_rows(bands):
    ndvi, evidence, flags = bands
    valid = (ndvi >= -1) & (ndvi <= 1) & (flags >= 0) & ((flags.astype(int) & UNCALIBRATED) == 0)
    observed = valid & (evidence == 1)
    return {"ndvi": _mean(ndvi[observed]), "includingEstimates": _mean(ndvi[valid & np.isin(evidence, [1, 2, 3])]),
            "coverage": round(100 * float(observed.mean()), 2)}


def _sample_frame(root, grid, samples, layer_id, frame):
    with open_local(root, frame["values"]) as ds:
        if (ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                or not np.allclose(raster_bounds(ds), grid["bounds"], atol=.001, rtol=0)):
            raise ValueError("The selected maps use different study grids. Rebuild the affected analysis.")
        native_shape = (ds.RasterYSize, ds.RasterXSize)
        windows = {key: sel.window(*native_shape) for key, sel in samples.items()}
        first = ds.GetRasterBand(1)
        nodata = first.GetNoDataValue()
        if len(samples) > 1:
            # One decompression per tile for a batch of fire masks.
            region = first.ReadAsArray()
        result = {}
        for key, (window, rows, cols) in windows.items():
            if layer_id == "ndvi-monthly-fused":
                bands = ds.ReadAsArray(*window, band_list=[1, 2, 6])
                result[key] = _ndvi_rows(bands[:, rows, cols])
                continue
            if len(samples) == 1:
                subset = first.ReadAsArray(*window)[rows, cols]
            else:
                x, y = window[:2]
                subset = region[rows + y, cols + x]
            if nodata is not None:
                subset = subset[subset != nodata]
            result[key] = _mean(subset[subset != NODATA])
        return layer_id, frame["captured"][:7], result


def _compatible(root, key, monthly):
    data = product(root, key)
    return data if data.get("boundary") == monthly["boundary"] else {}


def inspect(root, geometry):
    root = Path(root).resolve()
    monthly = read_manifest(root / archive_name("monthly"))
    grid = approved_grid(monthly)
    cells, point = _selection(geometry, grid)
    samples = {"roi": Samples(grid, cells, point)}
    series, years = {}, {}
    tasks = []
    for key in ("monthly", "dynamics", "rain", "structure", "trees"):
        manifest = monthly if key == "monthly" else _compatible(root, key, monthly)
        for layer in manifest.get("layers", []):
            if layer["id"] in ("eco-controls", "eco-recovery", "eco-discrepancy", "eco-rain-anomaly"):
                continue
            tasks.extend((layer["id"], f) for f in layer["frames"] if f.get("values"))

    def read(entry):
        return _sample_frame(root, grid, samples, *entry)

    # Overlap small independent raster reads, and constrain memory for large ROI scans.
    with ThreadPoolExecutor(max_workers=4 if len(cells) < 10000 else 1) as pool:
        for key, date, results in pool.map(read, tasks):
            value = results["roi"]
            if key in SERIES or key == "ndvi-monthly-fused":
                row = series.setdefault(date, {"date": date, "ndvi": None, "coverage": 0, "rain": None,
                                               "canopy": None, "height": None})
                if key == "ndvi-monthly-fused":
                    row.update(value)
                else:
                    row[SERIES[key]] = value
            if key not in ("eco-rain", "ndvi-monthly-fused"):
                year = int(date[:4])
                if value is not None:
                    years.setdefault(year, {})[key] = value
    return {"cells": len(cells), "series": [series[date] for date in sorted(series)],
            "years": [{"year": year, "values": years[year]} for year in sorted(years)]}


def _fire_samples(root, grid, dynamics):
    result = {}
    for key, event in dynamics["fires"].items():
        file = (root / event["masks"]).resolve()
        if not file.is_relative_to(root / DATA) or file.suffix != ".npz":
            raise ValueError("Invalid cached wildfire mask path.")
        with np.load(file, allow_pickle=False) as archive:
            indices = archive["burned"]
        if indices.ndim != 1 or indices.dtype.kind not in "ui" or np.any((indices < 0) | (indices >= grid["mask"].size)):
            raise ValueError("Invalid cached wildfire coordinates.")
        if len(indices):
            result[key] = Samples(grid, indices)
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
