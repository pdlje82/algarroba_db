"""One daily grid per weather source and date, rendered at the selected municipalities.

All three readings share a single acquisition pass. Never mix the old CSIC
ERA5 temperature grids with hourly EODC data. The server uses regional_rain's
native-cell renderer and clips against the same mainland polygons as probes.
"""

from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from archive import read_manifest, read_record, readonly
import regional_rain as rain

DAY = timedelta(days=1)
FIELDS = ("rain", "tmin", "tmax")
ASSET = re.compile(r"base-(pti|era5)-([0-9a-f]{16})-(rain|tmin|tmax)-(\d{4}-\d{2}-\d{2})-([1-4])")
ERA_START = date(1990, 1, 1)  # Earliest supported by the viewer's EODC reader.


def _resolve(root, asset, ids):
    match = ASSET.fullmatch(asset)
    if not match:
        raise ValueError("Choose a regional weather date.")
    product, revision, field, day, span = match.groups()
    version = rain._version(Path(root) / f"andarax.regional-{product}.sqlite")
    meta = rain._metadata(version)
    if revision != meta["revision"]:
        raise ValueError("Weather coverage changed. Reload the map archive.")
    codes = tuple(sorted(set(meta["ids"]).intersection(ids)))
    if not codes:
        raise ValueError("Select mainland municipalities with prepared weather.")
    return version, codes, field, day, int(span)


@lru_cache(maxsize=96)
def _values(version, field, day, span):
    # All days must contribute, even for an extreme. A clear day cannot fill
    # a gap in its neighbour. The requested field came from a fixed whitelist.
    end = date.fromisoformat(day) + (span - 1) * DAY
    with closing(readonly(version[0])) as db:
        records = db.execute("SELECT " + field + " FROM daily WHERE day BETWEEN ? AND ? ORDER BY day",
                             (day, str(end))).fetchall()
    if len(records) != span:
        raise ValueError("Weather date outside this source's coverage.")
    arrays = [rain._unpack(record[0]) for record in records]
    if span == 1:
        return arrays[0]
    reduce = {"rain": sum, "tmin": min, "tmax": max}[field]
    return [reduce(row) if all(map(isfinite, row)) else float("nan") for row in zip(*arrays, strict=True)]


def tile(root, asset, z, x, y, ids):
    version, codes, field, day, span = _resolve(root, asset, ids)
    meta = rain._metadata(version)
    return rain.render_grid(version, codes, meta["grid"], _values(version, field, day, span),
                            meta["palette"][field], z, x, y)


def pixel(root, body, ids):
    asset = body["asset"]
    version, codes, field, day, span = _resolve(root, asset, ids)
    lon, lat = float(body["lon"]), float(body["lat"])
    if not -5 < lon < -1 or not 35 < lat < 39:
        raise ValueError("Choose a location on the map.")
    index = rain._point_index(version, codes, lon, lat)
    if index is None:
        return dict(available=False, asset=asset)
    value = _values(version, field, day, span)[index]
    return dict(available=True, asset=asset, lon=lon, lat=lat, width=1, height=1,
                x=[.5, 1e7, 0, 0, 0, 0], y=[.5, 0, 1e7, 0, 0, 0],
                unit="mm" if field == "rain" else "°C", values=[value if isfinite(value) else None])


def mainland_towns(root, ids=None):
    """Keep the same municipal boundaries for weather maps and rainfall statistics."""
    from shapely import box
    from shapely.geometry import shape

    features = read_record(root / "regional/municipalities.geojson")["features"]
    selected = set(ids) if ids is not None else {
        f["properties"]["id"] for f in features if f["properties"]["proposed"]}
    towns = {}
    mainland = box(-5, 36.5, -1, 39)
    for feature in features:
        code = feature["properties"]["id"]
        if code in selected:
            polygon = shape(feature["geometry"])
            if not polygon.is_valid:
                raise ValueError("Check the mainland geometry for " + code)
            shape_here = polygon if mainland.covers(polygon) else polygon.intersection(mainland)
            if shape_here.area <= 0 or not shape_here.is_valid:
                raise ValueError("Check the mainland geometry for " + code)
            towns[code] = shape_here
    if not towns or set(towns) != selected:
        raise ValueError("Incomplete municipal boundaries for weather preparation.")
    return towns


