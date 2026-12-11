"""Start the local AL20 preparation command and report its durable progress."""

from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Thread
import time
from uuid import uuid4

from archive import preparation_active, preparation_lock, read_manifest, readonly
from import_products import CATALOG, SATELLITE as LAYER_IDS, preparation_options, published_layers, satellite_checkpoint_keys, selected_products

ROOT = Path(__file__).resolve().parent
START = date(2017, 1, 1)
JOB_NAME = "al20-satellite-job.json"
AL20_HOLD = "al20-satellite.hold"
PRODUCT_PREFERENCES = "map-import-products.json"
DATE = r"\d{4}-\d{2}-\d{2}"
WINDOW = re.compile(rf"^({DATE}) to ({DATE}): (.+)$")
FAILED_WINDOW = re.compile(rf"^({DATE}) to ({DATE}) remains unprepared\.")
LOG_TIME = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\] (.*)$")


def weeks(start, end):
    first = start
    day = start
    while day <= end:
        if day.weekday() in (0, 3) or day == end:
            yield first, day
            first = day + timedelta(days=1)
        day += timedelta(days=1)


def read_record(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def write_record(path, payload):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload), encoding="utf-8")
    for attempt in range(3):
        try:
            pending.replace(path)
            return
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(.04)


def save_product_preferences(root, products):
    chosen = selected_products(products, allow_empty=True)
    path = root / PRODUCT_PREFERENCES
    with preparation_lock(path):
        write_record(path, {"products": chosen})
    return chosen


