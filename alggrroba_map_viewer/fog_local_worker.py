"""Small historical studies using the same physical screens as the CERRA map."""
import calendar
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import time
from zipfile import BadZipFile

import numpy as np

from archive import checksum, preparation_lock, write_record
import fog_cerra
from fog_local import BASE, HOUR, MODEL, RESERVE, _archive, _plan, _stamp
from fog_local_grid import grid
from fog_physics import BITS, EXTRAPOLATED, classify, select, weights

# Store the measurements behind the colour rather than rounded map pixels.
VARIABLES = dict(temperature="temperature", dewpoint="dewpoint", spread="spread",
                 previous="previous", humidity="humidity", speed="speed", low="cloud",
                 cloud="total_cloud", solar="solar", lift="lift", east="east", north="north",
                 adjustment="adjustment", liquid="liquid")
PARAMETERS = dict(
    interpretation="Exploratory screen for conditions favourable to fog. No measured visibility, probability or water yield.",
    time="UTC, both endpoints included. Cooling uses the preceding hour, even at a month boundary.",
    horizontal="Modified Shepard weighting of four CERRA neighbours with the fifth as the distance cutoff. "
               "Paired variables require shared finite inputs. Wind is interpolated as east and north components.",
    vertical="Temperature and dew point at 2 m above local ground. Interpolate along the blended vertical profile. "
             "Extrapolation is capped at 1000 m. Outside the profile, temperature gradients are limited to "
             "-9.8 to +10 C/km and dew-point gradients to +/-10 C/km. Fallback gradients are -6.5 and -2 C/km.",
    radiation="Solar power <=10 W/m2, total cloud <=50%, wind <=3 m/s, T minus dew point <=1 + 1.5 x cold-air pooling (C).",
    advection="Wind 2-10 m/s, low cloud >=30%, lower T than previous hour, T minus dew point <=1 + exposure (C).",
    orographic="Low cloud >=20%, upslope component >=0.2 m/s, T minus dew point <=1.5 + elevation in km clipped to 0-1.5 (C).",
    liquid="Nearest usable profile value within 100 m, in g/kg. Diagnostic only.",
    all="Any positive screen counts once. With no hit all three screens must be evaluable for a negative.",
    frequency="100 x favourable cell-hours / valid cell-hours. Coverage is the share of selected cell-hours evaluated. "
              "Extrapolated is the percentage of valid cell-hours requiring vertical extrapolation.",
    inputs="Each statistic uses finite inputs only. Terrain statistics count cells once. Weather statistics count cell-hours.",
    units="Temperature, spread, previous temperature and corrections in deg C. Clouds and humidity in %. "
          "East, north, speed and lift in m/s. Solar in W/m2. Elevation in metres. Slope in degrees. Pooling and exposure 0-1.")


def _numbers(values):
    finite = values[np.isfinite(values)]
    return (len(finite), finite.sum(dtype="f8"), finite.min(), finite.max()) if len(finite) else (0, 0, np.inf, -np.inf)


def _merge(acc, batch):
    acc[..., :2] += batch[..., :2]
    acc[..., 2] = np.minimum(acc[..., 2], batch[..., 2])
    acc[..., 3] = np.maximum(acc[..., 3], batch[..., 3])


def _stats(values):
    n, total, low, high = map(float, values)
    return dict(min=low, mean=total/n, max=high, count=int(n)) if n else None