def _region(root, region, step):
    import numpy as np
    from shapely import box, area, intersection

    towns = mainland_towns(root, region["ids"])
    bounds = np.array([s.bounds for s in towns.values()]) / step
    # PTI edges align on quarter tenths of a degree. ERA grid *centres*
    # align on tenths. In both grids north is row zero.
    shift = 0 if step == .025 else .5
    west, south = np.floor(bounds[:, :2].min(axis=0) - shift).astype(int)
    east, north = np.ceil(bounds[:, 2:].max(axis=0) - shift).astype(int)
    x = np.round((np.arange(west, east) + shift + .5) * step, 5)
    y = np.round((np.arange(north - 1, south - 1, -1) + shift + .5) * step, 5)
    xc, yc = np.meshgrid(x, y)
    cells = box(xc - step/2, yc - step/2, xc + step/2, yc + step/2)
    masks = {}
    for code, polygon in sorted(towns.items()):
        masks[code] = area(intersection(cells, polygon)) > 0
        if not masks[code].any():
            raise ValueError("Missing native grid for " + code)
    return towns, masks, y, x


def _insert(target, y, x, cached, sy, sx, covered, *, saved_subset=False):
    """Align a saved rectangular subset to known centre coordinates."""
    import numpy as np
    iy, jy = np.where(np.isclose(y[:, None], sy[None, :], atol=1e-6, rtol=0))
    ix, jx = np.where(np.isclose(x[:, None], sx[None, :], atol=1e-6, rtol=0))
    if not len(iy) or not len(ix):
        # Older archives contain separate offshore rectangles. Skip those
        # only when reusing files, never silently accept a wrong download.
        if saved_subset and sy.size and sx.size and (
                sy.max() < y.min() or sy.min() > y.max() or sx.max() < x.min() or sx.min() > x.max()):
            return
        raise ValueError("Unexpected weather grid coordinates.")
    if len(set(jy)) != len(jy) or len(set(jx)) != len(jx) or len(set(iy)) != len(iy) or len(set(ix)) != len(ix):
        raise ValueError("Duplicate weather grid coordinates.")
    yy, xx = np.meshgrid(iy, ix, indexing="ij")
    take = ~covered[yy, xx]
    target[..., yy[take], xx[take]] = cached[..., jy[:, None], jx[None, :]][..., take]
    covered[yy, xx] = True


def _pti_field(root, field, index, first, last, y, x, wanted):
    """Split only at cached date boundaries and download uncovered geographic strips."""
    import numpy as np
    from regional_rain_build import _gaps
    from weather_sources import read_subset, ncss_file
    variable = field[1]
    weather = root / "sources/weather"
    saved = root / "regional" / ("rain/pti" if index == 0 else "weather/pti")
    dates = {first, last + DAY}
    cache = []
    for folder in (weather / "andarax/pti/netcdf", weather / "pti/netcdf", saved):
        for path in sorted(folder.rglob(f"{variable}-{first.year}-??-??-{first.year}-??-??.nc")):
            start = date.fromisoformat(path.stem[-21:-11])
            stop = date.fromisoformat(path.stem[-10:])
            if stop >= first and start <= last:
                dates.update([max(first, start), min(last, stop) + DAY])
                cache.append((path, start, stop))
    dates = sorted(dates)
    result = np.full(((last-first).days + 1, len(y), len(x)), np.nan, np.float32)
    for a, b in zip(dates, dates[1:]):
        dest = result[(a-first).days:(b-first).days]
        covered = np.zeros_like(wanted)
        def load(path, *, saved_subset=False):
            _, sy, sx, values = read_subset(path, variable, a, b-DAY, index)
            _insert(dest, y, x, values, sy, sx, covered, saved_subset=saved_subset)
        for path, start, stop in cache:
            if start <= a and stop >= b-DAY:
                load(path, saved_subset=True)
            if covered[wanted].all():
                break
        for rows, cols in _gaps(covered, wanted):
            ys, xs = y[rows], x[cols]
            bounds = [round(float(c), 6) for c in (xs[0] - .003, ys[-1] - .003, xs[-1] + .003, ys[0] + .003)]
            folder = saved / sha256(str(bounds).encode()).hexdigest()[:16]
            folder.mkdir(exist_ok=True, parents=True)
            file = ncss_file(field, folder, bounds, a, b-DAY)
            try:
                load(file)
            except (ValueError, RuntimeError):
                # Quarantine only a newly fetched, unreadable subset.
                file.replace(file.with_suffix(".invalid"))
                raise
        if not covered[wanted].all():
            raise ValueError(f"{variable} does not cover the mainland for {a} to {b-DAY}.")
    return result


