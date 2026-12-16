
"""Build a versioned monthly NDVI archive from restored clear observations."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import shutil
import tempfile
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from alhama import GROUP_VEGETATION, frame, layer
from archive import ArchiveWriter, read_manifest
from geodata import ANALYSIS_CRS, NDVI, NODATA, cutline_mask, geometry_bounds, keep_values, make_raster, pack_raster, ramp_legend, transform_geometry
from ndvi_monthly_calibration import apply_calibration, calibrate_sources
from ndvi_monthly_plan import daily_inputs
from ndvi_monthly_model import MonthlyObserved, month_bounds, monthly_composite, reconstruct_monthly, validate_monthly
from ndvi_monthly_sources import (
    former_cutout_cells, monthly_backfill_blockers, open_monthly_source, prepare_monthly_sources, restore_monthly_cutouts,
)
from ndvi_observations import HLS_URL, signature
from ndvi_reconstruction import median_clear
from ndvi_regular import sample_elevation
from ndvi_series import MONTHLY_LAYER, MONTHLY_START, REPORTS, TITLES, report_name
from regional import grid_for
from satellite_import import write_record
from satellite_progress import log_message
from wildfire_data import wildfire_payload


METHOD = "monthly-ndvi-hls-first-v2"
MAX_ZOOM = 12
FAMILIES = ("landsat-5", "landsat-7", "landsat-8", "landsat-9", "sentinel-2", "hls")
SOURCE_BITS = {family: 1 << index for index, family in enumerate(FAMILIES)}
UNCALIBRATED = 1 << len(FAMILIES)
OBSERVED_FIELDS = ("values", "first_day", "last_day", "count", "sources")
RESULT_FIELDS = (*OBSERVED_FIELDS, "evidence", "error", "seasonal_difference")
BANDS = ["Monthly NDVI", "Evidence class", "First supporting day", "Last supporting day",
         "Clear observation dates in the month", "Source flags", "Estimated mean absolute error", "Seasonal difference"]
UNITS = ["NDVI", "class", f"days since {MONTHLY_START}", f"days since {MONTHLY_START}",
         "dates", "bitmask", "NDVI", "NDVI"]
EVIDENCE = {0: "Unsupported", 1: "Observed", 2: "Linear estimate", 3: "Seasonal estimate"}
DIFFERENCE = [(-0.4, "#812f42"), (-0.2, "#b55b62"), (-0.08, "#df9984"), (0.0, "#eee8d7"),
              (0.08, "#94b2a1"), (0.2, "#578f76"), (0.4, "#234f48")]
EVIDENCE_PALETTE = [(0.0, "#6a7077"), (1.0, "#569e76"), (2.0, "#e4bd70"), (3.0, "#9681bf")]


def complete_through(through):
    return through if through.day == monthrange(through.year, through.month)[1] else through.replace(day=1) - timedelta(days=1)


def source_is_valid(values):
    return np.isfinite(values) & (values >= -1) & (values <= 1)


def read_source(root, record, grid, indices):
    with open_monthly_source(root, record) as dataset:
        if (dataset.RasterXSize, dataset.RasterYSize) != (grid["width"], grid["height"]):
            raise ValueError(f"{record['date']} {record['family']} is on a different study grid.")
        values = dataset.GetRasterBand(1).ReadAsArray().ravel()[indices].astype(np.float32)
    return np.where(source_is_valid(values), values, np.nan)


def median(values):
    return median_clear(np.stack(values)) if len(values) > 1 else values[0]


def merge_day(records, read, transforms, reference):
    """Deduplicate variants of a physical day before giving it one monthly vote."""
    accepted, grouped = daily_inputs(records)
    calibrated, fallback = [], []
    for family, members in grouped.items():
        values = median([read(record) for record in members])
        coefficients = transforms.get(family)
        connected = coefficients is not None or family == reference
        if coefficients is not None:
            values = apply_calibration(values, coefficients)
        flags = SOURCE_BITS[family] | (0 if connected else UNCALIBRATED)
        (calibrated if connected else fallback).append((values, flags))
    size = (calibrated or fallback)[0][0].shape if calibrated or fallback else None
    hls_values = median([read(record) for record in accepted]) if accepted else None
    if hls_values is not None:
        size = hls_values.shape
    combined = np.full(size, np.nan, np.float32)
    flags = np.zeros(size, np.uint16)
    if hls_values is not None:
        valid = source_is_valid(hls_values)
        combined[valid] = hls_values[valid]
        flags[valid] = SOURCE_BITS["hls"]
    for candidates in (calibrated, fallback):
        if not candidates:
            continue
        missing = flags == 0
        values = median([pixels for pixels, _ in candidates])
        combined[missing] = values[missing]
        for pixels, bit in candidates:
            flags[missing & source_is_valid(pixels)] |= bit
    return combined, flags


def sample_positions(grid, width=80, height=42):
    rows = np.linspace(0, grid["height"] - 1, min(height, grid["height"]), dtype=int)
    cols = np.linspace(0, grid["width"] - 1, min(width, grid["width"]), dtype=int)
    return (rows[:, None] * grid["width"] + cols).ravel()


def wildfire_days(root, base, grid, indices, *, catalog=None):
    payload = wildfire_payload(root, base) if catalog is None else catalog
    incidents, checkpoints = [], []
    for item in payload["features"]:
        properties = item["properties"]
        start = properties.get("start")
        if not start or item["geometry"]["type"] not in ("Polygon", "MultiPolygon"):
            continue
        shape = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
        projected = transform_geometry(shape, 4326, ANALYSIS_CRS)
        footprint = cutline_mask(projected, grid["bounds"], grid["width"], grid["height"]).ravel()[indices]
        if footprint.any():
            day = (date.fromisoformat(start) - MONTHLY_START).days
            incidents.append(np.where(footprint, day, NODATA).astype(np.int16))
            checkpoints.append({"id": item["id"], "name": properties.get("name"), "start": start})
    return (np.stack(incidents) if incidents else None), checkpoints


def new_store(folder, name, fields, periods, pixels):
    return np.memmap(Path(folder) / f"{name}.bin", mode="w+", dtype=np.float32, shape=(len(fields), periods, pixels))


def withhold_unchecked_cutouts(result, unchecked):
    rejected = (result.evidence >= 2) & unchecked
    if not rejected.any():
        return
    for name in ("values", "first_day", "last_day", "error", "seasonal_difference"):
        getattr(result, name)[rejected] = NODATA
    for name in ("count", "sources", "evidence"):
        getattr(result, name)[rejected] = 0


def assemble_observations(root, grid, indices, samples, records, windows, transforms, reference, store, progress):
    dated = defaultdict(list)
    for record in records:
        dated[date.fromisoformat(record["date"])].append(record)
    by_month = defaultdict(list)
    for day, members in sorted(dated.items()):
        by_month[day.replace(day=1)].append((day, members))
    sampled_dates, sampled_values, source_months = [], [], []
    phase = {"stage": "Compositing restored observations", "total": len(windows), "progressUnit": "months composited"}
    progress(**phase, done=0)
    for index, (first, last, _) in enumerate(windows):
        observed_days, values, contributors = [], [], []
        scene_ids = set()
        for day, members in by_month[first]:
            if day > last:
                continue
            pixels, flags = merge_day(members, lambda item: read_source(root, item, grid, indices), transforms, reference)
            observed_days.append(day)
            values.append(pixels)
            contributors.append(flags)
            scene_ids.update(identity for item in members for identity in item.get("sourceIds", ()))
        if values:
            pixels, flags = np.stack(values), np.stack(contributors)
            linked = np.isfinite(pixels) & ((flags & UNCALIBRATED) == 0)
            prefer_linked = linked.any(axis=0)
            omit = prefer_linked & ((flags & UNCALIBRATED) != 0)
            pixels[omit], flags[omit] = np.nan, 0
            observed = monthly_composite(observed_days, pixels, flags)
            for column, field in enumerate(OBSERVED_FIELDS):
                store[column, index] = getattr(observed, field)
            sampled_dates.extend(observed_days)
            sampled_values.extend(np.where((flags[:, samples] & UNCALIBRATED) == 0, pixels[:, samples], np.nan))
        else:
            store[:3, index] = NODATA
            store[3:, index] = 0
        source_months.append({"month": first.isoformat(), "clearDates": [str(day) for day, pixels in zip(observed_days, values)
                              if source_is_valid(pixels).any()], "acquisitions": sorted(scene_ids)})
        if index % 8 == 0 or index + 1 == len(windows):
            progress(**phase, done=index + 1, detail=str(first))
    return source_months, sampled_dates, np.asarray(sampled_values, dtype=np.float32).reshape(len(sampled_dates), len(samples))


def render_raster(grid, indices, values, *, names=None, units=None):
    if values.ndim == 1:
        image = np.full(grid["mask"].shape, NODATA, np.float32)
        image.ravel()[indices] = values
    else:
        image = np.full((len(values), *grid["mask"].shape), NODATA, np.float32)
        image.reshape(len(values), -1)[:, indices] = values
    return make_raster(grid["bounds"], image, names=names, units=units)


def encode_variant(writer, asset, grid, indices, image, base, palette, count, blank_id):
    if not count:
        if writer.asset(blank_id) is None:
            with writer.write_asset(blank_id, {"asset": blank_id}, allow_empty=True):
                pass
        return blank_id
    dataset = render_raster(grid, indices, image)
    pack_raster(writer, asset, dataset, {}, base["bounds"], MAX_ZOOM, palette=palette, retain=False)
    return asset


def render_months(writer, grid, indices, windows, reconstructed, base, key, source_months, progress):
    frames, quality_rows = [], []
    total = len(indices)
    phase = {"stage": "Rendering monthly maps", "workflowStep": "render", "total": len(windows), "progressUnit": "monthly maps rendered"}
    progress(**phase, done=0)
    for index, (first, last, center) in enumerate(windows):
        item = {field: reconstructed[column, index] for column, field in enumerate(RESULT_FIELDS)}
        status = item["evidence"]
        observed = int(np.count_nonzero(status == 1))
        estimated = int(np.count_nonzero(status >= 2))
        uncalibrated = int(np.count_nonzero(item["sources"].astype(np.uint16) & UNCALIBRATED))
        quality = {"observed": observed, "estimated": estimated, "missing": total - observed - estimated,
                   "areaPixels": total, "uncalibrated": uncalibrated}
        seasonal_count = int(np.count_nonzero(item["seasonal_difference"] != NODATA))
        percentage = lambda occupied: round(100 * occupied / total, 2)
        imagery = np.stack([item[field] for field in ("values", "evidence", "first_day", "last_day",
                                                      "count", "sources", "error", "seasonal_difference")])
        digest = sha256(key.encode())
        digest.update(memoryview(imagery).cast("B"))
        asset = f"{MONTHLY_LAYER}-{first}-{digest.hexdigest()[:16]}"
        blank_asset = f"{MONTHLY_LAYER}-transparent-{key}"
        spec = writer.asset(asset)
        if spec is None:
            dataset = render_raster(grid, indices, imagery, names=BANDS, units=UNITS)
            dataset.SetMetadata({"METHOD": METHOD, "PERIOD_START": str(first), "PERIOD_END": str(last),
                                 "OBSERVATION_MODE": "One vote per physical date",
                                 "EVIDENCE_CODES": json.dumps(EVIDENCE),
                                 "SOURCE_FLAGS": json.dumps(SOURCE_BITS | {"uncalibrated": UNCALIBRATED})})
            if observed + estimated:
                spec = pack_raster(writer, asset, dataset, {}, base["bounds"], MAX_ZOOM, palette=NDVI)
            else:
                spec = frame(asset=asset, minZoom=7, maxZoom=MAX_ZOOM, values=keep_values(writer.target, asset, dataset))
                with writer.write_asset(asset, spec, allow_empty=True):
                    pass
        variants = {
            "difference": {"asset": encode_variant(writer, asset + "-difference", grid, indices,
                            item["seasonal_difference"], base, DIFFERENCE, seasonal_count, blank_asset),
                           "coverage": percentage(seasonal_count)},
            "observed": {"asset": encode_variant(writer, asset + "-observed", grid, indices,
                         np.where(status == 1, item["values"], NODATA), base, NDVI, observed, blank_asset),
                         "coverage": percentage(observed)},
            "evidence": {"asset": encode_variant(writer, asset + "-evidence", grid, indices,
                         status, base, EVIDENCE_PALETTE, total, blank_asset), "coverage": percentage(observed + estimated)},
        }
        frames.append({**spec, **frame(str(center), periodStart=str(first), periodEnd=str(last), interval="month",
                                      coverage=percentage(observed + estimated), ndviQuality=quality, monthlyViews=variants,
                                      sourceDates=source_months[index]["clearDates"])})
        quality_rows.append({**source_months[index], **quality, "seasonalReferencePixels": seasonal_count})
        if index % 6 == 0 or index + 1 == len(windows):
            progress(**phase, done=index + 1, detail=str(first))
            log_message(f"Rendered {index + 1:,} of {len(windows):,} monthly maps through {last}.")
    return frames, quality_rows


def build_from_sources(root, target, base, grid, windows, records, source_report, work, progress,
                       *, sensor_profile=None, fire_catalog=None):
    mask = grid["mask"].ravel()
    indices = np.flatnonzero(mask)
    if not len(indices):
        raise ValueError("The study area has no 30 m grid cells.")
    sample_grid = sample_positions(grid)
    samples = np.searchsorted(indices, sample_grid[mask[sample_grid]])
    if not len(samples):
        samples = np.arange(min(64, len(indices)))
    coarse = indices[samples]
    progress(stage="Checking the sensor transitions", workflowStep="validation")
    if sensor_profile is None:
        transforms, sensor_report = calibrate_sources(records, lambda record: read_source(root, record, grid, coarse), progress)
    else:
        # Regional extensions share the published calibration, even for small
        # polygons with too few matchups to fit a stable sensor bridge.
        sensor_report = sensor_profile
        transforms = {k: v["coefficients"] for k, v in sensor_profile["sourceTransforms"].items()}
    reference = sensor_report.get("reference")
    incidents, fire_checks = wildfire_days(root, base, grid, indices, catalog=fire_catalog)
    unchecked = (former_cutout_cells(root, base, grid).ravel()[indices]
                 if source_report.get("cutouts", {}).get("cutoutDaysPending") else np.zeros(len(indices), dtype=bool))
    observed = new_store(work, "observed", OBSERVED_FIELDS, len(windows), len(indices))
    result = new_store(work, "reconstructed", RESULT_FIELDS, len(windows), len(indices))
    try:
        by_month, days, daily = assemble_observations(root, grid, indices, samples, records, windows,
                                                     transforms, reference, observed, progress)
        fire_samples = incidents[:, samples] if incidents is not None else None
        progress(stage="Validating estimates on withheld months")
        sample_observed = MonthlyObserved(**{name: observed[index][:, samples] for index, name in enumerate(OBSERVED_FIELDS)})
        terrain = sample_elevation(root, base, grid, grid["width"], grid["height"])
        calibration, model_report = validate_monthly(windows, sample_observed, fire_days=fire_samples,
                                                    elevation=terrain[coarse] if terrain is not None else None,
                                                    daily_holdouts=(days, daily), uncalibrated_flag=UNCALIBRATED)
        if source_report.get("backfillComplete"):
            historical = {item["family"] for item in records
                          if item["date"] < "2017" and item["family"] in ("landsat-5", "landsat-7")}
            unlinked = sorted(historical - transforms.keys())
            if unlinked or reference != "hls" or (not calibration and sensor_profile is None):
                write_record(root / REPORTS / "monthly-validation-audit.json", {
                    "sourceRevision": base["revision"], "sensorCalibration": sensor_report,
                    "gapValidation": model_report, "unlinkedHistoricalFamilies": unlinked,
                })
                raise ValueError("The monthly release did not pass the sensor continuity and gap validation checks. "
                                 "See monthly-validation-audit.json in the map data directory.")
        block = 16384
        phase = {"stage": "Filling supported gaps", "total": len(indices), "progressUnit": "grid cells processed"}
        progress(**phase, done=0)
        for start in range(0, len(indices), block):
            stop = min(start + block, len(indices))
            inputs = MonthlyObserved(**{field: observed[index, :, start:stop] for index, field in enumerate(OBSERVED_FIELDS)})
            estimates = reconstruct_monthly(windows, inputs, np.ones(stop - start, dtype=bool), calibration,
                                            fire_days=incidents[:, start:stop] if incidents is not None else None,
                                            uncalibrated_flag=UNCALIBRATED)
            withhold_unchecked_cutouts(estimates, unchecked[start:stop])
            for column, field in enumerate(RESULT_FIELDS):
                result[column, :, start:stop] = getattr(estimates, field)
            if start % (block * 8) == 0 or stop == len(indices):
                progress(**phase, done=stop)
        key = signature([METHOD, base["boundary"], grid["bounds"]])
        revision = uuid4().hex[:16]
        note = ("Monthly median of clear dates on the approved 30 m grid. Daily NASA HLS and Landsat 5/7 "
                "are supplemented by saved observations and selected originals for gaps and calibration. "
                "Only supported gaps use an estimate. Seasonal differences use the same calendar month in 2017–2025.")
        with ArchiveWriter(target, append=target.is_file(), resume=not target.is_file()) as writer:
            frames, months = render_months(writer, grid, indices, windows, result, base, key, by_month, progress)
            layer_entry = layer(MONTHLY_LAYER, TITLES["monthly"], GROUP_VEGETATION, "satellite", frames,
                                "USGS Landsat, Copernicus Sentinel-2 and NASA HLS", HLS_URL,
                                resolution="30 m", legend=ramp_legend(NDVI), note=note,
                                ndviSeries={"cadence": "monthly", "report": report_name("monthly", revision),
                                            "hlsProvider": source_report.get("hlsProvider"),
                                            "views": {"difference": {"legend": ramp_legend(DIFFERENCE)},
                                                      "evidence": {"legend": [
                                                          {"text": name, "color": color}
                                                          for name, (_, color) in zip(EVIDENCE.values(), EVIDENCE_PALETTE)]}}})
            first, last = str(windows[0][0]), str(windows[-1][1])
            report = {"method": METHOD, "grid": {"crs": ANALYSIS_CRS, "resolution": 30, "cells": len(indices)},
                      "start": first, "through": last, "inputRevision": base["revision"],
                      "sources": source_report, "sensorCalibration": sensor_report,
                      "gapValidation": model_report, "fireBreaks": fire_checks, "months": months,
                      "cutoutCellsWithEstimatesWithheld": int(unchecked.sum()),
                      "evidenceCodes": EVIDENCE, "sourceFlags": SOURCE_BITS | {"uncalibrated": UNCALIBRATED},
                      "seasonalReference": {"from": 2017, "through": 2025, "minimumObservedYears": 5}}
            write_record(root / REPORTS / report_name("monthly", revision), report)
            writer.publish({key: base[key] for key in ("title", "bounds", "boundary")} | {
                **({"regionalKey": base["revision"], "sensorProfile": signature(sensor_profile["sourceTransforms"]),
                    "nativeSignature": source_report.get("nativeSignature"),
                    "fireRevision": fire_catalog.get("revision") if fire_catalog else None,
                    "hasValidatedEstimates": bool(calibration)} if sensor_profile is not None else {}),
                "start": first, "end": last, "revision": revision, "layers": [layer_entry], "base": MONTHLY_LAYER,
                "preparedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "defaultLayer": MONTHLY_LAYER, "coverage": [[first, last]], "monthlyRelease": bool(source_report.get("backfillComplete")),
            })
        return frames, revision, report
    finally:
        observed._mmap.close()
        result._mmap.close()


def approved_grid(base):
    boundary = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    return grid_for({"utm": geometry_bounds(boundary), "cutline": boundary}, 30)


def restore_cutouts(root, through, *, start=None):
    """Run only the spatial recovery stage, independently of HLS availability."""
    first = start or MONTHLY_START
    if through < first:
        raise ValueError("The end date must follow the first date for source recovery.")
    base = read_manifest(root / "andarax.sqlite")
    grid = approved_grid(base)
    directory = root / REPORTS
    directory.mkdir(parents=True, exist_ok=True)

    def progress(**fields):
        write_record(directory / "monthly-cutouts-progress.json", {
            "state": "running", "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields,
        })

    records, cutouts = restore_monthly_cutouts(root, base, grid, first, through, progress)
    audit = {"state": "pending" if cutouts["cutoutDaysPending"] else "complete",
             "start": str(first), "through": str(through), "boundaryRevision": base["revision"],
             "originalDates": len(records), **cutouts}
    write_record(directory / "monthly-cutouts-audit.json", audit)
    write_record(directory / "monthly-cutouts-progress.json",
                 {**audit, "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    log_message(f"Restored {cutouts['restoredPixels']:,} dated 30 m cells. "
                f"{cutouts['cutoutDaysPending']:,} dates need their original imagery checked.")
    if cutouts["cutoutDaysPending"]:
        raise ValueError("Some original Sentinel-2 scenes remain unavailable. Resume the cutout recovery to retry them.")


def build_monthly(root, target, through, *, start=None, backfill=True):
    base = read_manifest(root / "andarax.sqlite")
    first = start or MONTHLY_START
    if first.day != 1 or first < MONTHLY_START or (backfill and first != MONTHLY_START):
        raise ValueError("The published monthly NDVI series starts in January 2008. Use a first-of-month date for a local pilot.")
    last = complete_through(through)
    if last < first:
        raise ValueError("Select at least one completed calendar month.")
    if target.is_file() and str(last) < read_manifest(target)["end"]:
        raise ValueError("The requested month would shorten the existing series.")
    windows = list(month_bounds(first, last))
    directory = root / REPORTS
    directory.mkdir(parents=True, exist_ok=True)
    tag = "monthly" if backfill else "monthly-pilot"
    status = {"source": "monthly", "start": str(first), "through": str(last), "state": "running",
              "workflowStep": "baseline"}

    def progress(**fields):
        status.update({"done": 0, "total": 0, "detail": None, "progressUnit": None, "activity": None,
                       "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields})
        write_record(directory / f"{tag}-progress.json", status)

    try:
        progress(stage="Checking the approved study outline")
        grid = approved_grid(base)
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError("Disk space is low. Free space in the map data directory before preparing the monthly series.")
        preflight = monthly_backfill_blockers(first, last) if backfill else []
        if preflight:
            detail = " ".join(preflight)
            progress(state="blocked", stage="Waiting for original satellite data", detail=detail)
            raise ValueError(detail)
        records, source_report = prepare_monthly_sources(root, base, grid, first, last, progress, backfill=backfill)
        write_record(directory / f"{tag}-source-audit.json", source_report)
        if backfill and not source_report.get("backfillComplete"):
            blockers = source_report.get("blockers", [])
            detail = " ".join(map(str, blockers)) or "The requested original satellite backfill is incomplete."
            progress(state="blocked", stage="Waiting for original satellite data", detail=detail[:500])
            raise ValueError(detail)
        if not records:
            raise ValueError("No quality-screened original observations are available for this period.")
        required = len(windows) * int(np.count_nonzero(grid["mask"])) * 4 * (len(OBSERVED_FIELDS) + len(RESULT_FIELDS))
        if shutil.disk_usage(root).free < required + 2 * 1024**3:
            raise ValueError("Free disk space for the monthly working rasters and the published maps.")
        with tempfile.TemporaryDirectory(prefix=f"{tag}-work-", dir=directory, ignore_cleanup_errors=True) as work:
            frames, revision, _ = build_from_sources(root, target, base, grid, windows, records, source_report, work, progress)
        progress(state="complete", workflowStep="ready", stage="Monthly NDVI ready" if backfill else "Monthly pilot ready",
                 done=len(frames), total=len(frames), progressUnit="monthly maps published",
                 detail=str(last), revision=revision)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        if status["state"] != "blocked":
            progress(state="failed", stage="Monthly preparation stopped", detail=str(error).splitlines()[0][:300])
        raise
