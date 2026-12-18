"""Fetch only missing official sheets, then re-plan before starting hydrology."""
from datetime import datetime, timezone
from pathlib import Path
import shutil
import tempfile
import time

import cnig
from archive import checksum, write_record
from lidar_local import BASE, TILE, resolve


def _space(base, required):
    if shutil.disk_usage(base).free < required + 1_000_000_000:
        raise ValueError("Free some storage for the CNIG sheets, terrain and 1 GB of working space.")


def prepare(root, task, worker):
    """Called under the existing terrain job lock. All filenames come from the GIS worker."""
    base = root/BASE
    cancel = base/"cancel"

    def stage(label, transfer=None):
        if cancel.exists():
            raise ValueError("Stopped by user.")
        progress = dict(key=task["key"], step=0, label=label)
        if transfer:
            progress["transfer"] = transfer
        write_record(base/"progress.json", progress)

    def boundary():
        current = resolve(root, task["region"])
        if current["geometry"] != task["geometry"]:
            raise ValueError("The region changed. Check coverage again.")
        return current

    stage("Checking the region and the CNIG sheet index")
    before = worker(root, "lidar-plan", boundary())
    if before["key"] != task["key"] or before["covered"] != task["covered"]:
        raise ValueError("Terrain coverage changed. Recheck the region before downloading.")
    if not before["index"]:
        raise ValueError("The CNIG sheet index is unavailable. Recheck files or use existing terrain.")
    missing = before["missing"]
    if not missing or not all(TILE.fullmatch(name) for name in missing):
        raise ValueError("No matching missing sheets. Recheck terrain coverage.")
    folder = base/"sources"
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent != base.resolve():
        raise ValueError("Choose a local survey cache in the map archive.")
    _space(base, before["maxBytes"] + before["downloadBytes"])
    for i, name in enumerate(missing, 1):
        target = folder/name
        if target.exists() or target.is_symlink():
            raise ValueError(f"{name} already exists in the cache. Check the file and recheck coverage.")
        label = f"CNIG {i}/{len(missing)} · {name}"
        # Never publish a partial transfer or overwrite a sheet supplied during the job.
        with tempfile.TemporaryDirectory(dir=folder, prefix="transfer-") as tmp:
            part = Path(tmp)/"sheet.part"
            transfer = dict(sheet=name, number=i, total=len(missing), attempt=1)
            stage("Downloading " + label, transfer)
            try:
                sec = cnig.download(name, part, cancel)
            except cnig.TransferFailed as exc:
                transfer.update(previousError=str(exc)[:320])
                stage("Waiting to retry " + label, transfer)
                part.unlink(missing_ok=True)
                time.sleep(2)
                transfer.update(attempt=2)
                stage("Retrying " + label, transfer)
                sec = cnig.download(name, part, cancel)
            stage("Validating " + label)
            details = worker(root, "lidar-validate", {
                **boundary(), "sheet": name, "staging": part.parent.name})
            meta = dict(details, name=name, sec=sec, bytes=part.stat().st_size,
                        sha256=checksum(part), downloaded=datetime.now(timezone.utc).isoformat(),
                        attribution="MDT50cm-cob3 2022-2025 CC-BY 4.0 scne.es")
            _space(base, before["maxBytes"])
            stage("Saving " + label)
            # Same-volume rename on Windows fails if a file appeared at this path.
            if target.exists():
                raise ValueError("The sheet is now present. Recheck files.")
            part.rename(target)
            write_record(target.with_suffix(".json"), meta)

    stage("Checking coverage of the downloaded terrain and drainage margin")
    current = boundary()
    after = worker(root, "lidar-plan", current)
    if (not after["index"] or after["missing"] or after["covered"] != after["cells"]
            or after["marginCovered"] != after["marginCells"]):
        raise ValueError("Gaps remain in the region or drainage margin. Recheck files to use the available area.")
    stage("Preparing the full terrain study")
    return dict(**current, key=after["key"], covered=after["covered"], jobKey=task["key"])
