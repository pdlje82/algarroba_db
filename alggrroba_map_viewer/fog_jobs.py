"""Fog jobs share a weather archive but publish separate immutable map revisions."""
import datetime as dt
import hashlib
import json
import math
import secrets
import shutil
import threading
from archive import checksum, read_record, write_record, preparation_lock, PreparationBusy
from map_notes import read_notes
from regional_runtime import active
from regional_terrain import current

BASE = "regional/fog/v2"
RESERVE = 50_000_000_000
VERSION = 2
HISTORY_MODEL = "paired-profile-v1"
MONTHS = [f"{y}-{m:02}" for y in range(2021, 2026) for m in range(1, 13)]
LOCK = threading.Lock()
RUNNING = set()


def scope(root, region):
    path = current(root)
    geometry = None
    if region:
        geometry = next((f["geometry"] for f in read_notes(root)["features"]
                         if f["id"] == region and f["geometry"]["type"] == "Polygon"), None)
        if not geometry:
            raise ValueError("Choose a saved region in Probes & Regions.")
    ids = sorted(active(root))
    key = [VERSION, region, geometry, ids, path.name if path else None]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:16], geometry, ids


def _estimate(root, folder, geometry, kind, cerra):
    data = read_record(folder / "grid.json")
    if data:
        n, extra = data["cells"], data["contextCells"]
    elif geometry:
        a = geometry["coordinates"][0]
        x, y = zip(*a)
        sx = 111320 * math.cos(math.radians(sum(y)/len(y)))
        xy = [((u-x[0])*sx, (v-y[0])*111000) for u, v in a]
        edges = list(zip(xy, xy[1:]))
        n = round(abs(sum(u*b-v*a for (u, v), (a, b) in edges))/1800)
        extra = round((1000*sum(math.dist(a, b) for a, b in edges)+math.pi*1e6)/900)
    else:
        n, extra = read_record(root/"regional/fog/progress.json").get("cells", 23500), 0
    count = n + extra
    weather = 0 if kind == "forecast" or cerra["ready"] else cerra.get("estimatedStorageBytes", cerra["estimatedBytes"])
    # Pessimistic uncompressed allowance for monthly shards plus terrain and summaries.
    size = int(count*(12_000 if kind == "forecast" else 43824*10)) + weather
    working = 512_000_000 + min(count, 100000)*750*12
    free = shutil.disk_usage(root).free
    blocked = ""
    if count > 100_000:
        blocked = "Choose a smaller region. Local preparation supports up to 100,000 terrain cells including surroundings."
    elif free-size-working < RESERVE:
        blocked = "Free space first. Fog preparation keeps at least 50 GB available for other maps."
    return dict(cells=n, contextCells=extra, retainedBytes=size, workingBytes=working,
                freeBytes=free, blocked=blocked)


def job(root):
    folder = root / BASE
    from fog_cerra import _read_saved
    info = _read_saved(lambda: read_record(folder / "job.json")) or {"state": "idle"}
    if info["state"] == "running" and root not in RUNNING:
        try:
            with preparation_lock(folder / "worker"):
                return dict(info, state="cancelled", detail="Preparation was interrupted. Resume from saved months.")
        except PreparationBusy:
            pass
    return info


def _cache_key(folder, source):
    return hashlib.sha256(f"{HISTORY_MODEL}/{source}/{folder.name}".encode()).hexdigest()[:12]


def _files(cache):
    try:
        files = read_record(cache / "files.json")
        return files if isinstance(files, dict) else {}
    except ValueError:
        return {}


def _intact(path, files, *, verify=False):
    """Fast metadata checks for browsing, full checksums before resuming a calculation."""
    try:
        stamp = files[path.name]
        stat = path.stat()
        return (stat.st_size == stamp["bytes"] and stat.st_mtime_ns == stamp["mtime"]
                and bool(stamp["sha256"]) and (not verify or checksum(path) == stamp["sha256"]))
    except (OSError, KeyError, TypeError):
        return False


def published(folder, source, *, root=None):
    """A missing grid or month must reopen the corresponding prepare action."""
    meta = read_record(folder/"history.json")
    if not meta:
        return {}
    count = meta.get("months", len(MONTHS))
    if type(count) is not int or not 1 <= count <= len(MONTHS) or bool(meta.get("partial")) != (count < len(MONTHS)):
        return {}
    if meta.get("incremental") and root is not None:
        from fog_cerra import prefix_revision
        source = prefix_revision(root, count)
    key = _cache_key(folder, "incremental" if meta.get("incremental") else source)
    if (not source or meta.get("source") != source or meta.get("cache") != key
            or not (folder/"terrain.npz").is_file()):
        return {}
    cache = folder/meta["cache"]
    files = _files(cache)
    dates = MONTHS[:count]
    if not all(_intact(cache/f"core-{stamp}.npz", files) for stamp in dates):
        return {}
    if meta["contextReady"] and meta.get("ring") and not all(_intact(cache/f"ring-{stamp}.npz", files) for stamp in dates):
        # Switch to a distinct revision so the tile cache cannot show the lost ring.
        return dict(meta, contextReady=False, revision=_map_revision(key, source, count, "core"))
    return meta


