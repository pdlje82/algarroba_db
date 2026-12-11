"""Construct regular NDVI rasters using dated clear pixels as the only inputs."""

from collections import defaultdict
from datetime import timedelta
import warnings

import numpy as np

from ndvi_series import MAX_SPAN, PERIOD_DAYS, START

NODATA = -9999
SPAN_BINS = (14, 21, MAX_SPAN)
MIN_CALIBRATION_DATES = 3


def valid(pixels):
    return np.isfinite(pixels) & (pixels >= -1) & (pixels <= 1)


def day_number(day):
    return (day - START).days


def season(day):
    return ("winter", "spring", "summer", "autumn")[(day.month % 12) // 3]


def periods(first, last):
    for offset in range(0, (last - first).days + 1, PERIOD_DAYS):
        start = first + timedelta(days=offset)
        end = min(start + timedelta(days=PERIOD_DAYS - 1), last)
        yield start, end, start + (end - start) // 2


def median_clear(stack):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "All-NaN slice encountered", RuntimeWarning)
        return np.nanmedian(np.where(valid(stack), stack, np.nan), axis=0)


class Reconstruction:
    """Track the last clear pixel and read ahead only as far as a valid bracket."""

    def __init__(self, dated, read, mask):
        self.dated = [(day_number(day), item) for day, item in dated]
        self.read = read
        self.mask = mask
        self.previous_value = np.full(mask.shape, NODATA, dtype=np.float32)
        self.previous_day = np.full(mask.shape, NODATA, dtype=np.int16)
        self.cursor = 0

    def remember(self, day, pixels):
        clear = self.mask & valid(pixels)
        self.previous_day[clear] = day
        np.copyto(self.previous_value, pixels, where=clear)

    def estimate(self, start, end, center, errors, *, render=True):
        first, last, target = map(day_number, (start, end, center))
        while self.cursor < len(self.dated) and self.dated[self.cursor][0] < first:
            day, item = self.dated[self.cursor]
            if day >= first - MAX_SPAN:
                self.remember(day, self.read(item))
            self.cursor += 1
        seeds = []
        while self.cursor < len(self.dated) and self.dated[self.cursor][0] <= last:
            day, item = self.dated[self.cursor]
            seeds.append((day, self.read(item)))
            self.cursor += 1

        if not render:
            for day, pixels in seeds:
                self.remember(day, pixels)
            return None

        bands = np.full((6, *self.mask.shape), NODATA, dtype=np.float32)
        values, evidence, before, after, count, error = bands
        evidence[self.mask] = 0
        count[self.mask] = 0
        for day, pixels in seeds:
            clear = self.mask & valid(pixels)
            before[clear & (count == 0)] = day
            after[clear] = day
            count[clear] += 1
        measured = count > 0
        if seeds:
            observed = seeds[0][1] if len(seeds) == 1 else median_clear(np.stack([pixels for _, pixels in seeds]))
            values[measured] = observed[measured]
            evidence[measured] = 1

        missing = self.mask & ~measured & (self.previous_day >= last + 1 - MAX_SPAN)
        for day, item in self.dated[self.cursor:self.cursor + MAX_SPAN]:
            if day - MAX_SPAN >= first or not missing.any():
                break
            missing &= self.previous_day >= day - MAX_SPAN
            if not missing.any():
                break
            pixels = self.read(item)
            filled = missing & valid(pixels)
            span = day - self.previous_day[filled]
            fraction = (target - self.previous_day[filled]) / span
            values[filled] = self.previous_value[filled] + fraction * (pixels[filled] - self.previous_value[filled])
            evidence[filled] = 2
            before[filled], after[filled] = self.previous_day[filled], day
            # Calibration is a per-season mean absolute error, rather than a pixel confidence interval.
            error[filled] = np.asarray(errors, dtype=np.float32)[np.searchsorted(SPAN_BINS, span)]
            missing[filled] = False
        for day, pixels in seeds:
            self.remember(day, pixels)
        return bands


def nearest_samples(samples, days, day, lower, upper, *, reverse=False):
    selected = np.flatnonzero((days >= lower) & (days <= upper))
    if reverse:
        selected = selected[::-1]
    if not selected.size:
        return np.full(samples.shape[1], np.nan), np.full(samples.shape[1], NODATA)
    usable = valid(samples[selected])
    closest = selected[usable.argmax(axis=0)]
    supported = usable.any(axis=0)
    return (np.where(supported, samples[closest, np.arange(samples.shape[1])], np.nan),
            np.where(supported, days[closest] - day, NODATA))


