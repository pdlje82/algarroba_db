"""Assemble clear, dated satellite observations before monthly NDVI reconstruction."""

from calendar import monthrange
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import errno
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic

import numpy as np
from osgeo import gdal, ogr

from andarax_boundary import compatible_boundary
from archive import read_manifest, read_record, write_record
from download_failure import DownloadFailed, describe_download_failure
from earthdata import TOKEN_REQUIRED, earthdata_token
from geodata import ANALYSIS_CRS, NODATA, crs, cutline_mask, lonlat_bounds, raster_bounds, subset_grid, transform_geometry
from landsat_gap_screen import PublicAssetSigner
from landsat_history import VERSION as LANDSAT_VERSION, catalog, crop_folder, cropped_bands, surface_ndvi
from ndvi_extras import REPORT_DIR as SCREENING, with_extra_observations
from ndvi_fill import observations
from ndvi_observations import (
    HLS_VERSION, SAVED_VERSION, open_local, prepare_observations, read_hls_cache, resample, save_daily, signature,
)
from ndvi_monthly_plan import (
    EXTRA_DAYS_PER_MONTH, MIN_CLEAR_DAYS, MISSING_FRACTION, PAIRS_PER_SEASON, THIN_FRACTION,
    choose_checks, preliminary_months, target_cells,
)
from ndvi_reconstruction import median_clear, valid
from ndvi_series import MIRROR_START, REPORTS, START
from regional import candidates, normalized_difference, read_asset
from satellite_import import series_job_name
from satellite_progress import SatelliteProgress, log_message
from wildfire_data import DIRECTORY

CACHE = "sources/andarax/ndvi-monthly/observations-v1"
HLS_FIRST = date(2013, 4, 11)
_CLEAN_SOURCE_ERRORS = (KeyError, OSError, RuntimeError, ValueError)


def _check_storage(error):
    """Local storage failures cannot be recovered by deferring an image."""
    if isinstance(error, (PermissionError, FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError)):
        raise error
    if isinstance(error, OSError) and error.errno in (
            errno.ENOSPC, errno.EIO, errno.EROFS, errno.ENOMEM, errno.EMFILE, errno.EFBIG):
        raise error
    if isinstance(error, RuntimeError) and re.search(
            r"no space left on device|not enough (?:free )?(?:space on the disk|disk space)|disk quota exceeded",
            str(error), re.I):
        raise OSError("Insufficient disk space for the monthly NDVI archive.") from None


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
    if record and record.get("path") == path.relative_to(root).as_posix() and path.is_file():
        return record
    if record.get("clearPixels") == 0 and "path" in record and record["path"] is None:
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
                        *, activity=None, transfer=None, prior=None, native_root=None):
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
    pixels = _raster(native_root or root, frame or regional_frame, native)
    pixels[~native["mask"] | ~valid(pixels)] = NODATA
    before = _bin_native(grid, pixels)
    ids = list((frame or regional_frame or {}).get("sourceIds", ()))
    if prior and prior.get("path"):
        # A previous cutout repair can contain cells absent in the original 10 m file.
        with open_monthly_source(root, prior) as raster:
            earlier = raster.GetRasterBand(1).ReadAsArray()
        occupied = valid(earlier)
        omitted = omitted & ~occupied.repeat(3, axis=0).repeat(3, axis=1)
        ids.extend(prior.get("sourceIds", ()))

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
            except _CLEAN_SOURCE_ERRORS as error:
                _check_storage(error)
                checked = False
                log_message(f"Source bands were unavailable while checking the omitted area for Sentinel-2 {day}.")

    report("Preparing the 30 m map from clear pixels")
    result = _bin_native(grid, pixels)
    if prior and prior.get("path"):
        np.copyto(result, earlier, where=occupied)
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


def mask_key(mask):
    return sha256(np.packbits(mask).tobytes()).hexdigest()[:16]


