"""Build regional vegetation layers from already published 30 m NDVI.

Monthly extensions arrive out of calendar order. Each year's input fingerprint
includes the previous December. Only the small annual arrays, never the full
monthly stack, need to be held across years.
"""

from datetime import datetime, timezone
from functools import partial
import json
from pathlib import Path
import sqlite3

import numpy as np
from osgeo import gdal, ogr

from archive import ArchiveWriter, read_manifest
import eco_dynamics as eco
from geodata import ANALYSIS_CRS, cutline_mask, raster_bounds, transform_geometry
from ndvi_observations import open_local, signature
from regional_dynamics import ANNUAL, LAYERS, METHOD, year_inputs


def _grid(monthly, first):
    # Re-snapping a reprojected municipality to the 30 m grid can add an extra
    # edge column. The stored transform is authoritative for cell addresses.
    values = first["values"]
    height, width = values["shape"]
    x, dx, rx, y, ry, dy = values["transform"]
    if (dx, rx, ry, dy) != (30, 0, 0, -30):
        raise ValueError("Regional vegetation requires monthly maps on the 30 m grid.")
    bounds = (x, y + height * dy, x + width * dx, y)
    shape = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(monthly["boundary"])), 4326, ANALYSIS_CRS)
    cells = np.flatnonzero(cutline_mask(shape, bounds, width, height))
    if not cells.size:
        raise ValueError("The monthly block has no cell centres inside its boundary.")
    return dict(width=width, height=height, bounds=bounds), cells


def _fires(catalog, code, grid, cells):
    # The catalogue indexes each incident by the municipalities it intersects.
    # Rasterize the full perimeter so a cross-boundary fire has the same
    # exclusion on either side of a block edge.
    parts = catalog.get("parts", {})
    features = [f for f in catalog["features"] if f.get("id") not in parts or
                any(p["id"] == code for p in parts[f["id"]])]
    return [(int(props["start"][:4]), idx) for props, _, idx in eco._footprints(features, grid, cells) if len(idx)]


def _previous_year(previous, year, digest):
    if previous.get("inputs", {}).get(str(year)) != digest:
        return None
    cached = {}
    for layer in previous["layers"]:
        key = layer["id"].removeprefix("eco-")
        if key in (*ANNUAL, "sensitivity"):
            frames = [f for f in layer["frames"] if f["captured"] == f"{year}-12-31"]
            if frames:
                cached[key] = dict(layer, frames=frames)
    return cached


def _saved_medians(folder, cached, grid, cells, bands):
    # If any of this year's files disappeared, regenerate the set from
    # monthly observations. _publish repairs missing content-addressed TIFFs.
    if not cached or not all(k in cached for k in ANNUAL):
        return None
    for layer in cached.values():
        if not (folder / layer["frames"][0]["values"]["path"]).is_file():
            return None
    frame = cached["annual"]["frames"][0]
    with open_local(folder, frame["values"]) as ds:
        if (ds.RasterCount != bands or ds.RasterXSize != grid["width"] or ds.RasterYSize != grid["height"]
                or not np.allclose(raster_bounds(ds), grid["bounds"], rtol=0, atol=.001)):
            return None
        values = ds.ReadAsArray().reshape(bands, -1)[:, cells]
    return np.where((values >= -1) & (values <= 1), values, np.nan)


def _calculate_year(source, frames, year, grid, cells, bands, publish):
    months = [frames[f"{year}-{m:02}"] for m in range(1, 13)]
    previous = frames.get(f"{year-1}-12")
    if previous is not None:
        months.insert(0, previous)
    data = eco._observations(source, months, grid, cells, lambda **_: None)
    metrics = [eco.annual(a[-12:], a[0] if previous is not None else np.full(a.shape[1], np.nan, np.float32))
               for a in data[:bands]]
    for key in ANNUAL:
        publish(key, year, [item[key] for item in metrics])
    medians = np.stack([item["annual"] for item in metrics])
    if bands == 2:
        # Only the final monthly release can carry validated gap estimates.
        # Subtraction propagates any missing observed or supported median.
        publish("sensitivity", year, [medians[1] - medians[0]])
    return medians