def _map_revision(key, source, count, part):
    return hashlib.sha256(f"{key}/{source}/{count}/{part}".encode()).hexdigest()[:12]


def plan(root, body):
    import fog_cerra
    key, geom, _ = scope(root, body.get("region", ""))
    kind, mechanism = body.get("kind", "history"), body.get("type", "all")
    if kind not in ("history", "forecast") or mechanism not in ("all", "radiation", "advection", "orographic"):
        raise ValueError("Choose history or forecast and a fog mechanism.")
    folder = root / BASE / key
    cerra = fog_cerra.status(root)
    history = published(folder, cerra.get("revision"), root=root)
    forecast = read_record(folder/"forecast.json")
    if forecast and (not (folder/"terrain.npz").is_file() or any(
            state["available"] and not (folder/f"{forecast['revision']}-{model}.npz").is_file()
            for model, state in forecast["models"].items())):
        forecast = {}
    hours = forecast.pop("byType", {}).get(mechanism, [])
    return dict(scope=key, job=job(root), cerra=cerra,
                history=history or dict(ready=False, contextReady=False),
                estimate=_estimate(root, folder, geom, kind, cerra),
                forecast=dict(forecast, hours=hours, ready=bool(hours)))


def request(root, action, body):
    if action == "fog-plan":
        return plan(root, body)
    folder = root / BASE
    folder.mkdir(exist_ok=True, parents=True)
    with LOCK:
        if action == "fog-cancel":
            if job(root)["state"] == "running":
                (folder/"cancel").touch()
            return plan(root, body)
        info = plan(root, body)
        if root in RUNNING or info["job"]["state"] == "running":
            raise ValueError("Another fog calculation is running.")
        if info["estimate"]["blocked"]:
            raise ValueError(info["estimate"]["blocked"])
        kind = body.get("kind", "history")
        if kind == "forecast" and not body.get("region"):
            raise ValueError("Save or select a region for the 48 h forecast.")
        if kind == "history" and not (info["cerra"]["ready"] or info["cerra"]["configured"]):
            raise ValueError("Set up Copernicus access before downloading the historical weather.")
        task = dict(kind=kind, region=body.get("region", ""), scope=info["scope"])
        if body.get("scope") != task["scope"]:
            raise ValueError("The region changed. Review the new estimate before preparing maps.")
        RUNNING.add(root)

    started = threading.Event()

    def launch():
        from eco_api import worker
        try:
            with preparation_lock(folder/"worker"):
                (folder/"cancel").unlink(missing_ok=True)
                write_record(folder/"job.json", dict(task, state="running", stage="Opening regional terrain"))
                started.set()
                try:
                    worker(root, "fog-build", task)
                    result = dict(state="complete", stage="Maps ready")
                except Exception as exc:
                    if (folder/"cancel").is_file():
                        result = dict(state="cancelled", detail="Stopped. Finished historical months are saved.")
                    else:
                        result = dict(state="failed", error=str(exc)[:360])
                write_record(folder/"job.json", dict(task, **result))
        except PreparationBusy:
            pass
        finally:
            started.set()
            with LOCK:
                RUNNING.discard(root)
    threading.Thread(target=launch, daemon=True).start()
    started.wait(1)
    return dict(info, job=dict(task, state="running", stage="Starting"))


def save(path, values):
    import numpy as np
    tmp = path.with_suffix(".part")
    with tmp.open("wb") as stream:
        np.savez_compressed(stream, **values)
    tmp.replace(path)


def load(path):
    import numpy as np
    with np.load(path, allow_pickle=False) as source:
        return {key: source[key] for key in source.files}


def forecast_table(start, outputs, inside):
    import numpy as np
    from fog_physics import BITS, select
    table = {}
    for kind in BITS:
        masks = {model: select(data["flags"][inside], kind) for model, data in outputs.items()}
        valid = np.logical_and.reduce([pair[0] for pair in masks.values()])
        coverage = 100 * valid.mean(axis=0)
        hits = [codes > 0 for _, codes in masks.values()]
        both = 100 * np.logical_and.reduce(hits).mean(axis=0)
        either = 100 * np.logical_or.reduce(hits).mean(axis=0)
        rows = []
        for j in range(48):
            when = start + dt.timedelta(hours=j)
            row = dict(time=when.isoformat(), coverage=coverage[j], both=None, either=None, icon=None, ukmo=None)
            for model, (ok, codes) in masks.items():
                if ok[:, j].any():
                    row[model] = 100 * (codes[:, j] > 0).mean()
            if len(masks) == 2 and coverage[j] > 0:
                row.update(both=both[j], either=either[j])
            rows.append(row)
        table[kind] = rows
    return table


