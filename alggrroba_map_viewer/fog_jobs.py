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
    info = read_record(folder / "job.json") or {"state": "idle"}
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


def published(folder, source):
    """A missing grid or month must reopen the corresponding prepare action."""
    meta = read_record(folder/"history.json")
    if (not source or meta.get("source") != source or meta.get("cache") != _cache_key(folder, source)
            or not (folder/"terrain.npz").is_file()):
        return {}
    cache = folder/meta["cache"]
    files = _files(cache)
    if not all(_intact(cache/f"core-{stamp}.npz", files) for stamp in MONTHS):
        return {}
    if meta["contextReady"] and meta.get("ring") and not all(_intact(cache/f"ring-{stamp}.npz", files) for stamp in MONTHS):
        # Switch to a distinct revision so the tile cache cannot show the lost ring.
        return dict(meta, contextReady=False, revision=hashlib.sha256((meta["cache"]+"core").encode()).hexdigest()[:12])
    return meta


def plan(root, body):
    import fog_cerra
    key, geom, _ = scope(root, body.get("region", ""))
    kind, mechanism = body.get("kind", "history"), body.get("type", "all")
    if kind not in ("history", "forecast") or mechanism not in ("all", "radiation", "advection", "orographic"):
        raise ValueError("Choose history or forecast and a fog mechanism.")
    folder = root / BASE / key
    cerra = fog_cerra.status(root)
    history = published(folder, cerra.get("revision"))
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
    if not status["ready"]:
        # A first-time ROI must not depend on running the ERA5 importer.
        if not (root/"regional/fog/terrain.npz").is_file():
            from fog_prepare import terrain
            terrain(root, stage)
        status = fog_cerra.fetch(root, stage, cancelled)
    if not status["ready"] or not status.get("revision"):
        raise ValueError("The hourly weather archive is incomplete. Resume the missing months.")
    key = _cache_key(folder, status["revision"])
    dates = MONTHS
    inside = cells["inside"]
    parts = [("core", np.flatnonzero(inside))]
    if not inside.all():
        parts.append(("ring", np.flatnonzero(~inside)))
    path = folder / key
    path.mkdir(exist_ok=True)
    files = _files(path)
    for name, indices in parts:
        current = published(folder, status["revision"])
        if (current.get("source") == status["revision"] and (name == "core" or current.get("contextReady"))
                and all(_intact(path/f"{name}-{stamp}.npz", files, verify=True) for stamp in dates)):
            continue
        label = "1 km surroundings" if name == "ring" else ("Region" if len(parts) == 2 else "Selected mainland")
        stage(label + " · opening hourly weather", 0, len(dates))
        completed = []
        for month, weather in fog_cerra.months(root):
            check()
            if month != dates[len(completed)]:
                raise ValueError("CERRA months are incomplete or out of order. Check the weather archive.")
            y, m = map(int, month.split("-"))
            hours = calendar.monthrange(y, m)[1]*24
            if weather["t"].shape[1] != hours+1:
                raise ValueError("Expected complete hourly data and a preceding hour for " + month)
            stage(label + " · " + month, len(completed), len(dates))
            dest = path/f"{name}-{month}.npz"
            if not _intact(dest, files, verify=True):
                if shutil.disk_usage(root).free < RESERVE + hours*len(indices)*12:
                    raise ValueError("Paused to keep 50 GB free. Free space and resume.")
                result = compute(weather, cells, indices, check, compact=True)
                check()
                result["summary"] = summary(result["flags"], month)
                save(dest, partition(result))
                del result
                stat = dest.stat()
                files[dest.name] = dict(bytes=stat.st_size, mtime=stat.st_mtime_ns, sha256=checksum(dest))
                write_record(path/"files.json", files)
            completed.append(month)
        if completed != dates or not all(_intact(path/f"{name}-{stamp}.npz", files) for stamp in dates):
            raise ValueError("CERRA needs all 60 months. Resume the weather download.")
        check()
        complete = name == "ring" or len(parts) == 1
        revision = hashlib.sha256((key+name).encode()).hexdigest()[:12]
        write_record(folder/"history.json", dict(ready=True, contextReady=complete, ring=len(parts)>1,
                     source=status["revision"], revision=revision, cache=key))
        stage(label + " ready", 60, 60)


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
    if info["history"]["ready"]:
        print("CERRA overview already prepared.")
        return
    request(root, "fog-build", dict(body, scope=info["scope"]))
    last = None
    while root in RUNNING:
        progress = job(root)
        if progress.get("stage") != last:
            last = progress.get("stage")
            print(dt.datetime.now().isoformat(timespec="seconds"), last,
                  progress.get("done", 0), "/", progress.get("total", 0), flush=True)
        time.sleep(3)
    final = job(root)
    if final.get("state") != "complete":
        raise ValueError(final.get("error") or final.get("detail") or "CERRA overview did not finish.")
    if not plan(root, body)["history"]["ready"]:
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
