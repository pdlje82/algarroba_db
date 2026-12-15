"""Seasonal rain spells, measured on each native daily series before spatial pooling."""

from datetime import date, timedelta

import numpy as np

from rain_periods import complete_periods, end_of_month

# Lower edges are inclusive. The first bin also accepts sub-millimetre spells
# when the user has lowered both wet-day and minimum-event thresholds.
BIN_EDGES = (5, 10, 20, 50, 100)
_FIELDS = ("frequency", "depth", "wetDays", "gapDays", "longestDry", "heavyShare", "dryArea",
           "total", "wetTotal", "heavyTotal", "gapCount", "gapTotal", "binCount", "binDepth")


def _seasons(start, length, months):
    """Clip to whole seasons. Never connect spells across unselected months."""
    end = start + timedelta(days=length - 1)
    available = [date(y, m, 1) for y in range(start.year, end.year + 1) for m in months]
    whole = [d for d in available if d >= start and end_of_month(d) <= end]
    for year, dates in complete_periods(whole, months).items():
        spans = []
        for day in dates:
            first = (day - start).days
            stop = (end_of_month(day) - start).days + 1
            if spans and spans[-1].stop == first:
                first = spans.pop().start
            spans.append(slice(first, stop))
        yield year, end_of_month(dates[-1]), spans


def _spells(values, wet, minimum, separation):
    """Work in cell-major order so each cell's wet dates form one sorted sequence."""
    length, size = values.shape
    cell, day = np.nonzero(values.T >= wet)
    wet_days = np.bincount(cell, minlength=size)
    longest = np.full(size, length, dtype=int)
    if not len(day):
        return wet_days, longest, cell, day, day, np.empty(0)

    # Count the actual longest dry run, including the leading and trailing
    # runs. This and wet-day count are independent of spell grouping/filters.
    same = cell[1:] == cell[:-1]
    first = np.r_[True, ~same]
    last = np.r_[~same, True]
    gap = np.diff(day) - 1
    longest[cell[first]] = np.maximum(day[first], length - day[last] - 1)
    np.maximum.at(longest, cell[1:][same], gap[same])

    # Coalesce across short interruptions. Sum only wet days. Apply the
    # minimum event depth after grouping so several small days can qualify.
    new = np.flatnonzero(first | np.r_[False, gap >= separation])
    finish = np.r_[new[1:] - 1, len(day) - 1]
    amount = np.add.reduceat(values[day, cell], new, dtype=np.float64)
    keep = amount >= minimum
    return wet_days, longest, cell[new[keep]], day[new[keep]], day[finish[keep]], amount[keep]


def _summarize(daily, spans, weights, active, wet, minimum, separation, heavy):
    found = np.zeros(len(weights), bool)
    longest = np.zeros(len(weights), int)
    counts = np.zeros(len(BIN_EDGES) + 1)
    depths = np.zeros_like(counts)
    total = wet_days = gap_count = gap_total = heavy_total = 0.
    for span in spans:
        values = daily[span, active]
        if not np.isfinite(values).all() or np.any(values < 0):
            return None
        total += values.sum(axis=0, dtype=np.float64) @ weights
        days, dry, cell, start, end, amount = _spells(values, wet, minimum, separation)
        wet_days += days @ weights
        np.maximum(longest, dry, out=longest)
        found[cell] = True
        contribution = weights[cell]
        volume = amount * contribution
        bins = np.searchsorted(BIN_EDGES, amount, side="right")
        counts += np.bincount(bins, weights=contribution, minlength=len(counts))
        depths += np.bincount(bins, weights=volume, minlength=len(depths))
        heavy_total += volume[amount >= heavy].sum()

        # Include only intervals bounded by two qualifying spells in the
        # same cell and span. A smaller, filtered-out shower may lie inside.
        pairs = cell[1:] == cell[:-1]
        pair_weights = contribution[1:][pairs]
        gap_count += pair_weights.sum()
        gap_total += ((start[1:] - end[:-1] - 1)[pairs] * pair_weights).sum()

    frequency = float(counts.sum())
    wet_total = float(depths.sum())
    return dict(frequency=frequency, depth=wet_total / frequency if frequency else None,
                wetDays=float(wet_days), longestDry=float(longest @ weights),
                gapDays=float(gap_total / gap_count) if gap_count else None,
                gapCount=float(gap_count), gapTotal=float(gap_total),
                dryArea=float(min(100, 100 * weights[~found].sum())),
                total=float(total), wetTotal=wet_total, heavyTotal=float(heavy_total),
                heavyShare=float(min(100, 100 * heavy_total / total)) if total else None,
                binCount=counts.tolist(), binDepth=depths.tolist())


def event_rows(start, daily, weights, months, wet=1, minimum=1, separation=1, heavy=20):
    """Summarize a contiguous days × cells matrix from a given first date.

    Weights represent supported areas. Omit truncated calendar endpoints,
    flag interior missing data, and retain zero-event seasons. Depth, gap
    length and heavy share use pooled numerators and denominators so later
    comparisons can pool years without overweighting event-poor summers.
    """
    daily = np.asarray(daily)
    weights = np.asarray(weights, dtype=np.float64)
    if daily.ndim != 2 or weights.shape != (daily.shape[1],):
        raise ValueError("Provide one area weight per rainfall cell.")
    if not np.isfinite(weights).all() or np.any(weights < 0) or not weights.sum() > 0:
        raise ValueError("No supported rainfall area for this selection.")
    active = np.flatnonzero(weights > 0)
    weights = weights[active] / weights.sum()
    rows = []
    for year, through, spans in _seasons(start, len(daily), months):
        metrics = _summarize(daily, spans, weights, active, wet, minimum, separation, heavy)
        rows.append(dict(year=year, date=str(through), partial=metrics is None, **(metrics or dict.fromkeys(_FIELDS))))
    return rows
