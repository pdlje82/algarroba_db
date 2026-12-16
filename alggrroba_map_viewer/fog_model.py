"""Screen for weather favouring fog. The thresholds are teaching assumptions.

The signs of the effects follow the Met Office's description of fog types
(https://weather.metoffice.gov.uk/learn-about/weather/types-of-weather/fog).
They are not fitted to visibility or deposition measurements. In particular,
a drop in local air temperature is only a proxy for advection over colder
ground. We do not infer a trajectory, a cloud base or a surface temperature.

All times are UTC. Each weather series is screened once before combining it
with small blocks of terrain cells. No hourly raster archive is needed.
"""

from datetime import date

import numpy as np


_ORIGIN = date(2021, 1, 1)
_TYPES = ("radiation", "advection", "orographic")
_WINDS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW", "Calm")
_CALM = .5
# Cap the largest cell × hour intermediate at about 800 KiB in float32.
_BLOCK = 200_000


def _clock(opts, size, full=False):
    first = date.fromisoformat(opts.get("first", "2021-01-01"))
    last = date.fromisoformat(opts.get("last", "2025-12-31"))
    start = max(0, (first - _ORIGIN).days * 24)
    stop = min(size, ((last - _ORIGIN).days + 1) * 24)
    hour = 24 if full else opts.get("hour", 24)
    times = np.arange(start, stop) if hour == 24 else np.arange(start + hour, stop, 24)
    if not full and "months" in opts and len(opts["months"]) < 12:
        times = times[np.isin(_months(times) + 1, opts["months"])]
    return times


def _months(times):
    days = np.datetime64(_ORIGIN) + times // 24
    return days.astype("datetime64[M]").astype(int) % 12


def _from(u, v):
    """10 m wind components point towards, bearings report where it came from."""
    return np.degrees(np.arctan2(-u, -v)) % 360


