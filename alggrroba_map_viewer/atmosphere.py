"""Atmosphere layers and hourly samples from a published CERRA fog history.

All times are selected on the same Madrid calendar as the fog maps. The
weather grid is in metres above *model* ground. Terrain mode reuses the saved
hourly fog model, including its 0.2 °C adjustments and 0.5 % humidity steps.
No on-demand network or GIS work is done while browsing.
"""
from datetime import date
from functools import lru_cache
import re
from zipfile import BadZipFile

import numpy as np

import fog_cerra as cerra
from fog_cds_fetch import coordinates
from fog_history import BLOCK, periods, values as history_values
from fog_jobs import BASE
from fog_model import _from
from fog_physics import (AIR_VALID, INVERSION, LIFT, WIND_VALID, WINDWARD,
                         _blend, _paired, unpack, weights)
from fog_reader import _available, _check, terrain

_AIR = ["#253647", "#445f89", "#508db2", "#50c4c0", "#cbf5d4"]
_HEAT = ["#454d92", "#4786b6", "#78c5c6", "#f0e2b1", "#e89a5c", "#b74747"]
SCALES = {
    **{"atm"+k: ("°C", [-10, 0, 10, 20, 30, 40], _HEAT) for k in ("temp", "dew", "localtemp")},
    **{"atm"+k: ("%", [30, 55, 75, 90, 100], _AIR) for k in ("humidity", "localhumidity")},
    **{"atm"+k: ("%", [0, 25, 50, 75, 100], _AIR)
       for k in ("low", "cloud", "inversion", "cold", "exposure", "lift", "share")},
    "atmspread": ("°C", [0, 2, 5, 10, 20], _AIR[::-1]),
    "atmspeed": ("m/s", [0, 2, 4, 8, 15], _AIR),
    "atmdirection": ("°", [0, 90, 180, 270, 360], ["#66ddf5", "#89db96", "#ffd080", "#ce9efa", "#66ddf5"]),
    "atmliquid": ("g/kg", [0, .01, .05, .1, .5], _AIR),
    "atmsolar": ("W/m²", [0, 200, 400, 600, 800, 1000], _HEAT),
    "atmvpd": ("kPa", [0, .5, 1, 2, 3, 5], _HEAT),
}
FLAGS = {"inversion": (AIR_VALID, INVERSION), "lift": (WIND_VALID, LIFT), "exposure": (WIND_VALID, WINDWARD)}
LOCAL = ("localtemp", "localhumidity", "vpd", "cold", *FLAGS)
LEVELS = {
    **{key: (2, *cerra.LEVELS) for key in ("temp", "humidity", "dew", "spread")},
    "liquid": cerra.LEVELS, "speed": (10,), "direction": (10,),
    "low": (0,), "cloud": (0,), "solar": (0,), **{key: (2,) for key in LOCAL},
}
THRESHOLD = ("above", "below")
CHUNK = 1_000_000  # cell-hours, independent of the selected number of years
ASSET = re.compile(
    r"fog-a2-([0-9a-f]{16})-([0-9a-f]{12})-([a-z]+)-([0-9]{1,3})-([a-z]+)-([a-z]+)-"
    r"(m?[0-9]{1,4}(?:\.[0-9]{1,6})?)-([0-9]{8})-([0-9]{8})-([0-9a-f]{1,3})-([0-9]{1,2})"
)