def _pti_rain(root, field, first, last, y, x, wanted, ids):
    """Use the published regional archive, even if raw checkpoint files were retired."""
    import numpy as np
    info = rain.status(root)
    if (info["ready"] and set(ids) <= set(info["ids"]) and str(first) >= info["start"] and
            str(last) <= info["end"] and info["grid"]["step"] == .025):
        grid = info["grid"]
        gx = grid["west"] + (np.arange(grid["width"]) + .5) * .025
        gy = grid["north"] - (np.arange(grid["height"]) + .5) * .025
        with closing(readonly(root / rain.ARCHIVE)) as db:
            rows = db.execute("SELECT day,amounts FROM frames WHERE cadence='daily' AND day BETWEEN ? AND ? ORDER BY day",
                              (str(first), str(last))).fetchall()
        if len(rows) == (last-first).days + 1:
            raw = np.stack([np.frombuffer(rain._unpack(blob), dtype="f") for day, blob in rows])
            result = np.full((len(raw), len(y), len(x)), np.nan, np.float32)
            covered = np.zeros_like(wanted)
            _insert(result, y, x, raw.reshape(len(raw), len(gy), len(gx)), gy, gx, covered)
            if covered[wanted].all():
                return result
    return _pti_field(root, field, 0, first, last, y, x, wanted)


def _pti(root, y, x, wanted, ids, stage):
    import numpy as np
    from regional_rain_build import START
    from weather_sources import WEATHER_SOURCES, source_end

    fields = WEATHER_SOURCES["pti"]["variables"]
    stage("Checking PTI-grid daily archive dates")
    ends = [min(date.today(), source_end(path)) for path, _ in fields]
    stop = max(ends)
    for year in range(START.year, stop.year+1):
        a, b = date(year, 1, 1), min(date(year, 12, 31), stop)
        data = np.full(((b-a).days+1, 3, len(y), len(x)), np.nan, np.float32)
        for i, (field, end) in enumerate(zip(fields, ends)):
            if end < a:
                continue
            stage(f"PTI-grid · {year} · {('rainfall','daily lows','daily highs')[i]}",
                  year - START.year, stop.year - START.year + 1)
            latest = min(b, end)
            values = (_pti_rain(root, field, a, latest, y, x, wanted, ids) if i == 0 else
                      _pti_field(root, field, i, a, latest, y, x, wanted))
            data[:len(values), i] = values
        yield a, data, None

