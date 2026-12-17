"""Read tiny summaries for whole months, individual flags for other queries.

Files are UTC months. A Madrid calendar month begins in the last one or two
UTC hours of the preceding month. The raw series has no hour before January
2021, so that first local hour stays absent. Repeated autumn hours both count.
"""
from functools import lru_cache
import calendar
from datetime import date
import numpy as np
from fog_physics import BITS, select, unpack, EXTRAPOLATED, INVERSION, LIFT, WINDWARD, AIR_VALID, WIND_VALID
from fog_model import _ORIGIN, _TYPES, _WINDS, _months, _frequencies, _peak, _year_rows, _duration

HOURS = (date(2026, 1, 1)-_ORIGIN).days*24
BLOCK = 512


def partition(data):
    """Keep probes cheap. One site reads at most 512 rows per month."""
    flags = data.pop("flags")
    for i in range(0, len(flags), BLOCK):
        data[f"flags{i//BLOCK}"] = flags[i:i+BLOCK]
    return data


def _flags(source, rows=slice(None)):
    if rows.start is not None:
        index, offset = divmod(rows.start, BLOCK)
        return source[f"flags{index}"][offset:offset+1]
    count = sum(key.startswith("flags") for key in source.files)
    if count == 1:
        return source["flags0"]
    return np.concatenate([source[f"flags{i}"] for i in range(count)])


@lru_cache(maxsize=1)
def local_clock():
    # EU transitions at 01 UTC on the last Sundays of March and October.
    # This fixed historical interval also works on Windows without tzdata.
    times = np.arange(HOURS)
    local = times + 1
    for year in range(2021, 2026):
        def change(month):
            day = date(year, month, 31)
            return ((day-_ORIGIN).days - (day.weekday()+1) % 7)*24+1
        local[change(3):change(10)] += 1
    return local


def periods(opts, profile=False):
    first, last = (date.fromisoformat(opts[k]) for k in ("first", "last"))
    start = (first-_ORIGIN).days*24
    end = ((last-_ORIGIN).days+1)*24
    clock = local_clock()
    pos = 0
    for year in range(2021, 2026):
        for m in range(1, 13):
            n = calendar.monthrange(year, m)[1]*24
            times = clock[pos:pos+n]
            pos += n
            if times[-1] < start or times[0] >= end:
                continue
            stamp = f"{year}-{m:02}"
            split = n-(times[-1] % 24+1)
            for part, span, month in ((0, slice(0, split), m), (1, slice(split, n), m % 12+1)):
                if not profile and month not in opts["months"]:
                    continue
                here = times[span]
                use = (here >= start) & (here < end)
                if not profile and opts["hour"] < 24:
                    use &= here % 24 == opts["hour"]
                if not profile and opts["hour"] >= 25:
                    use &= np.arange(span.start, span.stop)+pos-n == start+opts["hour"]-27
                if not use.any():
                    continue
                indices = np.flatnonzero(use)+span.start
                yield stamp, part if use.all() else None, indices, pos-n+indices


def counts(flags):
    out = []
    for kind in BITS:
        valid, codes = select(flags, kind)
        hit = codes > 0
        starts = hit[:, 0] + np.count_nonzero(hit[:, 1:] & ~hit[:, :-1], axis=1)
        out.extend((valid.sum(axis=1), hit.sum(axis=1), starts, hit[:, 0], hit[:, -1]))
        if kind == "all":
            dominant = [(codes == k).sum(axis=1) for k in (3, 2, 1)]
    out.extend(dominant)
    out.extend([((flags & bit) != 0).sum(axis=1)
                for bit in (EXTRAPOLATED, INVERSION, LIFT, WINDWARD, AIR_VALID, WIND_VALID)])
    return np.asarray(out, dtype="u2")


def summary(flags, month):
    year, m = map(int, month.split("-"))
    stop = ((date(year, m, calendar.monthrange(year, m)[1])-_ORIGIN).days+1)*24
    split = -(local_clock()[stop-1] % 24+1)
    return np.stack((counts(flags[:, :split]), counts(flags[:, split:])))


def _ratio(a, b):
    return np.divide(a, b, out=np.full(np.shape(a), np.nan), where=b > 0)


def _number(data, q, flags):
    if q == "dominant":
        good = data[0] > 0
        return np.where(good, np.where(data[20:23].any(axis=0), 3-data[20:23].argmax(axis=0), 0), np.nan)
    valid, hit, starts = data[flags:flags+3]
    if q == "duration":
        return _ratio(hit, starts)
    return 100 * _ratio(hit, valid)


