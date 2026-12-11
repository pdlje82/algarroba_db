"""Build dated, gap-filled NDVI from the approved area's saved observations."""

from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import shutil
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr
from PIL import Image, ImageColor

from alhama import GROUP_VEGETATION, frame, layer
from andarax_boundary import boundary_key, compatible_boundary
from archive import ArchiveWriter, preparation_lock, read_manifest
from geodata import (
    ANALYSIS_CRS, DISPLAY_CRS, NDVI, NODATA, encode_display_tiles, geometry_bounds, keep_values, lonlat_bounds,
    make_raster, ramp_legend, subset_grid, transform_geometry,
)
from ndvi_fill import COMMAND, FRESH_DAYS, LAYER, PREVIEW_ARCHIVE, PREVIEW_PREFIX, SEED_DAYS, observation_key, observations, signature
from ndvi_extras import with_extra_observations
from regional import STAC, candidates, coverage_score, grid_for, mosaic, normalized_difference
from satellite_import import START
from satellite_progress import SatelliteProgress, log_message

MAX_EXTRA_DATES = 8
SEED_TINT = (126, 176, 213)
STALE_TINT = (164, 161, 152)
SEED_TINT_LABEL = "#7eb0d5"
STALE_TINT_LABEL = "#a4a198"
METHOD = "last-clear-ndvi-v1"


def source_day(captured):
    return (date.fromisoformat(captured) - START).days


def source_date(number):
    return str(START + timedelta(days=int(number)))


def open_values(root, entry, grid):
    path = (root / entry["path"]).resolve()
    if not path.is_relative_to((root / "values").resolve()) or path.suffix != ".tif":
        raise ValueError(f"Invalid NDVI analysis path {entry['path']}.")
    west, _, _, north = grid["bounds"]
    source = gdal.Open(str(path))
    if ((source.RasterYSize, source.RasterXSize) != grid["mask"].shape
            or source.GetGeoTransform() != (west, 10, 0, north, 0, -10)
            or source.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)):
        raise ValueError(f"{path.name} does not match the approved 10 m NDVI grid.")
    return source


def read_values(root, entry, grid):
    with open_values(root, entry, grid) as source:
        return source.ReadAsArray()


def valid_pixels(pixels):
    return np.isfinite(pixels) & (pixels >= -1) & (pixels <= 1)


def copy_observation(values, dates, pixels, day, allowed):
    valid = allowed & valid_pixels(pixels)
    np.copyto(values, pixels, where=valid)
    dates[valid] = day
    return int(np.count_nonzero(valid))


def values_raster(grid, values, dates):
    return make_raster(grid["bounds"], np.stack((values, dates.astype(np.float32))),
                       names=["NDVI", "Source day"], units=["dimensionless", f"days since {START}"])


def fill_seed_from_catalogue(region, grid, values, dates, first, last, local_dates, used, progress):
    days = candidates(region["bounds"], first, last, ("ndvi",))
    anchor = (region["anchor"] - START).days
    order = sorted(days.keys() - local_dates, key=lambda day: (abs(source_day(day) - anchor), day))
    total = int(np.count_nonzero(grid["mask"]))
    errors = []
    for day in order:
        missing = grid["mask"] & (dates == NODATA)
        if not missing.any() or len(used) >= MAX_EXTRA_DATES:
            break
        subset, extra_grid = subset_grid(grid, missing)
        progress.stage(f"Checking {day} for clear pixels in the starting gaps", receiving=True)
        items = days[day]
        # Skip scenes that would fill less than 0.05% of the area and less than 5% of the remaining gaps.
        try:
            score = coverage_score(items, extra_grid, progress.bytes_received)
            if score < min(.05, .0005 * total / np.count_nonzero(missing)):
                continue
            progress.capture(day, 2 * len(items))
            progress.stage(f"Reading Sentinel-2 bands for starting gaps on {day}", receiving=True)
            bands, clear = mosaic(items, ("red", "nir"), extra_grid, progress)
        except (OSError, RuntimeError, ValueError) as error:
            message = str(error).splitlines()[0][:240]
            errors.append(f"{day} · {message}")
            log_message(f"Unable to use the supplemental date {day}. {message}")
            continue
        ndvi = normalized_difference(bands[1], bands[0], clear)
        filled = copy_observation(values[subset], dates[subset], ndvi, source_day(day), extra_grid["mask"])
        if filled:
            used.append({"date": day, "pixels": filled, "sourceIds": [item["id"] for item in items]})
            log_message(f"{day} supplies {filled:,} previously missing starting pixels.")
    return errors


