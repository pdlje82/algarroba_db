"""Screen extra Sentinel-2 dates and retain their new clear observations."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import base64
from hashlib import sha256
import json
import os
import shutil
from uuid import uuid4
import zlib

import numpy as np
from osgeo import gdal, ogr

from alhama import GROUP_VEGETATION, frame, layer
from andarax_boundary import compatible_boundary
from archive import ArchiveWriter, read_manifest
from geodata import (
    ANALYSIS_CRS, MIN_ZOOM, NDVI, NODATA, display_tiles, geometry_bounds, keep_values, lonlat_bounds,
    make_raster, ramp_legend, raster_painter, subset_grid, transform_geometry,
)
from ndvi_composite import read_values, valid_pixels
from ndvi_extras import PREFIX, PROGRESS_NAME, REPORT_DIR
from ndvi_fill import observations
from regional import STAC, grid_for, normalized_difference, read_asset
from satellite_import import START, write_record, weeks
from satellite_inventory import inventory
from satellite_progress import log_message

WORKERS = min(14, os.cpu_count() or 4)
ALIGNMENT = "andarax-pixel-screen-v1"
CHECKPOINT = "sentinel-extra"


def area_grids(manifest):
    geometry = ogr.CreateGeometryFromJson(json.dumps(manifest["boundary"]))
    cutline = transform_geometry(geometry, 4326, ANALYSIS_CRS)
    region = {"utm": geometry_bounds(cutline), "cutline": cutline, "bounds": manifest["bounds"]}
    return region, grid_for(region, 10), grid_for(region, 30)


def window_groups(dates, through):
    ordered = iter(sorted(dates))
    day = next(ordered, None)
    result = {}
    for first, last in weeks(START, through):
        bounds = str(first), str(last)
        entries = {}
        while day is not None and day <= bounds[1]:
            if day >= bounds[0]:
                entries[day] = dates[day]
            day = next(ordered, None)
        if entries:
            result[bounds] = entries
    return result


def bounded_results(entries, function, workers=WORKERS):
    """Keep enough work in flight for tile reads without retaining hundreds of rasters."""
    entries = iter(entries)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = set()
        for entry in entries:
            pending.add(pool.submit(function, entry))
            if len(pending) >= workers:
                complete, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in complete:
                    yield future.result()
        while pending:
            complete, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in complete:
                yield future.result()


def configure_range_reads():
    gdal.SetConfigOption("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
    gdal.SetConfigOption("GDAL_HTTP_TIMEOUT", "30")
    gdal.SetConfigOption("GDAL_HTTP_CONNECTTIMEOUT", "8")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "1")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "2")
    gdal.SetConfigOption("CPL_VSIL_CURL_CACHE_SIZE", str(96 * 1024**2))


def read_quality(href, grid, *, landsat=False):
    source = gdal.Open("/vsicurl/" + href)
    dataset = gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=grid["bounds"],
                        width=grid["width"], height=grid["height"], dstNodata=0, resampleAlg="near",
                        outputType=gdal.GDT_UInt16 if landsat else gdal.GDT_Byte)
    return dataset.ReadAsArray()


def packed(mask):
    return np.packbits(mask, axis=None)


def unpacked(cells, shape):
    return np.unpackbits(cells, count=shape[0] * shape[1]).reshape(shape).view(np.bool_)


def encode_mask(mask):
    return base64.b64encode(zlib.compress(packed(mask), level=2)).decode()


def decode_mask(value, shape):
    packed_cells = np.frombuffer(zlib.decompress(base64.b64decode(value)), dtype=np.uint8)
    return unpacked(packed_cells, shape)


def remaining_gaps(covered, grid, landsat_grid):
    dataset = make_raster(grid["bounds"], covered.astype(np.uint8), nodata=0)
    clear = gdal.Warp("", dataset, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}",
                      outputBounds=landsat_grid["bounds"], width=landsat_grid["width"], height=landsat_grid["height"],
                      dstNodata=0, resampleAlg="near").ReadAsArray()
    return landsat_grid["mask"] & (clear == 0)


def clear_sentinel(items, grid):
    clear = np.zeros_like(grid["mask"])
    scenes = []
    for item in items:
        try:
            classes = read_quality(item["assets"]["scl"]["href"], grid)
        except RuntimeError:
            classes = read_asset(item, "scl", grid)
        mask = (classes >= 4) & (classes <= 6) & grid["mask"]
        if mask.any():
            clear |= mask
            scenes.append((item, packed(mask)))
    return packed(clear), scenes


def extract_new_ndvi(scenes, needed, grid):
    """Read spectral bands only on scene footprints that can supply wanted cells."""
    output = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
    sources = []
    for item, clear in scenes:
        mask = needed & (output == NODATA) & unpacked(clear, needed.shape)
        cropped = subset_grid(grid, mask)
        if cropped is None:
            continue
        subset, clip = cropped
        red = read_asset(item, "red", clip)
        nir = read_asset(item, "nir", clip)
        valid = clip["mask"] & (red != NODATA) & (nir != NODATA) & np.isfinite(red) & np.isfinite(nir)
        values = normalized_difference(nir, red, valid)
        observed = valid_pixels(values)
        if observed.any():
            np.copyto(output[subset], values, where=observed)
            sources.append(item)
    cells = np.flatnonzero(valid_pixels(output))
    return cells, output.ravel()[cells], sources


def primary(clears, grid, known):
    if known:
        return max(known, key=lambda day: (known[day]["coverage"], day))
    return max(clears, key=lambda day: (np.count_nonzero(unpacked(clears[day][0], grid["mask"].shape)), day))


def screen_window(root, grid, entry):
    window, dates, known, earlier = entry
    allowed = grid["mask"]
    covered = np.zeros_like(allowed)
    received = earlier.get("frames", [])
    for capture in [*known.values(), *received]:
        covered |= valid_pixels(read_values(root, capture["values"], grid))

    clears, failures = {}, {}
    for day, items in dates.items():
        if day in known or any(frame["captured"] == day for frame in received):
            continue
        try:
            clears[day] = clear_sentinel(items, grid)
        except (OSError, RuntimeError, ValueError) as error:
            failures[day] = str(error).splitlines()[0][:230]

    known_in_window = {day: capture for day, capture in known.items() if day in dates}
    if failures and not known_in_window and not earlier.get("reference"):
        # A failed mask could change the main capture choice.
        return window, None, covered, received, [], {}, failures
    reference = earlier.get("reference") or primary(clears, grid, known_in_window)
    if not known and reference in clears:
        estimate = unpacked(clears[reference][0], allowed.shape)
        if np.count_nonzero(estimate) >= .5 * np.count_nonzero(allowed):
            covered |= estimate
    failed_reference = failures.pop(reference, None)
    if failed_reference and not known:
        return window, reference, covered, received, [], {}, {reference: failed_reference, **failures}
    outcomes = {frame["captured"]: "imported" for frame in received}
    outcomes.update((day, "already saved") for day in known if day != reference and day in dates)
    selected = []
    queue = sorted((day for day in clears if day != reference),
                   key=lambda day: (-np.count_nonzero(unpacked(clears[day][0], allowed.shape) & ~covered), day))
    for day in queue:
        mask, scenes = clears[day]
        needed = unpacked(mask, allowed.shape) & ~covered
        if not needed.any():
            outcomes[day] = "no new clear pixels"
            continue
        try:
            cells, values, sources = extract_new_ndvi(scenes, needed, grid)
            if len(cells):
                covered.ravel()[cells] = True
                selected.append((day, sources, cells, values))
                outcomes[day] = "imported"
            else:
                outcomes[day] = "no valid NDVI in gaps"
        except (OSError, RuntimeError, ValueError) as error:
            failures[day] = str(error).splitlines()[0][:230]
    return window, reference, covered, received, selected, outcomes, failures


def prepare_observation(target, grid, reference, entry):
    day, items, cells, values = entry
    digest = sha256(cells.tobytes() + values.tobytes()).hexdigest()[:16]
    asset = f"{PREFIX}{day}-{digest}"
    output = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
    output.ravel()[cells] = values
    fraction = round(100 * len(cells) / np.count_nonzero(grid["mask"]), 2)
    sources = [item["id"] for item in items]
    metadata = frame(day, day, asset=asset, minZoom=MIN_ZOOM, maxZoom=14, coverage=fraction, selectionCoverage=fraction,
                     supplemental=True, pixelsAdded=len(cells), referenceCapture=reference,
                     sourceIds=sources, acquisitionTimestamps=[item["properties"]["datetime"] for item in items],
                     sourceUrl=f"https://earth-search.aws.element84.com/v1/collections/{items[0]['collection']}/items/{sources[0]}")
    raster = make_raster(grid["bounds"], output, names=["NDVI"], units=["dimensionless"])
    _, clip = subset_grid(grid, valid_pixels(output))
    metadata["values"] = keep_values(target, asset, raster)
    tiles = list(display_tiles(lonlat_bounds(clip["bounds"]), metadata["maxZoom"], raster_painter(raster, NDVI)))
    return metadata, tiles


def prepare_window(root, target, grid, landsat_grid, entry):
    key, reference, covered, accepted, selected, outcomes, failures = screen_window(root, grid, entry)
    if shutil.disk_usage(root).free < 2 * 1024**3:
        raise ValueError("Disk space is low. The finished supplemental captures are saved for resume.")
    assets = [prepare_observation(target, grid, reference, entry) for entry in selected]
    gaps = encode_mask(remaining_gaps(covered, grid, landsat_grid)) if not failures else None
    return key, reference, accepted, assets, outcomes, failures, gaps


def make_manifest(base, through, frames):
    spec = layer("ndvi", "Greenness · NDVI", GROUP_VEGETATION, "satellite",
                 sorted(frames.values(), key=lambda item: item["captured"]),
                 "Copernicus Sentinel-2 via Earth Search", STAC, resolution="10 m",
                 legend=ramp_legend(NDVI), note="Clear pixels from additional captures within twice-weekly windows.")
    return {key: base[key] for key in ("title", "bounds", "boundary", "start")} | {
        "base": "ndvi", "end": str(through), "coverage": [], "revision": uuid4().hex[:16], "layers": [spec],
    }


def build_extra_ndvi(root, target, through):
    base = read_manifest(root / "andarax.sqlite")
    if through < START:
        raise ValueError(f"Choose an end date on or after {START}.")
    _, grid, landsat_grid = area_grids(base)
    catalogue = inventory(root, base, through)
    windows = window_groups(catalogue, through)
    extra = {window: days for window, days in windows.items() if len(days) > 1}
    total = sum(len(days) - 1 for days in extra.values())
    directory = root / REPORT_DIR
    progress_path = directory / PROGRESS_NAME
    current = {"phase": "sentinel", "total": total, "examined": 0, "imported": 0, "retry": 0,
               "through": str(through)}
    log_message(f"{len(catalogue):,} Sentinel-2 dates in {len(windows):,} windows. Screening {total:,} additional dates.")
    configure_range_reads()

    if not target.is_file():
        with ArchiveWriter(target, resume=True) as staged:
            staged.publish(make_manifest(base, through, {}))
    previous = read_manifest(target)
    if not compatible_boundary(base, previous):
        raise ValueError("The supplemental archive has a different study boundary.")
    frames = {f["captured"]: f for f in previous["layers"][0]["frames"]}
    current["imported"] = len(frames)
    saved_by_day = {f["captured"]: f for f in observations(base)}
    known = window_groups(saved_by_day, through)

    def account(state):
        current["examined"] += len(state.get("outcomes", {}))
        current["retry"] += state.get("retry", 0)
        current["imported"] = len(frames)

    with ArchiveWriter(target, append=True) as writer:
        jobs = []
        for key, days in extra.items():
            state = writer.checkpoint(CHECKPOINT, "/".join(key)) or {}
            if state.get("complete"):
                account(state)
            else:
                jobs.append((key, days, known.get(key, {}), state))
        jobs.sort(key=lambda job: (not bool(job[2]), job[0]))
        write_record(progress_path, current)
        prepare = lambda entry: prepare_window(root, target, grid, landsat_grid, entry)
        for index, result in enumerate(bounded_results(jobs, prepare), 1):
            key, reference, accepted, assets, outcomes, failures, gaps = result
            for metadata, tiles in assets:
                asset = metadata["asset"]
                saved = writer.asset(asset)
                if saved is None:
                    with writer.write_asset(asset, metadata) as add:
                        add(tiles)
                accepted.append(saved or metadata)
            frames.update((frame["captured"], frame) for frame in accepted)
            state = {
                "reference": reference, "frames": accepted, "outcomes": outcomes, "issues": failures,
                "complete": not failures, "retry": max(0, len(extra[key]) - 1 - len(outcomes)),
                "method": ALIGNMENT, "estimatedReference": not bool(known.get(key)),
            }
            if gaps is not None:
                state["remaining30"] = gaps
            writer.checkpoint(CHECKPOINT, "/".join(key), state)
            account(state)
            if assets or index % 8 == 0:
                writer.publish(make_manifest(base, through, frames), verify=False)
                write_record(progress_path, current)
                log_message(f"{current['examined']:,}/{total:,} extra dates reviewed. {len(frames):,} additional captures saved.")
            if failures:
                log_message(f"{key[0]} to {key[1]} has dates to retry. {next(iter(failures.values()))}")
        writer.publish(make_manifest(base, through, frames))
        current["phase"] = "landsat"
        write_record(progress_path, current)
        from landsat_gap_screen import assess_landsat
        assess_landsat(root, through, base, writer, windows, known, grid, landsat_grid, current)
        remaining = current["retry"] + current["landsatRetry"] + current["landsatPending"]
        current["phase"] = "needs-retry" if remaining else "complete"
        write_record(progress_path, current)
    log_message(f"Supplemental survey published {len(frames):,} captures from {total:,} candidate dates.")
