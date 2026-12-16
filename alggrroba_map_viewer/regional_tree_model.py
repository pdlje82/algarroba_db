"""Extend a tree-model rebuild with the saved annual mainland surveys.

The model and its inputs are published together in the same archive transaction.
A separate catalogue preserves the original study grids for historical analysis.
"""

from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from osgeo import gdal
from PIL import Image

from alhama import layer
from eco_structure import CLMS, COVER, HEIGHT, IGN, SU
from eco_structure_crops import TREE_IDS
from eco_trees import SCORE, SUPPORT, URL, combine
from geodata import (ANALYSIS_CRS, MIN_ZOOM, NODATA, crs, display_tiles, keep_values, lonlat_bounds,
                     ramp_legend, raster_painter, warp)
from import_products import GROUP_VEGETATION
from regional_dynamics import signature
from regional_structure import SOURCE
from regional_survey_status import MOSAIC
from regional_tree_inputs import TCD_SOURCE, read_window, source_list
from regional_tree_mask import read_mask
from tree_cover_catalog import additional_canopy

METHOD = "regional-tree-v1"
WINDOW = 1500
OUTPUTS = {
    "canopy": ("Tree cover estimate", "%", COVER, 14),
    "height": ("Vegetation height", "m", HEIGHT, 14),
    "score": ("Tree evidence score", "points", SCORE, 13),
    "support": ("Evidence quality", "points", SUPPORT, 13),
    "hatch": ("Low support", "mask", None, 12),
}


def snapshot(root):
    """Freeze the set of locally saved inputs at the start of this calculation."""
    additional = additional_canopy(root)
    years = set(TREE_IDS).union(additional)
    if (root / MOSAIC).is_file():
        years.add(2014)
    return {year: source_list(root, year, additional=additional) for year in sorted(years)}


def _raster(folder, key, bounds):
    west, south, east, north = bounds
    numeric = key in ("canopy", "height")
    ds = gdal.GetDriverByName("GTiff").Create(
        str(Path(folder) / (key + ".tif")), (east - west) // 10, (north - south) // 10,
        1, gdal.GDT_Float32 if numeric else gdal.GDT_Int16,
        options=["TILED=YES", "SPARSE_OK=YES", "COMPRESS=ZSTD"])
    ds.SetGeoTransform((west, 10, 0, north, 0, -10))
    ds.SetProjection(crs(ANALYSIS_CRS).ExportToWkt())
    band = ds.GetRasterBand(1)
    band.SetNoDataValue(NODATA)
    band.SetDescription(OUTPUTS[key][0])
    band.SetUnitType(OUTPUTS[key][1])
    return ds


