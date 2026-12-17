"""Hourly CERRA fog counts for charting, using published core cells only.

Return raw numerators and denominators. A zero denominator means that no
location was assessable in that hour, even if nearby hours were favourable.
"""
from functools import lru_cache
from calendar import monthrange
from zipfile import BadZipFile

import numpy as np

from archive import TOKEN
from atmosphere_profile import _selection
import fog
from fog_cerra import archive_status
from fog_history import BLOCK, local_clock, periods
from fog_jobs import BASE, _files, _intact, published, scope
from fog_physics import BITS, select
from fog_reader import _available, terrain


def _validate(body):
    if not isinstance(body, dict) or not isinstance(body.get("type"), str) or body["type"] not in BITS:
        raise ValueError("Choose a fog type.")
    if not all(isinstance(body.get(key), str) for key in ("first", "last")):
        raise ValueError("Choose a start and end date.")
    first, last = fog._range(body["first"], body["last"])
    site, region = body.get("site"), body.get("region", "")
    if not isinstance(site, dict) or not isinstance(region, str) or (region and not TOKEN.fullmatch(region)):
        raise ValueError("Choose a saved area or probe.")
    if set(site) == {"lon", "lat"}:
        if not all(type(site[key]) in (int, float) and -180 <= site[key] <= 180 for key in site) or abs(site["lat"]) >= 90:
            raise ValueError("Choose a valid probe location.")
    elif set(site) == {"roiId"}:
        if not isinstance(site["roiId"], str) or not TOKEN.fullmatch(site["roiId"]):
            raise ValueError("Choose a saved polygon.")
    elif set(site) != {"all"} or site["all"] is not True:
        raise ValueError("Choose the overview, one probe or one saved polygon.")
    return first, last, site, region


def _area(root, first, last, site, region):
    revision = archive_status(root)[0]["revision"]

    def publication(roi):
        key, _, ids = scope(root, roi)
        folder = root / BASE / key
        info = published(folder, revision, root=root)
        if not info.get("ready"):
            raise ValueError("Prepare CERRA fog history for this area first.")
        _available(info, first, last)
        return folder / info["cache"], terrain(folder), ids

    # A probe may be shown over a prepared region or over the overview.
    # A named polygon uses its own grid even if the displayed region differs.
    # Never splice 30 m and overview cells together across the date window.
    roi = site.get("roiId") or (region if "lon" in site else "")
    note = ""
    if roi:
        try:
            cache, cells, ids = publication(roi)
            target = {"all": True} if "roiId" in site else site
            indices, _ = _selection(root, cells, target, {}, ids)
        except ValueError:
            note = ("Using overview cells. This region has no 30 m history covering the full period."
                    if "roiId" in site else
                    "Using the overview. The probe lies outside the region’s core or the 30 m history is incomplete.")
        else:
            return cache, cells, indices, 30, "Using the saved region’s 30 m terrain grid."
    cache, cells, ids = publication("")
    indices, detail = _selection(root, cells, site, {}, ids)
    return cache, cells, indices, 490, " ".join(filter(None, (note, detail)))


@lru_cache(maxsize=384)
def _month(path, signature, kind, rows, subset, hours):
    """Reuse counts across local month boundaries and chart date changes.

    The key includes the verified file size, timestamp and digest. A packed
    selection costs at most 12.5 kB for the 100,000-cell terrain limit.
    """
    totals = np.zeros((2, hours), dtype="i4")
    mask = None if subset is None else np.unpackbits(np.frombuffer(subset, dtype="u1"), count=rows).astype(bool)
    try:
        with np.load(path, allow_pickle=False) as data:
            for start in range(0, rows, BLOCK):
                if mask is not None:
                    take = mask[start:start+BLOCK]
                    if not take.any():
                        continue
                flags = data[f"flags{start//BLOCK}"]
                if flags.shape != (min(rows-start, BLOCK), hours) or flags.dtype != np.uint16:
                    raise ValueError("Unexpected fog data layout.")
                if mask is not None:
                    flags = flags[take]
                valid, codes = select(flags, kind)
                totals[0] += np.count_nonzero(valid, axis=0)
                totals[1] += np.count_nonzero(valid & (codes > 0), axis=0)
    except (OSError, EOFError, KeyError, ValueError, BadZipFile) as exc:
        raise ValueError("The hourly fog archive is damaged. Resume fog preparation.") from exc
    return totals


def analyze(root, body):
    first, last, site, region = _validate(body)
    cache, cells, indices, resolution, note = _area(root, first, last, site, region)
    # The archive stores only core rows in the order of the terrain grid.
    # Exclude surrounding cells even after a context map has been published.
    inside = cells["inside"]
    rows = int(inside.sum())
    if not len(indices) or not inside[indices].all():
        raise ValueError("Choose a location within the calculated fog area.")
    subset = None
    if len(indices) != rows:
        mask = np.zeros(len(inside), bool)
        mask[indices] = True
        subset = np.packbits(mask[inside]).tobytes()

    files = _files(cache)
    chunks, times = [], []
    for stamp, _, columns, utc in periods(dict(first=first, last=last), profile=True):
        path = cache / f"core-{stamp}.npz"
        if not _intact(path, files):
            raise ValueError(f"Missing or damaged fog history for {stamp}. Resume fog preparation.")
        signature = tuple(files[path.name][key] for key in ("bytes", "mtime", "sha256"))
        hours = monthrange(*map(int, stamp.split("-")))[1] * 24
        counts = _month(path, signature, body["type"], rows, subset, hours)
        chunks.append(counts[:, columns])
        times.append(utc)
    if not times:
        raise ValueError("No matching hours in the historical record.")
    utc = np.concatenate(times)
    valid, hits = np.concatenate(chunks, axis=1)
    return dict(first=first, last=last, cells=len(indices), resolution=resolution, note=note,
                utc=utc.tolist(), local=local_clock()[utc].tolist(), valid=valid.tolist(), hits=hits.tolist())
