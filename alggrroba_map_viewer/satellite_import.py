"""Start a local map preparation command and report its durable progress."""

import argparse
from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from threading import Thread
import time
from uuid import uuid4

from archive import PreparationBusy, preparation_active, preparation_lock, read_manifest, read_record, readonly, write_record
from download_failure import describe_download_failure
from earthdata import TOKEN_REQUIRED, earthdata_token
from import_products import CATALOG, SATELLITE as LAYER_IDS, preparation_options, published_layers, satellite_checkpoint_keys, selected_products
from ndvi_extras import (
    ARCHIVE as EXTRA_ARCHIVE, COMMAND as EXTRA_COMMAND, LANDSAT_FILES, LANDSAT_PROGRESS,
    PROGRESS_NAME, REPORT_DIR, with_extra_observations,
)
from ndvi_fill import ARCHIVE as NDVI_ARCHIVE, COMMAND as NDVI_COMMAND, observations, published_product, signature

from ndvi_series import (
    COMMAND as SERIES_COMMAND, MIRROR_START, MONTHLY_START, REPORTS as SERIES_REPORTS, SOURCES as SERIES_SOURCES,
    archive_name as series_archive, layer_id as series_layer, ready_series,
)

from wildfire_data import CATALOG as FIRE_CATALOG, COMMAND as FIRE_COMMAND, COMPARISONS as FIRE_COMPARISONS
from wildfire_data import HISTORY as FIRE_HISTORY, PROGRESS as FIRE_PROGRESS, product as fire_product

ROOT = Path(__file__).resolve().parent
START = date(2017, 1, 1)
AL20_HOLD = "al20-satellite.hold"
ANDARAX_PRODUCTS = ("ndvi",)
AREAS = {"al20": LAYER_IDS, "andarax": ANDARAX_PRODUCTS}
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


def products_for(area, products=None, *, allow_empty=False):
    if area not in AREAS:
        raise ValueError("Choose a supported map area.")
    return selected_products(AREAS[area] if products is None else products, allow_empty=allow_empty)


def preferences_path(root, area):
    return root / ("map-import-products.json" if area == "al20" else "andarax-import-products.json")


def save_product_preferences(root, products, *, area="al20"):
    chosen = products_for(area, products, allow_empty=True)
    path = preferences_path(root, area)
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


def last_attempt_at(job):
    started = job.get("processStarted")
    if type(started) is not int or started <= 0:
        return None
    try:
        return datetime.fromtimestamp(started / 1_000_000_000, timezone.utc).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return None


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


def gap_fill_status(root, base):
    source = observations(base)
    target = root / NDVI_ARCHIVE
    ready = published_product(root)
    product = ready.get("layers", [{}])[0]
    prepared = len(product.get("frames", []))
    job_path = root / f"{NDVI_COMMAND}-satellite-job.json"
    job = read_record(job_path)
    running = bool(job) and job_is_running(job_path, job)
    log = tail(child_path(root, job.get("log"), ".log"))
    result_path = child_path(root, job.get("result"), ".result.json")
    result = read_record(result_path) if result_path else {}
    seed = product.get("gapFill", {}).get("seed") or {}
    current = (not ready.get("preview") and ready.get("boundary") == base.get("boundary")
               and ready.get("inputFingerprint") == signature(source) and prepared == len(source)
               and not seed.get("warning"))
    if running or preparation_active(target):
        state = "running"
    elif result.get("exitCode"):
        state = "failed"
    elif current:
        state = "complete"
    else:
        state = "idle"
    return {"state": state, "captures": prepared, "sourceCaptures": len(source), "through": base.get("end"),
            "revision": ready.get("revision") if prepared else None, "preview": ready.get("preview", False),
            "lastAttemptAt": last_attempt_at(job),
            "detail": log_entry(log[-1])["text"] if log and state in ("running", "failed") else None}


