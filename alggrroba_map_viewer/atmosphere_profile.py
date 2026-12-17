"""Atmospheric profiles and comparisons over the published CERRA terrain footprint.

Time series pool valid terrain cell-hours. The vertical column uses the
displayed frame's local clock and heights above the model surface.
"""
from datetime import date, timedelta
from calendar import monthrange
from math import atan2, degrees, hypot, isfinite
import numpy as np

import atmosphere
import fog
from fog_cerra import LEVELS
from fog_history import local_clock
from fog_jobs import scope
from fog_reader import _available, terrain
from map_notes import read_notes

ASPECTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
DEFAULT = dict(minElevation=0, maxElevation=4000, minSlope=0, maxSlope=90, aspect="all")
ORIGIN = date(2021, 1, 1)


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _selection(root, cells, site, filters, ids):
    if not isinstance(site, dict) or not isinstance(filters, dict):
        raise ValueError("Choose a probe, region or municipality.")
    point = "lon" in site or "lat" in site
    town, roi = site.get("municipality"), site.get("roiId")
    if sum((point, bool(town), bool(roi), site.get("all") is True)) != 1:
        raise ValueError("Choose a single comparison area.")
    if point:
        if not all(_number(site.get(key)) for key in ("lon", "lat")):
            raise ValueError("Choose a valid probe location.")
        index = fog._index(cells, site["lon"], site["lat"])
        if index is None or not cells["inside"][index]:
            raise ValueError("This probe is outside the calculated area. Select the regional overview or a closer probe.")
        return np.array([index]), ""
    mask = cells["inside"].copy()
    note = ""
    if town or roi:
        from shapely import contains_xy
        from shapely.geometry import shape
        if town:
            from regional_base_weather import mainland_towns
            if town not in ids:
                raise ValueError("Select an active municipality.")
            polygon = mainland_towns(root, [town]).get(town)
        else:
            geometry = next((f["geometry"] for f in read_notes(root)["features"]
                             if f["id"] == roi and f["geometry"]["type"] == "Polygon"), None)
            polygon = shape(geometry) if geometry else None
        if polygon is None or polygon.is_empty or not polygon.is_valid:
            raise ValueError("Choose a valid area in the study region.")
        mask &= contains_xy(polygon, cells["lon"], cells["lat"])
        if roi and not mask.any() and "lookup" not in cells:
            # One tiny polygon can lie between all overview centres. Use a
            # named, explicit point sample, never the surrounding municipality.
            p = polygon.representative_point()
            i = fog._index(cells, p.x, p.y)
            if i is not None and cells["inside"][i]:
                mask[i] = True
                note = "No overview cell centre in this polygon. Using one cell at an interior point. For finer terrain, calculate this saved region."
    if set(filters) - DEFAULT.keys():
        raise ValueError("Choose elevation, slope and aspect filters.")
    spec = {**DEFAULT, **filters}
    for key, name, maximum in (("Elevation", "height", 4000), ("Slope", "slope", 90)):
        low, high = spec["min"+key], spec["max"+key]
        if not (_number(low) and _number(high) and 0 <= low <= high <= maximum):
            raise ValueError("Check the elevation and slope ranges.")
        if low != 0 or high != maximum:
            mask &= (cells[name] >= low) & (cells[name] <= high)
    if spec["aspect"] != "all":
        if spec["aspect"] not in ASPECTS:
            raise ValueError("Choose a compass direction.")
        bearing = ASPECTS.index(spec["aspect"])*45
        angle = (cells["aspect"]-bearing+180) % 360-180
        mask &= (cells["slope"] > 0) & (angle >= -22.5) & (angle < 22.5)
    if not mask.any():
        raise ValueError("No terrain centres match this area and filter. Try the overview, a wider area or broader terrain limits.")
    return np.flatnonzero(mask), note


def _representatives(cells, indices, mode):
    # Source-grid samples on the same weather point are identical. Retain
    # their multiplicity so the result matches the area shown on the map.
    if mode == "grid" and len(indices) > 1:
        ids = atmosphere._refs(cells, indices)[0][:, 0]
        _, take, weights = np.unique(ids, return_index=True, return_counts=True)
        return indices[take], weights.astype("f8")
    return indices, np.ones(len(indices), "f8")


def _vertical(root, cells, indices, opts):
    mode = "grid" if opts["mode"] == "grid" else "blend"
    selected, weights = _representatives(cells, indices, mode)
    result = []
    for height in (2, *LEVELS):
        row = dict(height=height, liquid=None)
        for key in ("temp", "humidity", "liquid"):
            if key == "liquid" and height == 2:
                continue
            query = dict(opts, mode=mode, field=key, level=height, aggregation="mean")
            total = count = 0.
            for _, block in atmosphere.series(root, cells, query, selected):
                total += float(np.nansum(block, axis=1, dtype="f8") @ weights)
                count += float(np.isfinite(block).sum(axis=1) @ weights)
            row[key] = total / count if count else None
        result.append(row)
    return result