def _saved_average(root, folder, frame, day, grid):
    """Reuse a verified daily Sentinel-2 average from the existing 30 m cache."""
    original = frame["values"]["path"]
    path = folder / f"{day}-{signature([original])}.json"
    record = read_record(path)
    if (not record or record.get("inputRaster") != original or not record.get("clearPixels")
            or record.get("raster") != path.with_suffix(".tif").relative_to(root).as_posix()
            or not path.with_suffix(".tif").is_file()):
        return None
    ids = frame.get("sourceIds", ())
    result = {"date": day, "family": "sentinel-2", "platforms": _native_platforms(ids),
              "sourceIds": ids, "path": record["raster"], "clearPixels": record["clearPixels"],
              "cutoutChecked": False, "restoredPixels": 0}
    try:
        with open_monthly_source(root, result) as data:
            ref = data.GetSpatialRef()
            if (data.RasterCount == 1 and (data.RasterXSize, data.RasterYSize) == (grid["width"], grid["height"])
                    and ref and ref.IsSame(crs(ANALYSIS_CRS))
                    and np.allclose(raster_bounds(data), grid["bounds"], rtol=0, atol=1e-5)):
                return result
    except (RuntimeError, ValueError):
        pass
    return None


def _sentinel(root, base, grid, cache, first, through, progress, backfill, *, transfer=None,
              selection=None, targets=None, prior=None, inventory=None, local_days=None, completed=None,
              native_archive=None):
    native, omitted, cutout_version = _native_grid(root, base, grid)
    original = {item["captured"]: item for item in observations(with_extra_observations(root, base))}
    if native_archive:
        original.update({day: row for day, (_, row) in native_archive.items()})
    regional = root / "al20.sqlite"
    saved = {item["captured"]: item for item in observations(read_manifest(regional))} if regional.is_file() else {}

    def origin(day):
        return signature([cutout_version, original.get(day, {}).get("values"), saved.get(day, {}).get("values")])

    # The target mask can change as new HLS coverage arrives. A successfully
    # recovered observation remains valid for the same date, grid and inputs.
    repairs = {}
    if not backfill:
        for path in sorted((cache / "sentinel-targets").glob("*.json")):
            day = path.name[:10]
            if not str(first) <= day <= str(through):
                continue
            row = _cached(root, path.with_suffix(".tif"))
            if (row and row.get("cutoutChecked") and row.get("origin") == origin(day)
                    and row.get("purpose") in ("coverage", "calibration")):
                repairs[day] = row
                if completed is not None:
                    completed[day, "sentinel-2"] = row["purpose"]
    days = sorted(day for day in original.keys() | saved.keys() | repairs.keys() if str(first) <= day <= str(through))
    scenes = {}
    if selection is not None:
        days = sorted(selection)
        scenes = inventory
    elif backfill and omitted.any():
        for path in sorted((root / SCREENING).glob("sentinel-*.json")):
            inventory = read_record(path)
            if inventory.get("boundary") == base["boundary"]:
                scenes.update(inventory.get("days", {}))
    directory = cache / ("sentinel-targets" if selection is not None else "sentinel-2")
    averaged = root / REPORTS / SAVED_VERSION / signature(base["boundary"])
    directory.mkdir(parents=True, exist_ok=True)
    totals = {"cutoutSubpixels10m": int(omitted.sum()), "restoredPixels": 0, "cutoutDaysPending": 0}
    records = []
    stage = ("Checking selected Sentinel-2 originals" if selection is not None else
             "Restoring omitted Sentinel-2 cutouts" if backfill else "Reusing local Sentinel-2 observations")
    phase = {"stage": stage, "total": len(days),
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
                   "restoredPixels": totals["restoredPixels"], "retryDates": totals["cutoutDaysPending"] if backfill else 0}
        progress(**phase, done=done, activity=current, detail=f"{day} · {label}")

    if not days:
        progress(**phase, done=0)
    for index, day in enumerate(days, 1):
        frame, regional_frame = original.get(day), saved.get(day)
        identity = origin(day)
        missing_area, previous = omitted, None
        if selection is not None:
            previous = prior.get(day)
            if selection[day] == "coverage":
                focus = target_cells(targets[day[:7]], grid["mask"])
                missing_area = native["mask"] & focus.repeat(3, axis=0).repeat(3, axis=1)
                if frame or regional_frame:
                    missing_area &= omitted
            else:
                missing_area = native["mask"]
            # A targeted read can never certify a whole date for --restore-cutouts.
            identity = signature([identity, "target-v1", selection[day],
                                  [scene["id"] for scene in (scenes.get(day) or ())],
                                  (previous or {}).get("path"), mask_key(missing_area)])
        path = directory / f"{day}-{identity}.tif"
        prepared = _cached(root, path)
        if day in repairs and (not prepared or repairs[day]["clearPixels"] >= prepared["clearPixels"]):
            prepared = repairs[day]
        if not backfill and not prepared and frame and not regional_frame:
            prepared = _saved_average(root, averaged, frame, day, grid)
        if not prepared or (backfill and not prepared["cutoutChecked"]):
            prepared = _restore_native_day(root, path, grid, native, missing_area, frame, regional_frame, day,
                                           scenes, backfill, activity=activity, transfer=transfer, prior=previous,
                                           native_root=(native_archive or {}).get(day, (root,))[0])
        else:
            activity("Reusing a saved date", cached=True)
        if selection is not None and not prepared.get("purpose"):
            prepared.update(origin=origin(day), purpose=selection[day])
            write_record(path.with_suffix(".json"), prepared)
        if local_days is not None:
            local_days[day] = prepared
        totals["restoredPixels"] += prepared["restoredPixels"]
        if not prepared["cutoutChecked"]:
            totals["cutoutDaysPending"] += 1
            if backfill:
                counters["lastRetryDate"] = day
        if prepared["path"]:
            records.append(prepared)
        done = index
        label = ("Local date checked" if not backfill else
                 "Date checked" if prepared["cutoutChecked"] else "Original cutouts still need checking")
        activity(label, completed=True)
    return records, totals


