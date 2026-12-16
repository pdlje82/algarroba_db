"""Costed, single-writer regional preparation, isolated from the original imports."""
from datetime import date, datetime, timezone
from pathlib import Path
import os
import shutil
import threading
import time
import provider_status as providers

from archive import PreparationBusy, preparation_active, preparation_lock, read_record, write_record
from regional_runtime import ITEMS, APPROVED, active, checked, products, rain_status

LIMIT = 100_000_000_000
RESERVE = 50_000_000_000
FOLDER = Path("regional")
ALLOWANCE = FOLDER / "storage.json"
GB = 1_000_000_000
LIMITS = (100, 150, 200, 250, 300, 350, 400, 450, 500, 750, 1000, 1500, 2000, 3000, 4000)
STATUS = FOLDER / "preparation.json"
LOCK = FOLDER / "job"
# Annual subsets, indexed archive and working copy. Shared with the independent
# refresh that reads existing municipal boundaries while other imports run.
RAIN_STEP = ("rain", "PTI-grid daily and monthly rainfall since 1961 · all approved municipalities",
             160, 220, 80)
_guard = threading.Lock()
_running = set()


def _folder_bytes(folder):
    total = 0
    pending = [folder]
    while pending:
        try:
            entries = os.scandir(pending.pop())
        except FileNotFoundError:
            continue
        # Windows provides sizes in the directory listing. Avoid opening a
        # separate handle for each of the hundreds of thousands of raw crops.
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                except FileNotFoundError:
                    continue  # Another publisher replaced a temporary file.
    return total


def usage(root):
    return _folder_bytes(root / FOLDER)


def _saved_monthly_bytes(root, ids):
    """A resume already pays for saved source crops in the regional usage total."""
    from regional_ndvi import FOLDER as monthly_folder, BLOCK
    saved = 0
    for code in ids:
        folder = root / monthly_folder / code
        credit = 0
        for key in read_record(folder / "blocks.json").get("blocks", {}):
            if not BLOCK.fullmatch(key):
                raise ValueError("Invalid municipality block.")
            if not (folder / key / "batches").is_dir():
                continue
            sources = folder / key / "sources" / "andarax"
            for name in ("wildfires/landsat", "ndvi-monthly", "ndvi-series"):
                credit += _folder_bytes(sources / name)
        # A large saved area cannot offset new work in a different municipality.
        saved += min(credit, int((ITEMS[code]["area"] - ITEMS[code]["overlap"]) * 13e6))
    return saved


def space(root, peak=0, *, allowance=None):
    used = usage(root)
    free = shutil.disk_usage(root).free
    stored = read_record(root / ALLOWANCE).get("limitGB")
    if type(stored) is not int or stored not in LIMITS:
        stored = LIMIT // GB
    if allowance is None:
        allowance = stored
    if type(allowance) is not int or allowance not in LIMITS:
        raise ValueError("Choose a listed regional storage allowance.")
    limit = allowance * GB
    problems = []
    if free - peak < RESERVE:
        problems.append("This job would leave less than 50 GB free on the archive drive.")
    if used + peak > limit:
        problems.append(f"This job would exceed the {allowance} GB regional limit including working files. "
                        "Choose a larger allowance, a shorter interval or fewer municipalities.")
    return dict(used=used, free=free, limit=limit, reserve=RESERVE, blocked=" ".join(problems) or None,
                storedLimitGB=stored, limitsGB=LIMITS)


def _detail_cost(root, ids, product, first, through, area):
    """Estimate output from actual timeline dates. Transfer also includes source bands."""
    from regional_detail import products as detailed, selection
    days = (through - first).days + 1
    transfer = max(50, round(area * days * (.025 if product == "hls" else .18)))
    if not (root / "andarax.sqlite").is_file():
        return transfer, transfer, f"{days} days"
    _, frames = selection(root, product, first, through)
    dates = {frame["captured"] for frame in frames}
    # One square km holds 10,000 native or about 1,111 HLS pixels. Allow
    # 60 kB per native date for floats, tiles and metadata, or 16 kB per
    # HLS window including support bands and daily crops. These are planning
    # estimates. The worker checks real disk use throughout the download.
    per_date = .016 if product == "hls" else .060
    blocks = {}
    for item in detailed(root, ids):
        if item["source"] == product:
            blocks.setdefault(item["id"], []).append(item)
    km_dates = area * len(dates)
    saved = 0
    for code, parts in blocks.items():
        if len(parts) != parts[0]["blockCount"]:
            continue
        # A date counts only if every block has already published it. Keep
        # room for replacements even on a full refresh.
        common = dates.intersection(*({f["captured"] for f in p["manifest"]["layers"][0]["frames"]}
                                      for p in parts))
        saved += len(common)
        km_dates -= .75 * max(0, ITEMS[code]["area"] - ITEMS[code]["overlap"]) * len(common)
    suffix = " · includes previously prepared dates" if saved else ""
    return transfer, max(50, round(km_dates * per_date)), f"{len(dates)} dates{suffix}"


