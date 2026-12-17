"""On-demand historical fog studies. Never holds or writes the shared CERRA queue."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import threading

from archive import preparation_active, preparation_lock, PreparationBusy, read_record, write_record
import fog_cerra
from fog_jobs import HISTORY_MODEL, RESERVE, scope
from map_notes import read_notes

BASE = Path("regional/fog/local")
MODEL = "local-exposure-v2/" + HISTORY_MODEL
KEY = re.compile(r"[0-9a-f]{24}")
ASSET = re.compile(r"/api/eco/fog-local/([0-9a-f]{24})/(report\.json|(?:all|radiation|orographic|advection)(?:\.png|-detail\.png|\.csv|\.tif))")
HOUR = "%Y-%m-%dT%H"
GUARD = threading.Lock()


def _stamp(value):
    try:
        dt = datetime.strptime(value, HOUR)
        if dt.strftime(HOUR) == value:
            return dt
    except (ValueError, TypeError):
        pass
    raise ValueError("Choose a whole UTC hour within the saved CERRA history.")


def _archive(root):
    _, months, files = fog_cerra.archive_status(root)
    available = dict(first="", last="", months=0, total=len(fog_cerra.MONTHS))
    if fog_cerra.WARMUP in months:
        for month in fog_cerra.MONTHS:
            if month not in months:
                break
            day = fog_cerra.monthrange(*map(int, month.split("-")))[1]
            available["last"] = f"{month}-{day:02}T23"
            available["first"] = fog_cerra.MONTHS[0] + "-01T00"
            available["months"] += 1
    return available, files


def _plan(root, body, available, files):
    from fog_local_grid import estimate
    region = body.get("region")
    if not isinstance(region, str) or not region:
        raise ValueError("Choose a saved polygon for local fog analysis.")
    area, geometry, ids = scope(root, region)
    note = next((f for f in read_notes(root)["features"]
                 if f["id"] == region and f["geometry"] == geometry), None)
    if not note:
        raise ValueError("The region changed. Review the saved polygon again.")
    metres = body.get("metres", 30)
    mode = body.get("mode", "hour")
    if type(metres) is not int or metres not in (30, 5) or mode not in ("hour", "range", "all"):
        raise ValueError("Choose a 30 m or 5 m grid and an hourly or batch window.")
    cost = estimate(root, geometry, metres)
    cost.update(hours=0, cellHours=0)
    if not available["months"]:
        cost["blocked"] = "Prepare the first month of CERRA weather before running a local study."
        return cost, None
    first = available["first"] if mode == "all" else body.get("first", available["first"])
    last = first if mode == "hour" else available["last"] if mode == "all" else body.get("last")
    a, b = _stamp(first), _stamp(last)
    if not available["first"] <= first <= last <= available["last"]:
        raise ValueError("Choose an ordered interval within the available CERRA hours.")
    hours = (b-a) // timedelta(hours=1) + 1
    cost.update(hours=hours, cellHours=cost["cells"] * hours)
    if not ids:
        cost["blocked"] = "Activate a municipality containing this region."
    if shutil.disk_usage(root).free < RESERVE + 512_000_000:
        cost["blocked"] = "Local fog analysis keeps 50 GB free. Free some space before running it."
    # CERRA provides the preceding 23 UTC sample for cooling and the first
    # cloud-water and radiation records. Include that month in the identity.
    start = fog_cerra.MONTHS.index(first[:7])
    stop = fog_cerra.MONTHS.index(last[:7]) + 1
    months = fog_cerra.MONTHS[start:stop]
    dependencies = (fog_cerra.WARMUP, *fog_cerra.MONTHS[max(0, start-1):stop])
    hashes = {m: files[m]["sha256"] for m in dependencies}
    identity = [MODEL, fog_cerra.VERSION, area, cost.get("terrainRevision"), metres, first, last, hashes]
    key = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return cost, dict(key=key, region=region, name=note["properties"]["name"], geometry=geometry,
                      ids=ids, metres=metres, first=first, last=last, hours=hours,
                      months=list(months), hashes=hashes)


def _read(path):
    return fog_cerra._read_saved(lambda: read_record(path))


def _job(folder):
    record = _read(folder/"job.json") or dict(state="idle", key="", stage="", done=0, total=0)
    if record["state"] == "running" and not any(preparation_active(folder/key) for key in ("worker", "compute")):
        record = _read(folder/"job.json")
        if record.get("state") == "running":
            record.update(state="failed", error="Calculation interrupted. Run again to reuse completed months.")
    return record


def _saved(folder):
    entries = []
    for path in folder.glob("*/summary.json"):
        if not KEY.fullmatch(path.parent.name):
            continue
        try:
            row = _read(path)
            if (row.get("key") == path.parent.name and row.get("created") and
                    all((path.parent/name).stat().st_size == size for name, size in row["sizes"].items())):
                entries.append({k: v for k, v in row.items() if k != "sizes"})
        except (ValueError, KeyError, OSError):
            continue
    return sorted(entries, key=lambda x: x["created"], reverse=True)


def _launch(root, task):
    from eco_api import worker
    folder = root / BASE
    folder.mkdir(parents=True, exist_ok=True)
    started = threading.Event()
    errors = []

    def supervise():
        try:
            with preparation_lock(folder/"worker"):
                if preparation_active(folder/"compute"):
                    raise PreparationBusy("A local fog analysis is still running.")
                (folder/"cancel").unlink(missing_ok=True)
                info = dict(key=task["key"], state="running", done=0, total=task["hours"], stage="Reading terrain")
                write_record(folder/"job.json", info)
                started.set()
                try:
                    worker(root, "fog-local-build", task)
                    info.update(state="complete", stage="Local fog results ready", done=task["hours"])
                except Exception as exc:
                    if (folder/"cancel").exists():
                        info.update(state="cancelled", stage="Stopped. Finished months can be reused.")
                    else:
                        info.update(state="failed", stage="Local calculation stopped", error=str(exc)[:280])
                write_record(folder/"job.json", info)
        except (OSError, PreparationBusy) as exc:
            errors.append(exc)
        finally:
            started.set()

    threading.Thread(target=supervise, daemon=True).start()
    started.wait()
    if errors:
        raise errors[0]


def request(root, action, body):
    folder = root / BASE
    if not isinstance(body, dict) or action not in (
            "fog-local-plan", "fog-local-start", "fog-local-cancel", "fog-local-status"):
        raise ValueError("Choose a local fog action.")
    key = body.get("key", "")
    if not isinstance(key, str) or key and not KEY.fullmatch(key):
        raise ValueError("Unknown local fog study.")
    available, files = _archive(root)
    reply = dict(available=available, result=None)
    task = None
    if action == "fog-local-start" or action == "fog-local-plan" and "region" in body:
        reply["estimate"], task = _plan(root, body, available, files)
        key = task["key"] if task else ""
        reply["key"] = key
    with GUARD:
        job = _job(folder)
        if action == "fog-local-cancel":
            if not key or key != job["key"] or job["state"] != "running":
                raise ValueError("This local calculation is no longer running.")
            (folder/"cancel").touch()
        results = _saved(folder)
        if any(row["key"] == key for row in results):
            reply["result"] = _read(folder/key/"report.json")
        if action == "fog-local-start":
            if not task or reply["estimate"].get("blocked"):
                raise ValueError(reply["estimate"]["blocked"])
            if body.get("key") != key:
                raise ValueError("The saved area or weather window changed. Review the updated estimate.")
            if not reply["result"]:
                if job["state"] == "running":
                    raise PreparationBusy("Wait for the current local fog analysis or stop it first.")
                _launch(root, task)
                job = _job(folder)
                if job["state"] == "complete":
                    reply["result"] = _read(folder/key/"report.json")
                    results = _saved(folder)
        if reply["result"]:
            # An archived report is a snapshot, even after an ROI edit.
            result = reply["result"]
            saved = next((f for f in read_notes(root)["features"] if f["id"] == result["region"]), None)
            from regional_runtime import active
            reply["areaChanged"] = (not saved or saved["geometry"] != result["geometry"]
                                    or sorted(active(root)) != result["municipalities"])
        return dict(reply, job=job, results=results)


def asset(root, path):
    match = ASSET.fullmatch(path)
    if not match:
        raise ValueError("Unknown local fog file.")
    key, name = match.groups()
    folder = root / BASE / key
    record = _read(folder/"summary.json")
    data = folder/name
    if (record.get("key") != key or not data.is_file() or
            record.get("sizes", {}).get(name) != data.stat().st_size):
        raise ValueError("Local fog results unavailable. Run the study again.")
    mime = {".png": "image/png", ".tif": "image/tiff", ".csv": "text/csv", ".json": "application/json"}
    return data.read_bytes(), mime[data.suffix]