def restore_monthly_cutouts(root, base, grid, first, through, progress):
    """Prepare original Sentinel-2 cutouts independently of the Landsat and HLS backfill."""
    root = Path(root)
    return _sentinel(root, base, grid, _cache_folder(root, base, grid), first, through, progress, True)


def _landsat_inventory(root, base, first, through, progress, backfill, blockers):
    by_scene, periods = {}, []
    for path in sorted((root / DIRECTORY / "landsat").glob("catalog-*.json")):
        saved = read_record(path)
        # Existing scene descriptions have unsigned original assets. The raw cache is boundary-specific.
        if saved.get("boundary") != base["boundary"]:
            continue
        periods.append((path.name[8:18], path.name[19:29]))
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
                if not any(low <= str(start) and str(end) <= high for low, high in periods):
                    by_scene.update((item["id"], item) for item in catalog(root, base, start, end))
            except _CLEAN_SOURCE_ERRORS as error:
                _check_storage(error)
                message = describe_download_failure(error, "Microsoft Planetary Computer")
                blocker = message or f"The Landsat catalogue for {year} was unavailable."
                if blocker not in blockers:
                    blockers.append(blocker)
            progress(**catalogue, done=index, detail=f"Through {year}")

    return by_scene.values()


def _landsat_records(root, base, grid, cache, first, through, progress, backfill, blockers, *,
                     deferred=None, requested=None, local_keys=None, completed=None, purposes=None,
                     failure_reasons=None):
    """Read historical observations and cached newer scenes before requesting supplements."""
    raw_folder = crop_folder(root, base)
    day_groups = defaultdict(list)
    if requested is None:
        for item in _landsat_inventory(root, base, first, through, progress, backfill, blockers):
            day_groups[item["date"], item["platform"]].append(item)
    else:
        day_groups.update(requested)

    def exists(item):
        return (raw_folder / (signature([LANDSAT_VERSION, item["id"], item["assets"]]) + ".npz")).is_file()

    def destination(day, family, scenes):
        identity = signature([[item["id"], item["assets"]] for item in scenes])
        return cache / family / f"{day}-{identity}.tif"

    ordered = []
    for key, entries in sorted(day_groups.items()):
        day, family = key
        scenes = sorted(entries, key=lambda item: item["id"])
        saved = _cached(root, destination(day, family, scenes))
        local = [item for item in scenes if exists(item)]
        if saved and completed is not None and saved.get("purpose") in ("coverage", "calibration"):
            completed[key] = saved["purpose"]
        if saved or len(local) == len(scenes):
            if local_keys is not None:
                local_keys.add(key)
        elif deferred is not None and (family in ("landsat-8", "landsat-9")
                                       or family == "landsat-7" and day >= str(START)):
            deferred[key] = scenes
            scenes = local
        elif not backfill:
            scenes = local
        if scenes:
            ordered.append((key, scenes))

    signer = PublicAssetSigner()
    # Retry callbacks run inside crop workers. Serialize them with the main
    # thread's progress reports, which update the same on-disk status file.
    progress_lock = Lock()

    def retry(scene, attempt, reason):
        with progress_lock:
            progress(stage="Retrying Landsat image", detail=f"{scene} · attempt {attempt} of 3 · {reason}")

    def prepare(pair):
        (day, family), scenes = pair
        path = destination(day, family, scenes)
        path.parent.mkdir(parents=True, exist_ok=True)
        if saved := _cached(root, path):
            return saved, {}
        arrays, ids, failures = [], [], {}
        for scene in scenes:
            try:
                crop = cropped_bands(scene, raw_folder, grid, signer, on_retry=retry)
            except DownloadFailed as error:
                failures[scene["id"]] = str(error).removeprefix(scene["id"] + " · ")
                continue
            # QA_PIXEL bit 7 is water for Collection 2 TM, ETM+ and OLI.
            ndvi = surface_ndvi(crop, grid["mask"] & ((crop[0] & 128) == 0))
            if valid(ndvi).any():
                arrays.append(ndvi)
                ids.append(scene["id"])
        if not arrays and failures:
            return {}, failures
        if failures:
            # Never certify an incomplete daily mosaic under the full scene
            # key, even if a run is stopped immediately after writing it.
            path = destination(day, family, [scene for scene in scenes if scene["id"] not in failures])
        values = median_clear(np.stack(arrays)) if len(arrays) > 1 else (
            arrays[0] if arrays else np.full(grid["mask"].shape, NODATA, dtype=np.float32))
        record = _write_observation(root, path, grid, values,
                                    {"date": day, "family": family, "platforms": [family], "sourceIds": ids,
                                     "restoredPixels": 0, "purpose": (purposes or {}).get((day, family))})
        return record, failures

    records, failures = [], []
    stage = "Checking selected Landsat originals" if requested is not None else "Preparing Landsat 5/7 and local crops"
    phase = {"stage": stage, "total": len(ordered),
             "progressUnit": "Landsat date and sensor groups prepared"}
    progress(**phase, done=0)
    # Cap threads to limit memory held by simultaneously cropped band arrays.
    with ThreadPoolExecutor(max_workers=3) as executor:
        # Limit outstanding crops when the disk budget is reached mid-year.
        for offset in range(0, len(ordered), 12):
            batch = ordered[offset:offset+12]
            for index, (record, errors) in enumerate(executor.map(prepare, batch), offset + 1):
                if record.get("path"):
                    records.append(record)
                failures.extend(errors)
                if failure_reasons is not None:
                    failure_reasons.update(errors)
                if index == 1 or index % 12 == 0 or index == len(ordered):
                    with progress_lock:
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