def plan(root, body):
    ids = checked(body.get("ids"))
    if not set(ids).issubset(active(root)):
        raise ValueError("The study area changed. Reload the regional map first.")
    jobs = body.get("jobs")
    allowed = ("rain", "monthly", "catalogue", "comparison", "terrain", "osm", "periods", "hls", "sentinel-2", "structure")
    if not isinstance(jobs, list) or not jobs or any(j not in allowed for j in jobs) or len(set(jobs)) != len(jobs):
        raise ValueError("Choose regional products to prepare.")
    if not set(ids).issubset(APPROVED):
        raise ValueError("Some neighbours are outside the approved territory. Choose approved municipalities for preparation.")
    fire = body.get("fire")
    if "comparison" in jobs or ("structure" in jobs and fire is not None):
        from regional_fire_data import REGIONAL_FIRES
        events = read_record(root / REGIONAL_FIRES).get("features", [])
        if not any(f["id"] == fire and f["geometry"]["type"] != "Point" for f in events):
            raise ValueError("Choose a mapped fire perimeter.")
    blocks = products(root, ids) if "monthly" in jobs else []
    complete = {item["id"] for item in blocks if item["complete"] and
                sum(b["id"] == item["id"] and b["complete"] for b in blocks) == item["blockCount"]}
    pending = [i for i in ids if i not in complete and ITEMS[i]["area"] > ITEMS[i]["overlap"]]
    area = sum(ITEMS[i]["area"] - ITEMS[i]["overlap"] for i in pending)
    steps = []
    parameters = {}
    if "periods" in jobs:
        if not isinstance(body.get("rain"), dict) or not rain_status(root).get("ready"):
            raise ValueError("Prepare regional rainfall before choosing periods.")
        parameters["rain"] = body["rain"]
        steps.append(("periods", "Recalculate rainfall totals and changes from saved daily maps", 0, 15, 50))
    if "terrain" in jobs:
        steps.append(("terrain", "IGN terrain · 3D and slope filters for the approved area", 3000, 6000, 3000))
    if "terrain" in jobs or "osm" in jobs:
        from regional_osm import current, TRANSFER_MB, RETAINED_MB, WORKING_MB
        from terrain import published
        folder = current(root)
        ready = bool(folder and published(folder, "osm"))
        if not ready or "osm" in jobs:
            parameters["refreshOsm"] = ready
            action = "Check Geofabrik for a newer Andalucía extract" if ready else "Reuse the saved Andalucía extract when available"
            steps.append(("osm", f"OpenStreetMap · {action}. Build municipal details and surroundings.",
                          TRANSFER_MB, RETAINED_MB, WORKING_MB))
    if "structure" in jobs:
        if not fire and len(ids) != 1:
            raise ValueError("Choose one municipality or one fire for a detailed vegetation study.")
        steps.append(("structure", "Height, canopy and experimental tree evidence · one area", 300, 500, 500))
    for product in ("hls", "sentinel-2"):
        if product not in jobs:
            continue
        first = date.fromisoformat(body.get("first", ""))
        through = date.fromisoformat(body.get("through", ""))
        days = (through-first).days + 1
        if not (date(2017, 1, 1) <= first <= through <= date.today() and days <= 366):
            raise ValueError("Choose up to 366 days from 2017 through today.")
        parameters.update(first=first.isoformat(), through=through.isoformat())
        extra = sum(max(0, ITEMS[i]["area"] - ITEMS[i]["overlap"]) for i in ids)
        if extra > 0:
            volume, retained, interval = _detail_cost(root, ids, product, first, through, extra)
            steps.append((product, ("NASA HLS · three days" if product == "hls" else "Sentinel-2 · 10 m") +
                          f" · {interval}", volume, retained, 3000))
    if "rain" in jobs:
        steps.append(RAIN_STEP)
    if "catalogue" in jobs:
        steps.append(("catalogue", "Refresh all approved wildfire perimeters", 100, 60, 100))
    if "comparison" in jobs:
        steps.append(("comparison", "Before and after · individual satellite observations", 3000, 1000, 2000))
    if "monthly" in jobs and pending:
        steps.append(("monthly", f"Monthly NDVI · {len(pending)} municipalities · {area:,.1f} km² outside the archive",
                      round(area * 35), round(area * 13), 10000))
    retained = sum(s[3] for s in steps) * 10**6
    if "monthly" in jobs and pending:
        retained -= min(round(area * 13) * 10**6, _saved_monthly_bytes(root, pending))
    working = max((s[4] for s in steps), default=0) * 10**6
    info = space(root, retained + working, allowance=body.get("limitGB"))
    if not steps:
        info["blocked"] = "The selected territory is already covered by the original or prepared maps."
    return dict(**info, **parameters, ids=ids, pending=pending, jobs=[s[0] for s in steps], steps=[s[1] for s in steps],
                fire=fire, transfer=sum(s[2] for s in steps) * 10**6, retained=retained, working=working)


