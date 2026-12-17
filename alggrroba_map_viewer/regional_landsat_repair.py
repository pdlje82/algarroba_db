"""Recover reported raw Landsat crops without taking ownership of the monthly run.

Only the monthly worker can change its audits, validate results or publish maps.
This helper can add complete missing files to the same content-addressed cache.
"""
from collections import defaultdict
from datetime import date
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import BadZipFile, ZipFile

from archive import read_manifest, read_record
from download_failure import DownloadFailed
from ndvi_series import archive_name, signature
from regional_ndvi import BLOCK, FOLDER
from regional_runtime import APPROVED
from wildfire_data import DIRECTORY, LANDSAT_BANDS, LANDSAT_CROP_VERSION
import provider_status as providers

JOB = "landsatRepair"
_WORKING = 500_000_000


def status(root):
    from eco_api import DATA, active
    record = read_record(root / DATA / "status.json")
    if record.get("jobs") == [JOB]:
        if record.get("state") == "running" and not active(root):
            return dict(state="failed", stage="Recovery interrupted", detail="Check the remaining files again.")
        return record
    if active(root):
        return dict(state="busy", stage="Another analysis is running",
                    detail="You can recover Landsat files when it finishes.")
    return dict(state="idle")


def requests(root):
    from regional_jobs import STATUS
    current = read_record(root / STATUS)
    wanted = defaultdict(set)
    if current.get("job") != "monthly" or not current.get("pendingCount"):
        return wanted
    # The progress panel lists only the first ten pending batches. Use the
    # full on-disk audits and keep requests inside the approved job scope.
    for code in sorted(set(current.get("ids", ())).intersection(APPROVED)):
        folder = root / FOLDER / code
        for key, revision in read_record(folder / "blocks.json").get("blocks", {}).items():
            if not BLOCK.fullmatch(key):
                continue
            for path in (folder / key / "batches").glob("*.json"):
                batch = read_record(path)
                if batch.get("complete") is not False or batch.get("boundaryRevision") != revision:
                    continue
                ids = batch.get("report", {}).get("failedLandsatScenes", [])
                if ids:
                    wanted[code, key, revision].update(ids)
    return wanted


def _crop_name(scene):
    return signature([LANDSAT_CROP_VERSION, scene["id"], scene["assets"]]) + ".npz"


def _has_bands(path):
    # Read the ZIP directory only. Pixel validation belongs to the monthly worker.
    try:
        with ZipFile(path) as saved:
            return all(saved.getinfo(key + ".npy").file_size > 0 for key in LANDSAT_BANDS)
    except (OSError, KeyError, BadZipFile):
        return False


def _local_count(root, wanted):
    """Cost the recovery on demand. Never infer a saved crop from a scene ID alone."""
    found = 0
    for (code, key, revision), ids in wanted.items():
        work = root / FOLDER / code / key
        folder = work / DIRECTORY / "landsat"
        try:
            archive = work / archive_name("monthly")
            if not archive.is_file():
                continue
            entry = read_manifest(archive)
            if entry.get("regionalKey") != revision:
                continue
            boundary = entry["boundary"]
            crops = folder / signature(boundary)
            if not crops.is_dir():
                continue
            scenes = {}
            # Match the order and exact boundary of _landsat_inventory. Older
            # provider revisions with the same scene ID have different assets.
            for path in sorted(folder.glob("catalog-*.json")):
                catalog = read_record(path)
                if catalog.get("boundary") == boundary:
                    scenes.update((row["id"], row) for row in catalog.get("items", ()) if row["id"] in ids)
            found += sum(_has_bands(crops / _crop_name(scene)) for scene in scenes.values())
        except (OSError, KeyError, TypeError, ValueError, sqlite3.Error):
            # No published footprint yet, or a changing catalogue. Reserve
            # the full allowance for that block until the worker verifies it.
            continue
    return found


