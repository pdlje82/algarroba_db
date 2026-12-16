"""Build the municipality rainfall archive in QGIS Python, independent of Andarax."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import time
import zlib

import numpy as np
from pyproj import Transformer
from shapely import box, intersection, area
from shapely.geometry import shape
from shapely.ops import transform, unary_union

from archive import preparation_lock
from eco_rain import monthly_totals
from rain_maps import totals, trend_maps, period_means
from rain_periods import PRESETS, defaults, MIN_TREND, end_of_month, validate_rain, year_range
from weather_sources import WEATHER_SOURCES, source_end, ncss_file, read_subset

FIELD = WEATHER_SOURCES["pti"]["variables"][0]
STEP = .025
START = date(1961, 1, 1)
# Extending the archive must not silently change existing monthly anomaly maps.
ANOMALY_YEARS = (2008, 2025)


def _municipalities(root):
    collection = json.loads((root / "regional/municipalities.geojson").read_bytes())
    municipalities = {f["properties"]["id"]: shape(f["geometry"]) for f in collection["features"]
                      if f["properties"]["proposed"]}
    if not municipalities or any(not geometry.is_valid or geometry.is_empty for geometry in municipalities.values()):
        raise ValueError("Check the official municipal polygons before preparing rainfall.")
    return municipalities


def _grid(municipalities):
    borders = np.array([a.bounds for a in municipalities.values()]) / STEP
    west, south = np.floor(borders[:, :2].min(axis=0)).astype(int)
    east, north = np.ceil(borders[:, 2:].max(axis=0)).astype(int)
    x = np.round((np.arange(west, east) + .5) * STEP, 5)
    y = np.round((np.arange(north - 1, south - 1, -1) + .5) * STEP, 5)
    return y, x


def _weights(municipalities, y, x):
    """Fractional native-cell areas, projected in metres on the viewer's UTM grid."""
    transformer = Transformer.from_crs(4326, 25830, always_xy=True)
    xl, yl = np.meshgrid(x, y)
    cells = box(xl - STEP / 2, yl - STEP / 2, xl + STEP / 2, yl + STEP / 2)
    projected = np.array([transform(transformer.transform, cell) for cell in cells.flat])
    weights = {}
    for code, geometry in municipalities.items():
        polygon = transform(transformer.transform, geometry)
        west, south, east, north = geometry.bounds
        portion = ((xl >= west - STEP / 2) & (xl <= east + STEP / 2)
                   & (yl >= south - STEP / 2) & (yl <= north + STEP / 2)).ravel()
        values = np.zeros(portion.shape, np.float64)
        values[portion] = area(intersection(projected[portion], polygon))
        if not values.sum() > 0:
            raise ValueError("The rainfall grid does not cover municipality " + code)
        weights[code] = values
    return weights


def _gaps(covered, wanted):
    """Partition missing NCSS blocks without re-requesting existing annual subsets."""
    blocks = {}
    result = []
    for row, mask in enumerate(covered):
        edges = np.flatnonzero(np.diff(np.r_[False, ~mask, False]))
        next_blocks = {}
        for start, stop in edges.reshape((-1, 2)):
            rect = blocks.get((start, stop))
            if rect is None:
                rect = [row, row, start, stop]
                result.append(rect)
            rect[1] += 1
            next_blocks[start, stop] = rect
        blocks = next_blocks
    for top, bottom, left, right in result:
        iy, ix = np.where(wanted[top:bottom, left:right])
        if len(iy):
            yield slice(top + iy.min(), top + iy.max() + 1), slice(left + ix.min(), left + ix.max() + 1)


def _load(file, first, last, y, x, result, covered):
    _, yp, xp, rain = read_subset(file, "pr", first, last, 0)
    iy, jy = np.where(np.isclose(y[:, None], yp[None, :], atol=1e-6, rtol=0))
    ix, jx = np.where(np.isclose(x[:, None], xp[None, :], atol=1e-6, rtol=0))
    if not len(iy) or not len(ix):
        raise ValueError("Unexpected PTI-grid coordinates in " + file.name)
    rain[rain < 0] = np.nan
    rows, cols = np.meshgrid(iy, ix, indexing="ij")
    use = ~covered[rows, cols]
    result[:, rows[use], cols[use]] = rain[:, jy[:, None], jx[None, :]][:, use]
    covered[rows, cols] = True