def _write_windows(sources, outputs, weights, require_all, update):
    west, south, east, north = sources["bounds"]
    rows = range(north, south, -WINDOW * 10)
    cols = range(west, east, WINDOW * 10)
    counts, cells = Counter(), 0
    for i, top in enumerate(rows):
        update(i, len(rows))
        for left in cols:
            bounds = left, max(south, top - WINDOW * 10), min(east, left + WINDOW * 10), top
            mask = read_mask(sources["geometry"], bounds)
            if not mask.any():
                continue
            cells += int(mask.sum())
            data = read_window(sources, bounds, mask=mask)
            if not data:
                continue
            score, support = combine(data, weights, require_all=require_all)
            data.update(score=score, support=support,
                        hatch=np.where(np.isfinite(support), support < 70, np.nan))
            for key, values in data.items():
                valid = np.isfinite(values)
                if not valid.any():
                    continue
                counts[key] += int(valid.sum())
                if key in outputs:
                    if key in ("score", "support"):
                        values = np.rint(values)
                    outputs[key].GetRasterBand(1).WriteArray(
                        np.where(valid, values, NODATA), (left - west) // 10, (north - top) // 10)
    return {k: round(n * 100 / cells, 4) for k, n in counts.items()}


def _hatching(dataset):
    def paint(extent, width, height):
        values = warp(dataset, extent, width, height).ReadAsArray()
        y, x = np.ogrid[:height, :width]
        stripe = (x+y) % 8
        rgba = np.zeros((height, width, 4), dtype=np.uint8)
        rgba[(values == 1) & (stripe < 2)] = (11, 34, 46, 155)
        rgba[(values == 1) & (stripe == 2)] = (255, 242, 191, 170)
        return Image.fromarray(rgba)
    return paint


def _publish(writer, key, year, ds, bounds, coverage, canopy_source=None):
    """Reuse unchanged content across presets, including all structural frames."""
    digest = sha256(str((METHOD, bounds, key)).encode())
    band = ds.GetRasterBand(1)
    for row in range(0, ds.RasterYSize, 256):
        digest.update(band.ReadRaster(0, row, ds.RasterXSize, min(256, ds.RasterYSize - row)))
    asset = f"eco-wide{key}-{year}-{digest.hexdigest()[:16]}"
    _, _, palette, zoom = OUTPUTS[key]
    day = "07-01" if key in ("height", "canopy") else "12-31"
    flags = dict(year=year, captured=f"{year}-{day}", interval="year", label=str(year),
                 coverage=coverage[key], regionalTree=True, regionalTile=asset,
                 treeCoverage={k: v for k, v in coverage.items() if k not in ("score", "support", "hatch")})
    if key == "height" and year == 2014:
        flags.update(captured="2014-12-31", survey="Dec 2014 – Jan 2015", periodStart="2014-12-01",
                     periodEnd="2015-01-31", dataSource="IGN PNOA-LiDAR MDSnV · CC BY 4.0", sourceUrl=IGN)
    elif key == "height":
        flags.update(survey="Jul – Oct 2020", periodStart="2020-07-01", periodEnd="2020-10-31",
                     dataSource="Guerra-Hernández et al. · PNOA-LiDAR", sourceUrl=SOURCE)
    if canopy_source:
        flags["canopySource"] = canopy_source
    if key == "canopy":
        flags.update(survey=str(year), periodStart=f"{year}-01-01", periodEnd=f"{year}-12-31",
                     dataSource=canopy_source or "Su et al. · GEDI and Sentinel",
                     sourceUrl=CLMS if canopy_source == TCD_SOURCE else SU)
    saved = writer.asset(asset)
    if not saved:
        saved = dict(asset=asset, minZoom=MIN_ZOOM, maxZoom=zoom, values=keep_values(writer.target, asset, ds))
        paint = _hatching(ds) if key == "hatch" else raster_painter(ds, palette)
        with writer.write_asset(asset, {**saved, **flags}, allow_empty=True) as add:
            add(display_tiles(lonlat_bounds(bounds), zoom, paint, strip_rows=1))
    elif not (writer.target.parent / saved["values"]["path"]).is_file():
        if keep_values(writer.target, asset, ds)["path"] != saved["values"]["path"]:
            raise ValueError("Restored tree grid differs from the original output.")
    return {**saved, **flags}


def _layer(key, frames, score_note):
    title, unit, palette, _ = OUTPUTS[key]
    source, url, note = {
        "canopy": ("Su et al. · GEDI and Sentinel", SU,
                   "Annual modelled crown cover. Orchards, scrub and sparse trees can be confused. "
                   "The source can encode water or unmodelled locations as zero."),
        "height": ("PNOA-LiDAR", SOURCE,
                   "The 2014/15 survey keeps the highest positive return per 10 m cell. Blank cells lack "
                   "confirmed heights. The 2020 survey uses a pit-free canopy surface. Changes can reflect processing."),
        "score": ("Algarroba · same-year tree evidence", URL, score_note),
        "support": ("Algarroba · same-year tree evidence", URL,
                    "The available weight is reduced when inputs disagree. This measures evidence support."),
        "hatch": ("Algarroba", URL, "Hatching marks support below 70 points."),
    }[key]
    if any(f.get("canopySource") == TCD_SOURCE for f in frames):
        if key == "canopy":
            if all(f.get("canopySource") == TCD_SOURCE for f in frames):
                source, url = TCD_SOURCE, CLMS
            else:
                source += " + " + TCD_SOURCE
            note = ("Annual modelled crown cover. Copernicus uses the nearest 10 m cell. "
                    "Unclassified pixels stay empty and measured zeroes are retained.")
        if key in ("canopy", "score", "support"):
            note += (" From 2022, canopy comes from Copernicus Tree Cover Density. "
                     "A change at the source transition can reflect different methods.")
    return layer("eco-" + key, title, GROUP_VEGETATION, "event", frames, source, url, resolution=10,
                 unit=unit, regionalTree=True, legend=ramp_legend(palette) if palette else [], note=note)


def build(writer, snapshots, weights, require_all, score_note, progress, previous):
    """Prepare each year separately. A published year is reusable while its inputs match."""
    root = writer.target.parent
    frames = {k: [] for k in OUTPUTS}
    fingerprints = {}
    saved = previous.get("regionalTree", {})
    for year, sources in snapshots.items():
        progress(stage="Checking regional tree inputs", detail=str(year))
        stamp = signature([METHOD, sources["revision"], weights, require_all])
        fingerprints[str(year)] = stamp
        if saved.get("years", {}).get(str(year)) == stamp:
            rows = [(item["id"][4:], f) for item in saved["layers"] for f in item["frames"] if f["year"] == year]
            if all((root / frame["values"]["path"]).is_file() and writer.asset(frame["asset"])
                   for _, frame in rows):
                for key, frame in rows:
                    frames[key].append(frame)
                continue

        def update(done, total):
            progress(stage="Mapping tree evidence across the mainland", detail=str(year), done=done, total=total)

        with TemporaryDirectory(dir=root, prefix="tree-work-") as folder, ExitStack() as stack:
            outputs = {key: stack.enter_context(_raster(folder, key, sources["bounds"])) for key in OUTPUTS
                       if key in sources["inputs"] or key not in ("height", "canopy")}
            coverage = _write_windows(sources, outputs, weights, require_all, update)
            for i, (key, ds) in enumerate(outputs.items()):
                if key not in coverage:
                    continue
                progress(stage="Rendering regional tree maps", detail=f"{year} · {OUTPUTS[key][0]}",
                         done=i, total=len(outputs))
                frames[key].append(_publish(writer, key, year, ds, sources["bounds"], coverage,
                                            sources.get("canopySource")))
    layers = [_layer(k, rows, score_note) for k, rows in frames.items() if rows]
    return {"layers": layers, "years": fingerprints, "method": METHOD}