def prepare_seed(writer, source, grid, region, progress, previous=None, *, download=True):
    first, last = region["anchor"] - timedelta(days=SEED_DAYS), region["anchor"] + timedelta(days=SEED_DAYS)
    first = max(first, START)
    local = [entry for entry in source if first <= date.fromisoformat(entry["captured"]) <= last]
    local_signature = signature(local)
    if region.get("boundaryRevision"):
        local_signature = sha256((local_signature + region["boundaryRevision"]).encode()).hexdigest()[:20]
    key = f"{METHOD}-{local_signature}"
    cached = writer.checkpoint("ndvi-seed", key)
    if cached and (writer.target.parent / cached["values"]["path"]).is_file():
        values, dates = read_values(writer.target.parent, cached["values"], grid)
        return values, dates.astype(np.int16), cached
    total = int(np.count_nonzero(grid["mask"]))
    saved_file = Path(previous["values"]["path"]) if previous else None
    if saved_file and saved_file.name.startswith(f"ndvi-seed-{local_signature}-") and (writer.target.parent / saved_file).is_file():
        values, dates = read_values(writer.target.parent, previous["values"], grid)
        dates = dates.astype(np.int16)
        supplemental = list(previous["extraDates"])
        local_pixels = previous["localPixels"]
    else:
        values = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
        dates = np.full(grid["mask"].shape, NODATA, dtype=np.int16)
        supplemental = []
        for entry in sorted(local, key=lambda item: (abs(date.fromisoformat(item["captured"]) - region["anchor"]), item["captured"])):
            ndvi = read_values(writer.target.parent, entry["values"], grid)
            copy_observation(values, dates, ndvi, source_day(entry["captured"]), grid["mask"] & (dates == NODATA))
        local_pixels = int(np.count_nonzero(dates != NODATA))
    warning = None
    if download and np.count_nonzero(dates != NODATA) < .995 * total:
        try:
            dates_already_used = {entry["captured"] for entry in local} | {entry["date"] for entry in supplemental}
            errors = fill_seed_from_catalogue(region, grid, values, dates, first, last,
                                              dates_already_used, supplemental, progress)
            if errors and np.count_nonzero(dates != NODATA) < .995 * total:
                warning = "; ".join(errors)
        except (OSError, RuntimeError, ValueError) as error:
            warning = str(error).splitlines()[0][:240]
            log_message(f"Starting coverage uses available clear pixels. A supplemental source failed. {warning}")
    seed = {"from": str(first), "through": str(last), "localPixels": local_pixels,
            "filledPixels": int(np.count_nonzero(dates != NODATA)), "areaPixels": total,
            "extraDates": supplemental, "warning": warning,
            "values": keep_values(writer.target, f"ndvi-seed-{local_signature}", values_raster(grid, values, dates))}
    if warning is None:
        writer.checkpoint("ndvi-seed", key, seed)
    log_message(f"Starting coverage {local_pixels / total:.1%} from saved maps, {seed['filledPixels'] / total:.1%} with supplements.")
    return values, dates, seed


def describe_pixels(dates, day, total):
    known = dates != NODATA
    same = int(np.count_nonzero(dates == day))
    seeded = int(np.count_nonzero(dates > day))
    old = int(np.count_nonzero(known & (dates < day - FRESH_DAYS)))
    count = int(np.count_nonzero(known))
    return {
        "observed": same, "carried": count - same - seeded - old, "seeded": seeded, "stale": old,
        "missing": total - count, "areaPixels": total,
        "earliest": source_date(dates[known].min()), "latest": source_date(dates[known].max()),
    }


def color_tiles(grid, values, dates, day):
    valid = dates != NODATA
    bins = np.zeros(values.shape, dtype=np.uint8)
    stops, colors = zip(*NDVI)
    anchors = np.linspace(1, 85, len(stops))
    rgb = np.array([ImageColor.getrgb(color) for color in colors])
    normal = np.stack([np.interp(np.arange(1, 86), anchors, component) for component in rgb.T], axis=1)
    palette = np.rint(np.vstack(((0, 0, 0), normal, normal * .65 + np.array(SEED_TINT) * .35,
                                normal * .28 + np.array(STALE_TINT) * .72))).astype(np.uint8).tobytes()
    bins[valid] = np.rint(np.interp(values[valid], stops, anchors)).astype(np.uint8)
    bins[dates > day] += 85
    bins[valid & (dates < day - FRESH_DAYS)] += 170
    source = make_raster(grid["bounds"], bins, nodata=0)

    def paint(extent, width, height):
        tile = gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{DISPLAY_CRS}", width=width, height=height,
                        outputBounds=extent, dstNodata=0, resampleAlg="near").ReadAsArray()
        image = Image.fromarray(tile, "P")
        image.putpalette(palette)
        image.info["transparency"] = 0
        return image

    return paint


