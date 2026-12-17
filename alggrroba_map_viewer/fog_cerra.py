"""CERRA weather for all approved mainland cells. Never request one file per municipality.

Stored months correspond to 3-hour UTC *origins*. Temperatures, humidity, winds
and cloud cover use analyses and +1/+2 forecasts. Solar and cloud liquid use
+1/+2/+3 forecasts. The public iterator aligns by valid time, adding the previous
23 UTC sample for temperature changes. See CERRA.md for data conventions.
"""
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from zipfile import BadZipFile

from archive import checksum, preparation_lock, write_record

APP = Path(__file__).resolve().parent
FOLDER = Path("regional/fog/cerra")
VERSION = "cerra-hourly-v3"
SINGLE = "reanalysis-cerra-single-levels"
PROFILE = "reanalysis-cerra-height-levels"
DATASETS = {SINGLE: "10.24381/cds.622a565a", PROFILE: "10.24381/cds.38b394e6"}
LEVELS = (15, 50, 100, 200, 300, 500)
SURFACE = ("2m_temperature", "2m_relative_humidity", "10m_wind_speed", "10m_wind_direction",
           "low_cloud_cover", "total_cloud_cover")
UPPER = ("temperature", "relative_humidity")
MONTHS = tuple(f"{year}-{month:02}" for year in range(2021, 2026) for month in range(1, 13))
WARMUP = "2020-12-31"
SAVED = ("t", "d", "u", "v", "low", "cloud", "solar", "level_t", "level_d", "liquid")
FORECAST_ONLY = ("solar", "liquid")
# Bounds of the approved 72-town land grid snapped outwards to 0.05°, plus
# one surrounding cell in each direction. Validate the footprint before use.
AREA = (37.35, -3.4, 36.6, -1.8)
SETUP = "Install requirements-cds.txt in the viewer environment for CERRA."
CREDENTIALS = "Set a CDS personal access token in ~/.cdsapirc and accept the two CERRA dataset licences."


def _python():
    default = APP.parent / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return Path(os.environ.get("MAP_VIEWER_CDS_PYTHON", default))


