"""Monthly NDVI from screened observations and independently evaluated short fills.

All support dates are integer days since 2008-01-01. The compositor accepts
NaN and out-of-range values as missing. Products use -9999 for unsupported
continuous values and support dates, with an explicit zero evidence code.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from ndvi_reconstruction import NODATA, median_clear, season, valid


START = date(2008, 1, 1)
OBSERVED = 1
LINEAR = 2
SEASONAL = 3
MAX_MISSING_MONTHS = 2
REFERENCE_YEARS = (2017, 2025)
MIN_REFERENCE_YEARS = 5

MIN_CALIBRATION_MONTHS = 4
MIN_EVALUATION_MONTHS = 2
MIN_VALIDATION_SAMPLES = 30
MAX_VALIDATION_MAE = 0.10
MAX_VALIDATION_BIAS = 0.04


@dataclass
class MonthlyObserved:
    values: np.ndarray
    first_day: np.ndarray
    last_day: np.ndarray
    count: np.ndarray
    sources: np.ndarray


@dataclass
class MonthlyResult(MonthlyObserved):
    evidence: np.ndarray
    error: np.ndarray
    seasonal_difference: np.ndarray


def day_number(day):
    return (day - START).days


def month_bounds(first, through):
    """Return full calendar months only, as (start, end, center) triples."""
    result = []
    first = first.replace(day=1)
    while first <= through:
        following = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = following - timedelta(days=1)
        if end > through:
            break
        result.append((first, end, first + (end - first) // 2))
        first = following
    return result


def monthly_composite(days, values, sources):
    """One monthly median over the supplied unique dates, with original-date provenance."""
    values = np.asarray(values, dtype=np.float32)
    sources = np.asarray(sources, dtype=np.uint16)
    if values.shape != sources.shape or len(days) != len(values) or len(days) != len(set(days)):
        raise ValueError("A monthly composite requires one aligned raster and source mask per unique day.")
    shape = values.shape[1:]
    if not len(days):
        return MonthlyObserved(np.full(shape, NODATA, dtype=np.float32),
                               np.full(shape, NODATA, dtype=np.int16),
                               np.full(shape, NODATA, dtype=np.int16),
                               np.zeros(shape, dtype=np.uint16), np.zeros(shape, dtype=np.uint16))
    offsets = np.array([day_number(day) for day in days]).reshape((-1,) + (1,) * (values.ndim - 1))
    clear = valid(values)
    count = clear.sum(axis=0, dtype=np.uint16)
    first = np.where(count, np.where(clear, offsets, np.iinfo(np.int32).max).min(axis=0), NODATA)
    last = np.where(clear, offsets, NODATA).max(axis=0)
    source_mask = np.bitwise_or.reduce(np.where(clear, sources, 0), axis=0)
    observed = values[0] if len(days) == 1 else median_clear(values)
    return MonthlyObserved(np.where(count, observed, NODATA).astype(np.float32), first.astype(np.int16),
                           last.astype(np.int16), count, source_mask)


def _years_and_months(months):
    return np.array([start.year for start, _, _ in months]), np.array([start.month for start, _, _ in months])


def _seasonal_profile(values, month_numbers, use, *, minimum):
    profile = np.full((12, *values.shape[1:]), np.nan, dtype=np.float32)
    for calendar_month in range(1, 13):
        selected = values[use & (month_numbers == calendar_month)]
        if len(selected) >= minimum:
            enough = valid(selected).sum(axis=0) >= minimum
            profile[calendar_month - 1] = np.where(enough, median_clear(selected), np.nan)
    return profile


def _era(year):
    if year < 2013:
        return "2008–2012"
    if year < 2017:
        return "2013–2016"
    if year < 2020:
        return "2017–2019"
    return "2020 onward"


def _validation_key(day, months_missing):
    return f"{_era(day.year)} / {season(day)} / {months_missing}"


def _crosses_fire(first, last, fire_days):
    if fire_days is None or not len(fire_days):
        return np.zeros(np.shape(first), dtype=bool)
    return np.any((fire_days >= 0) & (first <= fire_days) & (fire_days <= last), axis=0)


def _predictions(left, right, left_normal, right_normal, target_normal, part):
    linear = left + part * (right - left)
    seasonal = target_normal + (left - left_normal) * (1 - part) + (right - right_normal) * part
    return linear, seasonal


def reconstruct_monthly(months, observed, mask, calibration, fire_days=None, *, uncalibrated_flag=0):
    """Keep measured values and fill only the validated short brackets.

    Seasonal interpolation adds the target calendar month's typical value to
    interpolated deviations at two bounding months. Where recorded fires
    affected a cell, only bounded linear fills on one side of a fire are
    eligible. This keeps the seasonal fit from blending fire regimes.
    Uncalibrated observations remain visible, without entering any estimate.
    """
    mask = np.asarray(mask, dtype=bool)
    fire_days = None if fire_days is None else np.asarray(fire_days)
    measured = valid(observed.values) & mask
    source_flags = np.asarray(observed.sources, dtype=np.uint16)
    calibrated = measured & ((source_flags & uncalibrated_flag) == 0)
    calibrated_values = np.where(calibrated, observed.values, NODATA)
    values = np.where(measured, observed.values, NODATA).astype(np.float32)
    first = np.where(measured, observed.first_day, NODATA).astype(np.int16)
    last = np.where(measured, observed.last_day, NODATA).astype(np.int16)
    count = np.where(measured, observed.count, 0).astype(np.uint16)
    sources = np.where(measured, source_flags, 0).astype(np.uint16)
    evidence = measured.astype(np.uint8)
    error = np.full_like(values, NODATA)
    seasonal_difference = np.full_like(values, NODATA)
    years, calendar = _years_and_months(months)

    if calibration and len(months) >= 3:
        centers = np.array([day_number(center) for _, _, center in months])
        normal = _seasonal_profile(calibrated_values, calendar, np.ones(len(months), dtype=bool), minimum=3)
        if fire_days is not None and len(fire_days):
            normal[:, np.any(fire_days >= 0, axis=0)] = np.nan

        # Work with pixel columns. The position arrays are reused for every target month.
        columns = np.arange(mask.size)
        flat_shape = (len(months), mask.size)
        observed_flat = measured.reshape(flat_shape)
        support = calibrated.reshape(flat_shape)
        positions = np.arange(len(months), dtype=np.int16)[:, None]
        preceding = np.maximum.accumulate(np.where(support, positions, -1), axis=0)
        following = np.minimum.accumulate(np.where(support, positions, len(months))[::-1], axis=0)[::-1]
        source_values = observed.values.reshape(flat_shape)
        source_first = observed.first_day.reshape(flat_shape)
        source_last = observed.last_day.reshape(flat_shape)
        source_families = source_flags.reshape(flat_shape)
        normal_flat = normal.reshape(12, mask.size)
        outputs = [array.reshape(flat_shape) for array in (values, first, last, sources, evidence, error)]
        burned = None if fire_days is None or not len(fire_days) else fire_days.reshape(len(fire_days), mask.size)
        for index, (_, _, center) in enumerate(months):
            prior, later = preceding[index], following[index]
            missing_months = later - prior - 1
            bracket = mask.ravel() & ~observed_flat[index] & (prior >= 0) & (later < len(months))
            bracket &= (missing_months > 0) & (missing_months <= MAX_MISSING_MONTHS)
            if not np.any(bracket):
                continue
            pixels = columns[bracket]
            left, right = prior[pixels], later[pixels]
            begin, end = source_first[left, pixels], source_last[right, pixels]
            allowed = ~_crosses_fire(begin, end, None if burned is None else burned[:, pixels])
            allowed &= (begin >= 0) & (end >= begin)
            fraction = (centers[index] - centers[left]) / (centers[right] - centers[left])
            linear, seasonal = _predictions(source_values[left, pixels], source_values[right, pixels],
                                            normal_flat[calendar[left] - 1, pixels],
                                            normal_flat[calendar[right] - 1, pixels],
                                            normal_flat[calendar[index] - 1, pixels], fraction)
            for span in range(1, MAX_MISSING_MONTHS + 1):
                group = calibration.get(_validation_key(center, span), {})
                candidates = (("seasonal", seasonal, SEASONAL), ("linear", linear, LINEAR))
                for name, estimate, code in candidates:
                    mae = group.get(name)
                    if mae is None:
                        continue
                    use = allowed & (missing_months[pixels] == span) & valid(estimate)
                    if not np.any(use):
                        continue
                    take = pixels[use]
                    outputs[0][index, take] = estimate[use]
                    outputs[1][index, take] = begin[use]
                    outputs[2][index, take] = end[use]
                    outputs[3][index, take] = source_families[left[use], take] | source_families[right[use], take]
                    outputs[4][index, take] = code
                    outputs[5][index, take] = mae
                    allowed[use] = False

    reference = (years >= REFERENCE_YEARS[0]) & (years <= REFERENCE_YEARS[1])
    profile = _seasonal_profile(calibrated_values, calendar, reference, minimum=MIN_REFERENCE_YEARS)
    for index, calendar_month in enumerate(calendar):
        normal = profile[calendar_month - 1]
        available = valid(values[index]) & valid(normal) & mask & ((sources[index] & uncalibrated_flag) == 0)
        np.subtract(values[index], normal, out=seasonal_difference[index], where=available)
    return MonthlyResult(values, first, last, count, sources, evidence, error, seasonal_difference)


class _Errors:
    def __init__(self):
        self.months = set()
        self.samples = 0
        self.absolute = self.squared = self.bias = self.persistence = 0.0

    def add(self, month, difference, persistence):
        if not difference.size:
            return
        self.months.add(month)
        self.samples += difference.size
        self.absolute += float(np.abs(difference).sum(dtype=np.float64))
        self.squared += float(np.square(difference).sum(dtype=np.float64))
        self.bias += float(difference.sum(dtype=np.float64))
        self.persistence += float(np.abs(persistence).sum(dtype=np.float64))

    def result(self):
        num = self.samples
        return {"months": len(self.months), "samples": num,
                "mae": round(self.absolute / num, 6) if num else None,
                "rmse": round((self.squared / num) ** .5, 6) if num else None,
                "bias": round(self.bias / num, 6) if num else None,
                "carryForwardMae": round(self.persistence / num, 6) if num else None}

    def qualifies(self, minimum_months):
        if len(self.months) < minimum_months or self.samples < MIN_VALIDATION_SAMPLES:
            return False
        return (self.absolute / self.samples <= MAX_VALIDATION_MAE
                and abs(self.bias / self.samples) <= MAX_VALIDATION_BIAS
                and self.absolute <= self.persistence + 0.005 * self.samples)


def _wins_on_trends(linear, seasonal):
    if not linear.samples or not seasonal.samples:
        return False
    # Compare identical pixels. Favor lower signed bias when errors are similar.
    return (seasonal.absolute <= linear.absolute + 0.005 * linear.samples
            and abs(seasonal.bias) <= abs(linear.bias) + 0.001 * linear.samples
            and (seasonal.absolute < linear.absolute - 0.001 * linear.samples
                 or abs(seasonal.bias) < abs(linear.bias) - 0.001 * linear.samples))


def _withheld_dates(months, daily, test_years):
    if daily is None:
        return {}
    dates, values = daily
    by_month = defaultdict(list)
    for day, raster in zip(dates, values, strict=True):
        if day.year in test_years:
            by_month[day.replace(day=1)].append((day, raster))
    check = _Errors()
    pattern = _Errors()
    observed = masked = 0
    withheld = []
    for first, _, center in months:
        captures = by_month[first]
        if len(captures) < 2:
            continue
        slot = min(range(len(captures)), key=lambda index: (abs(captures[index][0] - center), captures[index][0]))
        day, actual = captures[slot]
        other = [raster for index, (_, raster) in enumerate(captures) if index != slot]
        predicted = median_clear(np.stack(other))
        clear = valid(actual)
        shared = clear & valid(predicted)
        observed += int(clear.sum())
        errors = predicted[shared] - actual[shared]
        check.add(day, errors, errors)
        # Reuse an actual daily footprint as a realistic cloud or scan-line mask.
        hidden = clear & ~valid(other[0])
        masked += int(hidden.sum())
        usable = shared & hidden
        errors = predicted[usable] - actual[usable]
        pattern.add(day, errors, errors)
        withheld.append(str(day))
    total, shaped = check.result(), pattern.result()
    total.pop("carryForwardMae")
    shaped.pop("carryForwardMae")
    return {"dates": withheld, "clearPixels": observed, **total,
            "actualAcquisitionMasks": {"clearPixels": masked, **shaped}}


def validate_monthly(months, observed, fire_days=None, elevation=None, daily_holdouts=None, *, uncalibrated_flag=0):
    """Score common-support candidates using one- and two-month withheld blocks.

    Seasonal baselines exclude the test years and each year in a withheld
    block. Every third year is reserved for an independent evaluation gate.
    Measurements may be a spatial sample and must share the publication grid.
    """
    years, calendar = _years_and_months(months)
    test_years = sorted(set(years))[2::3]
    trusted = (np.asarray(observed.sources, dtype=np.uint16) & uncalibrated_flag) == 0
    values = np.where(trusted, observed.values, NODATA)
    fire_days = None if fire_days is None else np.asarray(fire_days)
    affected = None if fire_days is None or not len(fire_days) else np.any(fire_days >= 0, axis=0)
    centers = [day_number(center) for _, _, center in months]
    normal_by_years = {}
    scores = defaultdict(lambda: defaultdict(_Errors))
    total = defaultdict(int)
    by_year = defaultdict(_Errors)
    by_terrain = defaultdict(_Errors)
    break_rejections = 0
    for span in range(1, MAX_MISSING_MONTHS + 1):
        for start in range(1, len(months) - span):
            left, right = start - 1, start + span
            targets = []
            for index in range(start, right):
                target = months[index][2]
                key = _validation_key(target, span)
                phase = "heldout" if target.year in test_years else "calibration"
                clear = valid(values[index])
                total[key, phase] += int(np.count_nonzero(clear))
                targets.append((index, target, key, phase, clear))
            before, after = values[left], values[right]
            bracket = valid(before) & valid(after)
            if not np.any(bracket):
                continue
            blocked = _crosses_fire(observed.first_day[left], observed.last_day[right], fire_days)
            break_rejections += int(np.count_nonzero(bracket & blocked))
            bracket &= ~blocked
            withheld_years = tuple(sorted(set(test_years) | set(years[start:right])))
            if withheld_years not in normal_by_years:
                profile = _seasonal_profile(values, calendar, ~np.isin(years, withheld_years), minimum=3)
                if affected is not None:
                    profile[:, affected] = np.nan
                normal_by_years[withheld_years] = profile
            normal = normal_by_years[withheld_years]
            for index, target, key, phase, clear in targets:
                actual = values[index]
                fraction = (centers[index] - centers[left]) / (centers[right] - centers[left])
                linear, adjusted = _predictions(before, after, normal[calendar[left] - 1],
                                                normal[calendar[right] - 1], normal[calendar[index] - 1], fraction)
                supported = bracket & clear & valid(linear)
                common = supported & valid(adjusted)
                results = scores[key, phase]
                difference = linear - actual
                persistence = before - actual
                results["linear"].add(target, difference[supported], persistence[supported])
                results["linearMatched"].add(target, difference[common], persistence[common])
                results["seasonalMatched"].add(target, (adjusted - actual)[common], persistence[common])
                if phase == "heldout":
                    by_year[target.year].add(target, difference[supported], persistence[supported])
                    if elevation is not None:
                        for low, high in ((0, 500), (500, 1000), (1000, 2000), (2000, np.inf)):
                            band = supported & (elevation >= low) & (elevation < high)
                            by_terrain[str(low)].add(target, difference[band], persistence[band])

    calibration = {}
    checks = {}
    for key in sorted({key for key, _ in total}):
        fit, test = scores[key, "calibration"], scores[key, "heldout"]
        accepted = {}
        if fit["linear"].qualifies(MIN_CALIBRATION_MONTHS) and test["linear"].qualifies(MIN_EVALUATION_MONTHS):
            accepted["linear"] = test["linear"].result()["mae"]
        if (fit["seasonalMatched"].qualifies(MIN_CALIBRATION_MONTHS)
                and test["seasonalMatched"].qualifies(MIN_EVALUATION_MONTHS)
                and _wins_on_trends(fit["linearMatched"], fit["seasonalMatched"])
                and _wins_on_trends(test["linearMatched"], test["seasonalMatched"])):
            accepted["seasonal"] = test["seasonalMatched"].result()["mae"]
        if accepted:
            calibration[key] = accepted
        checks[key] = {"accepted": accepted,
                       **{phase: {"clearPixels": total[key, phase],
                                  **{name: results[name].result()
                                     for name in ("linear", "linearMatched", "seasonalMatched")}}
                          for phase, results in (("calibration", fit), ("heldout", test))}}
    return calibration, {
        "testYears": [int(year) for year in test_years],
        "maximumGapMonths": MAX_MISSING_MONTHS,
        "errorLimits": {"mae": MAX_VALIDATION_MAE, "absoluteBias": MAX_VALIDATION_BIAS,
                        "calibrationMonths": MIN_CALIBRATION_MONTHS, "heldOutMonths": MIN_EVALUATION_MONTHS,
                        "samples": MIN_VALIDATION_SAMPLES},
        "checkedStrata": checks, "fireCrossingBracketsExcluded": break_rejections,
        "heldoutLinearByYear": {int(year): value.result() for year, value in by_year.items()},
        "heldoutLinearByElevationM": {band: value.result() for band, value in by_terrain.items()},
        "withheldAcquisitions": _withheld_dates(months, daily_holdouts, test_years),
    }