def status(root):
    # A Windows reader can briefly lose access during an atomic progress update.
    for attempt in range(4):
        try:
            state = read_record(root / STATUS)
            break
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(.04)
    pending = state.get("pending", [])
    # Catalogue-only failures have no individual crops to retrieve. The
    # progress file may omit details beyond its first ten pending batches.
    if state.get("job") == "monthly" and state.get("pendingCount", 0) and (
            state["pendingCount"] > len(pending) or any(row.get("scenes") for row in pending)):
        from regional_landsat_repair import status as repair_status
        state["landsatRepair"] = repair_status(root)
    if state.get("state") == "running" and root not in _running and not preparation_active(root / LOCK):
        state.update(state="paused", detail="Preparation was interrupted. Run it again to reuse saved results.")
    if state.get("job") in ("monthly", "hls", "sentinel-2"):
        from regional_osm import current, refresh_status
        if current(root):
            overlay = refresh_status(root)
            if state.get("state") == "running" or overlay.get("state") == "running":
                state["osmRefresh"] = overlay
    return state or {"state": "idle"}


def _scope(request):
    if len(request["jobs"]) == 1 and request["jobs"][0] in ("hls", "sentinel-2"):
        return dict(job=request["jobs"][0], ids=request["ids"], first=request["first"], through=request["through"])
    return {"job": "monthly", "ids": request["ids"]} if "monthly" in request["jobs"] else {}


def start(root, body):
    from eco_api import worker
    request = plan(root, body)
    if request["blocked"]:
        raise ValueError(request["blocked"])
    if body.get("confirmed") != request["jobs"]:
        raise ValueError("The plan changed. Review the current estimate.")
    limit = request["limit"] // GB
    changed = limit != request["storedLimitGB"]
    if changed and body.get("confirmLimitGB") != limit:
        raise ValueError("Review and confirm the new regional storage allowance.")
    def launch():
        try:
            worker(root, "regional", request)
        except (OSError, ValueError) as error:
            latest = read_record(root / STATUS)
            write_record(root / STATUS, {**latest, "state": "failed", "stage": "Regional preparation stopped",
                                         "detail": str(error)})
        finally:
            with _guard:
                _running.discard(root)
    with _guard:
        if root in _running or preparation_active(root / LOCK):
            raise PreparationBusy("Another regional job is running.")
        (root / FOLDER).mkdir(parents=True, exist_ok=True)
        if changed:
            write_record(root / ALLOWANCE, {"limitGB": limit})
        write_record(root / STATUS, dict(state="running", stage="Checking regional inputs",
                                         detail=request["steps"][0], **_scope(request)))
        _running.add(root)
        threading.Thread(target=launch, daemon=True).start()
    return status(root)