def validate(opts):
    """Check user settings before opening any archive path."""
    if not isinstance(opts, dict):
        raise ValueError("Choose atmosphere map settings.")
    for key, pattern in (("scope", r"[0-9a-f]{16}"), ("revision", r"[0-9a-f]{12}")):
        if not isinstance(opts.get(key), str) or not re.fullmatch(pattern, opts[key]):
            raise ValueError("Reload the published CERRA area.")
    field, level, mode = (opts.get(k) for k in ("field", "level", "mode"))
    if not isinstance(field, str) or field not in LEVELS or type(level) is not int or level not in LEVELS[field]:
        raise ValueError("Choose a supported atmospheric variable and measurement height.")
    if mode not in (("terrain",) if field in LOCAL else ("grid", "blend")):
        raise ValueError("Choose a compatible atmosphere display mode.")
    method, limit = opts.get("aggregation", "mean"), opts.get("threshold", 0)
    if (method not in ("mean", "min", "max", *THRESHOLD)
            or (field in ("direction", "cold", *FLAGS) and method != "mean")
            or type(limit) not in (int, float) or not -10000 < limit < 10000):
        raise ValueError("Choose a valid atmospheric summary and threshold.")
    if not all(isinstance(opts.get(k), str) for k in ("first", "last")):
        raise ValueError("Choose a start and end date.")
    first, last = (date.fromisoformat(opts[k]) for k in ("first", "last"))
    months, hour = opts.get("months", list(range(1, 13))), opts.get("hour", 24)
    if (not 2021 <= first.year <= last.year <= 2025 or first > last
            or not isinstance(months, (list, tuple)) or not months
            or not all(type(m) is int and 1 <= m <= 12 for m in months)
            or type(hour) is not int or not 0 <= hour <= (50 if first == last else 24)):
        raise ValueError("Choose valid months and hours within 2021–2025.")
    return dict(opts, aggregation=method, threshold=limit, first=first.isoformat(), last=last.isoformat(),
                months=list(months), hour=hour)


def parse(asset):
    match = ASSET.fullmatch(asset) if isinstance(asset, str) else None
    if not match:
        raise ValueError("Unknown atmosphere map.")
    scope, revision, field, level, mode, method, limit, first, last, mask, hour = match.groups()
    return validate(dict(scope=scope, revision=revision, field=field, level=int(level), mode=mode,
                         aggregation=method, threshold=float(limit.replace("m", "-")), first=first, last=last,
                         months=[m+1 for m in range(12) if int(mask, 16) & (1 << m)], hour=int(hour)))


def _publication(root, opts):
    folder = root / BASE / opts["scope"]
    info = _check(root, folder, "history", opts["revision"])
    _available(info, opts["first"], opts["last"])
    return folder, info


@lru_cache(maxsize=4)
def _neighbours(area, lat, lon):
    y, x = coordinates(area)
    return weights(dict(lon=x, lat=y), dict(lat=np.frombuffer(lat, "f8"), lon=np.frombuffer(lon, "f8")))


def _refs(cells, indices):
    return _neighbours(tuple(cerra.AREA), *(np.asarray(cells[key][indices], "f8").tobytes() for key in ("lat", "lon")))


@lru_cache(maxsize=10)
def _component(path, stamp, digest, key):
    """Cache only requested members of a verified archive (at most ~95 MB)."""
    try:
        with np.load(path, allow_pickle=False) as data:
            if (str(data["month"]) != stamp or str(data["version"]) != cerra.VERSION
                    or not np.array_equal(data["levels"], cerra.LEVELS) or not np.array_equal(data["area"], cerra.AREA)):
                raise ValueError("Wrong CERRA grid or month.")
            out = data[key]
        shape = (cerra._cells(),)
        if key != "height":
            shape += (len(cerra._origins(stamp))*3,)
            if key in ("level_t", "level_d", "liquid"):
                shape += (len(cerra.LEVELS),)
        if out.shape != shape or out.dtype != np.float32:
            raise ValueError("Unexpected CERRA field layout.")
        return out
    except (OSError, EOFError, KeyError, ValueError, BadZipFile) as exc:
        raise ValueError(f"Damaged CERRA weather for {stamp}. Resume preparation.") from exc


