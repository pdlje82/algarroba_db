"""Assemble clear, dated satellite observations before monthly NDVI reconstruction."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
import re
from time import monotonic

import numpy as np
from osgeo import gdal, ogr

from andarax_boundary import compatible_boundary
from archive import read_manifest, read_record, write_record
from download_failure import DownloadFailed, describe_download_failure
from earthdata import TOKEN_REQUIRED, earthdata_token
from geodata import ANALYSIS_CRS, NODATA, cutline_mask, lonlat_bounds, subset_grid, transform_geometry
from landsat_gap_screen import PublicAssetSigner
from landsat_history import VERSION as LANDSAT_VERSION, catalog, crop_folder, cropped_bands, surface_ndvi
from ndvi_extras import with_extra_observations
from ndvi_fill import observations
from ndvi_observations import (
    HLS_VERSION, open_local, prepare_observations, resample, save_daily, signature,
)
from ndvi_reconstruction import median_clear, valid
from ndvi_series import MIRROR_START, REPORTS
from regional import candidates, normalized_difference, read_asset
from satellite_import import series_job_name
from satellite_progress import SatelliteProgress, log_message
from wildfire_data import DIRECTORY

CACHE = "sources/andarax/ndvi-monthly/observations-v1"
HLS_FIRST = date(2013, 4, 11)
SCREENING = "sources/andarax/ndvi-screening"
_CLEAN_SOURCE_ERRORS = (KeyError, OSError, RuntimeError, ValueError)


def open_monthly_source(root, record):
    path = (root / record["path"]).resolve()
    if not path.is_relative_to((root / "sources" / "andarax").resolve()) or path.suffix != ".tif":
        raise ValueError(f"Invalid monthly observation raster {path.name}.")
    return gdal.Open(str(path))


def _projection(geometry):
    shape = ogr.CreateGeometryFromJson(json.dumps(geometry))
    return transform_geometry(shape, 4326, ANALYSIS_CRS)


def _native_grid(root, base, grid):
    native = {**grid, "width": grid["width"] * 3, "height": grid["height"] * 3}
    dimensions = native["bounds"], native["width"], native["height"]
    native["mask"] = cutline_mask(_projection(base["boundary"]), *dimensions)
    old_outlines = []
    for path in sorted((root / "sources" / "andarax").glob("boundary*.geojson")):
        geometry = read_record(path).get("geometry")
        if geometry and geometry != base["boundary"] and compatible_boundary(base, {"boundary": geometry}):
            old_outlines.append(geometry)
    omitted = np.zeros_like(native["mask"])
    for geometry in old_outlines:
        omitted |= native["mask"] & ~cutline_mask(_projection(geometry), *dimensions)
    return native, omitted, signature(old_outlines)


def former_cutout_cells(root, base, grid):
    """Mark each 30 m cell touched by an approved boundary expansion."""
    _, omitted, _ = _native_grid(Path(root), base, grid)
    return omitted.reshape(grid["height"], 3, grid["width"], 3).any(axis=(1, 3)) & grid["mask"]


def _cache_folder(root, base, grid):
    key = signature([base["boundary"], grid["bounds"], grid["width"], grid["height"]])
    return root / CACHE / key


def monthly_backfill_blockers(first, through):
    if through >= HLS_FIRST and first < MIRROR_START and not earthdata_token():
        return [TOKEN_REQUIRED]
    return []


def _write_observation(root, path, grid, values, fields):
    count = int(valid(values).sum())
    if count:
        values[~valid(values)] = NODATA
        save_daily(path, grid, values)
    record = {**fields, "clearPixels": count, "path": path.relative_to(root).as_posix() if count else None}
    write_record(path.with_suffix(".json"), record)
    return record


def _cached(root, path):
    record = read_record(path.with_suffix(".json"))
    if record and (not record.get("path") or (root / record["path"]).is_file()):
        return record
    return None


def _raster(root, frame, grid):
    if not frame or not (root / frame["values"]["path"]).is_file():
        return np.full(grid["mask"].shape, NODATA, dtype=np.float32)
    with open_local(root, frame["values"]) as source:
        return resample(source, grid).astype(np.float32, copy=False)


def _bin_native(grid, pixels):
    blocks = pixels.reshape(grid["height"], 3, grid["width"], 3)
    clear = valid(blocks)
    count = clear.sum(axis=(1, 3))
    total = np.sum(blocks, axis=(1, 3), where=clear, dtype=np.float32)
    result = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
    np.divide(total, count, where=grid["mask"] & (count >= 6), out=result)
    return result


def _native_platforms(ids):
    names = {match[1].lower() for item in ids if (match := re.match(r"S2([ABC])[_-]", item, re.IGNORECASE))}
    return ["sentinel-2" + name for name in sorted(names)]


def _restore_native_day(root, path, grid, native, omitted, frame, regional_frame, day, remote, backfill,
                        *, activity=None, transfer=None):
    def report(label, **fields):
        if activity:
            activity(label, **fields)

    def band(item, name, label, scene, crop):
        report(label, **scene)
        data = read_asset(item, name, crop, receive=transfer.bytes_received if transfer else None)
        if transfer:
            transfer.band_read()
        return data

    saved = _cached(root, path)
    if saved and (saved["cutoutChecked"] or not backfill):
        report("Reusing a saved date", cached=True)
        return saved
    report("Retrying previously unavailable cutouts" if saved else "Reading saved 10 m greenness")
    pixels = _raster(root, frame or regional_frame, native)
    pixels[~native["mask"] | ~valid(pixels)] = NODATA
    before = _bin_native(grid, pixels)
    ids = list((frame or regional_frame).get("sourceIds", ()))

    if frame and regional_frame and (extra := subset_grid(native, omitted & ~valid(pixels))):
        index, crop = extra
        report("Checking the larger regional map for the same date")
        local = _raster(root, regional_frame, crop)
        use = crop["mask"] & valid(local)
        if use.any():
            np.copyto(pixels[index], local, where=use)
            ids.extend(regional_frame.get("sourceIds", ()))

    checked = True
    if missing := subset_grid(native, omitted & ~valid(pixels)):
        index, crop = missing
        checked = backfill
        if backfill:
            try:
                # The date stays fixed. Cloudy or invalid source pixels stay empty.
                items = remote.get(day)
                if transfer:
                    transfer.new_window(day, day)
                if items is None:
                    report("Looking up same-day scenes on Earth Search")
                    items = candidates(lonlat_bounds(crop["bounds"]), day, day, ("ndvi",)).get(day, ())
                if transfer:
                    transfer.capture(day, 3 * len(items))
                for number, item in enumerate(items, 1):
                    scene = {"scene": number, "scenes": len(items)}
                    target = pixels[index]
                    quality = band(item, "scl", "Reading the cloud and land mask", scene, crop)
                    clear = crop["mask"] & ~valid(target) & np.isin(quality, (4, 5))
                    if not clear.any():
                        if transfer:
                            transfer.bands_skipped(2)
                        continue
                    red = band(item, "red", "Reading the red band", scene, crop)
                    nir = band(item, "nir", "Reading the near-infrared band", scene, crop)
                    restored = normalized_difference(nir, red, clear & (red >= 0) & (nir >= 0))
                    use = valid(restored)
                    if use.any():
                        np.copyto(target, restored, where=use)
                        ids.append(item["id"])
            except _CLEAN_SOURCE_ERRORS:
                checked = False
                log_message(f"Source bands were unavailable while checking the omitted area for Sentinel-2 {day}.")

    report("Preparing the 30 m map from clear pixels")
    result = _bin_native(grid, pixels)
    metadata = {
        "date": day,
        "family": "sentinel-2",
        "platforms": _native_platforms(ids),
        "sourceIds": sorted(set(ids)),
        "restoredPixels": int(np.count_nonzero(valid(result) & ~valid(before))),
        "cutoutChecked": checked,
    }
    # Keep the usable daily result on failure. An online run retries unchecked cutouts.
    return _write_observation(root, path, grid, result, metadata)


def _sentinel(root, base, grid, cache, first, through, progress, backfill, *, transfer=None):
    native, omitted, cutout_version = _native_grid(root, base, grid)
    original = {item["captured"]: item for item in observations(with_extra_observations(root, base))}
    regional = root / "al20.sqlite"
    saved = {item["captured"]: item for item in observations(read_manifest(regional))} if regional.is_file() else {}
    days = sorted(day for day in original.keys() | saved.keys() if str(first) <= day <= str(through))
    scenes = {}
    if backfill and omitted.any():
        for path in sorted((root / SCREENING).glob("sentinel-*.json")):
            inventory = read_record(path)
            if inventory.get("boundary") == base["boundary"]:
                scenes.update(inventory.get("days", {}))
    directory = cache / "sentinel-2"
    directory.mkdir(parents=True, exist_ok=True)
    totals = {"cutoutSubpixels10m": int(omitted.sum()), "restoredPixels": 0, "cutoutDaysPending": 0}
    records = []
    phase = {"stage": "Restoring omitted Sentinel-2 cutouts", "total": len(days),
             "progressUnit": "Sentinel-2 dates checked"}
    counters = {"cachedDates": 0}
    next_report = 0
    done = 0

    def activity(label, *, cached=False, completed=False, **scene):
        nonlocal next_report
        if cached:
            counters["cachedDates"] += 1
            return
        # Coalesce fast cache hits but publish each potentially slow source read before it starts.
        now = monotonic()
        if completed and index not in (1, len(days)) and now < next_report:
            return
        next_report = now + 1
        current = {"source": "Sentinel-2", "date": day, "label": label, **scene, **counters,
                   "restoredPixels": totals["restoredPixels"], "retryDates": totals["cutoutDaysPending"]}
        progress(**phase, done=done, activity=current, detail=f"{day} · {label}")

    if not days:
        progress(**phase, done=0)
    for index, day in enumerate(days, 1):
        frame, regional_frame = original.get(day), saved.get(day)
        identity = signature([cutout_version, (frame or {}).get("values"), (regional_frame or {}).get("values")])
        path = directory / f"{day}-{identity}.tif"
        prepared = _restore_native_day(root, path, grid, native, omitted, frame, regional_frame, day, scenes, backfill,
                                       activity=activity, transfer=transfer)
        totals["restoredPixels"] += prepared["restoredPixels"]
        if not prepared["cutoutChecked"]:
            totals["cutoutDaysPending"] += 1
            counters["lastRetryDate"] = day
        if prepared["path"]:
            records.append(prepared)
        done = index
        label = "Date checked" if prepared["cutoutChecked"] else "Original cutouts still need checking"
        activity(label, completed=True)
    return records, totals


def restore_monthly_cutouts(root, base, grid, first, through, progress):
    """Prepare original Sentinel-2 cutouts independently of the Landsat and HLS backfill."""
    root = Path(root)
    return _sentinel(root, base, grid, _cache_folder(root, base, grid), first, through, progress, True)


def _landsat_records(root, base, grid, cache, first, through, progress, backfill, blockers):
    raw_folder = crop_folder(root, base)
    by_scene = {}
    for path in sorted((root / DIRECTORY / "landsat").glob("catalog-*.json")):
        saved = read_record(path)
        # Existing scene descriptions have unsigned original assets; raw crops use exact boundary signatures.
        for item in saved.get("items", ()):
            if str(first) <= item["date"] <= str(through):
                by_scene[item["id"]] = item

    if backfill:
        years = range(first.year, through.year + 1)
        catalogue = {"stage": "Checking the Landsat catalogue", "total": len(years),
                     "progressUnit": "Landsat catalogue years searched"}
        progress(**catalogue, done=0)
        for index, year in enumerate(years, 1):
            start, end = max(first, date(year, 1, 1)), min(through, date(year, 12, 31))
            try:
                by_scene.update((item["id"], item) for item in catalog(root, base, start, end))
            except _CLEAN_SOURCE_ERRORS as error:
                message = describe_download_failure(error, "Microsoft Planetary Computer")
                blocker = message or f"The Landsat catalogue for {year} was unavailable."
                if blocker not in blockers:
                    blockers.append(blocker)
            progress(**catalogue, done=index, detail=f"Through {year}")

    day_groups = defaultdict(list)
    for item in by_scene.values():
        stored = raw_folder / (signature([LANDSAT_VERSION, item["id"], item["assets"]]) + ".npz")
        if backfill or stored.is_file():
            day_groups[(item["date"], item["platform"])].append(item)
    signer = PublicAssetSigner()

    def prepare(pair):
        (day, family), scenes = pair
        scenes = sorted(scenes, key=lambda item: item["id"])
        directory = cache / family
        directory.mkdir(parents=True, exist_ok=True)
        identity = signature([[item["id"], item["assets"]] for item in scenes])
        path = directory / f"{day}-{identity}.tif"
        if saved := _cached(root, path):
            return saved, []
        arrays, ids, failures = [], [], []
        for scene in scenes:
            try:
                crop = cropped_bands(scene, raw_folder, grid, signer)
                # QA_PIXEL bit 7 is water for Collection 2 TM, ETM+ and OLI.
                ndvi = surface_ndvi(crop, grid["mask"] & ((crop[0] & 128) == 0))
            except _CLEAN_SOURCE_ERRORS:
                failures.append(scene["id"])
                continue
            if valid(ndvi).any():
                arrays.append(ndvi)
                ids.append(scene["id"])
        if not arrays and failures:
            return {}, failures
        values = median_clear(np.stack(arrays)) if len(arrays) > 1 else (
            arrays[0] if arrays else np.full(grid["mask"].shape, NODATA, dtype=np.float32))
        record = _write_observation(root, path, grid, values,
                                    {"date": day, "family": family, "platforms": [family], "sourceIds": ids,
                                     "restoredPixels": 0})
        if failures:
            path.with_suffix(".json").unlink(missing_ok=True)
        return record, failures

    records, failures = [], []
    ordered = sorted(day_groups.items())
    phase = {"stage": "Preparing Landsat observations", "total": len(ordered),
             "progressUnit": "Landsat date and sensor groups prepared"}
    progress(**phase, done=0)
    # Cap threads to limit memory held by simultaneously cropped band arrays.
    with ThreadPoolExecutor(max_workers=3) as executor:
        for index, (record, errors) in enumerate(executor.map(prepare, ordered), 1):
            if record.get("path"):
                records.append(record)
            failures.extend(errors)
            if index == 1 or index % 12 == 0 or index == len(ordered):
                progress(**phase, done=index, detail=ordered[index - 1][0][0])
    if failures:
        blockers.append(f"{len(failures):,} Landsat source crops could not be read.")
    return records, sorted(failures)


def _hls_record(day, saved):
    ids = saved.get("sourceIds", [])
    platforms = set()
    for source in ids:
        if source.startswith("HLS.L30."):
            platforms.add("landsat-hls")
        if source.startswith("HLS.S30."):
            platforms.add("sentinel-hls")
    return {"date": day, "family": "hls", "platforms": sorted(platforms), "sourceIds": ids,
            "path": saved.get("raster"), "clearPixels": saved.get("clearPixels", 0), "restoredPixels": 0}


def _cached_hls(root, base, first, through):
    directory = root / REPORTS / HLS_VERSION / signature(base["boundary"])
    dates = {}
    for path in sorted(directory.glob("*.json")):
        day = path.name[:10]
        if not str(first) <= day <= str(through):
            continue
        row = _hls_record(day, read_record(path))
        if row["path"] and (root / row["path"]).is_file():
            if day not in dates or row["clearPixels"] > dates[day]["clearPixels"]:
                dates[day] = row
    return dates


def _hls(root, base, grid, first, through, progress, backfill, blockers):
    dates = _cached_hls(root, base, first, through)
    if not backfill or through < HLS_FIRST:
        return list(dates.values()), "saved"

    earthdata = earthdata_token()
    blockers.extend(monthly_backfill_blockers(first, through))
    start = max(first, HLS_FIRST if earthdata else MIRROR_START)
    if start <= through:
        try:
            for day, saved in prepare_observations(root, base, "hls", grid, start, through, progress, earthdata):
                row = _hls_record(str(day), saved)
                if row["path"]:
                    dates[str(day)] = row
        except _CLEAN_SOURCE_ERRORS as error:
            if isinstance(error, DownloadFailed):
                blockers.insert(0, str(error))
            else:
                blockers.append("The HLS catalogue or original quality-screened bands could not be read. Resume to retry.")
            dates.update(_cached_hls(root, base, first, through))
    return list(dates.values()), "NASA Earthdata" if earthdata else "public mirror"


def prepare_monthly_sources(root, base, grid, first, through, progress, *, backfill=True):
    """Provide one original observation per family and day on the 30 m study grid.

    The backfill report identifies incomplete catalogue or source access so an
    unfinished build can be inspected without replacing the old published layer.
    """
    if through < first:
        raise ValueError("The monthly end date precedes the first observation date.")
    root = Path(root)
    cache = _cache_folder(root, base, grid)
    cache.mkdir(parents=True, exist_ok=True)
    blockers = []
    with SatelliteProgress(root, area=series_job_name("monthly")) as transfer:
        records, cutouts = _sentinel(root, base, grid, cache, first, through, progress, backfill, transfer=transfer)
    if backfill and cutouts["cutoutDaysPending"]:
        blockers.append(f"{cutouts['cutoutDaysPending']:,} Sentinel-2 dates still need original imagery for omitted areas.")
    landsat, failed_landsat = _landsat_records(root, base, grid, cache, first, through, progress, backfill, blockers)
    hls, provider = _hls(root, base, grid, first, through, progress, backfill, blockers)
    records = sorted([*records, *landsat, *hls], key=lambda record: (record["date"], record["family"]))
    ranges = {}
    for record in records:
        family, day = record["family"], record["date"]
        if family not in ranges:
            ranges[family] = [day, day]
        else:
            ranges[family][1] = day
    return records, {
        "backfillRequested": backfill,
        "backfillComplete": backfill and not blockers,
        "blockers": blockers,
        "sourceCounts": dict(Counter(record["family"] for record in records)),
        "sourceRanges": ranges,
        "cutouts": cutouts,
        "hlsProvider": provider,
        "failedLandsatScenes": failed_landsat,
        "qualityNotes": [
            "Landsat and HLS mask water along with invalid or obstructed pixels.",
            "Native Sentinel-2 cutout recovery uses original clear vegetation and bare-ground pixels.",
            "Saved native Sentinel-2 NDVI may retain water because its historical raster lacks per-pixel QA.",
            "Cached HLS mosaics retain acquisition IDs and sensor families where known.",
        ],
    }