def build_block(root, block, target, catalog, progress):
    """Build one immutable monthly snapshot. The caller serializes output writers."""
    gdal.UseExceptions()
    target = Path(target).resolve()
    monthly = block["manifest"]
    inputs = year_inputs(monthly)
    years = sorted(map(int, inputs))
    if not years:
        raise ValueError("No complete calendar year of monthly maps is available yet.")
    frames = {f["periodStart"][:7]: f for f in monthly["layers"][0]["frames"]}
    grid, cells = _grid(monthly, frames[f"{years[0]}-01"])
    previous = read_manifest(target) if target.is_file() else {}
    bands = 2 if monthly.get("monthlyRelease") else 1
    history = np.empty((bands, len(years), len(cells)), dtype=np.float32)
    fires = _fires(catalog, block["id"], grid, cells) if "features" in catalog else None
    layers = {}
    with ArchiveWriter(target, append=target.is_file(), resume=True) as writer:
        publish = partial(eco._publish, writer, monthly, grid, cells)
        for i, year in enumerate(years):
            progress(stage="Mapping annual vegetation", done=i, total=len(years), detail=str(year))
            digest = inputs[str(year)]
            history_year = writer.checkpoint("eco-dynamics", digest) or _previous_year(previous, year, digest)
            medians = _saved_medians(target.parent, history_year, grid, cells, bands)
            if medians is None:
                history_year = {}
                medians = _calculate_year(block["path"].parent, frames, year, grid, cells, bands,
                                          partial(publish, history_year))
                writer.checkpoint("eco-dynamics", digest, history_year)
            for key, layer in history_year.items():
                layers.setdefault(key, dict(layer, frames=[]))["frames"].extend(layer["frames"])
            history[:, i] = medians
            if i >= 2 and years[i-2] == year-2 and fires is not None:
                # A three-year window must contain all three consecutive
                # calendar years, including a supported median in each cell.
                window = history[:, i-2:i+1]
                median = np.median(window, axis=1)
                variability = window.std(axis=1)
                for fire_year, pixels in fires:
                    if year-2 <= fire_year <= year:
                        median[:, pixels] = np.nan
                        variability[:, pixels] = np.nan
                publish(layers, "median", year, median)
                publish(layers, "stability", year, variability)
        if len(years) >= 8:
            progress(stage="Estimating long-term greenness", done=len(years), total=len(years))
            publish(layers, "trend", years[-1], [eco.theil_sen(data, np.asarray(years)) for data in history])

        # An empty layer records a checked block without inventing a blank
        # measurement or forcing a new scan each time a map opens.
        layers.setdefault("annual", {"id": "eco-annual", "frames": []})
        revision = signature([METHOD, LAYERS, monthly["regionalKey"], monthly["revision"], inputs, catalog.get("revision")])
        manifest = dict(title=monthly["title"], bounds=monthly["bounds"], boundary=monthly["boundary"],
                        regionalKey=monthly["regionalKey"], sourceRevision=monthly["revision"], method=METHOD,
                        revision=revision, fireRevision=catalog.get("revision"), monthlyRelease=bands == 2,
                        hasValidatedEstimates=monthly.get("hasValidatedEstimates", False),
                        years=years, inputs=inputs, calculatedLayers=list(LAYERS),
                        start=f"{years[0]}-01-01", end=f"{years[-1]}-12-31",
                        coverage=[[f"{y}-01-01", f"{y}-12-31"] for y in years], base="eco-annual",
                        preparedAt=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        layers=list(layers.values()))
        with writer.db:
            writer.db.execute("DELETE FROM progress WHERE job='eco-dynamics'")
        writer.publish(manifest)
        if writer.append:
            try:
                eco._prune(writer, layers, target.parent, previous, {})
            except (OSError, sqlite3.Error, ValueError, KeyError) as error:
                print(f"Regional vegetation cleanup deferred. {error}", flush=True)
    progress(stage="Vegetation maps ready", done=len(years), total=len(years))
    return manifest
