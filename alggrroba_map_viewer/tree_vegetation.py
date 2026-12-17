"""Regional vegetation patches shared by the tree models and the plain Python viewer."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import sqlite3

from regional_dynamics import read_status, signature
from regional_fire_data import regional_fire_status
from regional_runtime import APPROVED, products
from regional_vegetation import _published


@dataclass(frozen=True)
class Patch:
    bounds: tuple
    cell: int
    files: tuple


def _published_patch(folder, frame):
    spec = frame.get("values")
    if not spec:
        return None
    path = (folder / spec["path"]).resolve()
    if not path.is_relative_to(folder / "values") or path.suffix != ".tif":
        raise ValueError("Invalid tree input map.")
    if not path.is_file():
        return None
    x, size, rx, y, ry, dy = spec["transform"]
    rows, cols = spec["shape"]
    if size not in (10, 30) or rx or ry or dy != -size or x % 10 or y % 10:
        raise ValueError("Tree evidence input is on another grid.")
    return Patch((int(x), int(y + rows*dy), int(x + cols*size), int(y)), int(size), (path,))


@lru_cache(maxsize=2)
def _vegetation(root, revision, fire_revision):
    """Reuse the display's validity checks for every monthly-derived block."""
    catalog = defaultdict(lambda: defaultdict(list))
    medians = {}
    variability = set()
    blocks = products(root, APPROVED)
    for key, _, frame, db, _, _ in _published(root, blocks, fire_revision):
        year = int(frame["captured"][:4])
        if key not in ("eco-summer", "eco-amplitude", "eco-stability", "eco-annual", "eco-median"):
            continue
        patch = _published_patch(db.parent, frame)
        if not patch:
            continue
        if key in ("eco-summer", "eco-amplitude", "eco-stability"):
            catalog[year][key[4:]].append(patch)
            if key == "eco-stability":
                variability.add((db, year))
        else:
            medians[db, year, key] = patch
    # Older blocks only published medians. Keep their tree inputs available
    # during the upgrade, then use the exact displayed standard deviation.
    for (db, year, key), mask in medians.items():
        if key != "eco-median" or (db, year) in variability:
            continue
        annual = [medians.get((db, y, "eco-annual")) for y in range(year - 2, year + 1)]
        if all(a and a.bounds == mask.bounds and a.cell == mask.cell for a in annual):
            files = tuple(p.files[0] for p in [mask, *annual])
            catalog[year]["stability"].append(Patch(mask.bounds, mask.cell, files))
    return catalog


def _revisions(root):
    return read_status(root).get("revision"), regional_fire_status(root).get("revision")


def published_vegetation(root):
    return _vegetation(root, *_revisions(root))


def vegetation_check(root, years, weights):
    """Fingerprint the contributing maps only. GeoTIFF names include grid and pixel hashes."""
    selected = tuple(k for k in ("summer", "amplitude", "stability") if weights.get(k))
    if not selected:
        return {}
    return dict(_stamps(root, *_revisions(root), tuple(sorted(map(int, years))), selected))


@lru_cache(maxsize=8)
def _stamps(root, revision, fire_revision, years, selected):
    # Status polling should not walk hundreds of files for an unchanged release.
    catalog = _vegetation(root, revision, fire_revision)
    return {str(y): signature(sorted(
        (key, tuple(path.relative_to(root).as_posix() for path in patch.files))
        for key in selected for patch in catalog.get(y, {}).get(key, ())
    )) for y in years}


def changed_years(root, saved, weights):
    current = vegetation_check(root, saved, weights)
    return sorted(year for year, stamp in saved.items() if stamp != current.get(year))


def vegetation_record(root, revision, years, weights):
    """Keep the original whole-archive check if a release changed during input selection."""
    stamps = vegetation_check(root, years, weights)
    if read_status(root).get("revision") != revision:
        return {}
    return {"revision": revision, "years": stamps}


def update_message(root, record, weights):
    if not record or record["revision"] == read_status(root).get("revision"):
        return None
    try:
        changed = changed_years(root, record["years"], weights)
    except (OSError, sqlite3.Error, ValueError):
        return "Cannot verify the latest vegetation maps. Check regional preparation."
    if changed:
        return "Vegetation inputs changed for " + ", ".join(changed) + ". Recalculate to update those years."
    return None
