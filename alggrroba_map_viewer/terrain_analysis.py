"""Read local observations by elevation, aspect and geography on a common 30 m grid."""

from contextlib import closing
from datetime import date
import json
import math
from pathlib import Path
import zlib

import numpy as np
from pyproj import Transformer

from analysis_progress import report
from archive import readonly
from eco_terrain import subsets, validate
from geodata import ANALYSIS_CRS
from rain_event_grid import _read
from rain_events import event_rows
from regional_terrain_stats import _grids, _indices
import regional_rain
import regional_terrain


class Selection:
    """Split at every display boundary, and also at each 100 m contour when matching.

    A and B use 'north' and 'south' as storage keys for compatibility with the
    existing time series and CSV tools. The actual filters can be independent.
    """

    def __init__(self, body):
        self.groups = body["groups"]
        self.names = ("north", "south")[:len(self.groups)]
        self.match = body.get("matchElevation", False)
        self.limits = [validate(group.get("terrain")) for group in self.groups]
        self.profile = "bands" in body
        self.edges = body.get("bands", [0, 4001])
        cuts = set(self.edges)
        if self.match:
            cuts.update(range(100, 4000, 100))
            # If A ends at 450 m and B goes higher, a B cell at 490 m should
            # not contribute just because both are in the 400–499 m stratum.
            for limits in self.limits:
                cuts.add(math.ceil(limits["minElevation"]))
                cuts.add(math.floor(limits["maxElevation"]) + 1)
        self.edges100 = np.array(sorted(c for c in cuts if self.edges[0] <= c <= self.edges[-1]))
        self.starts = np.searchsorted(self.edges100, self.edges[:-1])
        self.shape = len(self.groups), len(self.edges100) - 1
        self.raw = np.zeros(self.shape, dtype=np.int64)
        self.elevation = np.zeros(self.shape)
        self.slope = np.zeros(self.shape)

    def sizes(self, counts):
        """Use only the common amount in each stratum. Never duplicate a rare sample."""
        return np.broadcast_to(np.minimum(*counts), counts.shape) if self.match else counts

    def pool(self, values):
        return np.add.reduceat(values, self.starts, axis=1)

    def aggregate(self, sums, counts):
        sizes = self.sizes(counts)
        scaled = np.divide(sums * sizes, counts, out=np.zeros_like(sums, dtype=float), where=counts > 0)
        n = self.pool(sizes)
        return np.divide(self.pool(scaled), n, out=np.zeros_like(n, dtype=float), where=n > 0), n

    def collect(self, root, consume):
        """Rasterize each location once even when both filters share it."""
        locations = {}
        for i, group in enumerate(self.groups):
            key = tuple(group["municipalities"]), json.dumps(group.get("geometry"), sort_keys=True)
            locations.setdefault(key, []).append(i)
        total = sum(len(ids) for ids, _ in locations)
        done = 0
        stage = "Selecting terrain"
        report(stage, 0, total, "municipalities")
        for (ids, _), sides in locations.items():
            end = done + len(ids)
            shape = self.groups[sides[0]].get("geometry")
            for code, grid in _grids(root, ids, shape):
                rows, cols = np.nonzero(grid["mask"])
                surface = regional_terrain.sample(root, grid)
                if surface is None:
                    raise ValueError("Prepare regional terrain before comparing elevations or slopes.")
                samples = surface[rows, cols]
                strata = np.searchsorted(self.edges100, samples[:, 0], side="right") - 1
                inside = (strata >= 0) & (strata < self.shape[1])
                selected = {}
                for i in sides:
                    keep = inside & subsets(samples, self.limits[i])["roi"]
                    if not keep.any():
                        continue
                    bins = strata[keep]
                    self.raw[i] += np.bincount(bins, minlength=self.shape[1])
                    self.elevation[i] += np.bincount(bins, samples[keep, 0], minlength=self.shape[1])
                    self.slope[i] += np.bincount(bins, samples[keep, 1] / 10, minlength=self.shape[1])
                    selected[i] = (keep, bins)
                if selected:
                    consume(code, grid, rows, cols, selected)
                done += 1
                report(stage, done, total, "municipalities")
            if done < end:  # _grids skips municipalities outside a drawn region.
                done = end
                report(stage, done, total, "municipalities")
        if not self.raw.sum():
            raise ValueError("No terrain matches this selection. Widen your ranges or choose another location.")
        if self.match and not self.sizes(self.raw).sum():
            raise ValueError("No shared 100 m elevation bands. Widen the ranges or turn off elevation matching.")
        if not self.profile and not np.all(self.raw.sum(axis=1)):
            raise ValueError("One group has no matching terrain. Choose a wider area or change the filters.")

    def summaries(self):
        elevation, cells = self.aggregate(self.elevation, self.raw)
        slope, _ = self.aggregate(self.slope, self.raw)
        raw = self.pool(self.raw)
        result = []
        for j, (low, high) in enumerate(zip(self.edges, self.edges[1:])):
            groups = {}
            for i, name in enumerate(self.names):
                n, available = int(cells[i, j]), int(raw[i, j])
                terrain = {"elevation": round(float(elevation[i, j]), 1) if n else None,
                           "slope": round(float(slope[i, j]), 1) if n else None}
                groups[name] = dict(series=[], terrain=terrain, cells=n, rawCells=available,
                                    matchedShare=round(100 * n / available, 2) if available else None)
            result.append(dict(min=low, max=high - 1, comparison=groups, overlap=None))
        return result