def preview(root):
    from regional_jobs import space
    wanted = requests(root)
    count = sum(map(len, wanted.values()))
    # A regional grid has at most 1080 x 1080 cells and four 16-bit bands.
    saved = _local_count(root, wanted)
    remaining = count - saved
    waiting = bool(count and not remaining)
    retained = remaining * 10_000_000
    working = _WORKING if remaining else 0
    budget = space(root, retained + working)
    plan = dict(steps=[f"{saved} of {count} reported Landsat files found locally across {len(wanted)} blocks.",
                       "Monthly NDVI will validate these files on its next retry. Affected maps remain provisional."
                       if waiting else "Only missing files will be downloaded. Monthly NDVI validates them on its next retry."],
                savedCrops=saved, reportedCrops=count, awaitingValidation=waiting,
                downloadBytes=remaining * 20_000_000, retainedBytes=retained, workingBytes=working,
                usedBytes=budget["used"], limitBytes=budget["limit"])
    if not count:
        plan["blocked"] = "No individual Landsat files to recover. The monthly run handles other retries."
    elif not waiting and budget["blocked"]:
        plan["blocked"] = budget["blocked"]
    return plan


def _recover(work, base, grid, scene, signer):
    from landsat_history import crop_folder, cropped_bands
    from landsat_look import mirror_band

    if not all(mirror_band(scene, name) for name in LANDSAT_BANDS):
        raise DownloadFailed("The saved band identities could not be verified.")
    folder = crop_folder(work, base)
    key = _crop_name(scene)
    target = folder / key
    if target.is_file():
        if not _has_bands(target):
            raise DownloadFailed("The cached Landsat file is unreadable or has missing bands.")
        return False
    # Install only a complete crop. If monthly preparation finishes the
    # same scene first, keep its copy and discard our temporary download.
    with TemporaryDirectory(dir=folder, prefix="repair-") as scratch:
        cropped_bands(scene, Path(scratch), grid, signer)
        try:
            if os.name == "nt":
                os.rename(Path(scratch) / key, target)  # Windows refuses to replace an existing file.
            else:
                os.link(Path(scratch) / key, target)
        except FileExistsError:
            return False
    return True


def run(root, progress):
    from landsat_gap_screen import PublicAssetSigner
    from ndvi_monthly_sources import _landsat_inventory
    from regional_jobs import space
    from regional_ndvi_worker import baseline, blocks

    wanted = requests(root)
    total = sum(map(len, wanted.values()))
    checked = added = reused = 0
    missing = total - _local_count(root, wanted)
    issues = []
    last_check = None
    existing, _ = baseline(root)
    areas = read_record(root / "regional/municipalities.geojson").get("features", [])
    with providers.tracking():
        signer = PublicAssetSigner()
        for feature in areas:
            code = feature["properties"]["id"]
            if not any(k[0] == code for k in wanted):
                continue
            for key, base, grid in blocks(feature, existing):
                ids = wanted.pop((code, key, base["revision"]), None)
                if not ids:
                    continue
                work = root / FOLDER / code / key
                scenes = _landsat_inventory(work, base, date(2008, 1, 1), date.today(), progress, False, [])
                by_id = {item["id"]: item for item in scenes if item["id"] in ids}
                for scene_id in sorted(ids):
                    if last_check is None or monotonic() - last_check > 30:
                        budget = space(root, _WORKING + max(0, missing - added) * 10_000_000)
                        if budget["blocked"]:
                            raise ValueError(budget["blocked"])
                        last_check = monotonic()
                    name = f"{base['title']} · {scene_id}"
                    progress(stage="Recovering Landsat files", done=checked, total=total,
                             detail=f"{name} · {added} new · {reused} already saved", issues=issues)
                    try:
                        if scene_id not in by_id:
                            raise DownloadFailed("Missing from the saved scene catalogue.")
                        if _recover(work, base, grid, by_id[scene_id], signer):
                            added += 1
                        else:
                            reused += 1
                    except DownloadFailed as error:
                        issues.append(f"{name} · {error}")
                    checked += 1
        alternate = sum(row["fallbacks"] for row in providers.snapshot(final=True))
    if wanted:
        issues.append("The approved grid changed. Resume monthly preparation to review the affected blocks.")
    return dict(jobs=[JOB], state="partial" if issues else "complete", done=checked, total=total,
                stage="Some Landsat files still missing" if issues else "Landsat files awaiting monthly validation",
                detail=f"{added} new crops saved · {reused} already saved · {alternate} alternate band reads. "
                       "The pending count changes after monthly validation.", issues=issues)