def _era_block(folder, first, last, y, x):
    import numpy as np
    import orbit_weather

    bounds = list(map(float, [x[0], y[-1], x[-1], y[0]]))
    key = sha256(repr(bounds).encode()).hexdigest()[:16]
    target = folder / f"{key}-{first}-{last}.npz"
    cached_days = 0
    if target.is_file():
        with np.load(target, allow_pickle=False) as cache:
            cached_final = date.fromisoformat(str(cache["final"]))
            block = cache["days"]
            cached_days = len(block)
            expected = (last-first).days+1
            if (block.shape[1:] != (3, len(y), len(x)) or not 1 <= cached_days <= expected
                    or (cached_final >= last and cached_days != expected)):
                raise ValueError(f"Check the ERA5-Land checkpoint {target.name}.")
            # EODC can publish another day or revise preliminary values between
            # two updates on the same date. Only final periods are immutable.
            if cached_final >= last:
                return block, cached_final
    with TemporaryDirectory(dir=folder) as temp:
        hourly, final, snapshot = orbit_weather._hourly(Path(temp), first, last, bounds)
    days, yy, xx, fields = hourly
    if not (np.array_equal(yy,y) and np.array_equal(xx,x)):
        raise ValueError("ERA5-Land latitude or longitude order changed. Check the EODC source.")
    if not days or days != [first + i*DAY for i in range(len(days))] or days[-1] > last:
        raise ValueError("Check the daily ERA5-Land dates.")
    if cached_days and (len(days) < cached_days or final < cached_final):
        raise ValueError("ERA5-Land coverage regressed. Keeping the last checkpoint.")
    block = np.stack(fields, axis=1).astype("f")
    if block.shape != (len(days), 3, len(y), len(x)):
        raise ValueError("Incomplete ERA5-Land hourly aggregation.")
    _validate(block)
    pending = target.with_suffix(".tmp")
    with pending.open("wb") as stream:
        np.savez_compressed(stream, days=block, final=str(final), snapshot=snapshot, checked=str(date.today()))
    pending.replace(target)
    return block, final


def _era(root, y, x, wanted, stage):
    """Reuse final EODC days on the original footprint and request the missing strips."""
    import numpy as np
    import orbit_weather as orbit
    from regional_rain_build import _gaps
    from weather import read_daily, NODATA

    folder = root / "regional/weather/era5"
    folder.mkdir(exist_ok=True, parents=True)
    spec = read_record(root / orbit.STAGED)
    saved = {}
    if spec:
        if not orbit.status(root) or orbit._digest(root / orbit.FOLDER / spec["path"]) != spec["sha256"]:
            raise ValueError("The saved ERA5-Land observations failed their integrity check.")
        _, _, saved, footprint = read_daily(root / orbit.STAGED)
        if saved:
            final = min(max(saved), date.fromisoformat(spec["consolidated"]))
            _, h, w = next(iter(saved.values())).shape
            sy = np.round(footprint[3] - .1*(np.arange(h)+.5), 5)
            sx = np.round(footprint[0] + .1*(np.arange(w)+.5), 5)

    # Fixed year ranges give resumable checkpoints while keeping hourly
    # intermediates bounded. The last range may end at the provider's frontier.
    start, stop = ERA_START, date.today()
    while start <= stop:
        b = min(date(min(start.year+4,stop.year),12,31),stop)
        if saved:
            if start < min(saved):
                b = min(b, min(saved)-DAY)
            elif start <= final:
                b = min(b, final)
        data = np.full(((b-start).days+1, 3, len(y), len(x)), np.nan, np.float32)
        covered = np.zeros_like(wanted)
        stage(f"ERA5-Land · {start} to {b}", (start-ERA_START).days, (stop-ERA_START).days+1)
        if saved and min(saved) <= start <= final:
            previous = np.stack([saved[start+i*DAY] for i in range(len(data))])
            previous[previous == NODATA] = np.nan
            _insert(data, y, x, previous, sy, sx, covered)
        consolidated = b
        available = len(data)
        for rows, cols in _gaps(covered, wanted):
            block, confirmed = _era_block(folder,start,b,y[rows],x[cols])
            available = min(available, len(block))
            consolidated = min(consolidated,confirmed)
            data[:len(block), :, rows, cols] = block
            covered[rows, cols] = True
        if not covered[wanted].all():
            raise ValueError("ERA5-Land coverage is incomplete.")
        if available < len(data) and (b < stop or (saved and start+available*DAY <= max(saved))):
            raise ValueError("EODC has fewer dates than the saved archive. Try again later.")
        yield start, data[:available], consolidated
        start = b + DAY


def _validate(data):
    import numpy as np
    wet, low, high = (data[:, i] for i in range(3))
    if (np.isinf(data).any() or np.any(wet < 0) or np.any(low < -90) or np.any(high > 65)
            or np.any(high < -90) or np.any(low > 65)
            or np.any(low > high)):
        raise ValueError("Invalid daily grid. Check precipitation units and temperature extremes.")