def _cached_hls(root, base, grid, first, through):
    directory = root / REPORTS / HLS_VERSION / signature(base["boundary"])
    dates = {}
    for path in sorted(directory.glob("*.json")):
        day = path.name[:10]
        if not str(first) <= day <= str(through):
            continue
        cached = read_hls_cache(root, path, grid)
        if not cached:
            continue
        row = _hls_record(day, cached)
        if row["path"] and (root / row["path"]).is_file():
            if day not in dates or row["clearPixels"] > dates[day]["clearPixels"]:
                dates[day] = row
    return dates


def _hls(root, base, grid, first, through, progress, backfill, blockers, *, prefer_mirror=False):
    if not backfill or through < HLS_FIRST:
        return list(_cached_hls(root, base, grid, first, through).values()), "saved"

    # The online catalogue supplies the exact current scene IDs. Resolve its
    # crops in prepare_observations once, without mixing stale daily variants.
    dates = {}
    earthdata = None if prefer_mirror and first >= MIRROR_START else earthdata_token()
    blockers.extend(monthly_backfill_blockers(first, through))
    start = max(first, HLS_FIRST if earthdata else MIRROR_START)
    if start <= through:
        try:
            for day, saved in prepare_observations(root, base, "hls", grid, start, through, progress, earthdata):
                row = _hls_record(str(day), saved)
                if row["path"]:
                    dates[str(day)] = row
        except _CLEAN_SOURCE_ERRORS as error:
            _check_storage(error)
            if isinstance(error, DownloadFailed):
                blockers.insert(0, str(error))
            else:
                blockers.append("The HLS catalogue or original quality-screened bands could not be read. Resume to retry.")
    return list(dates.values()), "NASA Earthdata" if earthdata else "public mirror"


