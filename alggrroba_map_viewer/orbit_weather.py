"""Check and stage current Andarax ERA5-Land inputs independently of image imports.

The lightweight server only reads the status. The QGIS worker aggregates daily
maps using the CDS time convention. The optional helper reads public EODC data.
"""
import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from archive import preparation_lock, read_record, write_record

APP = Path(__file__).resolve().parent
READER = APP / ".venv/orbit" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
FOLDER = Path("sources/weather/andarax/era5-land")
BASE = FOLDER / "era5-land-2017-01-01-2021-12-31.json"
STAGED = FOLDER / "orbit.json"
URL = "https://eodc.eu/35-years-of-hourly-weather-over-land-one-datacube-era5-land-data-now-in-eodc-orbit/"
FIRST = date(2017, 1, 1)
BASE_END = date(2021, 12, 31)


def status(root, layers=None):
    """Only offer complete files. Their digest is checked again before use."""
    try:
        row = read_record(root / STAGED)
        if not re.fullmatch(r"orbit-[a-f0-9]{16}\.csv", row.get("path", "")):
            return None
        if (root / FOLDER / row["path"]).stat().st_size != row["bytes"]:
            return None
        result = {key: date.fromisoformat(row[key]).isoformat() for key in ("through", "consolidated", "checked")}
        if layers is not None:
            # A preliminary day may be corrected even when the most recent date is unchanged.
            expected = "weather-era5-land-" + row["sha256"][:16] + ".csv"
            published = {item["id"]: item.get("values") or {} for item in layers}
            result["needsPublication"] = any(
                Path(meta.get("path", "")).name != expected or meta.get("dayDefinition") != row["dayDefinition"]
                for meta in (published.get(f"era5-land-{field}", {}) for field in ("rain", "tmin", "tmax")))
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return None


