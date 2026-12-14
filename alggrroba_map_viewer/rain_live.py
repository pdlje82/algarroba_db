"""Read-only, on-demand municipal rainfall analysis for tiles and the pixel inspector."""
from array import array
from collections import Counter
from contextlib import closing
from datetime import date
from functools import lru_cache
from math import isfinite, nan, sqrt
from pathlib import Path
import re
from statistics import NormalDist
from threading import Lock

from archive import readonly
from rain_periods import ANNUAL, MIN_TREND, complete_periods, validate_rain, year_range
import regional_rain as rain

# The selection affects clipping only. Cache one numerical surface for every selection.
_request = re.compile(r"rg-([a-f0-9]{1,32})-rainlive-(trend|relative|trenddim|relativedim|confidence|difference|share|total)"
                      r"-([1-9abc]{1,12})-([0-9]{8})-([0-9]{16})")
_lock = Lock()
_critical = NormalDist().inv_cdf(.975)


@lru_cache(maxsize=1)
def _monthly(version):
    with closing(readonly(version[0])) as db:
        return {date.fromisoformat(day): rain._unpack(values) for day, values in db.execute(
            "SELECT day, amounts FROM frames WHERE cadence='monthly' ORDER BY day")}


@lru_cache(maxsize=6)
def totals(version, months):
    source = _monthly(version)
    return {year: array("d", map(sum, zip(*(source[d] for d in dates))))
            for year, dates in complete_periods(source, months).items()}


def slope(pairs):
    """Sen slope and pointwise 95% rank bounds, in mm per decade. Years are distinct."""
    n = len(pairs)
    if n < MIN_TREND:
        return nan, nan, nan
    slopes = sorted((b - a) / (y - x) for i, (x, a) in enumerate(pairs) for y, b in pairs[i+1:])
    count = len(slopes)
    ties = sum(k * (k - 1) * (2 * k + 5) for k in Counter(v for _, v in pairs).values() if k > 1)
    spread = _critical * sqrt((n * (n - 1) * (2 * n + 5) - ties) / 18)
    lower = max(0, round((count - spread) / 2) - 1)
    upper = min(count - 1, round((count + spread) / 2))
    middle = (slopes[(count-1)//2] + slopes[count//2]) / 2
    return middle * 10, slopes[lower] * 10, slopes[upper] * 10


@lru_cache(maxsize=6)
def _trends(version, months, interval):
    data = totals(version, months)
    years = year_range(data, interval)
    result = {k: [] for k in ("values", "lower", "upper", "years", "mean")}
    for series in zip(*(data[y] for y in years)):
        pairs = [(year, v) for year, v in zip(years, series) if isfinite(v)]
        estimate, lower, upper = slope(pairs)
        mean = sum(v for _, v in pairs) / len(pairs) if pairs else nan
        for field, value in zip(result.values(), (estimate, lower, upper, len(pairs), mean)):
            field.append(value)
    return result


def _means(data, interval):
    years = year_range(data, interval)
    return [sum(seq) / len(years) for seq in zip(*(data[y] for y in years))]


@lru_cache(maxsize=16)
def compute(version, mode, months, trend, a, b):
    if mode == "total":
        data = totals(version, months)
        year_range(data, trend)
        return dict(values=data[trend[0]])
    if mode in ("difference", "share"):
        def block(interval):
            values = _means(totals(version, months), interval)
            if mode == "share":
                annual = _means(totals(version, ANNUAL), interval)
                return [100 * v / total if total > 0 else nan for v, total in zip(values, annual)]
            return values
        earlier, later = block(a), block(b)
        return dict(earlier=earlier, later=later, values=[y-x for x, y in zip(earlier, later)])

    fields = _trends(version, months, trend)
    output = dict(fields)
    if mode.startswith("relative"):
        for key in ("values", "lower", "upper"):
            output[key] = [100 * v / m if m > 0 else nan for v, m in zip(fields[key], fields["mean"])]
    if mode == "confidence" or mode.endswith("dim"):
        signs = [nan if not isfinite(lo) else 1 if lo > 0 else -1 if hi < 0 else 0
                 for lo, hi in zip(output["lower"], output["upper"])]
        if mode == "confidence":
            output["values"] = signs
        else:
            output["uncertain"] = [s == 0 for s in signs]
    return output


def _surface(root, asset):
    from regional_runtime import decode
    match = _request.fullmatch(asset)
    if not match:
        raise ValueError("Invalid live rainfall map.")
    key, mode, digits, trend, periods = match.groups()
    months = tuple(int(d, 16) for d in digits)
    trend = (int(trend[:4]), int(trend[4:]))
    a, b = (int(periods[:4]), int(periods[4:8])), (int(periods[8:12]), int(periods[12:]))
    settings = dict(months=list(months), periodA=list(a), periodB=list(b))
    if mode != "total":
        settings["trend"] = list(trend)
    elif trend[0] != trend[1]:
        raise ValueError("Choose one rainfall year.")
    validate_rain(settings)
    if mode == "share" and months not in ((1, 2, 12), (3, 4, 5), (6, 7, 8), (9, 10, 11)):
        raise ValueError("Select one season within the calendar year.")
    version = rain._version(Path(root) / rain.ARCHIVE)
    codes, _ = rain._selection(version, decode(key), "monthly")
    # Avoid computing the same surface simultaneously for the first batch of map tiles.
    with _lock:
        fields = compute(version, mode, months, trend, a, b)
    return version, codes, mode.removesuffix("dim"), months, fields


def tile(root, asset, z, x, y):
    version, codes, mode, months, fields = _surface(root, asset)
    meta = rain._metadata(version)
    if mode in ("total", "confidence"):
        palette = meta["periods"]["annual" if mode == "total" else mode]["palette"]
    else:
        factor = max(6, len(months)) / 12
        limit = dict(trend=100 * factor, relative=20, share=10, difference=200 * factor)[mode]
        source = meta["periods"]["trend"]["palette"]
        palette = [(v * limit / source[-1][0], color) for v, color in source]
    return rain.render_grid(version, codes, meta["grid"], fields["values"], palette, z, x, y,
                            uncertain=fields.get("uncertain"))


def pixel(root, asset, lon, lat):
    version, codes, mode, _, fields = _surface(root, asset)
    i = rain._point_index(version, codes, lon, lat)
    unit = dict(trend="mm/decade", relative="%/decade", confidence="class",
                share="percentage points", difference="mm", total="mm")[mode]
    result = dict(available=True, lon=lon, lat=lat, width=1, height=1, x=[.5, 1e7, 0, 0, 0, 0],
                  y=[.5, 0, 1e7, 0, 0, 0], unit=unit)
    if mode == "confidence":
        result["labels"] = {-1: "Drier", 0: "Unresolved", 1: "Wetter"}
    for key, values in fields.items():
        result[key] = [values[i] if i is not None and isfinite(values[i]) else None]
    return result