def _sentinel_catalogue(root, base, first, through, targets, blockers, progress):
    """Reuse the screening index. Look up only missing metadata for sparse months."""
    scenes, periods, hints = {}, [], set()
    for path in sorted((root / SCREENING).glob("sentinel-*.json")):
        inventory = read_record(path)
        if inventory.get("boundary") == base["boundary"]:
            scenes.update(inventory.get("days", {}))
            periods.append((path.name[9:19], path.name[20:30]))
        elif inventory.get("boundary") and compatible_boundary(base, inventory):
            # Previous outlines provide useful dates, but may omit tiles.
            # Resolve the current footprint only for dates selected below.
            hints.update(inventory.get("days", {}))
            periods.append((path.name[9:19], path.name[20:30]))
    for month in sorted(targets):
        start = date.fromisoformat(month + "-01")
        if start < START or start < first or start > through:
            continue
        end = min(through, start.replace(day=monthrange(start.year, start.month)[1]))
        if any(low <= str(start) and str(end) <= high for low, high in periods):
            continue
        progress(stage="Checking the Sentinel-2 catalogue", detail=month)
        try:
            folder = root / CACHE / "catalogues" / signature(base["boundary"])
            path = folder / f"sentinel-{start}-{end}.json"
            saved = read_record(path)
            if "days" not in saved:
                saved = {"days": candidates(base["bounds"], start, end, ("ndvi",))}
                folder.mkdir(parents=True, exist_ok=True)
                write_record(path, saved)
            scenes.update(saved["days"])
        except _CLEAN_SOURCE_ERRORS as error:
            _check_storage(error)
            blockers.append(f"The Sentinel-2 catalogue for {month} was unavailable.")
    for day in hints:
        scenes.setdefault(day, None)
    return {day: rows for day, rows in scenes.items() if str(first) <= day <= str(through)}


def _preliminary(root, grid, first, through, records, former, progress):
    def read(record):
        with open_monthly_source(root, record) as dataset:
            if (dataset.RasterXSize, dataset.RasterYSize) != (grid["width"], grid["height"]):
                raise ValueError(f"{record['date']} {record['family']} is on a different study grid.")
            return dataset.GetRasterBand(1).ReadAsArray()

    return preliminary_months(first, through, records, grid["mask"], former, read, progress)


def _supplements(root, base, grid, cache, first, through, progress, blockers, hls, local, deferred, saved,
                 plan, completed, *, shared_calibration=False, failure_reasons=None):
    former = former_cutout_cells(root, base, grid)
    coverage, targets = _preliminary(root, grid, first, through, [*hls, *local], former, progress)
    scenes = _sentinel_catalogue(root, base, first, through, targets, blockers, progress)
    sentinel = {(day, "sentinel-2") for day in saved.keys() | scenes.keys()}
    # Calibration can request a few paired dates even without a screening index.
    sentinel.update((r["date"], "sentinel-2") for r in hls
                    if r["date"] >= str(START) and "sentinel-hls" in r["platforms"])
    modern = set(deferred)
    # A complete local capture should not use up a slot that could bring
    # genuinely new coverage. Retain all local overlap for calibration.
    expanded = former.any()
    recoverable = {key for key in sentinel if key[0] not in saved or (
        expanded and not saved[key[0]]["cutoutChecked"])}
    selection = choose_checks(recoverable | modern, local, hls, targets, completed)
    if shared_calibration:
        # Regional crops use the same validated sensor bridge as their neighbours.
        # Only spend new native-source requests on under-observed cells.
        selection = {key: reason for key, reason in selection.items() if reason != "calibration"}
    landsat = {key: deferred[key] for key in selection if key in deferred}
    selected = {day: reason for (day, family), reason in selection.items() if family == "sentinel-2"}
    plan.update(months=len(coverage), sparseMonths=len(targets),
                sentinelSelected=len(selected), sentinelSkipped=len(sentinel) - len(selected),
                landsatSelected=len(landsat), landsatSkipped=len(modern) - len(landsat),
                calibrationDates=sum(reason == "calibration" for reason in selection.values()))
    audit = {"plan": plan, "preliminaryMonths": coverage,
             "selectedChecks": [{"date": d, "family": f, "purpose": selection[d, f]} for d, f in sorted(selection)],
             "policy": {"minimumClearDays": MIN_CLEAR_DAYS, "missingFraction": MISSING_FRACTION,
                        "thinFraction": THIN_FRACTION, "extraDatesPerMonthPerFamily": EXTRA_DAYS_PER_MONTH,
                        "calibrationPairsPerSeasonPerFamily": 0 if shared_calibration else PAIRS_PER_SEASON}}
    (root / REPORTS).mkdir(parents=True, exist_ok=True)
    write_record(root / REPORTS / "monthly-download-plan.json", audit)
    progress(stage="Planning additional originals", workflowStep="supplements", plan=plan,
             detail=f"{len(selected)} Sentinel-2 and {len(landsat)} Landsat checks")
    extra, failed = [], []
    repairs = {"cutoutDaysPending": 0}
    if not blockers and landsat:
        extra, failed = _landsat_records(root, base, grid, cache, first, through, progress, True,
                                         blockers, requested=landsat, purposes=selection, failure_reasons=failure_reasons)
    if not blockers and selected:
        with SatelliteProgress(root, area=series_job_name("monthly")) as transfer:
            native, repairs = _sentinel(root, base, grid, cache, first, through, progress, True,
                                        transfer=transfer, selection=selected, targets=targets,
                                        prior=saved, inventory=scenes)
        extra.extend(native)
        if repairs["cutoutDaysPending"]:
            blockers.append(f"{repairs['cutoutDaysPending']:,} selected Sentinel-2 dates still need original imagery.")
    return extra, failed, repairs["cutoutDaysPending"], audit