def _weather(root, stamp, files, opts, times):
    """Read UTC hours by valid time. Forecast-only hour 00 belongs to the preceding file."""
    path = root / cerra.FOLDER
    level, field = opts["level"], opts["field"]

    def read(month, key):
        if not cerra._intact(path, month, files):
            raise ValueError(f"Missing CERRA weather for {month}. Resume preparation.")
        array = _component(path / (month+".npz"), month, files[month]["sha256"], key)
        return array[:, :, cerra.LEVELS.index(level)] if array.ndim == 3 else array

    def get(key):
        data = read(stamp, key)
        if key not in cerra.FORECAST_ONLY:
            return data[:, times]
        values = data[:, times-1]
        if times[0] == 0:
            i = cerra.MONTHS.index(stamp)
            previous = cerra.MONTHS[i-1] if i else cerra.WARMUP
            values[:, 0] = read(previous, key)[:, -1]
        return values

    if field in ("speed", "direction"):
        return get("u"), get("v")
    if field in ("low", "cloud", "liquid", "solar"):
        return (get(field),)
    prefix = "" if level == 2 else "level_"
    if field == "temp":
        return (get(prefix+"t"),)
    if field == "dew":
        return (get(prefix+"d"),)
    pair = (get(prefix+"t"), get(prefix+"d"))
    if field in ("localtemp", "vpd"):
        return (*pair, read(cerra.WARMUP, "height")[:, None])
    return pair