def extra_status(root):
    job_path = root / f"{EXTRA_COMMAND}-satellite-job.json"
    job = read_record(job_path)
    progress_path = root / REPORT_DIR / PROGRESS_NAME
    progress = read_record(progress_path)
    result_path = child_path(root, job.get("result"), ".result.json")
    if (job and job_is_running(job_path, job)) or preparation_active(root / EXTRA_ARCHIVE):
        state = "running"
    elif progress.get("phase") == "complete" and progress.get("through", "") >= str(date.today()):
        state = "complete"
    elif (result_path and result_path.is_file()
          and (not progress_path.exists() or result_path.stat().st_mtime_ns >= progress_path.stat().st_mtime_ns)
          and read_record(result_path).get("exitCode")):
        state = "failed"
    elif job or progress:
        state = "paused"
    else:
        state = "idle"
    log = tail(child_path(root, job.get("log"), ".log"))
    detail = next((log_entry(line)["text"] for line in reversed(log)
                   if line.startswith("Map preparation stopped.") or LOG_TIME.match(line)), None)
    if "landsatTotal" not in progress:
        preliminary = read_record(root / REPORT_DIR / LANDSAT_PROGRESS)
        if preliminary.get("through") == progress.get("through"):
            progress.update({field: value for field, value in preliminary.items() if field.startswith("landsat")})
    reports = [name for name in LANDSAT_FILES if (root / REPORT_DIR / name).is_file()]
    return {**progress, "state": state, "detail": detail, "reports": reports, "lastAttemptAt": last_attempt_at(job)}


def series_job_name(source):
    return f"{SERIES_COMMAND}-{source}"


def series_active(root, source, job=None):
    path = root / f"{series_job_name(source)}-satellite-job.json"
    if job is None:
        job = read_record(path)
    return bool(job and job_is_running(path, job)) or preparation_active(root / series_archive(source))


@contextmanager
def shared_hls_access(root, source, *, launching=False):
    """Serialize viewer starts until the PID is saved, and workers throughout cache use."""
    other = {"hls": "monthly", "monthly": "hls"}.get(source)
    if not other:
        yield
        return

    # The worker may start before its launcher returns. Use separate locks so it
    # never competes with its own launch. Older workers still own an archive lock.
    phase = "launch" if launching else "cache"
    with ExitStack() as locks:
        try:
            locks.enter_context(preparation_lock(root / f"{SERIES_COMMAND}-hls-{phase}"))
        except PreparationBusy as error:
            raise PreparationBusy("Another HLS or monthly NDVI job is starting or running. "
                                  "Check Map import before trying again.") from error
        if series_active(root, other):
            name = "Three-day HLS" if other == "hls" else "Monthly NDVI"
            raise PreparationBusy(f"{name} is already running. Wait for it to finish, then start this build. "
                                  "It will reuse the saved HLS observations.")
        yield


def monthly_pilot_status(root, base):
    if not base:
        return None
    path = root / (series_archive("monthly").removesuffix(".sqlite") + ".pilot.sqlite")
    try:
        pilot = read_manifest(path) if path.is_file() else {}
    except (OSError, sqlite3.Error, ValueError):
        return None
    if pilot.get("boundary") != base.get("boundary") or pilot.get("monthlyRelease"):
        return None
    layer = next((item for item in pilot.get("layers", ()) if item.get("id") == series_layer("monthly")), {})
    frames = len(layer.get("frames", ()))
    if frames:
        return {"start": pilot.get("start"), "through": pilot.get("end"), "frames": frames}
    return None


def series_activity_log(lines):
    """Expose progress events from this worker, excluding library diagnostics and signed image URLs."""
    entries = []
    for line in lines:
        stamp = LOG_TIME.match(line)
        if not stamp:
            continue
        message = stamp[2]
        retry = re.fullmatch(
            r"Range transfer failed for S2[ABC]_(\w{5})_(\d{4})(\d{2})(\d{2})_\d+_L2A (red|nir)"
            r"\. Retrying from a verified local copy\.", message)
        if retry:
            tile, year, month, day, band = retry.groups()
            name = "near-infrared" if band == "nir" else "red"
            entries.append({"time": stamp[1], "issue": True,
                            "text": f"{year}-{month}-{day} · {tile} · Partial read failed. Downloading the full {name} band."})
        elif re.fullmatch(r"(?:Found [\d,]+ HLS acquisition dates in \d{4}|"
                          r"(?:Prepared|Rendered) [\d,]+ of [\d,]+ (?:observation dates|monthly maps|three-day maps)"
                          rf" through {DATE}|Source bands were unavailable while checking the omitted area for Sentinel-2 {DATE})\.",
                          message):
            entries.append(log_entry(line, error="unavailable" in message))
    return entries[-10:]