def prepare_monthly_sources(root, base, grid, first, through, progress, *, backfill=True, regional=False,
                            native_archive=None):
    """Prepare HLS and historical observations before selecting modern network reads."""
    if through < first:
        raise ValueError("The monthly end date precedes the first observation date.")
    root = Path(root)
    cache = _cache_folder(root, base, grid)
    cache.mkdir(parents=True, exist_ok=True)
    blockers = []
    progress(stage="Checking the shared HLS archive", workflowStep="baseline")
    plan = {}

    def hls_progress(**fields):
        for key in ("hlsReused", "hlsPrepared"):
            if key in fields:
                plan[key] = fields[key]
        progress(**fields)

    hls, provider = _hls(root, base, grid, first, through, hls_progress, backfill, blockers,
                         prefer_mirror=regional)
    if blockers:
        # A failed HLS inventory must not trigger full-archive native fallback.
        return [], {"backfillRequested": backfill, "backfillComplete": False, "blockers": blockers,
                    "hlsProvider": provider, "sourceCounts": {"hls": len(hls)}}

    plan["hlsDates"] = len(hls)
    progress(stage="Preparing the historical record", plan=plan.copy())
    deferred, local_keys, saved, completed = {}, set(), {}, {}
    failure_reasons = {}
    landsat, failed_landsat = _landsat_records(root, base, grid, cache, first, through, progress, backfill,
                                               blockers, deferred=deferred, local_keys=local_keys, completed=completed,
                                               failure_reasons=failure_reasons)
    native, cutouts = _sentinel(root, base, grid, cache, first, through, progress, False,
                                local_days=saved, completed=completed, native_archive=native_archive)
    plan.update(historicalDates=sum(r["family"] in ("landsat-5", "landsat-7") and r["date"] < str(START)
                                    for r in landsat),
                localDates=len(native) + sum((row["date"], row["family"]) in local_keys for row in landsat))
    audit = {"plan": plan}
    local = [*native, *landsat]
    extra = []
    if backfill and not blockers:
        progress(stage="Preparing monthly coverage checks", workflowStep="coverage", plan=plan.copy())
        extra, failed, pending, audit = _supplements(
            root, base, grid, cache, first, through, progress, blockers, hls, local, deferred, saved, plan, completed,
            shared_calibration=regional, failure_reasons=failure_reasons)
        failed_landsat.extend(failed)
        # Intentional skips are not failed downloads. Only an attempted,
        # unsuccessful recovery should prevent publication.
        cutouts["cutoutDaysPending"] = pending

    by_key = {(row["date"], row["family"]): row for row in [*hls, *local, *extra]}
    records = [by_key[key] for key in sorted(by_key)]
    cutouts["restoredPixels"] = sum(row.get("restoredPixels", 0) for row in records)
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
        "downloadPlan": audit,
        "hlsProvider": provider,
        "failedLandsatScenes": failed_landsat,
        "landsatFailures": failure_reasons,
        "qualityNotes": [
            "Landsat and HLS mask water along with invalid or obstructed pixels.",
            "Native Sentinel-2 recovery uses original clear vegetation and bare-ground pixels.",
            "Saved native Sentinel-2 NDVI may retain water because its historical raster lacks per-pixel QA.",
            "Daily HLS has priority. Saved originals can cover empty cells on that day and never add a second vote.",
            "Plan counts refer to source checks, not network bytes or contributions to the final median.",
        ],
    }