def _download(folder, first, last, latitude, longitude, local_only):
    bounds = [round(float(c), 6) for c in (longitude[0] - .003, latitude[-1] - .003,
                                          longitude[-1] + .003, latitude[0] + .003)]
    directory = folder / sha256(str(bounds).encode()).hexdigest()[:16]
    directory.mkdir(exist_ok=True, parents=True)
    name = f"pr-{first}-{last}.nc"
    cached = (directory / name).is_file()
    if not cached and local_only:
        raise ValueError(f"PTI-grid for {first} to {last} requires an additional geographic subset.")
    target = ncss_file(FIELD, directory, bounds, first, last)
    return target, 0 if cached else target.stat().st_size


def _read_period(root, first, last, y, x, wanted, local_only, pool, cached):
    result = np.full(((last - first).days + 1, len(y), len(x)), np.nan, np.float32)
    covered = np.zeros(wanted.shape, bool)
    for path in cached:
        _load(path, first, last, y, x, result, covered)
        if np.all(covered[wanted]):
            break
    reused = int((covered & wanted).sum())
    # Separate the mainland from Alborán instead of downloading 80 km of sea.
    covered[~wanted.any(axis=1)] = True
    pending = [pool.submit(_download, root / "regional/rain/pti", first, last, y[rows], x[cols], local_only)
               for rows, cols in _gaps(covered, wanted)]
    received = 0
    for job in pending:
        path, count = job.result()
        _load(path, first, last, y, x, result, covered)
        received += count
    if np.any(wanted & ~covered):
        raise ValueError(f"Incomplete regional PTI-grid coverage in {first.year}.")
    result[:, ~wanted] = np.nan
    return result, received, reused


def _read_year(root, first, last, y, x, wanted, local_only, pool):
    """Split at cached dates, including the last partial year when a new release arrives."""
    weather = root / "sources/weather"
    dates = {first, last + timedelta(days=1)}
    cached = []
    for folder in (weather / "andarax/pti/netcdf", weather / "pti/netcdf", root / "regional/rain/pti"):
        for path in sorted(folder.rglob(f"pr-{first.year}-??-??-{first.year}-??-??.nc")):
            start = date.fromisoformat(path.stem[3:13])
            end = date.fromisoformat(path.stem[14:])
            if not (first <= end and start <= last):
                continue
            dates.update([max(first, start), min(last, end) + timedelta(days=1)])
            cached.append((path, start, end))
    dates = sorted(dates)
    arrays = []
    received = reused = 0
    for start, next_day in zip(dates, dates[1:]):
        end = next_day - timedelta(days=1)
        paths = [path for path, a, b in cached if a <= start and b >= end]
        data, downloaded, used = _read_period(root, start, end, y, x, wanted, local_only, pool, paths)
        arrays.append(data)
        received += downloaded
        reused += used * len(data)
    return np.concatenate(arrays), received, reused


def observations(root, progress, local_only=False):
    municipalities = _municipalities(root)
    y, x = _grid(municipalities)
    weights = _weights(municipalities, y, x)
    wanted = np.sum(list(weights.values()), axis=0).reshape(len(y), len(x)) > 0
    offline = False
    if local_only:
        latest = None
    else:
        try:
            latest = min(date.today(), source_end(FIELD[0]))
        except (OSError, RuntimeError, ValueError):
            latest = None
            offline = True
    if latest is None:
        files = [p for d in (root / "regional/rain/pti", root / "sources/weather/andarax/pti/netcdf")
                 for p in d.rglob("pr-????-??-??-????-??-??.nc")]
        if not files:
            raise ValueError("No cached PTI-grid dates are available.")
        latest = max(date.fromisoformat(p.stem[-10:]) for p in files)
    years = latest.year - START.year + 1
    daily = np.empty(((latest - START).days + 1, len(y), len(x)), np.float32)
    daily.fill(np.nan)
    received, reused = 0, 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(years):
            first = date(START.year + i, 1, 1)
            last = min(latest, date(first.year, 12, 31))
            progress(stage="Extending daily PTI-grid coverage", done=i, total=years,
                     detail=f"{first.year} · {received / 1e6:.1f} MB received")
            values, count, cells = _read_year(root, first, last, y, x, wanted, local_only or offline, pool)
            received += count
            reused += cells
            daily[(first - START).days:(last - START).days + 1] = values
    progress(stage="Daily observations available", done=years, total=years,
             detail=f"{len(daily)} dates · {received / 1e6:.1f} MB received")
    cached = sum(path.stat().st_size for path in (root / "regional/rain/pti").rglob("*.nc"))
    info = {"receivedBytes": received, "cachedBytes": cached, "reusedCellDays": reused, "offline": offline,
            "source": WEATHER_SOURCES["pti"]["release"], "sourceUrl": WEATHER_SOURCES["pti"]["url"],
            "start": str(START), "end": str(latest), "ids": sorted(weights),
            "grid": {"north": float(y[0] + STEP / 2), "west": float(x[0] - STEP / 2),
                     "step": STEP, "width": len(x), "height": len(y)}}
    return municipalities, daily, weights, info