def _label(tick, local, interval):
    day = ORIGIN + timedelta(days=int(local)//24)
    if interval == "month":
        return day.isoformat()[:7]
    if interval == "day":
        return day.isoformat()
    # Keep both occurrences of 02:00 when Madrid returns to winter time.
    return f"{day} {local%24:02d}:00 +{local-tick:02d}:00"


def _pack(stats, direction, operator):
    count, valid, total, second, low, high, above, below = stats
    mean = None
    if count:
        if direction:
            if hypot(total, second) > 1e-6 * count:
                mean = degrees(atan2(total, second)) % 360
                if mean >= 360:
                    mean = 0.
        else:
            mean = total / count
    scalar = count and not direction
    return dict(validHours=int(valid), mean=mean, min=low if scalar else None, max=high if scalar else None,
                above=int(above) if scalar else None, below=int(below) if scalar else None,
                exceedance=100 * (above if operator == "above" else below) / count if scalar else None)


def _summaries(blocks, weights, interval, threshold, operator, direction=False):
    totals = np.array([0., 0, 0, 0, np.inf, -np.inf, 0, 0])
    groups = {}
    clock = local_clock()
    for utc, data in blocks:
        ok = np.isfinite(data)
        counts = weights @ ok
        if direction:
            angles = np.radians(data.astype("f8"))
            sums = weights @ np.where(ok, np.sin(angles), 0.)
            other = weights @ np.where(ok, np.cos(angles), 0.)
            lo = hi = above = below = np.zeros_like(sums)
        else:
            sums = weights @ np.where(ok, data, 0.)
            other = np.zeros_like(sums)
            lo = np.where(ok, data, np.inf).min(axis=0)
            hi = np.where(ok, data, -np.inf).max(axis=0)
            above = weights @ (ok & (data > threshold))
            below = weights @ (ok & (data < threshold))
        rows = np.stack((counts, counts > 0, sums, other, lo, hi, above, below), axis=1)
        for t, local, row in zip(utc, clock[utc], rows):
            label = _label(int(t), int(local), interval)
            if label not in groups:
                groups[label] = row.copy()
                continue
            group = groups[label]
            group[:4] += row[:4]
            group[4] = min(group[4], row[4])
            group[5] = max(group[5], row[5])
            group[6:] += row[6:]
    if not groups:
        raise ValueError("No published hours match these dates.")
    series = []
    for name, stats in groups.items():
        totals[:4] += stats[:4]
        totals[4] = min(totals[4], stats[4])
        totals[5] = max(totals[5], stats[5])
        totals[6:] += stats[6:]
        series.append(dict(date=name, **_pack(stats, direction, operator)))
    return series, _pack(totals, direction, operator)


def _ecology(root, site, series, first, last):
    from fog_ecology import region_months
    from fog_prepare import point_months
    months = [s["date"] for s in series if first <= s["date"]+"-01" and
              last >= s["date"]+"-"+str(monthrange(*map(int, s["date"].split("-")))[1])]
    if not months:
        raise ValueError("Select at least one full calendar month to compare vegetation and rainfall.")
    if site.get("roiId"):
        values = region_months(root, site["roiId"], months)
        return [dict(date=m, **{key:dates[m][0] if m in dates else None for key, dates in values.items()},
                     coverage={key:dates.get(m, (None, 0))[1] for key, dates in values.items()}) for m in months]
    if "lon" in site and "lat" in site:
        return point_months(root, (site["lon"], site["lat"]), months)
    raise ValueError("Choose a saved region or a probe for the vegetation comparison.")


def analyze(root, body):
    opts = atmosphere.parse(body.get("asset"))
    region = body.get("region", "")
    if not isinstance(region, str):
        raise ValueError("Choose a saved weather region.")
    key, _, ids = scope(root, region)
    if key != opts["scope"]:
        raise ValueError("The study area changed. Reload the selected atmosphere map.")
    folder, info = atmosphere._publication(root, opts)
    cells = terrain(folder)
    site, filters = body.get("site", {}), body.get("filters", {})
    indices, note = _selection(root, cells, site, filters, ids)
    view = body.get("view", "vertical")
    if view not in ("vertical", "series", "ecology"):
        raise ValueError("Choose a weather profile view.")
    result = dict(unit=atmosphere.SCALES["atm"+opts["field"]][0], field=opts["field"],
                  cells=len(indices), elevation=float(cells["height"][indices].mean()),
                  first=opts["first"], last=opts["last"], note=note, vertical=[], series=[], ecology=[])
    if view == "vertical":
        result["vertical"] = _vertical(root, cells, indices, opts)
        return result
    interval = "month" if view == "ecology" else body.get("interval", "month")
    threshold = body.get("threshold", opts["threshold"])
    operator = body.get("operator", "above")
    if (interval not in ("hour", "day", "month") or not _number(threshold)
            or not -10000 < threshold < 10000 or operator not in ("above", "below")):
        raise ValueError("Choose an interval and a valid weather threshold.")
    opts = atmosphere.validate(dict(opts, first=body.get("first", opts["first"]),
                                    last=body.get("last", opts["last"]), hour=24, months=list(range(1,13))))
    first, last = opts["first"], opts["last"]
    _available(info, first, last)
    if interval == "hour" and (date.fromisoformat(last)-date.fromisoformat(first)).days >= 31:
        raise ValueError("Hourly charts support up to 31 days.")
    if view == "ecology" and (not ("lon" in site or site.get("roiId")) or {**DEFAULT, **filters} != DEFAULT):
        raise ValueError("Select an unfiltered probe or saved region for the vegetation comparison.")
    selected, weights = _representatives(cells, indices, opts["mode"])
    blocks = atmosphere.series(root, cells, opts, selected)
    rows, summary = _summaries(blocks, weights, interval, threshold, operator, opts["field"] == "direction")
    result.update(first=first, last=last, summary=summary, series=rows)
    if view == "ecology":
        result["ecology"] = _ecology(root, site, rows, first, last)
    return result