def windows_process_start(pid):
    """Return the start time of a live Windows process in Unix nanoseconds."""
    if os.name != "nt" or not isinstance(pid, int) or not 0 < pid < 2**32:
        return None
    from ctypes import POINTER, WinDLL, byref
    from ctypes.wintypes import BOOL, DWORD, FILETIME, HANDLE

    kernel = WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
    kernel.OpenProcess.restype = HANDLE
    kernel.GetExitCodeProcess.argtypes = [HANDLE, POINTER(DWORD)]
    kernel.GetProcessTimes.argtypes = [HANDLE, *([POINTER(FILETIME)] * 4)]
    kernel.CloseHandle.argtypes = [HANDLE]
    process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        code = DWORD()
        times = [FILETIME() for _ in range(4)]
        if not kernel.GetExitCodeProcess(process, byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        if not kernel.GetProcessTimes(process, *(byref(value) for value in times)):
            return None
        created = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime
        return (created - 116444736000000000) * 100
    finally:
        kernel.CloseHandle(process)


def job_is_running(job_path, job):
    started = windows_process_start(job.get("pid"))
    if started is None:
        return False
    expected = job.get("processStarted")
    # The earlier command-line launcher saved the PID and wrote the record after starting it.
    return started == expected if expected is not None else started <= job_path.stat().st_mtime_ns


def child_path(root, filename, suffix):
    if not filename:
        return None
    path = (root / filename).resolve()
    return path if path.parent == root and path.name.endswith(suffix) else None


def tail(path):
    if path is None or not path.is_file():
        return []
    with path.open("rb") as file:
        start = max(0, path.stat().st_size - 8192)
        file.seek(start)
        lines = file.read(8192).decode("utf-8", errors="replace").splitlines()
        return [line for line in (lines[1:] if start else lines) if line.strip()]


def log_entry(line, error=False):
    timestamp = LOG_TIME.match(line)
    text = timestamp[2] if timestamp else line
    issue = error or bool(re.search(r"\b(error|failed|retrying|unprepared)\b", text, re.IGNORECASE))
    return {"time": timestamp[1] if timestamp else None, "text": text[:500], "issue": issue}


def live_transfer(path):
    if path:
        try:
            snapshot = read_record(path)
            if time.time() - snapshot.get("updatedAt", 0) <= 10:
                return snapshot
        except (OSError, ValueError):
            pass
    return None


def activity(lines):
    lines = [log_entry(line)["text"] for line in lines]
    for line in reversed(lines):
        if match := WINDOW.match(line):
            first, last, detail = match.groups()
            captured = re.match(DATE, detail)
            phase = "Downloading and cropping" if captured else "Checking source imagery"
            if detail == "no usable new capture":
                phase = "No usable capture in this window"
            if lines[-1].startswith("Published "):
                phase = "Maps published"
            return {"label": phase, "from": first, "through": last,
                    "capture": captured.group() if captured else None}
        if match := FAILED_WINDOW.match(line):
            return {"label": "Source window needs a retry", "from": match[1], "through": match[2]}
        if line.startswith(("Validating the published archive", "Validating the archive")):
            return {"label": "Validating the archive"}
    return {"label": "Preparing the regional map"}


def window_counts(target, manifest, through, requested=LAYER_IDS):
    layers = {layer["id"]: layer for layer in manifest.get("layers", ()) if layer["id"] in requested}
    checkpoints = set()
    if requested and target.is_file():
        with closing(readonly(target)) as db:
            checkpoints = {row[0] for row in db.execute("SELECT key FROM progress WHERE job='sentinel-2'")}
    issues = {(issue["from"], issue["through"]) for issue in manifest.get("sourceIssues", ())
              if set(requested).intersection(issue.get("layers", LAYER_IDS))}
    ranges = [layers.get(layer_id, {}).get("coverage", ()) for layer_id in requested]
    total = checked = published = failed = 0
    for start, end in weeks(START, through) if requested else ():
        first, last = str(start), str(end)
        available = all(any(lo <= first and last <= hi for lo, hi in entries) for entries in ranges)
        done = available or any(key in checkpoints for key in satellite_checkpoint_keys(first, last, requested))
        total += 1
        checked += done
        published += available
        failed += not done and (first, last) in issues
    capture_dates = set.intersection(*(set(frame["captured"] for frame in layers.get(key, {}).get("frames", ()))
                                       for key in requested)) if requested else set()
    return {"totalWindows": total, "checkedWindows": checked, "publishedWindows": published,
            "failedWindows": failed, "captures": len(capture_dates), "latestCapture": max(capture_dates, default=None)}


def import_status(root, products=None):
    root = root.resolve()
    target = root / "al20.sqlite"
    job_path = root / JOB_NAME
    job = read_record(job_path)
    running = bool(job) and job_is_running(job_path, job)
    previous_products = selected_products(job.get("products", LAYER_IDS))
    preferences = selected_products(read_record(root / PRODUCT_PREFERENCES).get("products", ["ndvi"]), allow_empty=True)
    chosen = previous_products if running or products is None else selected_products(products)
    satellite = tuple(key for key in chosen if key in LAYER_IDS)
    reference = tuple(key for key in chosen if key not in LAYER_IDS)
    writer_active = preparation_active(target)
    through = date.fromisoformat(job["through"]) if running else date.today()
    manifest = read_manifest(target) if target.is_file() else {}
    counts = window_counts(target, manifest, through, satellite)
    layer_ids = {layer["id"] for layer in manifest.get("layers", ())}
    ready_references = sum(published_layers(key) <= layer_ids for key in reference)
    log = tail(child_path(root, job.get("log"), ".log"))
    errors = tail(child_path(root, job.get("errors"), ".log"))
    transfer = live_transfer(child_path(root, job.get("transfer"), ".transfer.json")) if running else None
    result_path = child_path(root, job.get("result"), ".result.json")
    result = read_record(result_path) if result_path else {}
    failure = None
    if running:
        state = "running" if writer_active or log else "starting"
    elif writer_active:
        state = "busy"
    elif (root / AL20_HOLD).is_file():
        state = "review"
    elif ready_references == len(reference) and (counts["publishedWindows"] == counts["totalWindows"] or (
            result.get("exitCode") == 0 and chosen == previous_products and job.get("through") == str(through)
            and counts["checkedWindows"] == counts["totalWindows"])):
        state = "complete"
    elif chosen == previous_products and (result.get("exitCode") or errors):
        state = "failed"
        failure = next((line[:280] for line in reversed(log + errors)
                        if line.startswith(("Map preparation stopped", "Set QGIS_PYTHON", "Import stopped"))),
                       "The import stopped. Resume to retry unfinished windows.")
    else:
        state = "paused" if job or counts["checkedWindows"] else "idle"
    recent_log = [log_entry(line) for line in log[-16:]] + [log_entry(line, error=True) for line in errors[-4:]]
    return {"state": state, "start": str(START), "through": str(through), "failure": failure,
            "revision": manifest.get("revision"), "activity": (transfer or activity(log)) if running else None,
            "transfer": transfer, "recentLog": recent_log, "products": chosen, "productGroups": CATALOG,
            "preferredProducts": preferences, "readyReferences": ready_references, "totalReferences": len(reference), **counts}


def start_import(root, products=LAYER_IDS):
    root = root.resolve()
    products = selected_products(products)
    job_path = root / JOB_NAME
    with preparation_lock(job_path):
        status = import_status(root, products)
        if status["state"] in ("running", "starting", "busy", "complete", "review"):
            return status
        if os.name != "nt":
            raise ValueError("Starting the AL20 import here requires the Windows QGIS launcher.")
        through = status["through"]
        run = str(date.today()) + "-" + uuid4().hex[:12]
        logfile = root / f"al20-satellite-{run}.log"
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        with logfile.open("xb") as output:
            worker = subprocess.Popen([sys.executable, "-u", str(Path(__file__)), str(root), run, through, *products],
                                      cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                      env=env, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        Thread(target=worker.wait, daemon=True).start()
        write_record(job_path, {"pid": worker.pid, "processStarted": windows_process_start(worker.pid),
                                "start": str(START), "through": through, "log": logfile.name, "products": products,
                                "transfer": f"al20-satellite-{run}.transfer.json",
                                "result": f"al20-satellite-{run}.result.json"})
        return import_status(root)


def run_import(root, run, through, products=LAYER_IDS):
    target = root / "al20.sqlite"
    products = selected_products(products)
    env = {**os.environ, "MAP_VIEWER_DATA_DIR": str(root), "MAP_VIEWER_SATELLITE_RUN": run}
    cmd = os.environ.get("ComSpec", "C:/Windows/System32/cmd.exe")
    launcher = [cmd, "/d", "/c", "call", "Prepare Maps.cmd", "al20"]
    exit_code = 1
    try:
        if not target.is_file():
            subprocess.run([*launcher, "--resume", "--basemap-only"], cwd=ROOT, env=env, check=True)
        satellite_options = ["--start", str(START), "--prioritize-years", "--publish-every", "4", "--continue-on-source-error"]
        scope = satellite_options if any(key in LAYER_IDS for key in products) else ["--basemap-only"]
        print("Preparing selected products: " + ", ".join(products), flush=True)
        subprocess.run([*launcher, "--resume", "--append", "--through", str(through), *scope, *preparation_options(products)],
                       cwd=ROOT, env=env, check=True)
        exit_code = 0
    except subprocess.CalledProcessError as error:
        exit_code = error.returncode
    except OSError as error:
        print(f"Import stopped. {error}", flush=True)
    finally:
        write_record(root / f"al20-satellite-{run}.result.json", {"exitCode": exit_code})
    return exit_code


if __name__ == "__main__":
    sys.exit(run_import(Path(sys.argv[1]), sys.argv[2], date.fromisoformat(sys.argv[3]), sys.argv[4:] or LAYER_IDS))