def _window(month, task):
    start = _stamp(month + "-01T00")
    length = calendar.monthrange(start.year, start.month)[1] * 24
    left = max(0, (_stamp(task["first"])-start)//timedelta(hours=1))
    right = min(length, (_stamp(task["last"])-start)//timedelta(hours=1)+1)
    if left >= right:
        raise ValueError("Empty historical window.")
    return left, right


def _calculate(weather, cells, refs, ratios, left, right, check):
    # Source index 0 is the preceding hour. Preserve it for exactly the
    # requested window. The full history and a single event use identical tests.
    subset = {k: v if v.ndim == 1 else v[:, left:right+1] for k, v in weather.items()}
    rows, hours = len(refs), right-left
    per_cell = np.zeros((len(BITS), 3, rows), dtype="i4")
    per_hour = np.zeros((len(BITS), 3, hours), dtype="i4")
    stats = np.tile([0., 0., np.inf, -np.inf], (len(VARIABLES), 1))
    step = min(8192, max(1, 150_000//hours))
    for pos in range(0, rows, step):
        check(pos/rows)
        sl = slice(pos, pos+step)
        data = classify(subset, {k: v[sl] for k, v in cells.items()}, refs[sl], ratios[sl], diagnostics=True)
        _merge(stats, np.array([_numbers(data[k]) for k in VARIABLES.values()]))
        flags = data["flags"]
        extra = (flags & EXTRAPOLATED) != 0
        for i, kind in enumerate(BITS):
            valid, codes = select(flags, kind)
            for j, mask in enumerate((codes != 0, valid, extra & valid)):
                per_cell[i, j, sl] = np.count_nonzero(mask, axis=1)
                per_hour[i, j] += np.count_nonzero(mask, axis=0)
    return dict(cells=per_cell, hours=per_hour, stats=stats)


def _saved_month(folder, token, rows, hours):
    path = folder / (token + ".npz")
    try:
        if checksum(path) != path.with_suffix(".sha256").read_text():
            return
        with np.load(path, allow_pickle=False) as data:
            if (data["cells"].shape == (len(BITS), 3, rows)
                    and data["hours"].shape == (len(BITS), 3, hours)
                    and data["stats"].shape == (len(VARIABLES), 4)):
                return dict(data)
    except (FileNotFoundError, BadZipFile, EOFError, ValueError, KeyError):
        return


def _months(root, task, cells, check):
    folder = root / BASE / "months"
    folder.mkdir(exist_ok=True)
    # Share full completed months across growing 'all available' runs.
    # Do not keep a second copy for individual events or partial months.
    terrain_id = sha256()
    for key in ("x", "y", "height", "slope", "aspect", "cold", "exposure"):
        terrain_id.update(cells[key].tobytes())
    refs = None
    rows = len(cells["x"])
    elapsed = 0
    for month in task["months"]:
        left, right = _window(month, task)
        def report(fraction=0):
            check("Testing hourly fog conditions for " + month, elapsed + int(fraction*(right-left)))
        report()
        i = fog_cerra.MONTHS.index(month)
        deps = [fog_cerra.WARMUP, *fog_cerra.MONTHS[max(i-1, 0):i+1]]
        whole = left == 0 and right == calendar.monthrange(*map(int, month.split("-")))[1]*24
        identity = [MODEL, fog_cerra.VERSION, terrain_id.hexdigest(), month, [task["hashes"][k] for k in deps]]
        token = sha256(json.dumps(identity).encode()).hexdigest()[:32]
        result = _saved_month(folder, token, rows, right-left) if whole else None
        if result is None:
            _, weather = next(fog_cerra.months(root, only=month))
            if refs is None:
                refs, ratios = weights(weather, cells)
            result = _calculate(weather, cells, refs, ratios, left, right, report)
            del weather
            if whole:
                path = folder / (token + ".npz")
                tmp = path.with_suffix(".part")
                with tmp.open("wb") as stream:
                    np.savez_compressed(stream, **result)
                tmp.replace(path)
                path.with_suffix(".sha256").write_text(checksum(path))
        elapsed += right-left
        yield result


def _percent(a, b):
    return float(100*int(a)/int(b)) if b else None


def _export(folder, kind, task, cells, meta, totals, hourly):
    from PIL import Image
    from osgeo import gdal, osr
    width, height = meta["width"], meta["height"]
    metres = task["metres"]
    west, _, _, north = meta["bounds"]
    col = ((cells["x"]-west)//metres).astype(int)
    row = ((north-cells["y"])//metres).astype(int)
    if (col.min() < 0 or row.min() < 0 or col.max() >= width or row.max() >= height
            or np.unique(row*width + col).size != len(row)):
        raise ValueError("The region grid and analysis cells do not align.")
    hit, valid, extra = totals
    freq = np.divide(100.*hit, valid, out=np.full(len(row), -9999.), where=valid > 0)
    def image(name, low, high):
        pixels = np.zeros((height, width, 4), dtype="u1")
        ratio = np.clip((freq-low)/(high-low), 0, 1)
        rgb = np.array([22, 51, 74]) + ratio[:, None] * np.array([66, 184, 135])
        pixels[row, col, :3] = np.rint(rgb)
        pixels[row, col, 3] = np.where(valid > 0, 255, 0)
        Image.fromarray(pixels).save(folder / (name+".png"))

    image(kind, 0, 100)
    scale = None
    if task["hours"] > 1 and np.any(valid):
        observed = freq[valid > 0]
        if observed.min() < observed.max():
            scale = [float(observed.min()), float(observed.max())]
            image(kind+"-detail", *scale)
    crs = osr.SpatialReference()
    crs.ImportFromEPSG(meta["epsg"])
    target = str(folder / (kind+".tif"))
    with gdal.GetDriverByName("GTiff").Create(target, width, height, 4, gdal.GDT_Float32,
                                               options=["COMPRESS=DEFLATE", "TILED=YES"]) as ds:
        ds.SetGeoTransform((west, metres, 0, north, 0, -metres))
        ds.SetProjection(crs.ExportToWkt())
        ds.SetMetadata(dict(MODEL=MODEL, FOG_TYPE=kind, START_UTC=task["first"], END_UTC=task["last"],
                            STUDY_KEY=task["key"], SOURCE="CERRA 5.5 km with local IGN terrain"))
        data = np.full((height, width), -9999, "f")
        for idx, (name, values) in enumerate(zip(
                ("Favourable percent", "Favourable hours", "Valid hours", "Extrapolated valid hours"),
                (freq, hit, valid, extra)), 1):
            data[row, col] = values
            band = ds.GetRasterBand(idx)
            band.SetDescription(name)
            band.SetNoDataValue(-9999)
            band.WriteArray(data)
    start = _stamp(task["first"])
    with (folder / (kind+".csv")).open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["hour_utc", "metres", "mechanism", "total_cells", "favourable_cells", "valid_cells",
                         "extrapolated_valid_cells", "favourable_percent", "coverage_percent", "study_key"])
        for n, (h, v, e) in enumerate(hourly.T):
            timestamp = (start+timedelta(hours=n)).isoformat() + "Z"
            writer.writerow([timestamp, metres, kind, len(row), h, v, e, _percent(h, v), _percent(v, len(row)), task["key"]])
    hits, valid, extrapolated = hourly.sum(axis=1, dtype="i8")
    return dict(scale=scale, hits=hourly[0].tolist(), valid=hourly[1].tolist(), frequency=_percent(hits, valid),
                coverage=_percent(valid, len(row)*task["hours"]), extrapolated=_percent(extrapolated, valid))


def _run(root, task, folder):
    last_update = 0
    def cancelled():
        return (folder/"cancel").exists()
    def check(message, done=0, total=0):
        nonlocal last_update
        if cancelled():
            raise InterruptedError("Local analysis stopped.")
        if time.monotonic() - last_update > .5 or done == task["hours"]:
            if shutil.disk_usage(root).free < RESERVE + 128_000_000:
                raise ValueError("Paused to keep 50 GB free. Free space and resume.")
            write_record(folder/"job.json", dict(state="running", key=task["key"], stage=message,
                                                 done=done if not total else 0, total=task["hours"]))
            last_update = time.monotonic()
    def verify():
        # Freeze the confirmed end hour even if a new regional month arrives.
        estimate, current = _plan(root, dict(task, mode="range"), *_archive(root))
        if not current or current["key"] != task["key"] or estimate.get("blocked"):
            raise ValueError(estimate.get("blocked") or "Region or source changed. Review the new estimate.")
        return current

    task = verify()
    cells, meta = grid(root, task["geometry"], task["ids"], task["metres"], check, cancelled)
    n = len(cells["x"])
    per_cell = np.zeros((len(BITS), 3, n), dtype="i4")
    per_hour = []
    stats = np.tile([0., 0., np.inf, -np.inf], (len(VARIABLES), 1))
    for batch in _months(root, task, cells, check):
        per_cell += batch["cells"]
        per_hour.append(batch["hours"])
        _merge(stats, batch["stats"])
    hourly = np.concatenate(per_hour, axis=2)
    if hourly.shape[2] != task["hours"] or not np.array_equal(hourly.sum(axis=2), per_cell.sum(axis=2)):
        raise ValueError("The hourly and spatial counts disagree. Check the weather archive.")
    inputs = {k: _stats(v) for k, v in zip(VARIABLES, stats)}
    for k in ("height", "slope", "cold", "exposure"):
        inputs["elevation" if k == "height" else k] = _stats(_numbers(cells[k]))
    output = folder / task["key"]
    output.mkdir(exist_ok=True)
    (output/"summary.json").unlink(missing_ok=True)
    series = {}
    for i, kind in enumerate(BITS):
        check("Saving " + kind + " maps and hourly counts", task["hours"])
        series[kind] = _export(output, kind, task, cells, meta, per_cell[i], hourly[i])
    verify()
    check("Publishing local study", task["hours"])
    summary = {k: task[k] for k in ("key", "region", "name", "metres", "first", "last", "hours")}
    summary.update(cells=n, created=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    weather = dict(fog_cerra._metadata(), months=task["months"], checksums=task["hashes"])
    report = dict(summary, terrain=meta, weather=weather, inputs=inputs, series=series,
                  parameters=PARAMETERS, model=MODEL, geometry=task["geometry"], municipalities=task["ids"])
    (output/"report.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")
    names = ["report.json"] + [kind+ext for kind in BITS for ext in (".png", ".csv", ".tif")]
    names.extend(kind+"-detail.png" for kind in BITS if series[kind]["scale"])
    sizes = {name: (output/name).stat().st_size for name in names}
    if not all(sizes.values()):
        raise ValueError("One of the local export files could not be saved.")
    write_record(output/"summary.json", dict(summary, sizes=sizes))
    return summary


def build(root, task):
    folder = Path(root) / BASE
    folder.mkdir(exist_ok=True, parents=True)
    with preparation_lock(folder/"compute"):
        return _run(root, task, folder)