def predict(folder, cells, stage, cancelled, check):
    import numpy as np
    from fog_forecast import MODELS, fetch
    from fog_physics import compute
    start = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    bounds = (cells["lon"].min(), cells["lat"].min(), cells["lon"].max(), cells["lat"].max())
    models, results = {}, {}
    for model in MODELS:
        check()
        def report(message, done=0, total=0):
            stage(model.upper() + " · " + message, done, total)
        try:
            report("Reading hourly profiles")
            weather = fetch(model, bounds, start, report, cancelled)
            report("Adjusting for terrain")
            data = compute(weather, cells, np.arange(len(cells["lon"])), check)
            if not np.any(data["flags"][cells["inside"]] & 56):
                raise ValueError("No usable forecast inside the polygon.")
            results[model] = data
            models[model] = dict(available=True)
        except InterruptedError:
            raise
        except (ValueError, OSError, RuntimeError) as error:
            models[model] = dict(available=False, error=str(error)[:160])
    if not results:
        raise ValueError("Both forecasts failed. " + " ".join(m["error"] for m in models.values()))
    check()
    revision = secrets.token_hex(6)
    old = read_record(folder/"forecast.json")
    for model, data in results.items():
        save(folder/f"{revision}-{model}.npz", data)
    check()
    report = dict(ready=True, revision=revision, start=start.isoformat(), models=models,
                  retrieved=dt.datetime.now(dt.timezone.utc).isoformat(),
                  byType=forecast_table(start, results, cells["inside"]))
    write_record(folder/"forecast.json", report)
    for model in MODELS:
        if old.get("revision"):
            try:
                (folder/f"{old['revision']}-{model}.npz").unlink(missing_ok=True)
            except PermissionError:
                pass

def reconstruct(root, folder, cells, stage, cancelled, check):
    import calendar
    import numpy as np
    import fog_cerra
    from fog_physics import compute
    from fog_history import summary, partition
    status = fog_cerra.status(root, verify=True)
    if not status["ready"] and not (root/"regional/fog/terrain.npz").is_file():
        from fog_prepare import terrain
        terrain(root, stage)

    # A growing archive does not yet have a five-year fingerprint. Use one
    # stable folder for this area and model, and bind each shard to the exact
    # weather known through its month. Reuse that folder after month 60.
    growing = _cache_key(folder, "incremental")
    incremental = not status["ready"] or (folder/growing).is_dir()
    key = growing if incremental else _cache_key(folder, status["revision"])
    path = folder / key
    path.mkdir(exist_ok=True)
    files = _files(path)
    visible = published(folder, status.get("revision"), root=root)
    inside = cells["inside"]
    core = np.flatnonzero(inside)
    ring = np.flatnonzero(~inside)
    region = "Region" if len(ring) else "Selected mainland"

    def publish(name, count, source):
        nonlocal visible
        # A resume checks older months too. Never shorten an intact timeline.
        if name == "core" and visible and count <= visible.get("months", len(MONTHS)):
            return
        check()
        last = MONTHS[count-1]
        y, m = map(int, last.split("-"))
        visible = dict(ready=True, contextReady=name == "ring" or not len(ring), ring=bool(len(ring)),
                       source=source, revision=_map_revision(key, source, count, name), cache=key,
                       incremental=incremental, months=count, partial=count < len(MONTHS),
                       first=MONTHS[0]+"-01", last=f"{last}-{calendar.monthrange(y, m)[1]}")
        write_record(folder/"history.json", visible)

    def calculate(name, indices, month, source, weather=None):
        check()
        dest = path/f"{name}-{month}.npz"
        stamp = files.get(dest.name, {})
        if (_intact(dest, files, verify=True)
                and (not incremental or stamp.get("weather") == source)):
            return
        label = "1 km surroundings" if name == "ring" else region
        stage(label + " · " + month, MONTHS.index(month), len(MONTHS))
        y, m = map(int, month.split("-"))
        hours = calendar.monthrange(y, m)[1]*24
        if shutil.disk_usage(root).free < RESERVE + hours*len(indices)*12:
            raise ValueError("Paused to keep 50 GB free. Free space and resume.")
        if weather is None:
            _, weather = next(fog_cerra.months(root, only=month))
        if weather["t"].shape[1] != hours+1:
            raise ValueError("Expected complete hourly data and a preceding hour for " + month)
        result = compute(weather, cells, indices, check, compact=True)
        check()
        result["summary"] = summary(result["flags"], month)
        save(dest, partition(result))
        stat = dest.stat()
        files[dest.name] = dict(bytes=stat.st_size, mtime=stat.st_mtime_ns, sha256=checksum(dest), weather=source)
        write_record(path/"files.json", files)

    completed = []
    def add_month(month, source, weather=None):
        if len(completed) >= len(MONTHS) or month != MONTHS[len(completed)] or not source:
            raise ValueError("CERRA months are incomplete or out of order. Check the weather archive.")
        calculate("core", core, month, source, weather)
        completed.append(month)
        publish("core", len(completed), source)

    if incremental:
        status = fog_cerra.fetch(root, stage, cancelled, on_month=add_month)
    else:
        for month, weather in fog_cerra.months(root):
            add_month(month, status["revision"], weather)
    if (completed != MONTHS or not status["ready"] or not status.get("revision")
            or visible.get("source") != status["revision"]
            or not all(_intact(path/f"core-{stamp}.npz", files) for stamp in MONTHS)):
        raise ValueError("CERRA needs all 60 months. Resume the weather download.")
    stage(region + " ready", len(MONTHS), len(MONTHS))
    if len(ring):
        for month, weather in fog_cerra.months(root):
            calculate("ring", ring, month, status["revision"], weather)
        if not all(_intact(path/f"ring-{stamp}.npz", files) for stamp in MONTHS):
            raise ValueError("Incomplete surrounding maps. Resume the calculation.")
        publish("ring", len(MONTHS), status["revision"])
        stage("1 km surroundings ready", len(MONTHS), len(MONTHS))