def series_status(root, source, base):
    root = root.resolve()
    job = read_record(root / f"{series_job_name(source)}-satellite-job.json")
    progress_path = root / SERIES_REPORTS / f"{source}-progress.json"
    stored = read_record(progress_path)
    # A retry can fail before it writes progress. Never carry a previous
    # attempt's deliberate pause, counters or workflow into that new job.
    started = job.get("processStarted")
    if stored and ((started and started > progress_path.stat().st_mtime_ns)
                   or stored.get("pausedProcessStarted", started) != started):
        stored = {}
    product = ready_series(root, source, base)
    layer = product["layers"][0] if product else {}
    online = source in ("hls", "monthly")
    earthdata = online and bool(earthdata_token())
    if series_active(root, source, job):
        state = "running"
    elif stored.get("state") in ("blocked", "paused"):
        state = stored["state"]
    elif stored.get("state") in ("running", "failed"):
        state = "failed"
    elif product:
        state = "complete"
    else:
        state = "idle"
    logfile = tail(child_path(root, job.get("log"), ".log"))
    result_path = child_path(root, job.get("result"), ".result.json")
    if state not in ("running", "blocked", "paused") and result_path and read_record(result_path).get("exitCode"):
        state = "failed"
    detail = stored.get("detail")
    if state == "failed" and stored.get("state") != "failed":
        detail = "Preparation stopped before it finished. Start it again to reuse the saved observations."
    if state == "blocked" and detail in (
        TOKEN_REQUIRED, "NASA HLS before 2020 requires an Earthdata Login token (EARTHDATA_TOKEN).",
    ):
        detail = "Earthdata token found. Start the build again." if earthdata else TOKEN_REQUIRED
    if state == "failed" and logfile and logfile[-1].startswith("Map preparation stopped"):
        detail = logfile[-1][:280]
    updated_at = stored.get("updatedAt")
    if not updated_at and stored:
        try:
            updated_at = datetime.fromtimestamp(progress_path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
        except OSError:
            pass
    transfer = None
    if state == "running" and stored.get("activity"):
        current = live_transfer(child_path(root, job.get("transfer"), ".transfer.json"))
        if current and current.get("from") == stored["activity"].get("date"):
            transfer = current
    return {**stored, "state": state, "detail": detail, "layer": series_layer(source), "revision": product.get("revision"),
            "activity": stored.get("activity") if state == "running" else None,
            "updatedAt": updated_at, "recentLog": series_activity_log(logfile), "transfer": transfer,
            **({"sourceCaptures": len(observations(base)),
                "acquisitionDates": layer.get("ndviSeries", {}).get("acquisitionDates")} if source == "saved" else {}),
            "frames": len(layer.get("frames", ())), "readyFrom": product.get("start"), "readyThrough": product.get("end"),
            "lastAttemptAt": last_attempt_at(job),
            **({"pilot": monthly_pilot_status(root, base)} if source == "monthly" and not product else {}),
            "available": bool(base) and (online or bool(observations(base))), "earthdata": earthdata,
            "sourceStart": str(MONTHLY_START if source == "monthly" else MIRROR_START if online and not earthdata else START)}


def layer_outputs(manifest):
    """Describe the saved frames for each product, independent of the selected import job."""
    outputs = {}
    for layer in manifest.get("layers", ()):
        frames = layer.get("frames", ())
        if not frames:
            continue
        summary = {"frames": len(frames)}
        for bound, field, select in (("start", "periodStart", min), ("through", "periodEnd", max)):
            dated = [frame.get(field) or frame.get("captured") for frame in frames]
            date_bound = select((value for value in dated if isinstance(value, str) and re.fullmatch(DATE, value)),
                                default=None)
            if date_bound:
                summary[bound] = date_bound
        outputs[layer["id"]] = summary
    return outputs


def import_status(root, products=None, *, area="al20", through=None):
    root = root.resolve()
    requested = products_for(area, products)
    target = root / f"{area}.sqlite"
    job_path = root / f"{area}-satellite-job.json"
    job = read_record(job_path)
    running = bool(job) and job_is_running(job_path, job)
    previous_products = products_for(area, job.get("products"))
    preferences = products_for(area, read_record(preferences_path(root, area)).get("products", ["ndvi"]), allow_empty=True)
    chosen = previous_products if running or products is None else requested
    satellite = tuple(key for key in chosen if key in LAYER_IDS)
    reference = tuple(key for key in chosen if key not in LAYER_IDS)
    writer_active = preparation_active(target)
    through = date.fromisoformat(job["through"]) if running else (through or date.today())
    manifest = read_manifest(target) if target.is_file() else {}
    counts = window_counts(target, manifest, through, satellite)
    layer_ids = {layer["id"] for layer in manifest.get("layers", ())}
    ready_references = sum(published_layers(key) <= layer_ids for key in reference)
    log = tail(child_path(root, job.get("log"), ".log"))
    errors = tail(child_path(root, job.get("errors"), ".log"))
    transfer = live_transfer(child_path(root, job.get("transfer"), ".transfer.json")) if running else None
    result_path = child_path(root, job.get("result"), ".result.json")
    result = read_record(result_path) if result_path else {}
    recent_lines = (log_entry(line)["text"] for line in reversed(log))
    retry_detail = next((message for line in recent_lines if FAILED_WINDOW.match(line)
                         and (message := describe_download_failure(line, "the imagery provider"))), None)
    failure = None
    if running:
        state = "running" if writer_active or log else "starting"
    elif writer_active:
        state = "busy"
    elif area == "al20" and (root / AL20_HOLD).is_file():
        state = "review"
    elif area == "andarax" and not target.is_file() and not (root / "andarax-draft.sqlite").is_file():
        state = "review"
    elif ready_references == len(reference) and (counts["publishedWindows"] == counts["totalWindows"] or (
            result.get("exitCode") == 0 and chosen == previous_products and job.get("through") == str(through)
            and counts["checkedWindows"] == counts["totalWindows"])):
        state = "complete"
    elif chosen == previous_products and (result.get("exitCode") or errors):
        state = "failed"
        summary = next((line[:280] for line in reversed(log + errors)
                        if line.startswith(("Map preparation stopped", "Set QGIS_PYTHON", "Import stopped"))),
                       "The import stopped. Resume to retry unfinished windows.")
        failure = describe_download_failure(summary, "the imagery provider") or retry_detail or summary
    else:
        state = "paused" if job or counts["checkedWindows"] else "idle"
    recent_log = [log_entry(line) for line in log[-16:]] + [log_entry(line, error=True) for line in errors[-4:]]
    reused = sum(bool(frame.get("reusedPixels")) for layer in manifest.get("layers", ()) if layer["id"] == "ndvi"
                 for frame in layer["frames"])
    status = {"state": state, "start": str(START), "through": str(through), "failure": failure, "retryDetail": retry_detail,
            "lastAttemptAt": last_attempt_at(job),
            "revision": manifest.get("revision"), "activity": (transfer or activity(log)) if running else None,
            "transfer": transfer, "recentLog": recent_log, "products": chosen, "productGroups": CATALOG, "reusedCaptures": reused,
            "preferredProducts": preferences, "readyReferences": ready_references, "totalReferences": len(reference), **counts}
    if area == "andarax":
        manifest = with_extra_observations(root, manifest)
        status["revision"] = manifest.get("revision")
        status["extraNdvi"] = extra_status(root)
        status["ndviSeries"] = {source: series_status(root, source, manifest) for source in SERIES_SOURCES}
        if not status["ndviSeries"]["monthly"]["revision"]:
            status["gapFill"] = gap_fill_status(root, manifest)
        status["wildfires"] = wildfire_status(root, manifest)
    status["layerOutputs"] = layer_outputs(manifest)
    return status


def wildfire_status(root, base):
    job_path = root / f"{FIRE_COMMAND}-satellite-job.json"
    job = read_record(job_path)
    progress_path = root / FIRE_PROGRESS
    activity = read_record(progress_path)
    running = preparation_active(root / (FIRE_COMMAND + ".sqlite")) or job_is_running(job_path, job)
    status = activity.get("state", "idle")
    if status == "running":
        status = "paused"
    result_path = child_path(root, job.get("result"), ".result.json")
    if (result_path and result_path.is_file() and not running
            and (not progress_path.exists() or result_path.stat().st_mtime_ns >= progress_path.stat().st_mtime_ns)
            and read_record(result_path).get("exitCode")):
        status = "failed"
        activity.setdefault("failure", "The wildfire preparation stopped. See the wildfire preparation log.")
    catalogue = fire_product(root, FIRE_CATALOG, base, vector=True)
    history = fire_product(root, FIRE_HISTORY, base)
    comparisons = fire_product(root, FIRE_COMPARISONS, base)
    revision = [catalogue.get("revision"), history.get("revision"), comparisons.get("revision")]
    recent = [log_entry(line) for line in tail(child_path(root, job.get("log"), ".log"))[-12:]]
    return {**activity, "state": "running" if running else status, "available": bool(base),
            "lastAttemptAt": last_attempt_at(job),
            "events": len(catalogue.get("features", [])), "months": len(history["layers"][0]["frames"]) if history else 0,
            "comparisons": sum(bool(item["options"]) for item in comparisons.get("comparisons", {}).values()),
            "revision": "-".join(item for item in revision if item), "recentLog": recent or activity.get("recentLog", [])}


def start_wildfires(root):
    root = root.resolve()
    path = root / "andarax.sqlite"
    if not path.is_file():
        raise ValueError("Prepare the approved Andarax study area first.")
    base = read_manifest(path)
    job_path = root / f"{FIRE_COMMAND}-satellite-job.json"
    with preparation_lock(job_path):
        status = wildfire_status(root, base)
        if status["state"] != "running":
            launch_worker(root, job_path, str(date.today()), (), "andarax", wildfires=True)
            status = wildfire_status(root, base)
        return status


def launch_worker(root, job_path, through, products, area, *, gap_fill=False, extra_ndvi=False, series_source=None,
                  wildfires=False):
    if os.name != "nt":
        raise ValueError("Starting the import here requires the Windows QGIS launcher.")
    run = str(date.today()) + "-" + uuid4().hex[:12]
    command = FIRE_COMMAND if wildfires else EXTRA_COMMAND if extra_ndvi else NDVI_COMMAND if gap_fill else area
    prefix = f"{series_job_name(series_source) if series_source else command}-satellite-{run}"
    logfile = root / f"{prefix}.log"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    mode = ["--extra-ndvi"] if extra_ndvi else ["--gap-fill"] if gap_fill else []
    if series_source:
        mode = ["--series-source", series_source]
    if wildfires:
        mode = ["--wildfires"]
    with logfile.open("xb") as output:
        worker = subprocess.Popen([sys.executable, "-u", str(Path(__file__)), "--area", area, *mode,
                                   str(root), run, through, *products], cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=output, stderr=subprocess.STDOUT, env=env,
                                  creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    Thread(target=worker.wait, daemon=True).start()
    write_record(job_path, {"pid": worker.pid, "processStarted": windows_process_start(worker.pid),
                            "start": str(START), "through": through, "log": logfile.name, "products": products,
                            "transfer": f"{prefix}.transfer.json", "result": f"{prefix}.result.json"})


def start_import(root, products=None, *, area="al20", through=None):
    root = root.resolve()
    products = products_for(area, products)
    job_path = root / f"{area}-satellite-job.json"
    with preparation_lock(job_path):
        status = import_status(root, products, area=area, through=through)
        if status["state"] in ("running", "starting", "busy", "complete", "review"):
            return status
        launch_worker(root, job_path, status["through"], products, area)
        return import_status(root, area=area)


def start_gap_fill(root):
    root = root.resolve()
    base_path = root / "andarax.sqlite"
    base = with_extra_observations(root, read_manifest(base_path)) if base_path.is_file() else {}
    job_path = root / f"{NDVI_COMMAND}-satellite-job.json"
    with preparation_lock(job_path):
        status = gap_fill_status(root, base)
        if status["sourceCaptures"] and status["state"] not in ("running", "complete"):
            launch_worker(root, job_path, base["end"], (), "andarax", gap_fill=True)
            status = gap_fill_status(root, base)
        return status


def start_extra_ndvi(root, through=None):
    root = root.resolve()
    if not (root / "andarax.sqlite").is_file():
        raise ValueError("Prepare the approved Andarax archive before screening additional dates.")
    through = str(through or date.today())
    job_path = root / f"{EXTRA_COMMAND}-satellite-job.json"
    with preparation_lock(job_path):
        status = extra_status(root)
        if status["state"] != "running" and (status["state"] != "complete" or status.get("through") != through):
            launch_worker(root, job_path, through, (), "andarax", extra_ndvi=True)
            status = extra_status(root)
        return status


def start_series(root, source):
    root = root.resolve()
    path = root / "andarax.sqlite"
    if not path.is_file():
        raise ValueError("Prepare the approved Andarax study area first.")
    base = with_extra_observations(root, read_manifest(path))
    job_path = root / f"{series_job_name(source)}-satellite-job.json"
    with preparation_lock(job_path):
        status = series_status(root, source, base)
        if not status["available"]:
            raise ValueError("Import original NDVI observations before building from saved maps.")
        if status["state"] != "running":
            with shared_hls_access(root, source, launching=True):
                launch_worker(root, job_path, str(date.today()), (), "andarax", series_source=source)
            status = series_status(root, source, base)
        return status


def run_import(root, run, through, products=None, *, area="al20", gap_fill=False, extra_ndvi=False,
               series_source=None, wildfires=False):
    products = products_for(area, products)
    env = {**os.environ, "MAP_VIEWER_DATA_DIR": str(root), "MAP_VIEWER_SATELLITE_RUN": run}
    cmd = os.environ.get("ComSpec", "C:/Windows/System32/cmd.exe")
    command = FIRE_COMMAND if wildfires else EXTRA_COMMAND if extra_ndvi else NDVI_COMMAND if gap_fill else area
    if series_source:
        command = SERIES_COMMAND
    launcher = [cmd, "/d", "/c", "call", "Prepare Maps.cmd", command]
    exit_code = 1
    try:
        options = []
        if wildfires:
            options = []
        elif series_source:
            options = ["--source", series_source, "--through", str(through)]
        elif extra_ndvi:
            options = ["--through", str(through)]
        elif not gap_fill:
            print("Preparing selected products: " + ", ".join(products), flush=True)
            options = ["--through", str(through), *preparation_options(products)]
            satellite = any(key in LAYER_IDS for key in products)
            if not satellite:
                options.append("--basemap-only")
            if area == "al20":
                if not (root / "al20.sqlite").is_file():
                    subprocess.run([*launcher, "--resume", "--basemap-only"], cwd=ROOT, env=env, check=True)
                options.extend(["--resume", "--append"])
                if satellite:
                    options.extend(["--start", str(START), "--prioritize-years", "--publish-every", "4", "--continue-on-source-error"])
        subprocess.run([*launcher, *options], cwd=ROOT, env=env, check=True)
        if extra_ndvi and read_record(root / REPORT_DIR / PROGRESS_NAME).get("phase") == "needs-retry":
            print("Retrying satellite dates with incomplete source transfers.", flush=True)
            subprocess.run([*launcher, *options], cwd=ROOT, env=env, check=True)
        exit_code = 0
    except subprocess.CalledProcessError as error:
        exit_code = error.returncode
    except OSError as error:
        print(f"Import stopped. {error}", flush=True)
    finally:
        job_name = series_job_name(series_source) if series_source else command
        write_record(root / f"{job_name}-satellite-{run}.result.json", {"exitCode": exit_code})
    return exit_code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--area", choices=AREAS, default="al20")
    parser.add_argument("--gap-fill", action="store_true")
    parser.add_argument("--extra-ndvi", action="store_true")
    parser.add_argument("--series-source", choices=SERIES_SOURCES)
    parser.add_argument("--wildfires", action="store_true")
    parser.add_argument("root", type=Path)
    parser.add_argument("run")
    parser.add_argument("through", type=date.fromisoformat)
    parser.add_argument("products", nargs="*")
    args = parser.parse_args()
    sys.exit(run_import(args.root, args.run, args.through, args.products or None, area=args.area,
                        gap_fill=args.gap_fill, extra_ndvi=args.extra_ndvi, series_source=args.series_source,
                        wildfires=args.wildfires))