def rain_weights(root, selection, info, support):
    """Count land by native PTI cell. Terrain resolution never becomes rainfall resolution."""
    grid = info["grid"]
    transformer = Transformer.from_crs(ANALYSIS_CRS, 4326, always_xy=True)
    counts = np.zeros((*selection.shape, len(support)), dtype=np.int64)

    def add(code, block, rows, cols, selected):
        group = selection.groups[next(iter(selected))]
        shape = group.get("geometry") or {}
        if shape.get("type") == "Point":
            version = regional_rain._version(root / regional_rain.ARCHIVE)
            index = regional_rain._point_index(version, group["municipalities"], *shape["coordinates"])
            indices = np.full(rows.shape, -1 if index is None else index)
        else:
            indices = _indices(transformer, block, rows, cols, grid)
        for i, (keep, strata) in selected.items():
            pixels = indices[keep]
            valid = pixels >= 0
            np.add.at(counts[i], (strata[valid], pixels[valid]), 1)

    selection.collect(root, add)
    counts[:, :, ~support] = 0
    supported = counts.sum(axis=2)
    effective = selection.sizes(supported)
    scale = np.divide(effective, supported, where=supported > 0, out=np.zeros_like(supported, dtype=float))
    weights = selection.pool(counts * scale[:, :, None])
    totals = selection.pool(effective)
    weights /= np.maximum(totals[:, :, None], 1)
    if not np.any(totals):
        raise ValueError("No supported rainfall cells in this selection. Choose another area or wider limits.")
    bands = selection.summaries()
    for j, band in enumerate(bands):
        if len(selection.names) == 2 and np.all(totals[:, j]):
            band["overlap"] = round(100 * float(np.minimum(*weights[:, j]).sum()), 2)
        for i, group in enumerate(band["comparison"].values()):
            group["rainCells"] = int(np.count_nonzero(weights[i, j]))
            group["rainCoverage"] = round(100 * int(totals[i, j]) / max(1, group["cells"]), 3)
    return bands, weights