def build(root, task):
    from fog_grid import grid
    base = root/BASE
    key, geom, ids = scope(root, task["region"])
    if key != task["scope"]:
        raise ValueError("The region changed. Review the current selection and retry.")
    folder = base/key
    folder.mkdir(exist_ok=True, parents=True)

    def cancelled():
        return (base/"cancel").exists()

    def check():
        if cancelled():
            raise InterruptedError("Fog preparation cancelled.")

    def stage(message, done=0, total=0):
        check()
        write_record(base/"job.json", dict(task, state="running", stage=message, done=done, total=total))

    check()
    path = folder/"terrain.npz"
    if path.exists():
        cells = load(path)
    else:
        cells = grid(root, geom, ids, stage)
        save(path, cells)
    n = int(cells["inside"].sum())
    write_record(folder/"grid.json", dict(cells=n, contextCells=len(cells["inside"])-n, region=task["region"]))
    estimate = plan(root, task)["estimate"]
    if estimate["blocked"]:
        raise ValueError(estimate["blocked"])
    if task["kind"] == "forecast":
        predict(folder, cells, stage, cancelled, check)
    else:
        reconstruct(root, folder, cells, stage, cancelled, check)
    return dict(ready=True)


def run_overview(root):
    """Keep the same guarded job alive independently of a browser session."""
    import time
    body = dict(kind="history", type="all", region="")
    info = plan(root, body)
    if info["history"]["ready"] and not info["history"].get("partial"):
        print("CERRA overview already prepared.")
        return
    request(root, "fog-build", dict(body, scope=info["scope"]))
    last = None
    while root in RUNNING:
        try:
            progress = job(root)
        except PermissionError:
            # Progress is advisory. Keep the supervising process and its
            # worker lock alive while Windows temporarily holds job.json.
            time.sleep(3)
            continue
        if progress.get("stage") != last:
            last = progress.get("stage")
            print(dt.datetime.now().isoformat(timespec="seconds"), last,
                  progress.get("done", 0), "/", progress.get("total", 0), flush=True)
        time.sleep(3)
    final = job(root)
    if final.get("state") != "complete":
        raise ValueError(final.get("error") or final.get("detail") or "CERRA overview did not finish.")
    saved = plan(root, body)["history"]
    if not saved["ready"] or saved.get("partial"):
        raise ValueError("Check the saved area and history files before continuing.")
    print("CERRA overview verified.")


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from archive import data_directory
    parser = argparse.ArgumentParser(description="Prepare CERRA history for the selected mainland area.")
    parser.add_argument("--overview", action="store_true", required=True, help="Download and calculate missing months")
    parser.add_argument("--root", type=Path, help="Local map archive")
    args = parser.parse_args()
    try:
        run_overview((args.root or data_directory()).resolve())
    except (OSError, ValueError, PreparationBusy) as exc:
        parser.exit(1, f"CERRA preparation stopped. {exc}\n")