def _save_csv(db, numeric, target, stage):
    """One native grid CSV per release. Skip unselected cells and leave source gaps empty."""
    from weather import COLUMNS
    if target.exists() and target.stat().st_size:
        return
    target.parent.mkdir(exist_ok=True, parents=True)
    temp = target.with_suffix(".tmp")
    total = db.execute("SELECT COUNT(*) FROM daily").fetchone()[0]
    with temp.open("w", encoding="ascii", newline="") as out:
        out.write(",".join(COLUMNS)+"\n")
        for i, (day, *raw) in enumerate(db.execute("SELECT day,rain,tmin,tmax FROM daily ORDER BY day")):
            if i % 200 == 0:
                stage(f"Saving weather table · {day}", i, total)
            fields = [rain._unpack(record) for record in raw]
            lines = []
            for loc, coord in numeric:
                values = [field[loc] for field in fields]
                if not any(map(isfinite, values)):
                    continue
                lines.append(day + coord + ",".join(format(v, ".9g") if isfinite(v) else "" for v in values) + "\n")
            out.writelines(lines)
    temp.replace(target)

def pack(writer, region, product, stage):
    """Build a replaceable regional source archive. Do not edit the live publication."""
    import numpy as np
    from alhama import layer, GROUP_WATER
    from geodata import RAIN, TEMP, ramp_legend
    from orbit_weather import URL
    from regional_rain_build import _pack
    from weather import SOURCES, COLUMNS
    from weather_sources import WEATHER_SOURCES

    if product not in ("pti", "era5") or writer.append:
        raise ValueError("Use a staged regional PTI-grid or ERA5-Land archive.")
    provider = "pti" if product == "pti" else "era5-land"
    source = SOURCES[provider]
    step = source["step"]
    root = writer.target.parent
    stage("Checking municipal weather grids")
    towns, masks, y, x = _region(root, region, step)
    wanted = np.logical_or.reduce(list(masks.values()))
    use = wanted.ravel()
    grid = dict(north=float(y[0]+step/2), west=float(x[0]-step/2), step=step, width=len(x), height=len(y))
    palettes = dict(rain=RAIN, tmin=TEMP, tmax=TEMP)
    info = dict(ids=sorted(towns), grid=grid, palette=palettes)
    db = writer.db
    db.executescript("""
        DROP TABLE IF EXISTS geography;
        DROP TABLE IF EXISTS metadata;
        DROP TABLE IF EXISTS daily;
        DELETE FROM assets;
        CREATE TABLE geography(id TEXT PRIMARY KEY, polygons TEXT NOT NULL);
        CREATE TABLE metadata(json TEXT NOT NULL);
        CREATE TABLE daily(day TEXT PRIMARY KEY,rain BLOB,tmin BLOB,tmax BLOB,cells BLOB) WITHOUT ROWID;
    """)
    digest = sha256(json.dumps(info,sort_keys=True).encode())
    for code in info["ids"]:
        polygons = json.dumps(towns[code].__geo_interface__, separators=(",",":"))
        digest.update(polygons.encode())
        db.execute("INSERT INTO geography VALUES(?,?)", (code, polygons))
    days = []
    counts = []
    last_final = None
    periods = _pti(root, y, x, wanted, info["ids"], stage) if product == "pti" else _era(root, y, x, wanted, stage)
    for first, data, final in periods:
        if not len(data) or (days and first != days[-1] + DAY):
            raise ValueError("Non-contiguous regional weather dates.")
        if final:
            last_final = final
        _validate(data)
        data[:, :, ~wanted] = np.nan
        # Daily counts by field and municipality preserve source gaps at coastal cells.
        # Codes are in metadata order, uint16 little endian. Do not impute uncovered areas.
        valid = np.isfinite(data)
        coverage = np.stack([valid[:,:,mask].sum(axis=2) for mask in masks.values()], axis=2).astype("<u2")
        counts.append(coverage)
        for i, record in enumerate(data):
            day = first + i*DAY
            fields = [_pack(frame) for frame in record]
            digest.update(str(day).encode())
            for field in fields:
                digest.update(field)
            days.append(day)
            db.execute("INSERT INTO daily VALUES(?,?,?,?,?)", (str(day), *fields, coverage[i].tobytes()))
        db.commit()
    if not days:
        raise ValueError("No complete regional weather dates are available.")
    counts = np.concatenate(counts)
    published = {}
    if writer.target.exists():
        published = {entry["id"]:entry["weatherDays"] for entry in read_manifest(writer.target)["layers"]
                     if entry.get("weatherDays")}
    for i, field in enumerate(FIELDS):
        previous = published.get(provider + "-" + field)
        if not previous:
            continue
        # Refuse a temporarily shortened catalogue or lost daily checkpoints.
        # A provider may legitimately revise values within its preliminary period.
        first = date.fromisoformat(previous["first"])
        last = date.fromisoformat(previous["last"])
        old_absent = set(previous["missing"])
        if (days[0] > first or days[-1] < last or
                any(first <= day <= last and str(day) not in old_absent
                    for day, valid in zip(days,counts[:, i].any(axis=1)) if not valid)):
            raise ValueError("Weather coverage regressed. Keeping the last complete archive.")
    revision = digest.hexdigest()[:16]
    info.update(revision=revision, first=str(days[0]), last=str(days[-1]))
    db.execute("INSERT INTO metadata VALUES(?)", (json.dumps(info),))
    records = [(int(i), f",{x[i%len(x)]},{y[i//len(x)]},") for i in np.flatnonzero(use)]
    relative = Path("values") / writer.target.stem / f"weather-{revision}.csv"
    _save_csv(db, records, root / relative, stage)
    if product == "pti":
        url = WEATHER_SOURCES["pti"]["url"]
        release = WEATHER_SOURCES["pti"]["release"]
        definition = WEATHER_SOURCES["pti"]["day"]
    else:
        url = URL
        release = "Copernicus ERA5-Land · EODC Orbit hourly"
        definition = ("UTC days use rain ending at 01:00 through the next 00:00 and air temperature "
                      f"extremes at 00:00–23:00. Final through {last_final}. Later dates are preliminary.")
    bounds = [grid["west"], float(y[-1] - step/2), float(x[-1] + step/2), grid["north"]]
    numeric = dict(path=relative.as_posix(), crs="4326", fields=list(COLUMNS), sourceRelease=release,
                   dayDefinition=definition, gridSpacing=step, bounds=bounds)
    result = []
    for i, (field, title) in enumerate(zip(FIELDS, ("Rainfall","Minimum temperature","Maximum temperature"))):
        available = np.flatnonzero(counts[:, i].any(axis=1))
        if not len(available):
            raise ValueError(f"No valid mainland cells for {title.lower()}.")
        first, last = int(available[0]), int(available[-1])
        values = counts[first:last+1, i]
        missing = [str(days[first+j]) for j in np.flatnonzero(~values.any(axis=1))]
        reports = {}
        for j,(code, mask) in enumerate(masks.items()):
            cells = int(mask.sum())
            reports[code] = dict(cells=cells, days=int((values[:, j]>0).sum()),
                                 completeDays=int((values[:, j]==cells).sum()))
        gaps = int((values < [r["cells"] for r in reports.values()]).any(axis=1).sum())
        a, b = str(days[first]), str(days[last])
        prefix = f"base-{product}-{revision}-{field}-"
        dates = dict(first=a,last=b,prefix=prefix,missing=missing,days=len(available),
                     nativeCells=len(records),municipalities=reports,daysWithGaps=gaps)
        asset = prefix + a + "-1"
        spec = dict(asset=asset, minZoom=5, maxZoom=10, captured=a, label=a, interval="daily", start=a, days=1)
        with writer.write_asset(asset, spec, allow_empty=True):
            pass
        result.append(layer(
            provider + "-" + field, f"{title} · {source['title']}", GROUP_WATER, "weather",
            [spec], source["source"], url, resolution=source["resolution"], values=numeric,
            weatherDays=dates, legend=ramp_legend(palettes[field], "mm" if i == 0 else "°C"),
            note=f"Daily source coverage {a} to {b}. {definition} Missing native cells stay blank. "
                 "The CSV covers all prepared mainland municipalities."))
    return result
