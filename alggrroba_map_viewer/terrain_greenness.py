"""Sample published, calibrated monthly rasters for arbitrary terrain groups.

The original study grid and extension blocks have common 30 m cell centres.
Each archive window is read once per month for every group and height band.
"""

from collections import defaultdict
import sqlite3

import numpy as np

from analysis_progress import report
from archive import read_manifest, read_record
from ndvi_monthly import UNCALIBRATED, approved_grid
from ndvi_observations import open_local
from ndvi_series import archive_name
from regional_ndvi_worker import blocks
from regional_runtime import products
from study_boundaries import project


def _assign(grid, points):
    """Remove centres assigned to this grid so a seam never counts twice."""
    left, _, _, top = grid["bounds"]
    selected = []
    remaining = []
    for x, y, strata in points:
        r = round(top / 30) - y
        c = x - round(left / 30)
        keep = (r >= 0) & (r < grid["height"]) & (c >= 0) & (c < grid["width"])
        keep[keep] = grid["mask"][r[keep], c[keep]]
        if keep.any():
            selected.append((r[keep], c[keep], strata[keep]))
        if not keep.all():
            remaining.append((x[~keep], y[~keep], strata[~keep]))
    points[:] = remaining
    return selected


def _jobs(root, selection):
    locations = defaultdict(list)

    def store(code, grid, rows, cols, groups):
        left, _, _, top = grid["bounds"]
        for i, (keep, strata) in groups.items():
            locations[code].append((round(left / 30) + cols[keep].astype(np.int32),
                                    round(top / 30) - rows[keep].astype(np.int32),
                                    (i * selection.shape[1] + strata).astype(np.int16)))

    selection.collect(root, store)
    source = read_manifest(root / archive_name("monthly"))
    base = project(source["boundary"])
    native = approved_grid(source)
    jobs = {}
    missing = set()
    stage = "Checking monthly NDVI coverage"
    report(stage, 0, len(locations), "municipalities")
    required = selection.sizes(selection.raw).ravel() > 0
    done = 0
    for feature in read_record(root / "regional/municipalities.geojson")["features"]:
        code = feature["properties"]["id"]
        if code not in locations:
            continue
        points = locations[code]
        if selection.match:
            points = [(x[required[k]], y[required[k]], k[required[k]]) for x, y, k in points if required[k].any()]
        selected = _assign(native, points)
        if selected:
            jobs.setdefault("base", (root, source, []))[2].extend(selected)
        if points:
            try:
                parts = {p["key"]: p for p in products(root, [code])}
            except sqlite3.OperationalError as error:
                raise ValueError("A selected monthly NDVI archive could not be read. "
                                 "Check import status and retry when this municipality is ready.") from error
            for name, spec, grid in blocks(feature, base):
                selected = _assign(grid, points)
                if selected:
                    part = parts.get(name)
                    if not part or part["manifest"]["regionalKey"] != spec["revision"]:
                        missing.add(code)
                    else:
                        jobs[code, name] = (part["path"].parent, part["manifest"], selected)
                if not points:
                    break
        if points:
            missing.add(code)
        locations[code] = None
        done += 1
        report(stage, done, len(locations), "municipalities")
    if missing:
        raise ValueError(f"Monthly NDVI is missing in {len(missing)} selected municipalities. "
                         "Prepare missing data or narrow the selection to covered terrain.")
    if not jobs:
        raise ValueError("No monthly NDVI maps cover the selected terrain.")
    return [(folder, {f["captured"][:7] + "-01": f for f in archive["layers"][0]["frames"]}, points)
            for folder, archive, points in jobs.values()]


def _totals(evidence, strata, length):
    """Keep actual observations and supported estimates as distinct statistics."""
    values, kind, flags = evidence
    valid = ((values >= -1) & (values <= 1) & (flags >= 0)
             & ((flags.astype(np.int32) & UNCALIBRATED) == 0))
    result = []
    for keep in (valid & (kind == 1), valid & np.isin(kind, [1, 2, 3])):
        bins = strata[keep]
        result.append((np.bincount(bins, values[keep], minlength=length), np.bincount(bins, minlength=length)))
    return result


def greenness(root, selection):
    jobs = _jobs(root, selection)
    # A sparse interim release must not shift the area from one month to the next.
    dates = sorted(set.intersection(*(set(frames) for _, frames, _ in jobs)))
    if not dates:
        raise ValueError("No common monthly NDVI dates yet. Prepare missing data or compare smaller areas.")
    length = selection.raw.size
    totals = np.zeros((len(dates), 2, 2, length))
    step = 0
    total = len(dates) * len(jobs)
    stage = "Reading calibrated NDVI"
    report(stage, 0, total, "maps")
    for folder, frames, points in jobs:
        rows, cols, strata = [np.concatenate(part) for part in zip(*points)]
        points.clear()
        left, top = int(cols.min()), int(rows.min())
        width, height = int(cols.max()) - left + 1, int(rows.max()) - top + 1
        rows -= top
        cols -= left
        for t, day in enumerate(dates):
            with open_local(folder, frames[day]["values"]) as ds:
                evidence = ds.ReadAsArray(left, top, width, height, band_list=[1, 2, 6])[:, rows, cols]
            totals[t] += _totals(evidence, strata, length)
            step += 1
            report(stage, step, total, "maps")

    bands = selection.summaries()
    for day, (measured, reconstructed) in zip(dates, totals):
        # Re-match on each month's available evidence. A cloudy band on one
        # slope must not bias the other towards a different elevation mix.
        obs, n = selection.aggregate(*measured.reshape(2, *selection.shape))
        all_values, available = selection.aggregate(*reconstructed.reshape(2, *selection.shape))
        for j, band in enumerate(bands):
            for i, group in enumerate(band["comparison"].values()):
                if group["cells"]:
                    group["series"].append(dict(
                        date=day, ndvi=round(float(obs[i, j]), 5) if n[i, j] else None,
                        includingEstimates=round(float(all_values[i, j]), 5) if available[i, j] else None,
                        coverage=round(100 * float(n[i, j]) / group["cells"], 2)))
    return bands
