"""Plan original imagery requests from observed 30 m coverage, before any gap filling."""
from collections import defaultdict
from datetime import date

import numpy as np

from ndvi_monthly_calibration import hls_product
from ndvi_monthly_model import month_bounds
from ndvi_reconstruction import median_clear, season, valid

# Download priorities, not thresholds for accepting estimated NDVI.
MISSING_FRACTION = 0.01
THIN_FRACTION = 0.10
MIN_CLEAR_DAYS = 2
EXTRA_DAYS_PER_MONTH = 2
PAIRS_PER_SEASON = 3
MODERN = {"sentinel-2": "S30", "landsat-8": "L30", "landsat-9": "L30"}


def represented(record, family):
    """The daily HLS mosaic records contributing products, not pixel-level sensor IDs."""
    product = MODERN.get(family)
    if not product or not record:
        return False
    label = "sentinel-hls" if product == "S30" else "landsat-hls"
    return label in record.get("platforms", ()) or any(
        item.startswith("HLS." + product + ".") for item in record.get("sourceIds", ()))


def daily_inputs(records):
    """Keep clear native cells for holes in the daily HLS mosaic. HLS wins ties."""
    hls = [row for row in records if row["family"] == "hls"]
    others = defaultdict(list)
    for row in records:
        family = row["family"]
        if family != "hls":
            others[family].append(row)
    return hls, others


def preliminary_months(first, through, records, mask, former, read, progress):
    """Compute one preliminary median at a time. Never use estimates as observations.

    The preliminary NDVI is discarded: only its support guides downloads. Final
    medians are recomputed after calibration with all selected measurements.
    """
    dates = defaultdict(lambda: defaultdict(list))
    for row in records:
        dates[row["date"][:7]][row["date"]].append(row)
    months = month_bounds(first, through)
    cells = int(mask.sum())
    if not cells:
        raise ValueError("The study area has no usable cells.")
    former = former[mask]
    outlines = int(former.sum())
    summary, targets = {}, {}
    phase = dict(stage="Checking observed monthly coverage", workflowStep="coverage",
                 total=len(months), progressUnit="preliminary months checked")
    progress(**phase, done=0)
    for index, (start, _, _) in enumerate(months, 1):
        month = start.isoformat()[:7]
        daily = []
        for day, members in sorted(dates[month].items()):
            hls, others = daily_inputs(members)
            # HLS first. Count a second product on the same day only where
            # the first is absent, never as independent temporal support.
            layer = np.full(cells, np.nan, np.float32)
            for record in [*hls, *(item for group in others.values() for item in group)]:
                values = read(record)[mask]
                np.copyto(layer, values, where=~np.isfinite(layer) & valid(values))
            if np.isfinite(layer).any():
                daily.append(layer)
        count = np.zeros(cells, np.uint8)
        absent = np.ones(cells, bool)
        if daily:
            stack = np.stack(daily)
            count = np.isfinite(stack).sum(axis=0, dtype=np.uint8)
            # Bound working memory even in months with near-daily coverage.
            for left in range(0, cells, 65536):
                block = slice(left, left + 65536)
                absent[block] = ~valid(median_clear(stack[:, block]))
            del stack
        missing = int(absent.sum())
        thin = count < MIN_CLEAR_DAYS
        sparse = (missing >= cells * MISSING_FRACTION or thin.sum() >= cells * THIN_FRACTION
                  or outlines and (absent & former).sum() >= outlines * MISSING_FRACTION)
        if sparse:
            # One bit per study cell. No season-sized stacks of in-memory rasters.
            targets[month] = np.packbits(thin)
        summary[month] = {"clearDays": len(daily), "missingCells": missing,
                          "thinCells": int(thin.sum()), "missingFormerCutoutCells": int((absent & former).sum()),
                          "sparse": bool(sparse)}
        progress(**phase, done=index, detail=f"{month} · {missing:,} of {cells:,} cells without a clear date")
    return summary, targets


def target_cells(packed, mask):
    cells = np.zeros(mask.shape, bool)
    cells[mask] = np.unpackbits(packed, count=int(mask.sum()))
    return cells


def _spread(days, limit):
    """Take a bounded, deterministic sample distributed across the interval."""
    if limit <= 0:
        return []
    ordered = sorted(days)
    if len(ordered) <= limit:
        return ordered
    return [ordered[int((i + 0.5) * len(ordered) / limit)] for i in range(limit)]


def choose_checks(candidates, local, hls, sparse, completed=None):
    """Select additional date/sensor pairs without spending the budget twice on resume."""
    completed = completed or {}
    harmonized = {row["date"]: row for row in hls}
    cached = {(row["date"], row["family"]) for row in local if row.get("path")}
    groups, matches = defaultdict(set), defaultdict(set)
    for day, family in sorted(candidates | cached | completed.keys()):
        if family not in MODERN and family != "landsat-7":
            continue
        record = harmonized.get(day)
        if represented(record, family):
            if hls_product(record) == MODERN[family]:
                matches[family, season(date.fromisoformat(day))].add(day)
        elif day[:7] in sparse and (day, family) in candidates and (day, family) not in completed:
            groups[day[:7], family].add(day)

    selected = {}
    for (month, family), days in groups.items():
        spent = sum(purpose == "coverage" and sensor == family and day[:7] == month
                    for (day, sensor), purpose in completed.items())
        for day in _spread(days, max(0, EXTRA_DAYS_PER_MONTH - spent)):
            selected[day, family] = "coverage"
    for (family, _), days in matches.items():
        # A cloudy check also consumes the sample budget when the job resumes.
        have = sum((day, family) in cached or (day, family) in completed for day in days)
        remaining = PAIRS_PER_SEASON - have
        if remaining > 0:
            needed = [d for d in days if (d, family) not in cached and (d, family) not in completed
                      and (d, family) in candidates]
            for day in _spread(needed, remaining):
                selected[day, family] = "calibration"
    return selected