def _means(values, weights):
    """Apply positive weights only. A gap on contributing land invalidates that date."""
    result = np.full((*weights.shape[:2], len(values)), np.nan)
    for i, side in enumerate(weights):
        for j, fractions in enumerate(side):
            active = np.flatnonzero(fractions)
            if active.size:
                # Chunk by dates for long daily histories; large float64 temporaries
                # should never scale with the number of elevation bands.
                for k in range(0, len(values), 512):
                    part = values[k:k+512, active]
                    result[i, j, k:k+len(part)] = np.einsum("ij,j->i", part, fractions[active])
    return result.round(6)


def _dry_years(start, series, limit, hydro):
    """Like the Overview dry chart, threshold the area mean and reset each reporting year."""
    result = []
    for year in range(start.year, start.year + len(series) // 365 + 2):
        first = date(year - 1, 10, 1) if hydro else date(year, 1, 1)
        after = date(year, 10, 1) if hydro else date(year + 1, 1, 1)
        lo, hi = (first - start).days, (after - start).days
        if lo < 0 or hi > len(series):
            continue
        period = series[lo:hi]
        days = None
        if np.all(np.isfinite(period) & (period >= 0)):
            wet = np.flatnonzero(period >= limit)
            days = int(np.diff(np.r_[-1, wet, len(period)]).max()) - 1
        last = date.fromordinal(after.toordinal() - 1)
        result.append(dict(date=str(last), year=year, days=days))
    return result


def _rain(root, body, selection):
    kind = body["kind"]
    info = regional_rain.status(root)
    grid = info["grid"]
    size = grid["width"] * grid["height"]
    start, end = date.fromisoformat(info["start"]), date.fromisoformat(info["end"])
    with closing(readonly(root / regional_rain.ARCHIVE)) as db:
        support = np.frombuffer(db.execute("SELECT mask FROM support").fetchone()[0], dtype=bool)
        bands, weights = rain_weights(root, selection, info, support)
        active = np.flatnonzero(weights.any(axis=(0, 1)))
        weights = weights[:, :, active]
        if kind == "rain":
            total, = db.execute("SELECT COUNT(*) FROM frames WHERE cadence='monthly'").fetchone()
            values = np.empty((total, len(active)), dtype=np.float32)
            dates = []
            stage = "Reading monthly rainfall"
            report(stage, 0, total, "months")
            for i, (day, encoded) in enumerate(db.execute(
                    "SELECT day, amounts FROM frames WHERE cadence='monthly' ORDER BY day")):
                dates.append(day)
                values[i] = np.frombuffer(zlib.decompress(encoded), dtype="<f4")[active]
                if (i + 1) % 32 == 0 or i + 1 == total:
                    report(stage, i + 1, total, "months")
        else:
            months = body["settings"]["months"] if kind == "events" else range(1, 13)
            values = _read(db, start, end, size, active, months)
    report("Calculating terrain histories")
    means = _means(values, weights) if kind != "events" else None
    separate = {}
    for j, band in enumerate(bands):
        for i, (key, group) in enumerate(band["comparison"].items()):
            if kind == "events":
                rows = event_rows(start, values, weights[i, j], **body["settings"]) if group["rainCells"] else []
                separate[key] = dict(rows=rows, coverage=group["rainCoverage"], cells=group["rainCells"])
            elif kind == "daily":
                separate[key] = [float(v) if np.isfinite(v) else None for v in means[i, j]]
            elif group["rainCells"]:
                if kind == "dry":
                    group["series"] = _dry_years(start, means[i, j], body.get("limit", 1), body.get("hydro", False))
                else:
                    group["series"] = [dict(date=d, rain=float(v) if np.isfinite(v) else None)
                                       for d, v in zip(dates, means[i, j])]
    if separate:
        bands[0].update(start=str(start), end=str(end), series=separate)
    return bands


def analyze(root, body):
    """One read per native observation, independent of the number of displayed bands."""
    root = Path(root)
    selection = Selection(body)
    if body["kind"] == "ndvi":
        from terrain_greenness import greenness
        bands = greenness(root, selection)
    else:
        bands = _rain(root, body, selection)
    return {"profile": bands} if selection.profile else bands[0]