class Errors:
    def __init__(self):
        self.days = set()
        self.samples = 0
        self.absolute = self.squared = self.bias = self.carry_absolute = 0.0

    def add(self, date, errors, persistence):
        if not len(errors):
            return
        self.days.add(date)
        self.samples += len(errors)
        self.absolute += float(np.abs(errors).sum())
        self.squared += float(np.square(errors).sum())
        self.bias += float(errors.sum())
        self.carry_absolute += float(np.abs(persistence).sum())

    def report(self):
        count = self.samples
        return {"dates": len(self.days), "samples": count,
                "mae": round(self.absolute / count, 5) if count else None,
                "rmse": round((self.squared / count) ** .5, 5) if count else None,
                "bias": round(self.bias / count, 5) if count else None,
                "carryForwardMae": round(self.carry_absolute / count, 5) if count else None}


def validate(dates, samples, terrain=None):
    """Hide consecutive date blocks and test estimates against actual clear pixels.

    Every third available year is held out from calibration. Nearby measurements
    outside a masked block remain available to estimate it. Validation is on a
    systematic spatial sample, with elevation strata where a DEM is available.
    """
    days = np.array([day_number(date) for date in dates])
    years = sorted({date.year for date in dates})
    test_years = years[2::3] or (years[-1:] if len(years) > 1 else [])
    masks = (3, 7)
    combined = defaultdict(Errors)
    calibration = defaultdict(Errors)
    by_year = defaultdict(Errors)
    by_terrain = defaultdict(Errors)
    cloud_pattern = Errors()
    cloud_reference = 0
    reference = defaultdict(int)
    for index, date in enumerate(dates):
        day = days[index]
        actual = samples[index]
        held_out = date.year in test_years
        for halo in masks:
            key = "test" if held_out else "calibration", 2 * halo + 1
            reference[key] += int(np.count_nonzero(valid(actual)))
            before, left = nearest_samples(samples, days, day, day - MAX_SPAN, day - halo - 1, reverse=True)
            after, right = nearest_samples(samples, days, day, day + halo + 1, day + MAX_SPAN)
            span = right - left
            usable = valid(actual) & valid(before) & valid(after) & (span <= MAX_SPAN)
            error = np.zeros_like(actual)
            persistence = before - actual
            error[usable] = persistence[usable] + (-left[usable] / span[usable]) * (after[usable] - before[usable])
            combined[key].add(date, error[usable], persistence[usable])
            if held_out:
                by_year[date.year].add(date, error[usable], persistence[usable])
                if halo == 3 and index > 0 and day - days[index - 1] <= MAX_SPAN:
                    # Use another acquisition's actual clear-pixel footprint on the withheld date.
                    cloudy = ~valid(samples[index - 1])
                    cloud_reference += int(np.count_nonzero(cloudy & valid(actual)))
                    cloud_pick = usable & cloudy
                    cloud_pattern.add(date, error[cloud_pick], persistence[cloud_pick])
                if terrain is not None:
                    for low, high in ((0, 500), (500, 1000), (1000, 2000), (2000, float("inf"))):
                        pick = usable & (terrain >= low) & (terrain < high)
                        by_terrain[str(low)].add(date, error[pick], persistence[pick])
            else:
                low = 0
                for upper in SPAN_BINS:
                    pick = usable & (span > low) & (span <= upper)
                    calibration[season(date), upper].add(date, error[pick], persistence[pick])
                    low = upper

    def error_for(name, upper):
        group = calibration[name, upper]
        if len(group.days) < MIN_CALIBRATION_DATES:
            return NODATA
        return round(group.absolute / group.samples, 3)

    estimate = {name: [error_for(name, upper) for upper in SPAN_BINS]
                for name in ("winter", "spring", "summer", "autumn")}
    return estimate, {
        "testYears": test_years, "spanBinsDays": list(SPAN_BINS),
        "calibrationBySeason": {f"{name}-{upper}": value.report()
                                for (name, upper), value in calibration.items()},
        "checks": [{"group": key[0], "daysMasked": key[1], "heldOutClearSamples": total,
                    **combined[key].report()} for key, total in sorted(reference.items())],
        "testByYear": {year: stat.report() for year, stat in by_year.items()},
        "testUnderAnotherAcquisitionMask": {"heldOutClearSamples": cloud_reference, **cloud_pattern.report()},
        "testByElevationBandLowerMetres": {low: stat.report() for low, stat in by_terrain.items()},
    }