def _changes(monthly, info, request):
    from rain_maps import PERIOD, SIGNED, CONFIDENCE
    settings = validate_rain(request)
    months = tuple(settings["months"])
    _, summed = totals(monthly, months)
    if not summed:
        raise ValueError("No complete rainfall periods for these months.")
    key = next((name for name, (_, group) in PRESETS.items() if group == months), "custom")
    years = year_range(summed, settings["trend"]) if "trend" in settings else sorted(summed)
    delta = period_means(summed, settings["periodA"], settings["periodB"])[0]
    if not np.isfinite(delta).any():
        raise ValueError("No cells have complete rainfall observations in both periods.")
    info["difference"] = dict(settings, totalLayer="eco-rain-" + key, trendYears=[years[0], years[-1]])
    if key == "custom":
        yield key, [date(y, 1, 1) for y in summed], np.stack(list(summed.values())), [
            (v * len(months), colour) for v, colour in PERIOD]
    span = max(6, len(months))
    yield "difference", [date(settings["periodB"][1], 1, 1)], delta[None], [
        (v * span / 6, colour) for v, colour in SIGNED]
    if len(years) >= MIN_TREND:
        trends, direction = trend_maps(summed, years)
        end = [date(years[-1], 1, 1)]
        yield "trend", end, trends[:1], [(v * span / 12, colour) for v, colour in SIGNED]
        yield "confidence", end, direction[None], CONFIDENCE


def _periods(daily, info, request=None):
    from eco_rain import RAIN, ANOMALY
    from rain_maps import PERIOD

    start = date.fromisoformat(info["start"])
    dates = [start + timedelta(days=i) for i in range(len(daily))]
    yield "daily", dates, daily, [(value / 5, colour) for value, colour in RAIN]
    monthly = {}
    for year in range(start.year, dates[-1].year + 1):
        first = max(0, (date(year, 1, 1) - start).days)
        end = (date(year + 1, 1, 1) - start).days
        monthly.update(monthly_totals(dates[first:end], daily[first:end].astype(np.float64)))
    if not monthly:
        raise ValueError("No complete months of regional rainfall were found.")
    info["monthlyEnd"] = str(end_of_month(max(monthly)))
    # Keep interactive period changes bitwise aligned with the archived monthly frames.
    monthly = {day: value.astype(np.float32) for day, value in monthly.items()}
    yield "monthly", list(monthly), np.stack(list(monthly.values())), RAIN
    normals = {}
    for month in {d.month for d in monthly}:
        reference = [a for d, a in monthly.items()
                     if d.month == month and ANOMALY_YEARS[0] <= d.year <= ANOMALY_YEARS[1]]
        if len(reference) < 10:
            normals[month] = np.full(daily.shape[1:], np.nan)
            continue
        series = np.stack(reference)
        count = np.isfinite(series).sum(axis=0)
        normals[month] = np.where(count >= 10, np.nansum(series, axis=0, dtype=np.float64) / np.maximum(count, 1),
                                  np.nan)
    if any(np.isfinite(value).any() for value in normals.values()):
        info["anomalyYears"] = list(ANOMALY_YEARS)
        yield "anomaly", list(monthly), np.stack([a - normals[d.month] for d, a in monthly.items()]), ANOMALY
    annual = {}
    for key, (_, months) in PRESETS.items():
        _, summed = totals(monthly, months)
        if not summed:
            continue
        if key == "annual":
            annual = summed
        yield key, [date(y, 1, 1) for y in summed], np.stack(list(summed.values())), [
            (v * len(months), colour) for v, colour in PERIOD]
    if request or len(annual) >= MIN_TREND:
        yield from _changes(monthly, info, request or defaults(annual))


def _pack(values):
    return zlib.compress(np.asarray(values, dtype="<f4").tobytes(), level=3)


