"""Read-only inventory of published local maps, including older study boundaries."""
from functools import lru_cache

from archive import read_record
import fog_local
import lidar_local


@lru_cache(maxsize=256)
def _metadata(path, revision):
    # Reports contain thousands of candidate faces or hourly measurements.
    # Cache only the small index, and invalidate on replacement.
    report = read_record(path)
    if report["key"] != path.parent.name or not report["region"] or not report["cells"]:
        raise ValueError("Invalid study identity.")
    common = {k: report[k] for k in ("key", "region", "name", "created", "metres", "cells")}
    if "terrain" in report:
        grid = report["terrain"]
        if grid["epsg"] != 25830:
            raise ValueError("Unsupported local grid.")
        return dict(common, kind="fog", bounds=grid["bounds"], width=grid["width"], height=grid["height"],
                    first=report["first"], last=report["last"], hours=report["hours"],
                    coverage={name: report["series"][name]["coverage"]
                              for name in ("all", "advection", "orographic", "radiation")})
    if report["model"] != lidar_local.MODEL:
        raise ValueError("Unknown terrain model.")
    left, top = report["left"], report["top"]
    width, height, step = report["width"], report["height"], report["metres"]
    return dict(common, kind="terrain", bounds=[left, top-height*step, left+width*step, top],
                width=width, height=height, covered=report["covered"], missing=len(report["missing"]),
                range=report["range"])


def catalogue(root):
    terrain, fog = root / lidar_local.BASE, root / fog_local.BASE
    runs, skipped = [], 0
    # Workers publish full studies atomically. Ignore staging directories and
    # interrupted partial work, even if they already contain a report.
    for folder, marker in ((terrain, "report.json"), (fog, "summary.json")):
        for entry in folder.glob("*/" + marker):
            if not lidar_local.KEY.fullmatch(entry.parent.name):
                continue
            try:
                path = entry.parent / "report.json"
                stat = path.stat()
                row = _metadata(path, (stat.st_mtime_ns, stat.st_size))
                if folder == fog:
                    saved = read_record(entry)
                    if row["kind"] != "fog" or saved["key"] != row["key"]:
                        raise ValueError("Mismatched fog study.")
                    for name in ("report.json", *(kind+".png" for kind in row["coverage"])):
                        if not saved["sizes"][name] or (entry.parent/name).stat().st_size != saved["sizes"][name]:
                            raise ValueError("Incomplete map.")
                elif row["kind"] != "terrain" or not all((entry.parent/(band+".tif")).stat().st_size
                        for band in ("flags", "area", "relief", "shade", "height", "depth", "curvature", "slope", "flow")):
                    raise ValueError("Incomplete terrain study.")
                runs.append(row)
            except (OSError, KeyError, ValueError, TypeError):
                skipped += 1
    return dict(runs=sorted(runs, key=lambda row: row["created"], reverse=True), skipped=skipped)
