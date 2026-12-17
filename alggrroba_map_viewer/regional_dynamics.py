"""Local vegetation products derived only from published monthly municipality blocks.

One writer owns the derived archives. It never acquires the regional importer's
lock or opens its SQLite files for writing. The ordinary viewer imports this
module without NumPy or QGIS.
"""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from archive import PreparationBusy, preparation_active, preparation_lock, read_manifest, read_record, write_record
from regional_fire_data import REGIONAL_FIRES
from regional_ndvi import BLOCK, CODE

METHOD = "regional-vegetation-v1"
FOLDER = Path("regional/dynamics")
STATUS = FOLDER / "status.json"
LOCK = FOLDER / "writer"
ANNUAL = ("annual", "amplitude", "summer", "winter", "contrast", "quality")
WINDOW = ("median", "stability")
LAYERS = tuple("eco-" + name for name in (*ANNUAL, *WINDOW, "trend", "sensitivity"))


def signature(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


def _months(manifest):
    rows = {}
    for frame in manifest["layers"][0]["frames"]:
        month = (frame.get("periodStart") or frame["captured"])[:7]
        if month in rows:
            raise ValueError(f"Duplicate regional NDVI month {month}.")
        rows[month] = frame
    return rows


def eligible_years(manifest):
    months = _months(manifest)
    return sorted(int(y) for y in {m[:4] for m in months}
                  if all(f"{y}-{i:02}" in months for i in range(1, 13)))


def year_inputs(manifest):
    """Previous December affects winter support even when it arrives out of sequence."""
    months = _months(manifest)
    def fingerprint(year):
        dates = [f"{year-1}-12"] + [f"{year}-{i:02}" for i in range(1, 13)]
        return signature([METHOD, manifest["regionalKey"], manifest["monthlyRelease"],
                          [months.get(month, {}).get("asset") for month in dates]])
    return {str(y): fingerprint(y) for y in eligible_years(manifest)}


def destination(root, block):
    code, key = block["id"], block["key"]
    if not CODE.fullmatch(code) or not BLOCK.fullmatch(key):
        raise ValueError("Invalid vegetation grid.")
    return root / FOLDER / code / key / "andarax.eco.sqlite"


def read_status(root):
    data = read_record(root / STATUS)
    return data or dict(state="idle", done=0, total=0, detail="", revision="")


def fits(result, monthly):
    return (result.get("method") == METHOD and result.get("regionalKey") == monthly["regionalKey"]
            and result.get("monthlyRelease") == monthly["monthlyRelease"])


def current(result, monthly, catalog):
    # Older six-layer releases can still be displayed while the missing maps
    # are being computed. Absence of a rendered frame can also mean no support.
    return (fits(result, monthly) and result.get("inputs") == year_inputs(monthly)
            and result.get("calculatedLayers") == list(LAYERS)
            and result.get("fireRevision") == catalog.get("revision"))


def _error(error):
    # This status is displayed locally. Do not copy traceback, environment or URLs.
    message = str(error).splitlines()[0][:230] if str(error) else "Vegetation preparation stopped."
    return "Could not read the local maps." if "://" in message else message


def _status(root, state, revision, done, total, detail, error=None):
    status = dict(state=state, done=done, total=total, detail=detail, revision=revision,
                  updated=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if error:
        status["error"] = error
    write_record(root / STATUS, status)
    return status


def prepare(root, ids):
    """One bounded sweep of the current selection. The viewer schedules the next sweep."""
    from regional_runtime import ITEMS, checked, products
    root = Path(root)
    ids = checked(ids)
    (root / FOLDER).mkdir(parents=True, exist_ok=True)
    try:
        with preparation_lock(root / LOCK):
            revision = read_status(root)["revision"]
            try:
                catalog = read_record(root / REGIONAL_FIRES)
                blocks = [b for b in products(root, ids) if eligible_years(b["manifest"])]
                required = {i for i in ids if ITEMS[i]["proposed"] and ITEMS[i]["area"] > ITEMS[i]["overlap"]}
                return _prepare(root, blocks, catalog, revision, required)
            except Exception as error:
                return _status(root, "error", revision, 0, 0, "Retrying automatically.", _error(error))
    except PreparationBusy:
        return read_status(root)


def _prepare(root, blocks, catalog, revision, required):
    from regional_jobs import space
    from regional_dynamics_worker import build_block
    pending = []
    failures = []
    total = len(blocks)
    for block in blocks:
        target = destination(root, block)
        try:
            result = read_manifest(target) if target.is_file() else {}
        except (OSError, sqlite3.Error, ValueError) as error:
            failures.append(block["manifest"]["title"] + " · " + _error(error))
            continue
        if not current(result, block["manifest"], catalog):
            pending.append((block, target))
    done = total - len(pending) - len(failures)
    last = -10

    def progress(**fields):
        nonlocal last
        now = time.monotonic()
        if now - last < 1:
            return
        last = now
        stage = fields.get("stage", "Calculating vegetation")
        _status(root, "running", revision, done, total, f"{place} · {stage}")

    # Re-check space between blocks, allowing the active importer priority.
    for block, target in pending:
        place = block["manifest"]["title"] + " · " + block["key"]
        try:
            budget = space(root, 2_000_000_000)
            if budget["blocked"]:
                failures.append(budget["blocked"])
                break
            progress()
            target.parent.mkdir(parents=True, exist_ok=True)
            with preparation_lock(target):
                build_block(root, block, target, catalog, progress)
            done += 1
            revision = uuid4().hex[:16]
            _status(root, "running", revision, done, total, place)
        except (OSError, sqlite3.Error, ValueError, RuntimeError, PreparationBusy) as error:
            failures.append(place + " · " + _error(error))
    if failures:
        return _status(root, "error", revision, done, total, "Retrying unfinished vegetation maps automatically.", failures[0])
    counts = Counter(b["id"] for b in blocks if b["complete"])
    waiting = not total or not required.issubset(counts) or any(
        counts[b["id"]] < b["blockCount"] for b in blocks)
    detail = ("Waiting for a full calendar year of monthly maps." if not total else
              "Available years prepared. More follow as monthly maps arrive." if waiting else
              "Available vegetation maps prepared.")
    return _status(root, "waiting" if waiting else "ready", revision, done, total, detail)


def _sources(root, ids):
    """Cheap poll of the monthly archives, including SQLite's live write-ahead logs."""
    from regional_ndvi import FOLDER as monthly_folder
    from ndvi_series import archive_name

    def stamp(path):
        try:
            st = path.stat()
            return st.st_mtime_ns, st.st_size
        except FileNotFoundError:
            return None

    if not ids or not (root / monthly_folder).is_dir():
        return None
    inputs = []
    for code in ids:
        folder = root / monthly_folder / code
        for path in sorted(folder.glob("*/" + archive_name("monthly"))):
            inputs.append((path, stamp(path), stamp(path.with_name(path.name + "-wal"))))
    return (stamp(root / REGIONAL_FIRES), tuple(ids), inputs) if inputs else None


def watch(root, stop):
    """Watch only while the viewer runs, including downloads from an older viewer."""
    import analysis_progress
    from eco_api import worker
    from regional_runtime import active

    def connected(message):
        if stop.is_set():
            raise InterruptedError()

    previous = None
    while not stop.is_set():
        delay = 30
        try:
            ids = active(root)
            source = _sources(root, ids)
            if source and source != previous and not preparation_active(root / LOCK):
                # The worker also holds an inter-process lock. If the owner exits,
                # its private input pipe closes and any partial work is resumable.
                with analysis_progress.reporting(connected):
                    result = worker(root, "regional-dynamics", {"ids": ids})
                if result["state"] in ("error", "running"):
                    delay = 90 if result["state"] == "error" else 15
                else:
                    previous = source
        except (OSError, sqlite3.Error, ValueError, RuntimeError, KeyError) as error:
            if stop.is_set():
                return
            delay = 90
            try:
                (root / FOLDER).mkdir(parents=True, exist_ok=True)
                with preparation_lock(root / LOCK):
                    _status(root, "error", read_status(root)["revision"], 0, 0,
                            "Retrying automatically.", _error(error))
            except (OSError, ValueError, PreparationBusy):
                pass
        stop.wait(delay)
