"""Read the independent, resumable monthly archives for approved municipalities.

The local HTTP server uses only the standard library. The QGIS worker imports
the raster pipeline after validation, never in the request process.
"""

from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path
import re

from archive import read_manifest, read_record
from ndvi_series import MONTHLY_START, archive_name
from regional_fire_data import REGIONAL_FIRES

FOLDER = Path("regional/ndvi")
BLOCK = re.compile(r"(mainland|alboran)(-\d+-\d+)?")
CODE = re.compile(r"[0-9]{11}")


def products(root, ids):
    """List usable spatial blocks, including the observed-only interim releases."""
    result = []
    today = date.today()
    latest = today if today.day == monthrange(today.year, today.month)[1] else today.replace(day=1) - timedelta(days=1)
    fire_revision = read_record(Path(root) / REGIONAL_FIRES).get("revision")
    for code in sorted(set(ids)):
        if not CODE.fullmatch(code):
            raise ValueError("Unknown municipality code.")
        folder = Path(root) / FOLDER / code
        plan = read_record(folder / "blocks.json")
        for key in plan.get("blocks", []):
            if not BLOCK.fullmatch(key):
                raise ValueError("Invalid municipality block.")
            path = folder / key / archive_name("monthly")
            if not path.is_file():
                continue
            manifest = read_manifest(path)
            if manifest.get("regionalKey") != plan["blocks"][key]:
                continue
            latest_release = (manifest["monthlyRelease"] and manifest["end"] >= str(latest)
                              and manifest.get("fireRevision") == fire_revision)
            result.append({"id": code, "key": key, "path": path, "manifest": manifest,
                           "complete": latest_release, "blockCount": len(plan["blocks"])})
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
