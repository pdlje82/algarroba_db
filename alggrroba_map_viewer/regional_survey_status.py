"""Lightweight IGN first-flight progress for the viewer. No GIS imports."""
from pathlib import Path

from archive import read_record
from regional_structure import ROOT

MOSAIC = ROOT / "shared/height-2014.tif"
REPORT = MOSAIC.with_suffix(".json")
PILOT = Path("sources/andarax/eco-structure/mdsnv")
TILES = MOSAIC.parent / "ign-and-se"
LOCK = MOSAIC.parent / "source-height-2014"
# First-run estimate for the approved mainland and IGN AND SE mask. Recount
# exact intersecting windows in QGIS before downloading, even on a resume.
EXPECTED = 689


def progress_info(done, total, detail, *, ready=False, coverage=None):
    pending = max(0, total - done)
    return dict(state="complete" if ready else "partial" if done else "idle",
                ready=ready, done=done, total=total, detail=detail, coverage=coverage,
                # Budget uncompressed 1200 x 1200 Float32 tiles plus headers.
                estimatedBytes=pending * 5_800_000)


def status(root):
    root = Path(root)
    try:
        info = read_record(root / REPORT)
    except (OSError, ValueError):
        info = {}
    if info.get("ready"):
        try:
            file = (root / MOSAIC).stat()
            if file.st_size == info.get("bytes") and file.st_mtime_ns == info.get("modified"):
                return info
        except OSError:
            pass
    elif info:
        return info
    saved = len({path.name for folder in (TILES, PILOT)
                 for path in (root / folder).glob("*-*-300.tif") if path.is_file()})
    return progress_info(min(saved, EXPECTED), EXPECTED,
                         "IGN first LiDAR survey · Dec 2014 – Jan 2015. Only positive vegetation returns qualify.")
