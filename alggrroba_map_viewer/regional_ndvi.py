"""Read the independent, resumable monthly archives for approved municipalities.

The local HTTP server uses only the standard library. The QGIS worker imports
the raster pipeline after validation, never in the request process.
"""

from calendar import monthrange
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
import re

from archive import read_manifest, read_record
from ndvi_series import MONTHLY_START, REPORTS, archive_name, report_name, signature
from regional_fire_data import REGIONAL_FIRES

FOLDER = Path("regional/ndvi")
BLOCK = re.compile(r"mainland(-\d+-\d+)?")
_OFFSHORE = re.compile(r"alboran(-\d+-\d+)?")
CODE = re.compile(r"[0-9]{11}")


def mainland_blocks(record):
    """Read legacy indices without counting Alborán or rewriting an active job's files."""
    return {k: v for k, v in record.get("blocks", {}).items() if not _OFFSHORE.fullmatch(k)}


@lru_cache(maxsize=3)
def _base_profile(path, stamp):
    revision = read_manifest(path)["revision"]
    report = read_record(path.parent / REPORTS / report_name("monthly", revision))
    transforms = report.get("sensorCalibration", {}).get("sourceTransforms")
    return signature(transforms) if transforms else None


@lru_cache(maxsize=160)
def _native_assets(path, stamp, through, key):
    detail = read_manifest(path)
    if detail.get("regionalKey") != key:
        return None
    frames = {f["captured"]: f["asset"] for layer in detail["layers"] if layer["id"] == "ndvi"
              for f in layer["frames"] if f["captured"] <= through and f.get("values", {}).get("path")}
    return signature(frames) if frames else None


def native_signature(work, through, key):
    from regional_detail import FILES
    path = work / FILES["sentinel-2"]
    if path.is_file():
        return _native_assets(path, path.stat().st_mtime_ns, str(through), key)


def release_current(work, manifest, through, fire_revision, profile):
    """A date alone cannot certify the inputs used for a published monthly map."""
    return (manifest.get("monthlyRelease") and manifest.get("end", "") >= str(through)
            and profile is not None and manifest.get("sensorProfile") == profile
            and manifest.get("fireRevision") == fire_revision
            and manifest.get("nativeSignature") == native_signature(work, through, manifest["regionalKey"]))


def products(root, ids):
    """List usable spatial blocks, including the observed-only interim releases."""
    result = []
    today = date.today()
    latest = today if today.day == monthrange(today.year, today.month)[1] else today.replace(day=1) - timedelta(days=1)
    fire_revision = read_record(Path(root) / REGIONAL_FIRES).get("revision")
    base = Path(root) / archive_name("monthly")
    profile = _base_profile(base, base.stat().st_mtime_ns) if base.is_file() else None
    for code in sorted(set(ids)):
        if not CODE.fullmatch(code):
            raise ValueError("Unknown municipality code.")
        folder = Path(root) / FOLDER / code
        plan = mainland_blocks(read_record(folder / "blocks.json"))
        for key in plan:
            if not BLOCK.fullmatch(key):
                raise ValueError("Invalid municipality block.")
            path = folder / key / archive_name("monthly")
            if not path.is_file():
                continue
            manifest = read_manifest(path)
            if manifest.get("regionalKey") != plan[key]:
                continue
            latest_release = release_current(path.parent, manifest, latest, fire_revision, profile)
            result.append({"id": code, "key": key, "path": path, "manifest": manifest,
                           "complete": latest_release, "blockCount": len(plan)})
    return result


def build(root, ids, progress, through=None):
    """Run in the existing QGIS worker. Dates stop at the last complete month."""
    from regional_ndvi_worker import prepare
    from ndvi_monthly import complete_through

    through = date.fromisoformat(through) if isinstance(through, str) else through or date.today()
    last = complete_through(through)
    if last < MONTHLY_START or not ids or not all(CODE.fullmatch(code) for code in ids):
        raise ValueError("Select a municipality and at least one completed month since January 2008.")
    return prepare(Path(root), sorted(set(ids)), progress, last)