def execute(root, request):
    from regional_boundaries import prepare
    path = root / STATUS
    started = time.monotonic()
    checked_at = written_at = -10
    last_stage = None
    summary = _scope(request)
    current = {}
    writes = threading.Lock()

    def publish():
        if providers.enabled():
            summary["providers"] = providers.snapshot()
        write_record(path, {**current, **summary, "state": "running", "seconds": round(time.monotonic() - started),
                            "updated": datetime.now(timezone.utc).isoformat()})

    def heartbeat(finished):
        # A long catalogue request or crop can span several UI polls.
        while not finished.wait(2):
            with writes:
                if current and time.monotonic() - written_at >= 1:
                    try:
                        publish()
                    except OSError:
                        # The next normal report will retry and propagate a persistent failure.
                        pass

    def report(**event):
        nonlocal checked_at, written_at, last_stage
        now = time.monotonic()
        allocating = event.get("stage") == "Validating regional NDVI"
        if allocating or now - checked_at > 3:
            budget = space(root, request["working"] if allocating else min(1_000_000_000, request["working"]))
            if budget["blocked"]:
                raise ValueError(budget["blocked"])
            # Time the interval from completion. Otherwise a slow scan can
            # force another full scan on every progress event.
            checked_at = now = time.monotonic()
        elif shutil.disk_usage(root).free - min(GB, request["working"]) < RESERVE:
            raise ValueError("This job would leave less than 50 GB free on the archive drive.")
        with writes:
            # Ordinary image and map progress updates must not erase pending work.
            summary.update({key: event[key] for key in ("pendingCount", "pending", "recoveredCount", "batchProgress")
                            if key in event})
            if event.get("retainedFrames"):
                summary["retainedFrames"] = summary.get("retainedFrames", 0) + event.pop("retainedFrames")
            current.clear()
            current.update(event)
            if now - written_at >= .45 or event.get("stage") != last_stage or "pendingCount" in event:
                last_stage = event.get("stage")
                written_at = now
                publish()

    with preparation_lock(root / LOCK):
        check = space(root, request["working"] + request["retained"])
        if check["blocked"]:
            raise ValueError(check["blocked"])
        prepare(root)
        for job in request["jobs"]:
            if job == "rain":
                import regional_rain_build
                regional_rain_build.build(root, report)
            elif job == "catalogue":
                import regional_fire_catalog
                report(stage="Refreshing regional wildfire perimeters")
                with preparation_lock(root / regional_fire_catalog.REGIONAL_FIRES):
                    regional_fire_catalog.build(root, progress=report)
            elif job == "periods":
                import regional_rain_build
                regional_rain_build.update_periods(root, request["rain"], report)
            elif job == "terrain":
                import regional_terrain
                regional_terrain.build(root, report)
            elif job == "osm":
                import regional_osm
                regional_osm.build(root, report, refresh=request["refreshOsm"])
            elif job == "structure":
                import regional_structure
                regional_structure.build(root, request["ids"], request["fire"], report)
            elif job == "comparison":
                import regional_fire_comparison
                with preparation_lock(root / regional_fire_comparison.REGIONAL_FIRES):
                    regional_fire_comparison.build(root, request["fire"], report)
            elif job in ("monthly", "hls", "sentinel-2"):
                from earthdata import earthdata_token
                from landsat_look import usgs_configured
                summary["providerAccess"] = dict(nasa=bool(earthdata_token()), usgs=bool(usgs_configured()))
                with providers.tracking():
                    finished = threading.Event()
                    sampler = threading.Thread(target=heartbeat, args=(finished,), daemon=True)
                    sampler.start()
                    try:
                        if job == "monthly":
                            import regional_ndvi
                            regional_ndvi.build(root, request["pending"], report)
                        else:
                            import regional_detail
                            regional_detail.build(root, request["ids"], job, request["first"], request["through"], report)
                    finally:
                        finished.set()
                        sampler.join()
                        summary["providers"] = providers.snapshot(final=True)
        final = dict(state="complete", stage="Preparation complete", detail="Reload maps to see the new data.",
                     seconds=round(time.monotonic() - started), used=usage(root), **summary)
        if summary.get("pendingCount"):
            final.update(state="partial", stage="Monthly NDVI · some images still missing",
                         detail="Load the available maps now or resume to retry the remaining dates.")
        elif summary.get("retainedFrames"):
            final.update(state="partial", stage="Detailed maps · previous observations kept",
                         detail=f'{summary["retainedFrames"]} local frames had better data in the archive. '
                                "Load saved maps now or repeat this interval to check again.")
        elif summary.get("recoveredCount"):
            final.update(detail="All pending images were recovered. Load saved maps to see the new data.")
        write_record(path, final)
        return final