def _rose(u, v):
    """Eight 45° sectors centred clockwise from north, plus calm hours."""
    bins = ((_from(u, v) + 22.5) // 45).astype(int) % 8
    bins[np.hypot(u, v) < _CALM] = 8
    return np.bincount(bins, minlength=9)


def _atmosphere(raw, quantity):
    if quantity in ("humidity", "spread"):
        t, d = raw["t"], raw["d"]
        if quantity == "spread":
            series = np.maximum(0, t - d)
        else:
            # Magnus approximation over water at each hour before averaging.
            series = 100 * np.minimum(1, np.exp(17.625 * (d / (243.04 + d) - t / (243.04 + t))))
    elif quantity == "speed":
        series = np.hypot(raw["u"], raw["v"])
    elif quantity == "cloud":
        series = raw["low"]
    elif quantity == "direction":
        u, v = raw["u"], raw["v"]
        ok = np.isfinite(u) & np.isfinite(v)
        if u.size == 1:
            return _from(u[0], v[0]) if ok[0] and np.hypot(u[0], v[0]) >= _CALM else np.nan
        # A long-term vector mean can cancel out even on windy days. Give
        # every moving hour a vote and omit ties rather than favouring north.
        sectors = _rose(u[ok], v[ok])[:8]
        winners = np.flatnonzero(sectors == sectors.max())
        return winners[0] * 45 if winners.size == 1 else np.nan
    else:
        raise ValueError("Unknown fog map quantity.")
    good = series[np.isfinite(series)]
    return good.mean(dtype=float) if good.size else np.nan


def _project(terrain, cells, u, v):
    # Terrain aspect faces downhill, so air blowing from that bearing rises.
    aspect = np.radians(terrain["aspect"][cells, None])
    slope = -np.sin(np.radians(terrain["slope"][cells, None]))
    lift = np.sin(aspect) * slope * u
    lift += np.cos(aspect) * slope * v
    return lift


def _wind_map(terrain, cells, raw, quantity):
    u, v = raw["u"], raw["v"]
    speed = np.hypot(u, v)
    good = np.isfinite(speed)
    n = good.sum()
    if not n:
        return np.nan
    if quantity == "exposure":
        # Count non-calm winds within ±90° of the downhill bearing. Sorting
        # once avoids projecting five years of winds for each slope.
        moving = good & (speed >= _CALM)
        bearings = _from(u[moving], v[moving])
        circle = np.sort(np.r_[bearings, bearings + 360])
        start = (terrain["aspect"][cells] - 90) % 360
        count = np.searchsorted(circle, start + 180) - np.searchsorted(circle, start, side="right")
        return np.where(terrain["slope"][cells] > 0, count * (100 / n) * terrain["exposure"][cells], 0)
    # The lift map uses the same upslope-flow test as the orographic screen.
    u, v = u[good], v[good]
    out = np.empty(cells.size)
    block = max(1, _BLOCK // n)
    for i in range(0, cells.size, block):
        lift = _project(terrain, cells[i:i + block], u, v)
        out[i:i + block] = 100 * (lift >= .2).mean(axis=1)
    return out


def _screen(weather, index, times, raw, kind):
    """Separate the valid denominator from hours that could pass anywhere."""
    if kind not in ("all", *_TYPES):
        raise ValueError("Unknown fog mechanism.")
    spread = np.maximum(0, raw["t"] - raw["d"])
    speed = np.hypot(raw["u"], raw["v"])
    valid = np.isfinite(spread) & np.isfinite(speed)
    candidates = {}
    if kind in ("all", "radiation"):
        valid &= np.isfinite(raw["solar"]) & np.isfinite(raw["cloud"])
        candidates[1] = (raw["solar"] <= 10) & (raw["cloud"] <= 50) & (speed <= 3) & (spread <= 2.5)
    if kind in ("all", "advection"):
        # Check the immediately preceding UTC hour, even if it is outside
        # the user's window. Missing temperatures are never treated as dry.
        previous = np.where(times > 0, weather["t"][index, times - 1], np.nan)
        valid &= np.isfinite(previous) & np.isfinite(raw["low"])
        candidates[2] = ((speed >= 2) & (speed <= 10) & (raw["low"] >= 30)
                         & (raw["t"] < previous) & (spread <= 2))
    if kind in ("all", "orographic"):
        valid &= np.isfinite(raw["low"])
        candidates[3] = (raw["low"] >= 20) & (speed >= .2) & (spread <= 3)
    keep = valid & np.logical_or.reduce(list(candidates.values()))
    drivers = {key: raw[key][keep] for key in ("u", "v")}
    drivers["gap"] = spread[keep]
    drivers.update({key: flag[keep] for key, flag in candidates.items()})
    return times[valid], times[keep], drivers


def _codes(terrain, cells, drivers):
    """Count each hour once in the union. Give specific upslope flow priority
    over transport and transport priority over calm cooling on overlaps.
    """
    gap = drivers["gap"]
    flags = np.zeros((cells.size, gap.size), dtype=np.uint8)
    if 1 in drivers:
        flags[drivers[1] & (gap <= 1 + 1.5 * terrain["cold"][cells, None])] = 1
    if 2 in drivers:
        flags[drivers[2] & (gap <= 1 + terrain["exposure"][cells, None])] = 2
    if 3 in drivers:
        lift = _project(terrain, cells, drivers["u"], drivers["v"])
        allowance = 1.5 + np.clip(terrain["height"][cells, None] / 1000, 0, 1.5)
        flags[drivers[3] & (lift >= .2) & (gap <= allowance)] = 3
    return flags


def _dominant(codes):
    # Use the same priority in the event of exact ties.
    counts = np.stack([(codes == k).sum(axis=1) for k in (3, 2, 1)])
    return np.where(counts.any(axis=0), 3 - counts.argmax(axis=0), 0)


def _duration(codes, times):
    # A run of k hours has k-1 adjacent pairs. Calendar gaps, missing hours
    # and excluded months cannot be crossed even after candidate screening.
    flags = codes > 0
    hours = flags.sum(axis=1)
    pairs = (flags[:, 1:] & flags[:, :-1] & (np.diff(times) == 1)).sum(axis=1)
    return np.divide(hours, hours - pairs, out=np.full(hours.shape, np.nan), where=hours > 0)


def _series(weather, index, times):
    return {key: weather[key][index, times] for key in ("t", "d", "u", "v", "low", "cloud", "solar")}


def values(weather, terrain, opts):
    """One value per flat terrain cell. NaN indicates an unavailable estimate."""
    quantity = opts.get("quantity", "frequency")
    if quantity == "cold":
        return terrain["cold"] * 100.
    if quantity == "immersion":
        height = terrain["height"]
        inside = (height >= opts["base"]) & (height <= opts["top"])
        return np.where(np.isfinite(height), inside * 100., np.nan)

    refs = terrain["weather"]
    out = np.full(refs.size, np.nan, np.float32)
    times = _clock(opts, weather["t"].shape[1])
    if not times.size:
        return out
    for index in np.unique(refs):
        if not 0 <= index < weather["t"].shape[0]:
            continue
        cells = np.flatnonzero(refs == index)
        raw = _series(weather, index, times)
        if quantity in ("lift", "exposure"):
            out[cells] = _wind_map(terrain, cells, raw, quantity)
        elif quantity in ("frequency", "duration", "dominant"):
            kind = "all" if quantity == "dominant" else opts.get("type", "all")
            valid, candidates, drivers = _screen(weather, index, times, raw, kind)
            if not valid.size:
                continue
            block = max(1, _BLOCK // max(1, candidates.size))
            for i in range(0, cells.size, block):
                group = cells[i:i + block]
                codes = _codes(terrain, group, drivers)
                if quantity == "frequency":
                    out[group] = np.count_nonzero(codes, axis=1) * (100 / valid.size)
                elif quantity == "dominant":
                    out[group] = _dominant(codes)
                else:
                    out[group] = _duration(codes, candidates)
        else:
            out[cells] = _atmosphere(raw, quantity)
    return out


def _frequencies(valid_bins, event_bins, size):
    counts = np.bincount(event_bins, minlength=size)
    totals = np.bincount(valid_bins, minlength=size)
    return [float(100 * hits / n) if n else None for hits, n in zip(counts, totals)]


def _peak(frequencies):
    # Missing cells are distinct from dry hours. A zero-event series has no peak.
    values = np.asarray(frequencies, dtype=float)
    return int(np.nanargmax(values)) if np.any(values > 0) else None


def _year_rows(times, valid, events, oro_valid, oro_events):
    """Keep partial selected periods distinct from the full summer comparison."""
    rows = []
    for year in range(_ORIGIN.year, 2026):
        bounds = [(day - _ORIGIN).days * 24 for day in (
            date(year, 1, 1), date(year, 6, 1), date(year, 9, 1), date(year + 1, 1, 1))]
        lo, june, sept, hi = bounds
        if not times.size or times[0] >= hi or times[-1] < lo:
            continue
        start, a, b, stop = valid.searchsorted(bounds)
        first, c, d, last = events.searchsorted(bounds)
        summer = [june, sept]
        complete = np.diff(oro_valid.searchsorted(summer))[0] == sept - june
        rows.append(dict(year=year, validHours=int(stop - start),
                         hours=int(last - first) if stop > start else None,
                         summerHours=int(d - c) if b > a else None,
                         orographicSummerHours=int(np.diff(oro_events.searchsorted(summer))[0]) if complete else None))
    return rows


def profile(weather, terrain, opts):
    """Summarise one site's full clock within the inclusive date window."""
    if len(terrain["weather"]) != 1:
        raise ValueError("Choose one location for a fog profile.")
    index = terrain["weather"][0]
    if not 0 <= index < weather["t"].shape[0]:
        raise ValueError("No weather series covers this location.")
    times = _clock(opts, weather["t"].shape[1], full=True)
    raw = _series(weather, index, times)
    kind = opts.get("type", "all")
    valid, candidates, drivers = _screen(weather, index, times, raw, kind)
    codes = _codes(terrain, np.array([0]), drivers)
    detected = codes[0] > 0
    events = candidates[detected]
    month, event_month = _months(valid), _months(events)
    by_month = _frequencies(month, event_month, 12)
    daily = _frequencies(valid % 24, events % 24, 24)
    heat = _frequencies(month * 24 + valid % 24, event_month * 24 + events % 24, 288)
    monthly = []
    for m in range(12):
        kinds = codes[0, detected][event_month == m]
        monthly.append(np.bincount(kinds, minlength=4)[1:].tolist() if by_month[m] is not None else [None] * 3)

    u, v = drivers["u"][detected], drivers["v"][detected]
    rose = _rose(u, v)
    # Keep the ecological comparison on upslope hours even when the profile
    # displays radiation or advection fog. Use the upslope screen's own
    # denominator so missing cooling inputs cannot erase valid lift hours.
    oro_valid, oro_times, oro_drivers = _screen(weather, index, times, raw, "orographic")
    oro_hours = oro_times[_codes(terrain, np.array([0]), oro_drivers)[0] > 0]
    years = _year_rows(times, valid, events, oro_valid, oro_hours)

    favoured = int(_dominant(codes)[0])
    peak = _peak(by_month)
    summers = [row["summerHours"] for row in years if row["summerHours"] is not None]
    return dict(validHours=valid.size, hours=events.size if valid.size else None,
                summerHours=sum(summers) if summers else None,
                days=np.unique(events // 24).size if valid.size else None,
                dominant=_TYPES[favoured - 1] if favoured else None,
                wind=_WINDS[rose.argmax()] if events.size else None,
                month=peak + 1 if peak is not None else None, hour=_peak(daily),
                duration=float(_duration(codes, candidates)[0]) if events.size else None,
                monthly=monthly, daily=daily, heat=[heat[m:m + 24] for m in range(0, 288, 24)],
                rose=rose[:8].tolist(), calm=int(rose[8]), years=years)