def preview(root):
    free = shutil.disk_usage(root).free
    plan = dict(steps=["Use one hourly Copernicus ERA5-Land series from EODC Orbit from 2017 onwards.",
                       "Check the original Andarax grid and overlapping observations. Keep the older CSIC files separately.",
                       "Use the normal ERA5-Land import after the current batch finishes to publish the maps."],
                downloadBytes=120_000_000, retainedBytes=15_000_000, workingBytes=200_000_000)
    if not READER.is_file():
        plan["blocked"] = "Install the optional EODC weather reader and reopen the viewer."
    elif not (root / BASE).is_file():
        plan["blocked"] = "Import the original ERA5-Land weather package first."
    elif free < 50_250_000_000:
        plan["blocked"] = "Free space for the ERA5-Land update and the 50 GB reserve."
    return plan


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _hourly(folder, first, through, bounds):
    import numpy as np
    from cds_weather import daily_from_hourly

    request, target = folder / "request.json", folder / "hourly.npz"
    request.write_text(json.dumps(dict(first=str(first), through=str(through), bounds=bounds)), encoding="utf-8")
    try:
        response = subprocess.run([str(READER), "-I", "-B", str(APP / "orbit_reader.py"), str(request), str(target)],
                                  capture_output=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ValueError("The ERA5-Land request timed out. Retry when the connection is stable.") from None
    if response.returncode:
        # Keep environment paths and connection details out of the viewer.
        reason = re.search(rb"could not be read from EODC \((\w+)\)", response.stderr)
        kind = reason[1].decode() if reason else "reader unavailable"
        raise ValueError(f"Could not read ERA5-Land from EODC ({kind}). Check the reader and connection, then retry.")
    with np.load(target, allow_pickle=False) as raw:
        end = date.fromisoformat(str(raw["through"]))
        consolidated = min(end, date.fromisoformat(str(raw["consolidated"])))
        if not first <= end <= through:
            raise ValueError("Unexpected ERA5-Land dates.")
        origin = datetime.combine(first, time(), tzinfo=timezone.utc)
        hours = [origin + timedelta(hours=i) for i in range(24 * ((end - first).days + 1) + 1)]
        y, x = raw["latitude"], raw["longitude"]
        values = {key: (hours, y, x, raw[field]) for key, field in (("temperature", "t2m"), ("rain", "tp"))}
        if any(v.shape != (len(hours), len(y), len(x)) for _, _, _, v in values.values()):
            raise ValueError("Incomplete ERA5-Land hourly grid.")
        daily = daily_from_hourly(values, first, end)
        return daily, consolidated, str(raw["snapshot"])


def _check(daily, saved, footprint, final):
    """Check coordinates, complete days and agreement over common grid cells."""
    import numpy as np
    from geodata import NODATA

    days, y, x, fields = daily
    west, south, east, north = footprint
    if (not np.allclose(x, np.linspace(west+.05, east-.05, len(x)), rtol=0, atol=1e-5)
            or not np.allclose(y, np.linspace(north-.05, south+.05, len(y)), rtol=0, atol=1e-5)
            or fields[0].shape[1:] != next(iter(saved.values())).shape[1:]):
        raise ValueError("The ERA5-Land grids differ. The existing weather data have been kept.")
    if days[-1] < max(saved):
        raise ValueError("EODC has fewer dates than the saved archive. Retry after the provider catches up.")
    # The old temperature grid extends over the sea. Use the stable rainfall
    # footprint for all three fields, so a failed chunk cannot erase land cells.
    land = np.logical_or.reduce([d[0] != NODATA for d in saved.values()])
    if not land.any() or any(not np.isfinite(a[:, land]).all() for a in fields):
        raise ValueError("Incomplete ERA5-Land land cells. Retry the weather check.")
    rain, low, high = fields
    if np.nanmin(rain) < 0 or np.nanmin(low) < -90 or np.nanmax(high) > 65 or np.any(low > high):
        raise ValueError("Unexpected ERA5-Land values. Check the source units and try again.")
    # Preliminary values can legitimately change when ECMWF consolidates them.
    shared = [i for i, d in enumerate(days) if d <= final and d in saved]
    if not shared:
        raise ValueError("No matching dates to check the current weather data.")
    stats = {}
    for j, (key, values) in enumerate(zip(("rain", "tmin", "tmax"), fields)):
        old = np.stack([saved[days[i]][j] for i in shared])
        new = values[shared]
        valid = (old != NODATA) & np.isfinite(new)
        if not valid.any():
            raise ValueError(f"No matching {key} observations for the ERA5-Land check.")
        delta = np.abs(new[valid] - old[valid])
        stats[key] = dict(count=int(valid.sum()), meanAbsoluteError=round(float(delta.mean()), 5),
                          p99=round(float(np.percentile(delta, 99)), 5))
    return stats


def _temperature_pattern(root, daily):
    """Cross-check spatial orientation against fully sampled local PTI cells, if saved."""
    import numpy as np
    from weather_sources import read_subset

    start, end = date(2021, 1, 1), BASE_END
    folder = root / FOLDER.parent / "pti/netcdf"
    days, y, x, fields = daily
    result = {}
    for j, key in enumerate(("tmin", "tmax"), 1):
        source = folder / f"{key}-{start}-{end}.nc"
        if not source.is_file():
            continue
        _, fine_y, fine_x, fine = read_subset(source, key, start, end, j)
        coarse = fields[j][days.index(start):days.index(end)+1]
        pairs = []
        for r, lat in enumerate(y):
            for c, lon in enumerate(x):
                group = fine[:, abs(fine_y-lat) < .05, :][:, :, abs(fine_x-lon) < .05]
                values = coarse[:, r, c]
                if group.shape == (365, 4, 4) and np.isfinite(group).all() and np.isfinite(values).all():
                    pairs.append((group.mean(), values.mean()))
        if len(pairs) < 3:
            continue
        pti, orbit = np.asarray(pairs).T
        correlation = float(np.corrcoef(pti, orbit)[0, 1])
        if not np.isfinite(correlation) or correlation <= 0:
            raise ValueError(f"Check the ERA5-Land {key} grid. Its temperature pattern disagrees with PTI-grid.")
        result[key] = dict(cells=len(pairs), correlation=round(correlation, 4),
                           meanAbsoluteDifference=round(float(np.abs(pti - orbit).mean()), 4))
    return result


def _prepare(root, through, progress):
    from weather import COLUMNS, read_daily
    from weather_sources import write_daily_rows

    previous = status(root)
    file = root / STAGED
    if file.exists() and not previous:
        raise ValueError("The previous ERA5-Land weather download is incomplete. Check the saved files.")
    if previous:
        spec = read_record(file)
        if _digest(file.parent / spec["path"]) != spec["sha256"]:
            raise ValueError("The saved ERA5-Land inputs have changed. Check the weather files before importing.")
        if previous["checked"] >= str(date.today()) and spec["requested"] >= str(through):
            return file
    progress(stage="Checking the saved weather grid", done=0, total=4, detail="Original Andarax archive · 0.1° cells")
    _, saved_csv, saved, footprint = read_daily(file if previous else root / BASE)
    # Never splice EODC temperatures onto the incompatible CSIC temperature
    # series. Revisit preliminary days plus a month of final data on refresh.
    final = date.fromisoformat(previous["consolidated"]) if previous else BASE_END
    first = max(FIRST, final - timedelta(days=30)) if previous else FIRST
    bounds = [round(c + pad, 1) for c, pad in zip(footprint, (.05, .05, -.05, -.05))]
    with TemporaryDirectory(dir=file.parent, prefix="orbit-") as work:
        progress(stage="Reading hourly ERA5-Land from EODC", done=1, total=4,
                 detail=f"{first} onwards · air temperature and precipitation")
        daily, consolidated, snapshot = _hourly(Path(work), first, through, bounds)
        progress(stage="Comparing weather observations", detail="Checking matching days and native cells", done=2, total=4)
        checks = _check(daily, saved, footprint, final)
        pattern = spec.get("pti2021", {}) if previous else _temperature_pattern(root, daily)
        if consolidated < final:
            raise ValueError("The provider has withdrawn previously final ERA5-Land dates. Retry later.")
        # On migration only the rain field in the independent daily package
        # is comparable. Check both temperatures as well on every subsequent refresh.
        if checks["rain"]["meanAbsoluteError"] > .12 or (
                previous and any(checks[k]["meanAbsoluteError"] > .03 for k in ("tmin", "tmax"))):
            errors = ", ".join(f"{k} {s['meanAbsoluteError']:.3f}" for k, s in checks.items())
            raise ValueError(f"ERA5-Land overlap needs review. Mean absolute differences in mm and °C · {errors}. Saved maps unchanged.")
        days, y, x, fields = daily
        progress(stage="Saving daily weather inputs", done=3, total=4, detail=f"Through {days[-1]}")
        staged = Path(work) / "daily.csv"
        with staged.open("w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out)
            writer.writerow(COLUMNS)
            start = 0
            if previous:
                # Preserve final observations exactly, including their decimal precision.
                with saved_csv.open(newline="", encoding="utf-8-sig") as src:
                    for row in csv.DictReader(src):
                        if row["date"] <= str(final):
                            writer.writerow([row[key] for key in COLUMNS])
                start = (final - first).days + 1
            write_daily_rows(writer, days[start:], y, x, [a[start:] for a in fields])
        digest = _digest(staged)
        target = file.parent / f"orbit-{digest[:16]}.csv"
        if target.exists() and _digest(target) != digest:
            raise ValueError("The cached weather file failed its integrity check. Saved maps unchanged.")
        end = str(days[-1])
        convention = ("EODC hourly ERA5-Land from 2017 uses UTC days with rain "
                      "ending 01:00 to the next 00:00 and temperature extremes at 00:00–23:00. "
                      f"Final through {consolidated}. Later days are preliminary.")
        result = dict(provider="era5-land", path=target.name, bytes=staged.stat().st_size, sha256=digest,
                      requested=str(through), checked=str(date.today()), through=end, consolidated=str(consolidated),
                      sourceUrl=URL, snapshot=snapshot, overlap=checks, dayDefinition=convention,
                      comparison="EODC" if previous else "CSIC", pti2021=pattern,
                      release=f"Copernicus ERA5-Land · EODC Orbit from 2017 through {end}")
        check = Path(work) / "check.json"
        check.write_text(json.dumps({**result, "path": staged.name}), encoding="utf-8")
        _, _, reread, _ = read_daily(check)
        if len(reread) != (days[-1] - FIRST).days + 1 or max(reread) != days[-1]:
            raise ValueError("Incomplete daily weather history. Saved maps unchanged.")
        if not target.exists():
            staged.replace(target)
        if previous:
            result["previous"] = spec["path"] if spec["path"] != target.name else spec.get("previous")
        write_record(file, result)
        # Keep one previous generation. Never remove originals or published values.
        if previous:
            old = spec.get("previous") or ""
            if old not in (result.get("previous"), target.name) and re.fullmatch(r"orbit-[a-f0-9]{16}\.csv", old):
                archived = file.parent / old
                try:
                    if archived.is_file() and not archived.is_symlink() and _digest(archived)[:16] == old[6:22]:
                        archived.unlink()
                except OSError:
                    pass  # A reader may still be using the old generation on Windows.
        return file


def prepare(root, through, progress):
    plan = preview(root)
    if plan.get("blocked"):
        raise ValueError(plan["blocked"])
    with preparation_lock(root / STAGED):
        return _prepare(root, through, progress)


def run(root, progress):
    file = prepare(root, date.today(), progress)
    info = read_record(file)
    return dict(state="complete", jobs=["era5Inputs"], stage="ERA5-Land inputs verified", done=4, total=4,
                detail=f"Saved through {info['through']}. Final through {info['consolidated']}. "
                       "Use the ERA5-Land import to publish the weather maps after the current batch finishes.")