def _read(folder, name, size, cells, options):
    q = options["quantity"]
    flags = list(BITS).index(options["type"])*5
    totals = np.zeros((29, size), "i4")
    series = np.zeros(size)
    denominator = np.zeros(size)
    sectors = np.zeros((8, size), "i4")
    previous, end = None, None
    samples = 0
    for stamp, part, indices, utc in periods(options):
        with np.load(folder/f"{name}-{stamp}.npz") as source:
            if q in ("duration", "frequency", "dominant", "support", "inversion", "lift", "exposure"):
                if part is None:
                    block = _flags(source)[:, indices]
                    chunk = counts(block)
                    # Selected daily-cycle samples do not form consecutive episodes.
                    if options["hour"] < 24:
                        chunk[flags+2] = chunk[flags+1]
                else:
                    chunk = source["summary"][part]
                totals += chunk
                if previous is not None and end+1 == utc[0]:
                    totals[flags+2] -= previous & chunk[flags+3]
                previous, end = chunk[flags+4], utc[-1]
            elif q == "direction":
                bins = (_flags(source)[:, indices] >> 6) & 15
                for direction in range(8):
                    sectors[direction] += (bins == direction).sum(axis=1)
                if len(indices) == 1:
                    series = unpack(q, source[q][:, indices[0]])
            else:
                values = unpack(q, source[q][:, indices])
                series += np.nansum(values, axis=1)
                denominator += np.isfinite(values).sum(axis=1)
        samples += len(indices)
    if not samples:
        return np.full(size, np.nan)
    if q in ("frequency", "duration", "dominant"):
        return _number(totals, q, flags)
    if q == "direction":
        tied = (sectors == sectors.max(axis=0)).sum(axis=0) != 1
        return series if samples == 1 else np.where(tied, np.nan, sectors.argmax(axis=0)*45)
    if q == "support":
        return 100 * _ratio(totals[27]-totals[23], totals[27])
    if q == "inversion":
        return 100 * _ratio(totals[24], totals[27])
    if q == "lift":
        return 100 * _ratio(totals[25], totals[28])
    if q == "exposure":
        return 100 * _ratio(totals[26], totals[28]) * cells
    return _ratio(series, denominator)


def values(folder, cells, info, opts):
    if opts["quantity"] == "cold":
        return cells["cold"] * 100
    if opts["quantity"] == "immersion":
        return ((cells["height"] >= opts["base"]) & (cells["height"] <= opts["top"]))*100.
    inside = cells["inside"]
    out = np.full(len(inside), np.nan)
    for name, mask in (("core", inside), ("ring", ~inside)):
        if mask.any() and (name == "core" or info["contextReady"]):
            out[mask] = _read(folder/info["cache"], name, mask.sum(), cells["exposure"][mask], opts)
    return out


def _area(flags, kind):
    valid, codes = select(flags, kind)
    # ROI hours require all cell centres and at least a quarter favourable.
    usable = valid.all(axis=0)
    positive = usable & ((codes > 0).mean(axis=0) >= .25)
    return usable, positive, codes


def profile(folder, data, cells, opts, index):
    count = int(cells["inside"].sum())
    if index is None:
        name, rows, selection = "core", slice(None), cells["inside"]
    elif index >= count:
        if not data["contextReady"]:
            raise ValueError("The region is ready. This site is in the surroundings still being calculated.")
        name, rows, selection = "ring", slice(index-count, index-count+1), index
    else:
        name, rows, selection = "core", slice(index, index+1), index
    samples = []
    rose = np.zeros(9, int)
    previous = None
    for stamp, _, indices, utc in periods(opts, profile=True):
        if stamp != previous:
            with np.load(folder/data["cache"]/f"{name}-{stamp}.npz") as stored:
                month_flags = _flags(stored, rows)
            previous = stamp
        flags = month_flags[:, indices]
        ok, yes, codes = _area(flags, opts["type"])
        ov, oy, _ = _area(flags, "orographic")
        # Give each qualifying hour one prevailing type and one wind vote.
        winner = 3-np.stack([(codes == i).sum(axis=0) for i in (3, 2, 1)]).argmax(axis=0)
        winds = ((flags >> 6) & 15)[:, yes]
        favoured = codes[:, yes] > 0
        if winds.size:
            choice = np.stack([((winds == i) & favoured).sum(axis=0) for i in range(9)]).argmax(axis=0)
            rose += np.bincount(choice, minlength=9)
        samples.append(np.stack((utc, ok, yes, ov, oy, winner)))
    if not samples:
        raise ValueError("No matching hours in the historical record.")
    times, ok, yes, ov, oy, winner = np.hstack(samples)
    local = local_clock()[times]
    valid, events = local[ok > 0], local[yes > 0]
    kinds = winner[yes > 0]
    month, event_month = _months(valid), _months(events)
    by_month = _frequencies(month, event_month, 12)
    daily = _frequencies(valid % 24, events % 24, 24)
    heat = _frequencies(month*24+valid % 24, event_month*24+events % 24, 288)
    monthly = [np.bincount(kinds[event_month == m], minlength=4)[1:].tolist()
               if by_month[m] is not None else [None]*3 for m in range(12)]
    years = _year_rows(local, valid, events, local[ov > 0], local[oy > 0])
    peak = _peak(by_month)
    summers = [r["summerHours"] for r in years if r["summerHours"] is not None]
    dominant = 3-int(np.bincount(kinds, minlength=4)[1:][::-1].argmax())
    return dict(validHours=valid.size, hours=events.size if valid.size else None,
                summerHours=sum(summers) if summers else None, days=np.unique(events//24).size if valid.size else None,
                dominant=_TYPES[dominant-1] if events.size else None, wind=_WINDS[rose.argmax()] if events.size else None,
                month=peak+1 if peak is not None else None, hour=_peak(daily),
                duration=float(_duration(yes[None, :], times)[0]) if events.size else None,
                monthly=monthly, daily=daily, heat=[heat[m:m+24] for m in range(0, 288, 24)],
                rose=rose[:8].tolist(), calm=int(rose[8]), years=years,
                height=float(cells["height"][selection].mean()), slope=float(cells["slope"][selection].mean()),
                aspect=None if index is None else float(cells["aspect"][index]))