def _environment():
    # QGIS sets Python paths to its own bundled interpreter.
    return {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH", "PYTHONHOME")}


@lru_cache(maxsize=3)
def _packages(python, stamp):
    try:
        # Only look for installed packages. No API contact or token reads.
        code = ("import importlib.util as u; "
                "raise SystemExit(not all(u.find_spec(n) for n in ('cdsapi','eccodes','numpy')))")
        return subprocess.run([str(python), "-B", "-c", code], env=_environment(),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _key_present():
    """Mirror the CDS client's key lookup. A saved placeholder or plain text is insufficient."""
    key = os.environ.get("CDSAPI_KEY")
    if key is None:
        config = Path(os.environ.get("CDSAPI_RC", Path.home() / ".cdsapirc"))
        try:
            if config.stat().st_size > 16384:
                return False
            with config.open(encoding="utf-8") as lines:
                for line in lines:
                    name, sep, value = line.strip().partition(":")
                    if sep and name == "key":
                        key = value.strip()
        except (OSError, UnicodeError):
            return False
    return bool(key and ":" not in key and not key.startswith(("<", "#")) and len(key.split()) == 1)


def _access():
    python = _python()
    try:
        folders = [python.parent.parent / "Lib/site-packages"] if os.name == "nt" else list(
            (python.parent.parent / "lib").glob("python*/site-packages"))
        stamp = tuple(p.stat().st_mtime_ns for p in folders if p.is_dir())
        installed = python.is_file() and _packages(python, stamp)
    except OSError:
        installed = False
    credentials = _key_present()
    return dict(configured=installed and credentials, dependenciesReady=installed, credentialsFound=credentials)


def _cells():
    n, w, s, e = AREA
    return (round((n-s)*20)+1)*(round((e-w)*20)+1)


def _origins(month):
    if month == WARMUP:
        return [datetime(2020, 12, 31, 21, tzinfo=timezone.utc)]
    start = datetime.fromisoformat(month + "-01").replace(tzinfo=timezone.utc)
    return [start + timedelta(hours=i*3) for i in range(monthrange(start.year, start.month)[1]*8)]


def _task(kind, origins):
    heights = kind.startswith("profile")
    forecast = kind.endswith("forecast")
    product = PROFILE if heights else SINGLE
    fields = list(UPPER if heights else SURFACE)
    if kind == "terrain":
        fields = ["orography"]
    elif forecast:
        fields.append("specific_cloud_liquid_water_content" if heights else "surface_solar_radiation_downwards")
    first = origins[0]
    job = "forecast" if forecast else "analysis"
    query = dict(data_type=["reanalysis"], variable=fields, product_type=[job] if heights else job,
                 year=[str(first.year)], month=[f"{first.month:02}"],
                 day=sorted({d.strftime("%d") for d in origins}),
                 time=sorted({d.strftime("%H:00") for d in origins}),
                 data_format="grib", area=list(AREA), grid=[.05, .05])
    if forecast:
        query["leadtime_hour"] = ["1", "2", "3"]
    if heights:
        query["height_level"] = [f"{v}_m" for v in LEVELS]
    else:
        query["level_type"] = "surface_or_atmosphere"
    messages = len(fields)*len(origins)*(3 if forecast else 1)*(len(LEVELS) if heights else 1)
    # Even uncompressed float32 + a generous GRIB header must fit. A single
    # whole-Europe field is normally larger than either of the pilot batches.
    limit = messages * (4*_cells() + 1024)
    if limit > 96_000_000:
        raise ValueError("The requested CERRA batch exceeds the regional download limit.")
    return dict(product=product, query=query, cycles=[d.isoformat() for d in origins], limit=limit)


def _cost(month):
    hours = len(_origins(month))*3
    # The live pilot returned 2,102 bytes per analysis field for 528 cells,
    # and 2,106 per forecast. Constant fields can compress further.
    return hours*(7+3*len(LEVELS)+(6+2*len(LEVELS))/3)*(3*_cells()+522)


def _parts(month):
    kinds = ("surface analysis", "profile analysis", "surface forecast", "profile forecast")
    return ("terrain", *kinds) if month == WARMUP else kinds


def _task_name(task):
    return sha256(json.dumps(task, sort_keys=True).encode()).hexdigest()[:20]


def _progress(root, month):
    """Report only local checkpoints. The CDS ticket and signed URL stay private."""
    folder = Path(root) / FOLDER / ("pending-" + month)
    if not folder.is_dir():
        return None
    fields = []
    origins = _origins(month)
    for kind in _parts(month):
        path = folder / _task_name(_task(kind, origins))
        state = ("saved" if path.with_suffix(".npz").is_file() else
                 "requested" if path.with_suffix(".job").is_file() else "pending")
        fields.append(dict(kind=kind, state=state))
    return dict(period=month, pilot=month == WARMUP, fields=fields)


def _metadata():
    return dict(version=VERSION, area=list(AREA), grid=[.05, .05], levels=list(LEVELS), datasets=DATASETS,
                coverage="All 72 mainland municipalities plus a one-cell halo. Alborán excluded.",
                attribution="Contains modified Copernicus Climate Change Service information, CC BY 4.0.",
                source="CERRA 5.5 km Lambert fields regridded by CDS to 0.05° longitude/latitude.",
                timing="UTC analyses at 00,03,…,21 and 1–2 h forecasts. Solar and cloud liquid use 1–3 h forecasts.",
                conversion="°C, dew point from mixed-phase RH, 10 m east/north wind m/s, cloud %, hourly solar W/m², cloud liquid g/kg.",
                percentageTolerance="Clip humidity and cloud fractions within 0.01 percentage points of either bound. Other outliers remain missing.",
                waterTolerance="Treat numerical noise down to -1e-12 kg/kg of cloud liquid as zero.",
                profile="CERRA heights above model orography. Level heights returned in metres above sea level.")


def _read_saved(read):
    """Wait briefly for Windows to release a shared weather file."""
    for attempt in range(3):
        try:
            return read()
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(.05 * (attempt + 1))


def _index(folder, *, resuming=False):
    # A missing file is normal on the first run. An existing unreadable
    # manifest must never become the starting point for an empty publication.
    path = folder / "manifest.json"
    try:
        record = json.loads(_read_saved(lambda: path.read_text(encoding="utf-8-sig")))
        if not (isinstance(record, dict) and isinstance(record.get("files"), dict)
                and isinstance(record.get("source"), dict) and record["source"].get("version")):
            raise ValueError("Invalid CERRA index")
        if record["source"] == _metadata():
            return record
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        if resuming:
            raise ValueError("Cannot read the saved CERRA index. Check access to manifest.json and resume. "
                             "The saved weather files have been kept.") from None
    return dict(source=_metadata(), files={})


def _intact(folder, month, files, verify=False, *, resuming=False):
    path = folder / (month + ".npz")
    try:
        info = files[month]
        stat = _read_saved(path.stat) if resuming else path.stat()
        return (stat.st_size == info["bytes"] and stat.st_mtime_ns == info["mtime"] and
                bool(info["sha256"]) and (not verify or _read_saved(lambda: checksum(path)) == info["sha256"]))
    except (FileNotFoundError, KeyError, TypeError):
        return False
    except OSError:
        if resuming:
            raise ValueError(f"Cannot verify the saved CERRA file for {month}. Check file access and resume.") from None
        return False


def _revision(record, dates):
    keys = [record["source"], [record["files"][m]["sha256"] for m in dates]]
    return sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()[:20]


def prefix_revision(root, count):
    """A later download must not invalidate earlier, already mapped weather."""
    if type(count) is not int or not 1 <= count <= len(MONTHS):
        return ""
    folder = Path(root) / FOLDER
    record = _index(folder)
    dates = (WARMUP, *MONTHS[:count])
    if not all(_intact(folder, m, record["files"]) for m in dates):
        return ""
    return _revision(record, dates)


def archive_status(root, *, verify=False):
    """Check local data without reading credentials or launching a second interpreter."""
    folder = Path(root) / FOLDER
    record = _index(folder)
    files = record["files"]
    checked = [month for month in (WARMUP, *MONTHS) if _intact(folder, month, files, verify)]
    missing = [month for month in MONTHS if month not in checked]
    done = len(MONTHS) - len(missing)
    ready = not missing and WARMUP in checked
    revision = _revision(record, checked) if ready else ""
    return dict(ready=ready, done=done, total=len(MONTHS), revision=revision), checked, files


def status(root, *, verify=False):
    """Only the preparation worker and reader hash the actual arrays."""
    state, checked, files = archive_status(root, verify=verify)
    access = _access()
    remaining = [m for m in (WARMUP, *MONTHS) if m not in checked]
    estimate = int(sum(_cost(m) for m in remaining))
    detail = ("CERRA historical weather ready." if state["ready"] else SETUP if not access["dependenciesReady"]
              else CREDENTIALS if not access["credentialsFound"] else
              "Resume from verified months." if checked else "Start with a small regional grid check and January 2021.")
    return dict(**access, **state, cropReady=WARMUP in checked,
                progress=_progress(root, remaining[0]) if remaining else None,
                pilotReady=WARMUP in checked and MONTHS[0] in checked, detail=detail,
                estimatedBytes=estimate, savedBytes=sum(files[m]["bytes"] for m in checked),
                transferredBytes=sum(files[m].get("transfer", 0) for m in checked),
                estimatedStorageBytes=sum(len(_origins(m))*3*_cells()*(7+3*len(LEVELS))*4 for m in remaining),
                cells=_cells(), levels=list(LEVELS))


def _check(cancelled):
    if cancelled():
        raise InterruptedError("CERRA preparation stopped. Resume to reuse verified months.")


def _request(folder, task, cancelled):
    """Only numeric cache files cross the boundary between the two Python environments."""
    _check(cancelled)
    name = _task_name(task)
    path = folder / (name + ".part")
    command = [str(_python()), "-B", str(APP / "fog_cds_fetch.py"), str(path)]
    with subprocess.Popen(command, env=_environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
        try:
            content = json.dumps(task).encode()
            while True:
                _check(cancelled)
                try:
                    output = child.communicate(content, timeout=1)[0]
                    break
                except subprocess.TimeoutExpired:
                    content = None
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    if child.returncode:
        # Only the helper's controlled messages are displayable.
        detail = next((line[12:] for line in output.decode(errors="replace").splitlines()
                       if line.startswith("CERRA_ERROR ")), "CERRA reader failed. Check requirements-cds.txt.")
        raise ValueError(detail)
    return path


def _batch(folder, task, cancelled):
    """Reuse completed product parts when another request fails in the same month."""
    import numpy as np
    name = _task_name(task)
    path = folder / (name + ".npz")
    def saved_part():
        with np.load(path, allow_pickle=False) as data:
            return dict(data)

    try:
        return _read_saved(saved_part)
    except (FileNotFoundError, EOFError, BadZipFile, ValueError):
        # Replace an invalid part only once a readable replacement is ready.
        pass
    except OSError:
        raise ValueError("Cannot read a saved CERRA download. Check file access and resume.") from None
    part = _request(folder, task, cancelled)
    with np.load(part, allow_pickle=False) as data:
        result = dict(data)
    part.replace(path)
    return result


def _dewpoint(temp, humidity):
    """Magnus over water with CERRA's mixed ice/water saturation below freezing."""
    import numpy as np
    # CERRA PUG 5.1.1.4 and 5.1.2.4. Below -23°C RH is relative to ice.
    water = 17.625*temp/(243.04+temp)
    ice = 22.587*temp/(273.86+temp)
    fraction = np.clip((temp+23)/23, 0, 1)**2
    with np.errstate(divide="ignore", invalid="ignore"):
        log_p = np.log(humidity/100) + np.log(fraction*np.exp(water) + (1-fraction)*np.exp(ice))
        result = 243.04*log_p/(17.625-log_p)
    return np.minimum(temp, result).astype(np.float32)


def _solar(energy):
    """Each three-hour forecast starts at zero accumulated energy. Never difference across cycles."""
    import numpy as np
    cycles = energy.reshape(len(energy), -1, 3)
    delta = np.diff(cycles, axis=2, prepend=np.float32(0))/3600
    # Allow small negative packing errors around sunrise or sunset.
    delta[delta < -1] = np.nan
    return np.maximum(delta, 0).reshape(energy.shape)


def _convert(surface, profile, analysis=None, upper=None):
    """Cycles start with analysis then use hours one and two of that cycle's forecast."""
    import numpy as np
    def merge(values, reference):
        if reference is None:
            return values
        # The cycle's third forecast hour coincides with the next analysis.
        result = values.copy()
        result[:, 0::3] = reference
        result[:, 1::3] = values[:, 0::3]
        result[:, 2::3] = values[:, 1::3]
        return result

    def valid(values, low, high):
        return np.where((values >= low) & (values <= high), values, np.nan).astype(np.float32)

    def percent(values):
        # A saturated level in the CDS crop can decode as 100.0015%.
        # Dropping such cells selectively removes conditions favourable to fog.
        return np.clip(valid(values, -.01, 100.01), 0, 100)

    data = {k: merge(surface[k], None if analysis is None else analysis[k])
            for k in ("t", "rh", "speed", "direction", "low", "cloud")}
    heights = {k: merge(profile[k], None if upper is None else upper[k]) for k in ("level_t", "level_rh")}
    t = valid(data["t"] - 273.15, -90, 65)
    ht = valid(heights["level_t"] - 273.15, -90, 65)
    speed = valid(data["speed"], 0, 150)
    # North can return as 360.00146 degrees after GRIB packing.
    direction = np.clip(valid(data["direction"], -.01, 360.01), 0, 360) % 360
    radians = np.deg2rad(np.where(speed == 0, 0, direction))
    # The cropped GRIB's clear-air zero can decode just below zero (about
    # -8e-19 kg/kg). Treating it as missing would average only cloudy points.
    liquid = np.maximum(0, valid(profile["liquid"], -1e-12, .03)) * 1000
    return dict(t=t, d=_dewpoint(t, percent(data["rh"])),
                u=-speed*np.sin(radians), v=-speed*np.cos(radians),
                low=percent(data["low"]), cloud=percent(data["cloud"]),
                solar=valid(_solar(surface["energy"]), 0, 1600), level_t=ht,
                level_d=_dewpoint(ht, percent(heights["level_rh"])),
                liquid=liquid)


def _verify(area, month, weather):
    import numpy as np
    n, hours = _cells(), len(_origins(month))*3
    if not np.array_equal(area, AREA):
        raise ValueError("The CERRA crop does not match the approved mainland grid.")
    for key in SAVED:
        a = weather[key]
        shape = (n, hours, len(LEVELS)) if key.startswith("level_") or key == "liquid" else (n, hours)
        if a.shape != shape or a.dtype != np.float32 or np.isinf(a).any() or not np.isfinite(a).any():
            raise ValueError(f"No valid regional CERRA {key} grid for {month}. Resume to retry.")
    if month == WARMUP:
        height = weather["height"]
        if height.shape != (n,) or not (np.isfinite(height) & (height >= -100) & (height < 4000)).all():
            raise ValueError("Invalid mainland CERRA orography.")


def _read(path, month):
    import numpy as np
    with np.load(path, allow_pickle=False) as data:
        if (str(data["month"]) != month or str(data["version"]) != VERSION or
                not np.array_equal(data["levels"], LEVELS)):
            raise ValueError("Wrong month, version or levels in the saved CERRA file.")
        arrays = {k: data[k] for k in SAVED}
        if month == WARMUP:
            arrays["height"] = data["height"]
        _verify(data["area"], month, arrays)
    return arrays


def _prepare_month(folder, month, stage, done, cancelled):
    import numpy as np
    origins = _origins(month)
    pilot = month == WARMUP
    label = "Checking regional CERRA crops" if pilot else ("CERRA pilot · " if month == MONTHS[0] else "CERRA · ") + month
    inputs, total = {}, 0
    work = folder / ("pending-" + month)
    work.mkdir(exist_ok=True)
    for kind in _parts(month):
        _check(cancelled)
        stage(label + " · " + kind, done, len(MONTHS))
        task = _task(kind, origins)
        values = _batch(work, task, cancelled)
        size = int(values.pop("transferred"))
        if not (0 < size <= task["limit"]):
            raise ValueError("Unexpected CERRA transfer size. Check the regional crop.")
        total += size
        inputs[kind] = values
    weather = _convert(inputs["surface forecast"], inputs["profile forecast"],
                       inputs["surface analysis"], inputs["profile analysis"])
    if pilot:
        weather["height"] = inputs["terrain"]["height"][:, 0]
    _verify(AREA, month, weather)
    _check(cancelled)
    tmp = work / "prepared.npz"
    np.savez_compressed(tmp, month=month, version=VERSION, area=AREA, levels=LEVELS, **weather)
    _read(tmp, month)
    target = folder / (month + ".npz")
    tmp.replace(target)
    stat = target.stat()
    return dict(sha256=checksum(target), bytes=stat.st_size, mtime=stat.st_mtime_ns, transfer=total,
                prepared=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                missing={k: int(np.isnan(v).sum()) for k, v in weather.items()})


def _terrain(root):
    import numpy as np
    try:
        with np.load(root / FOLDER.parent / "terrain.npz", allow_pickle=False) as terrain:
            n, w, s, e = AREA
            lat, lon = terrain["lat"], terrain["lon"]
            if (np.unique(terrain["town"]).size == 72 and lat.shape == lon.shape and
                    (lat >= s+.05).all() and (lat <= n-.05).all() and
                    (lon >= w+.05).all() and (lon <= e-.05).all()):
                return
    except (OSError, EOFError, ValueError, KeyError, BadZipFile):
        pass
    raise ValueError("Check fog terrain for all 72 mainland municipalities before requesting CERRA.")


def fetch(root, stage, cancelled, *, on_month=None):
    """Check both real products on a single origin. Only then allow a full pilot month and continuation."""
    root = Path(root)
    folder = root / FOLDER
    _check(cancelled)
    _terrain(root)
    folder.mkdir(exist_ok=True, parents=True)
    with preparation_lock(folder / "import"):
        record = _index(folder, resuming=True)
        files = record["files"]
        done = sum(_intact(folder, m, files) for m in MONTHS)
        for index, month in enumerate((WARMUP, *MONTHS)):
            _check(cancelled)
            if _intact(folder, month, files, verify=True, resuming=True):
                if index and on_month:
                    on_month(month, _revision(record, (WARMUP, *MONTHS[:index])))
                continue
            if month in MONTHS and _intact(folder, month, files):
                done -= 1
            access = _access()
            if not access["configured"]:
                raise ValueError(SETUP if not access["dependenciesReady"] else CREDENTIALS)
            if shutil.disk_usage(folder).free < 50_000_000_000 + 500_000_000:
                raise ValueError("CERRA paused to keep 50 GB free. Free space and resume.")
            try:
                files[month] = _prepare_month(folder, month, stage, done, cancelled)
            except ValueError as error:
                raise ValueError(f"CERRA {month}. {error}") from None
            write_record(folder / "manifest.json", record)
            # Only discard our request parts after the verified replacement
            # and its fingerprint are both durable. Keep an interrupted month.
            work = folder / ("pending-" + month)
            for part in work.glob("*.npz"):
                if len(part.stem) == 20 and all(c in "0123456789abcdef" for c in part.stem):
                    part.unlink(missing_ok=True)
            if not any(work.iterdir()):
                work.rmdir()
            if month != WARMUP:
                done += 1
                stage(f"CERRA {month} verified", done, len(MONTHS))
                if on_month:
                    on_month(month, _revision(record, (WARMUP, *MONTHS[:index])))
        return status(root)


def months(root, *, only=None):
    """Yield one month at a time, [terrain-independent source cell, UTC hour, optional height]."""
    import numpy as np
    from fog_cds_fetch import coordinates
    folder = Path(root) / FOLDER
    files = _index(folder)["files"]
    lat, lon = coordinates(AREA)
    previous = {}
    # One period only needs orography, its preceding cycle and its own file.
    # This avoids opening the entire archive on each new arrival.
    dates = MONTHS
    if only is not None:
        index = MONTHS.index(only)
        dates = MONTHS[max(0, index-1):index+1]
    for month in (WARMUP, *dates):
        if not _intact(folder, month, files, verify=True):
            raise ValueError(f"Missing or damaged CERRA data for {month}. Resume preparation.")
        current = _read(folder / (month + ".npz"), month)
        if month == WARMUP:
            height = current.pop("height")
        elif only is None or month == only:
            result = dict(lat=lat, lon=lon, height=height)
            for key, values in current.items():
                # Forecast-only values start at 01 UTC, so take both 23 and
                # 00 from last month's final cycle. Others begin at 00.
                valid = values[:, :-1] if key in FORECAST_ONLY else values
                result[key] = np.concatenate((previous[key], valid), axis=1)
            result["level_z"] = np.broadcast_to(height[:, None, None] + np.asarray(LEVELS, np.float32),
                                                result["level_t"].shape)
            yield month, result
            del result
        previous = {k: v[:, -2 if k in FORECAST_ONLY else -1:].copy() for k, v in current.items()}
        del current