def _publish(db, municipalities, daily, weights, info, progress, request=None):
    db.executescript("""
        CREATE TABLE metadata(json TEXT NOT NULL);
        CREATE TABLE support(mask BLOB NOT NULL);
        CREATE TABLE geography(id TEXT PRIMARY KEY, area REAL, supported REAL, polygons TEXT);
        CREATE TABLE frames(cadence TEXT, day TEXT, amounts BLOB, PRIMARY KEY(cadence,day)) WITHOUT ROWID;
        CREATE TABLE means(cadence TEXT, id TEXT, amounts BLOB, PRIMARY KEY(cadence,id)) WITHOUT ROWID;
    """)
    # Keep one fixed support for all dates. Some PTI sea cells along the
    # coastline contain no observations, including Almería's offshore island.
    support = np.isfinite(daily).any(axis=0).ravel()
    db.execute("INSERT INTO support VALUES(?)", (support.tobytes(),))
    info["periods"] = {}
    digest = sha256()
    for code, geometry in municipalities.items():
        polygons = json.dumps(geometry.__geo_interface__, separators=(",", ":"))
        w = weights[code]
        db.execute("INSERT INTO geography VALUES(?,?,?,?)", (code, w.sum(), w[support].sum(), polygons))
        digest.update(code.encode())
        digest.update(geometry.wkb)
    _append(db, _periods(daily, info, request), support, weights, info, progress, digest)


def _append(db, frames, support, weights, info, progress, digest):
    for count, (key, dates, values, palette) in enumerate(frames):
        progress(stage="Preparing municipal rainfall", done=count, total=13, detail=key.title())
        unit = {"trend": "mm/decade", "confidence": "class"}.get(key, "mm")
        info["periods"][key] = {"first": str(dates[0]), "last": str(dates[-1]), "count": len(dates),
                                "palette": palette, "unit": unit}
        flat = values.reshape((len(dates), -1))
        for day, raster in zip(dates, flat, strict=True):
            amount = _pack(raster)
            digest.update(amount)
            db.execute("INSERT INTO frames VALUES(?,?,?)", (key, str(day), amount))
        for code, w in weights.items():
            selected = support & (w > 0)
            if selected.any():
                # NaN propagates from any incomplete date on supported land.
                means = np.average(flat[:, selected], axis=1, weights=w[selected])
            else:
                means = np.full(len(dates), np.nan)
            db.execute("INSERT INTO means VALUES(?,?,?)", (key, code, _pack(means)))
    digest.update(json.dumps(info.get("difference"), sort_keys=True).encode())
    info["revision"] = digest.hexdigest()[:20]
    db.execute("DELETE FROM metadata")
    db.execute("INSERT INTO metadata VALUES(?)", (json.dumps(info, separators=(",", ":")),))
    db.commit()


