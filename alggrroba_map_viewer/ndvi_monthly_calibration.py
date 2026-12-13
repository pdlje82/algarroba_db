"""Calibrate clear daily NDVI between overlapping sensor families."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache

import numpy as np


IDENTITY = (1.0, 0.0)
ROY_SURFACE_NDVI = (0.9723, 0.0235)
ROY_STUDY = "https://doi.org/10.1016/j.rse.2015.12.024"
REFERENCE_ORDER = ("hls", "landsat-8", "landsat-9", "sentinel-2", "landsat-7", "landsat-5")
MIN_DATES = 6
MIN_CELLS = 20
MAX_CELLS_PER_MATCH = 384

# A bridge uses a pure HLS product where possible. Native Landsat and HLS L30
# are paired on the same day. Adjacent-track historical overlaps can be a few
# days apart, which makes the recorded validation error important.
LINKS = {
    "sentinel-2": (("hls", 0, "S30"), ("landsat-8", 3, None)),
    "landsat-8": (("hls", 0, "L30"), ("sentinel-2", 3, None)),
    "landsat-9": (("hls", 0, "L30"), ("landsat-8", 3, None)),
    "landsat-7": (("landsat-8", 3, None), ("hls", 3, "L30")),
    "landsat-5": (("landsat-7", 3, None), ("landsat-8", 3, None)),
}


def is_clear(values):
    return np.isfinite(values) & (values >= -1) & (values <= 1)


def apply_calibration(values, coefficients):
    """Apply a validated affine transform and retain the input nodata values."""
    values = np.asarray(values, dtype=np.float32)
    if coefficients is None or tuple(coefficients) == IDENTITY:
        return values
    slope, intercept = coefficients
    return np.where(is_clear(values), np.clip(values * slope + intercept, -1, 1), values)


def hls_product(record):
    families = {part for item in record.get("sourceIds", [])
                for part in item.split(".") if part in ("L30", "S30")}
    return next(iter(families)) if len(families) == 1 else None


def matched_values(source, target, samples, lag, observations, product):
    target = [(day, index) for day, index in target
              if not product or hls_product(observations[index]) == product]
    target_days = [day for day, _ in target]
    window = timedelta(days=lag)
    pairs = []
    for day, index in source:
        first = bisect_left(target_days, day - window)
        last = bisect_right(target_days, day + window)
        for other_day, other_index in target[first:last]:
            pairs.append((abs((day - other_day).days), day, other_day, index, other_index))
    used_source, used_target = set(), set()
    for _, day, other_day, index, other_index in sorted(pairs):
        if day in used_source or other_day in used_target:
            continue
        left, right = samples(index), samples(other_index)
        if left.shape != right.shape:
            raise ValueError("Sensor calibration samples must use the same grid.")
        common = np.flatnonzero(is_clear(left) & is_clear(right))
        if common.size < MIN_CELLS:
            continue
        if common.size > MAX_CELLS_PER_MATCH:
            strata = np.linspace(0, common.size - 1, num=MAX_CELLS_PER_MATCH, dtype=np.intp)
            common = common[strata]
        used_source.add(day)
        used_target.add(other_day)
        yield day, other_day, left[common], right[common]


def fit_affine(matches):
    left = np.concatenate([match[2] for match in matches]).astype(np.float64)
    right = np.concatenate([match[3] for match in matches]).astype(np.float64)
    if np.percentile(left, 90) - np.percentile(left, 10) < 0.08:
        return None
    # Pixel counts within a date are not independent replicates. Weight each
    # matched date pair equally and downweight extreme residuals within it.
    base = np.concatenate([np.full(match[2].size, 1 / match[2].size) for match in matches])
    design = np.column_stack((left, np.ones_like(left)))
    weights = base
    for _ in range(6):
        scale = np.sqrt(weights)
        result = np.linalg.lstsq(design * scale[:, None], right * scale, rcond=None)[0]
        residual = np.abs(right - design @ result)
        cutoff = max(0.01, 1.345 * 1.4826 * np.median(residual))
        weights = base * np.minimum(1, cutoff / np.maximum(residual, cutoff))
    slope, intercept = map(float, result)
    if not (0.5 <= slope <= 1.5 and abs(intercept) <= 0.25):
        return None
    return slope, intercept


def holdout_groups(matches):
    years = defaultdict(list)
    for index, (day, _, _, _) in enumerate(matches):
        years[day.year].append(index)
    if len(years) >= 3 and all(len(matches) - len(indices) >= 4 for indices in years.values()):
        return list(years.values()), "whole years"
    return [group.tolist() for group in np.array_split(np.arange(len(matches)), 3)], "contiguous date blocks"


def metrics(matches, coefficients):
    errors = []
    seasons = defaultdict(list)
    for (day, _, left, right), transform in zip(matches, coefficients):
        residuals = apply_calibration(left, transform) - right
        signed = float(np.mean(residuals))
        errors.append((signed, float(np.mean(np.abs(residuals))), float(np.mean(residuals ** 2))))
        seasons[(day.month % 12) // 3].append(signed)
    bias, mae, mse = np.mean(errors, axis=0)
    labels = ("winter", "spring", "summer", "autumn")
    seasonal = {labels[key]: {"matches": len(values), "bias": float(np.mean(values))}
                for key, values in sorted(seasons.items())}
    return {"bias": float(bias), "mae": float(mae), "rmse": float(np.sqrt(mse)),
            "seasonalBias": float(np.mean([abs(item["bias"]) for item in seasonal.values()])),
            "seasons": seasonal}


def validate_bridge(matches, published):
    if len(matches) < MIN_DATES:
        return None, {"status": "insufficient paired dates"}
    folds, holdout = holdout_groups(matches)
    heldout_coefficients = [None] * len(matches)
    for group in folds:
        withheld = set(group)
        coefficients = fit_affine([match for i, match in enumerate(matches) if i not in withheld])
        for i in group:
            heldout_coefficients[i] = coefficients
    candidates = {"identity": metrics(matches, [IDENTITY] * len(matches))}
    transforms = {"identity": IDENTITY}
    if published is not None:
        candidates["roy2016"] = metrics(matches, [published] * len(matches))
        transforms["roy2016"] = published
    if all(coefficients is not None for coefficients in heldout_coefficients):
        full = fit_affine(matches)
        if full is not None:
            candidates["localAffine"] = metrics(matches, heldout_coefficients)
            transforms["localAffine"] = full
    baseline = candidates["identity"]

    # Prioritize the bias between seasons. A correction must improve this
    # measure by a measurable amount without raising the date-weighted MAE.
    viable = [name for name, result in candidates.items() if name != "identity"
              and result["seasonalBias"] < baseline["seasonalBias"] - 0.001
              and abs(result["bias"]) <= abs(baseline["bias"]) + 0.001
              and result["mae"] <= baseline["mae"]]
    selected = min(viable, key=lambda name: (candidates[name]["seasonalBias"],
                                            abs(candidates[name]["bias"]), candidates[name]["mae"]),
                   default="identity")
    return transforms[selected], {
        "status": "validated", "selected": selected, "coefficients": list(transforms[selected]),
        "heldOutBy": holdout, "foldSizes": [len(group) for group in folds], "validation": candidates,
        **({"publishedCandidate": ROY_STUDY} if published is not None else {}),
    }


def calibrate_sources(observations, sample, progress=None):
    """Return reference-connected coefficients and a held-out evidence report.

    Each record has an ISO date and a family. The sample callback supplies the
    same spatially systematic, QA-screened sample of each dated raster.
    """
    observations = list(observations)
    by_family = defaultdict(list)
    for index, record in enumerate(observations):
        by_family[record["family"]].append((date.fromisoformat(record["date"]), index))
    for dated in by_family.values():
        dated.sort()

    @lru_cache(maxsize=256)
    def samples(index):
        return np.asarray(sample(observations[index]), dtype=np.float32).ravel()

    reference = next((family for family in REFERENCE_ORDER if family in by_family), None)
    transforms = {reference: IDENTITY} if reference else {}
    paths = {reference: [reference]} if reference else {}
    bridges = []
    tested = set()
    total = sum(target in by_family for family, options in LINKS.items()
                if family in by_family for target, _, _ in options)
    while True:
        connected = len(transforms)
        for family, targets in LINKS.items():
            if family in transforms or family not in by_family:
                continue
            for target, lag, product in targets:
                if target not in transforms or (family, target) in tested:
                    continue
                tested.add((family, target))
                if progress:
                    progress(stage="Checking sensors on held-out dates", done=len(bridges), total=total,
                             progressUnit="possible sensor comparisons checked", detail=f"{family} to {target}")
                matches = sorted(matched_values(by_family[family], by_family[target], samples, lag,
                                                observations, product), key=lambda match: match[0])
                published = ROY_SURFACE_NDVI if (family, target) == ("landsat-7", "landsat-8") else None
                coefficients, result = validate_bridge(matches, published)
                bridges.append({"from": family, "to": target, "hlsProduct": product, "maxLagDays": lag,
                                "matchedDates": len(matches),
                                "matchups": [{"source": day.isoformat(), "target": other.isoformat(),
                                              "sampleCells": int(left.size)}
                                             for day, other, left, _ in matches], **result})
                if coefficients is not None:
                    slope, intercept = coefficients
                    scale, offset = transforms[target]
                    transforms[family] = (scale * slope, scale * intercept + offset)
                    paths[family] = [family, *paths[target]]
                    break
        if len(transforms) == connected:
            break

    return transforms, {
        "reference": reference, "bridges": bridges,
        "sourceTransforms": {family: {"path": paths[family], "coefficients": list(coefficients)}
                             for family, coefficients in transforms.items()},
        "unlinkedFamilies": sorted(by_family.keys() - transforms.keys()),
    }