def build_composite(root, target, *, preview=False):
    base = with_extra_observations(root, read_manifest(root / "andarax.sqlite"))
    source = observations(base)
    if not source:
        raise ValueError("Prepare original NDVI for Alpujarra–Andarax before filling gaps.")
    preview_path = root / PREVIEW_ARCHIVE
    if not preview and not target.is_file():
        if not preview_path.is_file() or not read_manifest(preview_path)["layers"][0]["frames"]:
            with preparation_lock(preview_path):
                build_composite(root, preview_path, preview=True)
    original = next(item for item in base["layers"] if item["id"] == "ndvi")
    cutline = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    region = {"utm": geometry_bounds(cutline), "cutline": cutline, "bounds": base["bounds"],
              "anchor": date.fromisoformat(source[0]["captured"])}
    if base.get("previousBoundaryKey"):
        region["boundaryRevision"] = boundary_key(base["boundary"])
    grid = grid_for(region, 10)
    fingerprint = signature(source)
    work = source[:4] if preview else source
    total = int(np.count_nonzero(grid["mask"]))
    prepared = []

    def manifest(seed=None):
        limit = prepared[-1]["captured"] if prepared else ""
        if len(prepared) == len(source):
            limit = base["end"]
        coverage = [[start, min(limit, end)] for start, end in original.get("coverage", []) if start <= limit]
        notes = (f"Same-day clear pixels replace earlier values. Blue tint marks later dates used to seed the starting map. "
                 f"Muted colours mark earlier values older than {FRESH_DAYS} days.")
        if preview:
            notes = "Preview from saved captures. Nearby scenes are checked for the full build. " + notes
        derived = layer(LAYER, "Greenness · Gap-filled NDVI", GROUP_VEGETATION, "satellite", prepared,
                        "Copernicus Sentinel-2 via Earth Search", STAC, resolution="10 m",
                        legend=ramp_legend(NDVI), note=notes, coverage=coverage)
        derived["gapFill"] = {"freshDays": FRESH_DAYS, "seedDays": SEED_DAYS, "seed": seed,
                              "seedColor": SEED_TINT_LABEL, "staleColor": STALE_TINT_LABEL}
        return {key: base[key] for key in ("title", "bounds", "boundary", "start", "end")} | {
            "base": LAYER, "defaultLayer": LAYER, "coverage": coverage, "revision": uuid4().hex[:16],
            "inputFingerprint": fingerprint, "inputCaptures": len(source), "layers": [derived], "preview": preview,
        }

    if not target.is_file():
        with ArchiveWriter(target, resume=True) as staged:
            staged.publish(manifest())
    previous = read_manifest(target)
    if not compatible_boundary(base, previous):
        raise ValueError("The gap-filled archive belongs to a different study boundary.")
    ready_count = len(previous["layers"][0]["frames"])
    progressive = not ready_count or (previous["boundary"] == base["boundary"] and previous["inputFingerprint"] == fingerprint)
    with ArchiveWriter(target, append=True) as writer, SatelliteProgress(root, area=COMMAND + ("-preview" if preview else "")) as progress:
        log_message(f"Preparing {len(work):,} gap-filled captures.")
        known_seed = previous["layers"][0].get("gapFill", {}).get("seed")
        values, dates, seed = prepare_seed(writer, source, grid, region, progress, previous=known_seed, download=not preview)
        chain = sha256(repr((METHOD, seed["values"]["path"])).encode())
        for index, entry in enumerate(work, 1):
            captured = entry["captured"]
            day = source_day(captured)
            ndvi = read_values(root, entry["values"], grid)
            copy_observation(values, dates, ndvi, day, grid["mask"])
            chain.update(repr(observation_key(entry)).encode())
            prefix = PREVIEW_PREFIX if preview else LAYER + "-"
            asset = f"{prefix}{captured}-{chain.hexdigest()[:16]}"
            saved = writer.asset(asset)
            if saved is None:
                if shutil.disk_usage(root).free < 2 * 1024**3:
                    raise ValueError("Disk space is low. Finished gap-filled maps are staged for resume.")
                quality = describe_pixels(dates, day, total)
                spec = frame(captured, captured, coverage=round(100 * (1 - quality["missing"] / total), 2),
                             selectionCoverage=entry.get("selectionCoverage", entry.get("coverage", 100)),
                             sourceUrl=entry.get("sourceUrl", STAC), gapQuality=quality,
                             values=keep_values(writer.target, asset, values_raster(grid, values, dates)))
                saved = encode_display_tiles(writer, asset, spec, region["bounds"], 14, color_tiles(grid, values, dates, day))
            prepared.append(saved)
            if index == 1 or index % 8 == 0:
                log_message(f"Gap-filled {index:,} of {len(work):,} captures through {captured}.")
                if progressive and index > ready_count:
                    writer.publish(manifest(seed), verify=False)
        writer.publish(manifest(seed))
        log_message(f"Published {len(prepared):,} gap-filled captures with per-pixel source dates.")