def _replace_rain(pending, target):
    # Windows readers can briefly hold the previous database open during a
    # probe or an analysis. Never delete it to make room for the replacement.
    for attempt in range(8):
        try:
            pending.replace(target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(min(.05 * 2**attempt, 1))


def update_periods(root, request, progress):
    """Recalculate local changes and trends without invoking the download pipeline."""
    from contextlib import closing
    from regional_rain import ARCHIVE
    target = Path(root) / ARCHIVE
    settings = validate_rain(request)
    if not target.is_file():
        raise ValueError("Prepare municipal rainfall before choosing comparison years.")
    with preparation_lock(target):
        pending = target.with_suffix(".partial")
        try:
            shutil.copyfile(target, pending)
            with closing(sqlite3.connect(pending)) as db:
                info = json.loads(db.execute("SELECT json FROM metadata").fetchone()[0])
                grid = info["grid"]
                support = np.frombuffer(db.execute("SELECT mask FROM support").fetchone()[0], dtype=bool)
                shapes = {code: shape(json.loads(raw)) for code, raw in db.execute("SELECT id, polygons FROM geography")}
                x = grid["west"] + (np.arange(grid["width"]) + .5) * grid["step"]
                y = grid["north"] - (np.arange(grid["height"]) + .5) * grid["step"]
                weights = _weights(shapes, y, x)
                monthly = {date.fromisoformat(day): np.frombuffer(zlib.decompress(raw), dtype="<f4")
                           for day, raw in db.execute("SELECT day, amounts FROM frames WHERE cadence='monthly' ORDER BY day")}
                for key in ("custom", "difference", "trend", "confidence"):
                    info["periods"].pop(key, None)
                    db.execute("DELETE FROM frames WHERE cadence=?", (key,))
                    db.execute("DELETE FROM means WHERE cadence=?", (key,))
                info.update(customComparison=True, receivedBytes=0)
                _append(db, _changes(monthly, info, settings), support, weights, info, progress,
                        sha256(info["revision"].encode()))
            _replace_rain(pending, target)
        finally:
            pending.unlink(missing_ok=True)
    progress(stage="Municipal rainfall analysis ready", done=13, total=13)
    return info


def spatial_history(root, ids, geometry, cadence="monthly"):
    """Intersect the active municipal polygons and native PTI cells in projected area."""
    from contextlib import closing
    from analysis_progress import report
    from archive import readonly
    from regional_rain import ARCHIVE, _row, _selection, _version
    report("Matching the area to rainfall cells")
    polygon = shape(geometry)
    if polygon.geom_type not in ("Polygon", "MultiPolygon") or polygon.is_empty or not polygon.is_valid:
        raise ValueError("Select a valid region or wildfire perimeter.")
    version = _version(Path(root) / ARCHIVE)
    codes, missing = _selection(version, ids, cadence)
    with closing(readonly(version[0])) as db:
        grid = json.loads(db.execute("SELECT json FROM metadata").fetchone()[0])["grid"]
        supported = np.frombuffer(db.execute("SELECT mask FROM support").fetchone()[0], dtype=bool)
        shapes = [shape(json.loads(raw)) for code, raw in db.execute("SELECT id, polygons FROM geography")
                  if code in codes]
        region = polygon.intersection(unary_union([item for item in shapes if item.intersects(polygon)]))
        if region.is_empty or not region.area:
            raise ValueError("The chosen region does not intersect the active municipalities.")
        x = grid["west"] + (np.arange(grid["width"]) + .5) * grid["step"]
        y = grid["north"] - (np.arange(grid["height"]) + .5) * grid["step"]
        weights = _weights({"selected": region}, y, x)["selected"]
        chosen = np.flatnonzero(supported & (weights > 0))
        area = float(weights.sum())
        observed = float(weights[chosen].sum()) if not missing else 0
        rows = []
        total, = db.execute("SELECT count(*) FROM frames WHERE cadence=?", (cadence,)).fetchone()
        unit = "days" if cadence == "daily" else "months"
        for day, encoded in db.execute("SELECT day, amounts FROM frames WHERE cadence=? ORDER BY day", (cadence,)):
            if len(rows) % 64 == 0:
                report("Reading rainfall in this area", len(rows), total, unit)
            if observed:
                values = np.frombuffer(zlib.decompress(encoded), dtype="<f4")
                mean = float(np.dot(values[chosen], weights[chosen])) / observed
            else:
                mean = float("nan")
            rows.append(_row(day, mean, observed, area))
        report("Reading rainfall in this area", len(rows), total, unit)
    return {"series": rows, "municipalities": {}, "missing": missing,
            "coverage": round(100 * observed / area, 3)}


def build(root, progress, *, local_only=False):
    from regional_rain import ARCHIVE, status
    root = Path(root)
    target = root / ARCHIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    with preparation_lock(target):
        from regional_jobs import RAIN_STEP, space
        budget = space(root, sum(RAIN_STEP[3:]) * 10**6)
        if budget["blocked"]:
            raise ValueError(budget["blocked"])
        municipalities, daily, weights, info = observations(root, progress, local_only)
        previous = status(root)
        if set(previous["ids"]) - set(info["ids"]):
            raise ValueError("The new rainfall grid omits saved municipalities. The existing record was kept.")
        if previous.get("end", "") > info["end"] or previous.get("start", info["start"]) < info["start"]:
            raise ValueError("PTI-grid has fewer dates than the saved release. The existing record was kept.")
        request = None
        if previous.get("customComparison"):
            request = {k: v for k, v in previous["difference"].items() if k in ("months", "periodA", "periodB", "trend")}
            info["customComparison"] = True
        pending = target.with_suffix(".partial")
        if pending.exists():
            pending.unlink()
        db = sqlite3.connect(pending)
        try:
            _publish(db, municipalities, daily, weights, info, progress, request)
        finally:
            db.close()
        _replace_rain(pending, target)
        progress(stage="Municipal rainfall ready", done=13, total=13,
                 detail=f"{len(municipalities)} municipalities through {info['end']}")
    return info


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_folder", type=Path)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    build(args.archive_folder, lambda **fields: print(json.dumps(fields), flush=True), local_only=args.local_only)