def _complete_blend(field, refs, ratios):
    """Same float32 arithmetic as fog_physics._blend for finite inputs.

    All hours use the same denominator. Keep the four weighted rows in
    small strips so a month of high-resolution cells fits in working memory.
    """
    field = np.ascontiguousarray(field)
    out = np.empty((len(refs), field.shape[1]), "f")
    total = ratios.sum(axis=1, keepdims=True)
    step = max(1, 64_000 // field.shape[1])
    for start in range(0, len(refs), step):
        rows = slice(start, start+step)
        i, w = refs[rows], ratios[rows]
        result = field[i[:, 0]]
        result *= w[:, :1]
        for column in range(1, refs.shape[1]):
            part = field[i[:, column]]
            part *= w[:, column, None]
            result += part
        result /= total[rows]
        out[rows] = result
    return out


def _convert(field, data, refs):
    if refs is not None:
        if all(np.isfinite(v).all() for v in data):
            # Local temperature uses T only, but the dew point and model
            # ground must still be checked for matching spatial support.
            if field in ("localtemp", "vpd"):
                return _complete_blend(data[0], *refs)
            data = tuple(_complete_blend(v, *refs) for v in data)
        elif len(data) == 1:
            return _blend(data[0], *refs)
        else:
            data, _ = _paired(data, *refs)
    if len(data) == 1 or field == "localtemp" or field == "vpd":
        return data[0]
    a, b = data
    if field in ("speed", "direction"):
        speed = np.hypot(a, b)
        return speed if field == "speed" else np.where(speed >= .5, _from(a, b), np.nan)
    if field == "spread":
        return np.maximum(a-b, 0)
    # Relative to liquid water, as in the fog model, including cold hours.
    return 100 * np.minimum(1, np.exp(17.625 * (b / (243.04+b) - a / (243.04+a))))


@lru_cache(maxsize=2)
def _packed(path, revision, key):
    # The published arrays are uint8, at most 74.4 MB for a full 30 m site.
    with np.load(path, allow_pickle=False) as data:
        return data[key]


@lru_cache(maxsize=56)
def _flag_block(path, revision, index):
    # One overview month fits (at most ~43 MB). Consecutive hourly frames
    # reuse it, while a probe only needs its own 512-row section.
    with np.load(path, allow_pickle=False) as data:
        return data[f"flags{index}"]


def _flag_values(path, revision, rows, times, field):
    """Read only the 512-cell flag blocks containing the requested sites."""
    support, bit = FLAGS[field]
    out = np.empty((len(rows), len(times)), "u1")
    blocks = rows // BLOCK
    for i in np.unique(blocks):
        selected = np.flatnonzero(blocks == i)
        flags = _flag_block(path, revision, i)[np.ix_(rows[selected] % BLOCK, times)]
        out[selected] = np.where(flags & support, np.where(flags & bit, 100, 0), 255)
    return out


def _terrain_parts(folder, info, cells, indices, stamp):
    """Translate subset indices to rows of the separately published core/ring."""
    inside = cells["inside"]
    for name, mask in (("core", inside), ("ring", ~inside)):
        if name == "ring" and not info["contextReady"]:
            continue
        take = np.flatnonzero(mask[indices])
        if take.size:
            rows = mask.cumsum()[indices[take]]-1
            yield folder / info["cache"] / f"{name}-{stamp}.npz", take, rows


def _local(field, inputs, air):
    if field == "localhumidity":
        return unpack("humidity", inputs["humidity"])
    # The same blended 2 m reference as fog_physics._vertical. Avoid
    # reconstructing six vertical levels for every cell during playback.
    temp = air + unpack("adjustment", inputs["adjustment"])
    if field == "localtemp":
        return temp
    humidity = unpack("humidity", inputs["humidity"])
    return .61094 * np.exp(17.625 * temp / (243.04+temp)) * np.maximum(0, 1-humidity/100)


def _series(root, cells, opts, indices, folder, info, *, sources=False):
    """With sources=True, reduce grid values once for all display pixels."""
    field = opts["field"]
    flags = field in FLAGS
    local = field in LOCAL
    raw = not local or field in ("localtemp", "vpd")
    files = cerra._index(root / cerra.FOLDER)["files"] if raw else {}
    refs = _refs(cells, indices) if raw and not sources else None
    grid = opts["mode"] == "grid"
    size = cerra._cells() if sources else len(indices)
    step = max(1, CHUNK // size)
    inactive = None if sources or info["contextReady"] else ~cells["inside"][indices]
    for stamp, _, times, utc in periods(opts):
        if raw:
            # Validate and slice the small source grid once per month, even
            # when the much larger terrain output needs many time chunks.
            fields = _weather(root, stamp, files, opts, times)
        parts = []
        if local and field != "cold":
            for path, take, rows in _terrain_parts(folder, info, cells, indices, stamp):
                if flags:
                    parts.append((take, _flag_values(path, info["revision"], rows, times, field)))
                else:
                    parts.append((take, rows, path))
        for start in range(0, len(times), step):
            cut = slice(start, start+step)
            selected = times[cut]
            if raw:
                data = tuple(v if v.shape[1] == 1 else v[:, cut] for v in fields)
                values = _convert(field, data, None if grid else refs)
                if grid and not sources:
                    values = values[refs[0][:, 0]]
            if field == "cold":
                values = np.broadcast_to(cells["cold"][indices, None]*100, (size, len(selected))).copy()
            elif flags:
                values = np.full((size, len(selected)), np.nan, "f")
                for take, block in parts:
                    v = block[:, cut]
                    values[take] = np.where(v == 255, np.nan, v)
                if field == "exposure":
                    values *= cells["exposure"][indices, None]
            elif local:
                out = np.full((size, len(selected)), np.nan, "f")
                for take, rows, path in parts:
                    keys = ("humidity", "adjustment") if field == "vpd" else (
                        "humidity" if field == "localhumidity" else "adjustment",)
                    inputs = {k: _packed(path, info["revision"], k)[np.ix_(rows, selected)] for k in keys}
                    out[take] = _local(field, inputs, values[take] if raw else None)
                values = out
            if inactive is not None:
                values[inactive] = np.nan
            yield utc[cut], values.astype("f", copy=False)


def series(root, cells, opts, indices):
    """Yield (UTC hour offsets from 2021-01-01, raw hourly values[site, time]).

    The caller's order, including repeated site indices, is preserved. Map
    thresholds and time aggregation are deliberately left to the caller.
    """
    opts = validate(opts)
    indices = np.asarray(indices)
    if (indices.ndim != 1 or not indices.size or indices.dtype.kind not in "iu"
            or indices.min() < 0 or indices.max() >= len(cells["inside"])):
        raise ValueError("Choose locations inside the published area.")
    folder, info = _publication(root, opts)
    yield from _series(root, cells, opts, indices, folder, info)


def _reduce(blocks, size, opts):
    method = opts["aggregation"]
    direction = opts["field"] == "direction"
    total, count = np.zeros(size), np.zeros(size, "i4")
    if direction:
        cosine = np.zeros(size)
    if method in ("min", "max"):
        total[:] = np.nan
        reduce = np.fmin if method == "min" else np.fmax
    for _, values in blocks:
        if method in ("min", "max"):
            total = reduce(total, reduce.reduce(values, axis=1))
            continue
        valid = np.isfinite(values)
        complete = valid.all()
        count += values.shape[1] if complete else valid.sum(axis=1)
        sum_rows = np.sum if complete else np.nansum
        if direction:
            radians = np.deg2rad(values.astype("f8"))
            total += sum_rows(np.sin(radians), axis=1)
            cosine += sum_rows(np.cos(radians), axis=1)
        elif method in THRESHOLD:
            test = np.greater if method == "above" else np.less
            total += 100 * test(values, opts["threshold"]).sum(axis=1)
        else:
            total += sum_rows(values, axis=1, dtype="f8")
    if method in ("min", "max"):
        return total
    if direction:
        angle = np.degrees(np.arctan2(total, cosine)) % 360
        angle[angle == 360] = 0  # round-off at north
        return np.where(np.hypot(total, cosine) > 1e-6*count, angle, np.nan)
    return np.divide(total, count, out=np.full(size, np.nan), where=count > 0)


def _linear_mean(root, cells, opts, indices, folder, info):
    """Means commute with interpolation only where spatial support is fixed."""
    refs = _refs(cells, indices)
    points = np.zeros(cerra._cells())
    total, count = np.zeros(len(indices)), np.zeros(len(indices), "i4")
    for _, values in _series(root, cells, opts, indices, folder, info, sources=True):
        complete = np.isfinite(values).all(axis=0)
        points += values[:, complete].sum(axis=1, dtype="f8")
        count += complete.sum()
        # Missing neighbours change the denominator at that hour. Evaluate
        # only these columns individually, to match the hourly series.
        gaps = np.flatnonzero(~complete)
        step = max(1, CHUNK // len(indices))
        for i in range(0, len(gaps), step):
            block = _blend(values[:, gaps[i:i+step]], *refs)
            total += np.nansum(block, axis=1, dtype="f8")
            count += np.isfinite(block).sum(axis=1)
    total += _blend(points, *refs)
    return np.divide(total, count, out=np.full(len(indices), np.nan), where=count > 0)


@lru_cache(maxsize=64)
def _frame(root, asset, cache, context):
    """Keep 60 monthly numeric frames for replay, without retaining tile images.

    Only the values survive here, under 52 MB even for 64 maximum-size sites.
    The caller checks the publication before every lookup.
    """
    opts = parse(asset)
    folder = root / BASE / opts["scope"]
    info = dict(revision=opts["revision"], cache=cache, contextReady=context)
    cells = terrain(folder)
    field, mode = opts["field"], opts["mode"]
    indices = np.arange(len(cells["inside"]))
    if mode == "grid":
        blocks = _series(root, cells, opts, indices, folder, info, sources=True)
        values = _reduce(blocks, cerra._cells(), opts)[_refs(cells, indices)[0][:, 0]]
    elif (mode == "blend" and opts["aggregation"] == "mean"
          and field in ("temp", "dew", "spread", "low", "cloud", "liquid", "solar")):
        values = _linear_mean(root, cells, opts, indices, folder, info)
    elif field in FLAGS and opts["hour"] == 24 and opts["first"][:7] != opts["last"][:7]:
        # Use the fog model's existing whole-month summary fast path.
        values = history_values(folder, cells, info, dict(opts, type="all", quantity=field))
    elif field == "cold":
        values = cells["cold"] * 100
    else:
        values = _reduce(_series(root, cells, opts, indices, folder, info), len(indices), opts)
    if not info["contextReady"]:
        values[~cells["inside"]] = np.nan
    values.setflags(write=False)
    return values


def resolve(root, asset):
    opts = parse(asset)
    folder, info = _publication(root, opts)
    values = _frame(root, asset, info["cache"], info["contextReady"])
    scale = "atmshare" if opts["aggregation"] in THRESHOLD else "atm"+opts["field"]
    return terrain(folder), values, scale
