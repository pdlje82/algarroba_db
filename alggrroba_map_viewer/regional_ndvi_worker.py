"""Prepare monthly extensions in isolated, aligned grids under the regional archive."""

from datetime import date, datetime, timezone
from collections import defaultdict
import json
import re
import tempfile
import time
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr
from shapely import box, get_parts, to_wkb, union_all

from alhama import GROUP_VEGETATION, layer
from archive import ArchiveWriter, preparation_lock, read_manifest, read_record, write_record
from download_failure import DownloadFailed
import provider_status as providers
from geodata import ANALYSIS_CRS, NDVI, geometry_bounds, normalized_bounds, ramp_legend, transform_geometry
from ndvi_fill import observations
from ndvi_monthly import (METHOD, OBSERVED_FIELDS, RESULT_FIELDS, UNCALIBRATED, assemble_observations,
                          build_from_sources, render_months)
from ndvi_monthly_model import MonthlyObserved, month_bounds, reconstruct_monthly
from ndvi_monthly_sources import HLS_FIRST, prepare_monthly_sources
from ndvi_observations import HLS_URL, signature
from ndvi_series import MIRROR_START, MONTHLY_LAYER, MONTHLY_START, REPORTS, TITLES, archive_name, ready_series, report_name
from regional import grid_for, merge_ranges
from regional_fire_data import REGIONAL_FIRES
from regional_detail import FILES as DETAIL_FILES
from regional_ndvi import FOLDER, mainland_blocks, native_signature, products, release_current
from study_boundaries import project

# Bound the largest working grid to 32.4 km across. Grid origin and pixel centres
# coincide with the original 30 m Landsat/HLS grids at every municipality edge.
SIDE = 1080 * 30


def baseline(root):
    base = read_manifest(root / "andarax.sqlite")
    series = ready_series(root, "monthly", base)
    if not series:
        raise ValueError("Prepare monthly NDVI for the existing archive before extending it.")
    record = read_record(root / REPORTS / report_name("monthly", series["revision"]))
    calibration = record.get("sensorCalibration", {})
    if (record.get("method") != METHOD or calibration.get("reference") != "hls"
            or not {"landsat-5", "landsat-7", "hls"}.issubset(calibration.get("sourceTransforms", {}))):
        raise ValueError("A matching monthly sensor calibration report is required for regional NDVI.")
    return project(base["boundary"]), calibration


def blocks(feature, existing):
    """Split at land boundaries, excluding cells already in the monthly archive."""
    missing = project(feature["geometry"]).difference(existing)
    # Same ETRS89 northing split as src/mainland.js. Preserve coastal islets
    # and build exactly the previous mainland geometry, including its grid key.
    shape = union_all([g for g in get_parts(missing) if g.area > 0 and g.bounds[3] >= 4020000])
    if shape.is_empty:
        return
    west, south, east, north = normalized_bounds(shape.bounds, 30)
    for x in range(west, east, SIDE):
        for y in range(south, north, SIDE):
            chunk = shape.intersection(box(x, y, x + SIDE, y + SIDE))
            if not chunk.area:
                continue
            chunk = union_all([g for g in get_parts(chunk) if g.area > 0])
            geom = ogr.CreateGeometryFromWkb(to_wkb(chunk))
            grid = grid_for({"utm": geometry_bounds(geom), "cutline": geom}, 30)
            if not grid["mask"].any():
                continue
            boundary = transform_geometry(geom, ANALYSIS_CRS, 4326)
            geo = json.loads(boundary.ExportToJson())
            key = "mainland" if east - west <= SIDE and north - south <= SIDE else f"mainland-{x}-{y}"
            spec = {"title": feature["properties"]["name"], "bounds": list(geometry_bounds(boundary)),
                    "boundary": geo, "revision": signature([METHOD, geo, grid["bounds"]]), "layers": []}
            yield key, spec, grid


def study_blocks(root, ids, *, require_calibration=True):
    # Native moisture observations share the municipal cutlines, but their
    # two infrared bands never pass through the NDVI calibration model.
    if require_calibration:
        existing, calibration = baseline(root)
    else:
        existing, calibration = project(read_manifest(root / "andarax.sqlite")["boundary"]), None
    features = read_record(root / "regional/municipalities.geojson").get("features", [])
    by_code = {f["properties"]["id"]: f for f in features}
    if set(ids) - by_code.keys():
        raise ValueError("Municipality boundaries are unavailable. Refresh the regional catalogue.")
    for code in ids:
        folder = root / FOLDER / code
        folder.mkdir(parents=True, exist_ok=True)
        planned = list(blocks(by_code[code], existing))
        record = {"blocks": {key: base["revision"] for key, base, _ in planned}}
        previous = read_record(folder / "blocks.json")
        if previous and mainland_blocks(previous) != record["blocks"]:
            raise ValueError("The monthly footprint changed. Review the existing regional grids before rebuilding.")
        if not previous:
            write_record(folder / "blocks.json", record)
        for key, base, grid in planned:
            work = folder / key
            work.mkdir(parents=True, exist_ok=True)
            yield code, work, base, grid, calibration


def native_frames(root, work, base, first, last):
    """Prefer a new full municipal observation, then the original broad AL20 crops."""
    frames = {}
    for path in (root / "al20.sqlite", work / DETAIL_FILES["sentinel-2"]):
        if not path.is_file():
            continue
        manifest = read_manifest(path)
        if path.parent == work and manifest.get("regionalKey") != base["revision"]:
            continue
        if not box(*manifest["bounds"]).intersects(box(*base["bounds"])):
            continue
        for frame in observations(manifest):
            day = frame["captured"]
            if str(first) <= day <= str(last) and (path.parent / frame["values"]["path"]).is_file():
                frames[day] = (path.parent, frame)
    return frames


def _safe_reason(message):
    if "://" in message or "token=" in message.lower():
        return "A satellite imagery request failed."
    return message


class PendingBatch(ValueError):
    """Only an incomplete source inventory may be deferred, never a build error."""

    def __init__(self, base, work, first, last, report):
        self.period = first, last
        scenes = [s for s in report.get("failedLandsatScenes", []) if re.fullmatch(r"[\w.-]+", s)]
        messages = list(report.get("blockers", ()))
        failures = report.get("landsatFailures", {})
        messages.extend(failures[scene] for scene in scenes if scene in failures)
        reason = " ".join(dict.fromkeys(messages)) or "Original satellite observations are incomplete."
        self.issue = dict(municipality=base["title"], block=work.name, first=str(first), last=str(last),
                          reason=_safe_reason(reason)[:400], scenes=scenes)
        super().__init__(self.issue["reason"])


class _ProgressFailure(Exception):
    """Keep local storage and status errors out of imagery error handlers."""


def source_batch(work, base, grid, first, last, progress, *, root=None):
    native = native_frames(root, work, base, first, last) if root else {}
    inputs = signature({day: row["asset"] for day, (_, row) in native.items()}) if native else None
    path = work / "batches" / f"{first}-{last}.json"
    audit = read_record(path)
    if (audit.get("boundaryRevision") == base["revision"] and audit.get("complete")
            and audit.get("nativeInputs") == inputs
            and all((work / record["path"]).is_file() for record in audit["records"])):
        return {**audit, "reused": True}
    def notify(**event):
        try:
            progress(**event)
        except Exception as error:
            raise _ProgressFailure() from error

    try:
        records, report = prepare_monthly_sources(work, base, grid, first, last, notify, regional=True,
                                                   native_archive=native)
    except _ProgressFailure as stopped:
        raise stopped.__cause__
    except DownloadFailed as error:
        records, report = [], {"backfillComplete": False, "blockers": [_safe_reason(str(error))]}
    audit = {"boundaryRevision": base["revision"], "complete": report.get("backfillComplete", False),
             "first": str(first), "last": str(last), "records": records, "report": report, "nativeInputs": inputs}
    path.parent.mkdir(parents=True, exist_ok=True)
    write_record(path, audit)
    if not audit["complete"]:
        raise PendingBatch(base, work, first, last, report)
    return audit


def interim(work, base, grid, windows, records, profile, progress):
    """Expose the actual monthly medians on disk before the full reconstruction.

    A provisional month has observed values and explicitly unsupported gaps.
    It cannot be used as if it were a validated, complete monthly release.
    """
    target = work / archive_name("monthly")
    previous = read_manifest(target) if target.is_file() else {}
    profile_key = signature(profile["sourceTransforms"])
    if previous.get("monthlyRelease"):
        return
    rows = {r["periodStart"]: r for r in previous["layers"][0]["frames"]} if previous else {}
    if previous.get("sensorProfile") != profile_key:
        rows.clear()
    # A new detailed capture can improve a provisional month on resume.
    inputs = defaultdict(list)
    for record in records:
        inputs[record["date"][:7]].append(record["path"])
    digests = {str(first): signature(sorted(inputs[str(first)[:7]])) for first, _, _ in windows}
    pending = [m for m in windows if rows.get(str(m[0]), {}).get("sourceDigest") != digests[str(m[0])]]
    if not pending:
        return
    transforms = {k: v["coefficients"] for k, v in profile["sourceTransforms"].items()}
    indices = np.flatnonzero(grid["mask"])
    key = signature([METHOD, base["boundary"], grid["bounds"]])
    with ArchiveWriter(target, append=target.is_file(), resume=not target.is_file()) as writer:
        for period in pending:
            original = np.empty((len(OBSERVED_FIELDS), 1, len(indices)), np.float32)
            sources, _, _ = assemble_observations(work, grid, indices, np.arange(1), records, [period],
                                                  transforms, profile["reference"], original, progress)
            measured = MonthlyObserved(**dict(zip(OBSERVED_FIELDS, original)))
            observed = reconstruct_monthly([period], measured, np.ones(len(indices), bool), {},
                                           uncalibrated_flag=UNCALIBRATED)
            result = np.stack([getattr(observed, field) for field in RESULT_FIELDS])
            frames, _ = render_months(writer, grid, indices, [period], result, base, key, sources, progress)
            rows[str(period[0])] = {**frames[0], "sourceDigest": digests[str(period[0])]}
        frames = [rows[month] for month in sorted(rows)]
        entry = layer(MONTHLY_LAYER, TITLES["monthly"], GROUP_VEGETATION, "satellite", frames,
                      "USGS Landsat, Copernicus Sentinel-2 and NASA HLS", HLS_URL, resolution="30 m",
                      legend=ramp_legend(NDVI), note="Provisional monthly medians. Gaps remain unfilled until validation.",
                      ndviSeries={"cadence": "monthly"})
        first, last = frames[0]["periodStart"], frames[-1]["periodEnd"]
        writer.publish({key: base[key] for key in ("title", "bounds", "boundary")} | {
            "regionalKey": base["revision"], "sensorProfile": profile_key, "revision": uuid4().hex[:16],
            "start": first, "end": last, "layers": [entry], "base": MONTHLY_LAYER,
            "preparedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "defaultLayer": MONTHLY_LAYER, "monthlyRelease": False,
            "coverage": merge_ranges((r["periodStart"], r["periodEnd"]) for r in frames),
        }, verify=False)


def periods(last):
    # Publish small first batches promptly. Modern HLS is available on the public
    # mirror even when historical LP DAAC access is temporarily unavailable.
    yield MONTHLY_START, date(2008, 1, 31)
    for year in range(MONTHLY_START.year, last.year + 1):
        first = date(year, 2 if year == 2008 else 1, 1)
        if year == MIRROR_START.year and first <= last:
            yield first, date(year, 1, 31)
            first = date(year, 2, 1)
        if first <= last:
            yield first, min(last, date(year, 12, 31))


def phases(last):
    batches = list(periods(last))
    public, restricted = [], []
    for first, end in batches[1:]:
        needs_access = first < MIRROR_START and end >= HLS_FIRST
        (restricted if needs_access else public).append((first, end))
    return [batch for batch in (batches[:1], public, restricted) if batch]


def validate_and_publish(root, work, target, base, grid, calibration, fire_catalog, last, report):
    if "features" not in fire_catalog:
        raise ValueError("Update the regional wildfire catalogue before filling monthly NDVI gaps.")
    records, batches = [], []
    for first, end in periods(last):
        audit = source_batch(work, base, grid, first, end, report, root=root)
        records.extend(audit["records"])
        batches.append({"first": str(first), "last": str(end), "sourceCounts": audit["report"]["sourceCounts"],
                        "hlsProvider": audit["report"]["hlsProvider"]})
    windows = month_bounds(MONTHLY_START, last)
    report(stage="Validating regional NDVI", detail=f"{len(records)} clear source dates")
    source_report = {"backfillComplete": True, "batches": batches,
                     "nativeSignature": native_signature(work, last, base["revision"]),
                     "hlsProvider": "NASA Earthdata and Microsoft Planetary Computer public HLS mirror"}
    folder = work / REPORTS
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="regional-work-", dir=folder, ignore_cleanup_errors=True) as scratch:
        build_from_sources(work, target, base, grid, windows, records, source_report, scratch, report,
                           sensor_profile=calibration, fire_catalog=fire_catalog)


def prepare(root, ids, progress, last):
    """Keep unrelated blocks moving, then revisit only the missed source batches."""
    gdal.UseExceptions()
    fire_catalog = read_record(root / REGIONAL_FIRES)
    schedule = phases(last)
    pending = {}
    recovered = 0
    ready = set()
    reused = 0
    blocks_seen = set()
    batches_per_block = sum(map(len, schedule))

    def counts():
        return dict(ready=len(ready), reused=reused, retrying=retry and bool(pending),
                    total=None if phase is schedule[0] else len(blocks_seen) * batches_per_block)

    def update(stage, detail):
        # Keep the live response small. Full inventories and failures remain in batches/*.json.
        progress(stage=stage, detail=detail, pendingCount=len(pending), recoveredCount=recovered, batchProgress=counts(),
                 pending=list(pending.values())[:10])

    for phase in [*schedule, None]:
        retry = phase is None
        if retry and not pending:
            break
        retry_blocks = defaultdict(list)
        if retry:
            # Let short provider cooldowns expire before the final pass. Longer
            # Retry-After deadlines stay enforced by the individual providers.
            delay = max((s for row in providers.snapshot() for s in row["cooldown"].values()), default=0)
            if delay:
                update("Waiting to retry satellite data", f"Giving providers up to {min(delay, 180)} seconds to recover.")
                time.sleep(min(delay, 180))
            for code, work, period in pending:
                retry_blocks[code, work].append(period)
        selected = sorted({code for code, _ in retry_blocks}) if retry else ids
        for code, work, base, grid, calibration in study_blocks(root, selected):
            batch_list = retry_blocks.get((code, work)) if retry else phase
            if not batch_list:
                continue

            def report(**fields):
                fields["detail"] = " · ".join(filter(None, (base["title"], work.name, fields.get("detail"))))
                fields["batchProgress"] = counts()
                progress(**fields)

            def defer(error):
                pending[code, work, error.period] = error.issue
                ready.discard((work, error.period))
                update("Monthly NDVI · image data pending",
                       f"{base['title']} · {error.period[0]} – {error.period[1]} · {error}")

            target = work / archive_name("monthly")
            with preparation_lock(target):
                previous = read_manifest(target) if target.is_file() else {}
                if previous.get("monthlyRelease") and (
                        previous.get("end", "") > str(last)
                        or release_current(work, previous, last, fire_catalog.get("revision"),
                                           signature(calibration["sourceTransforms"]))):
                    continue
                blocks_seen.add(work)
                for first, end in batch_list:
                    report(stage="Retrying missing monthly imagery" if retry else "Preparing monthly NDVI",
                           detail=f"{first} – {end}")
                    try:
                        audit = source_batch(work, base, grid, first, end, report, root=root)
                    except PendingBatch as error:
                        defer(error)
                        continue
                    interim(work, base, grid, month_bounds(first, end), audit["records"], calibration, report)
                    ready.add((work, (first, end)))
                    reused += int(audit.get("reused", False))
                    if retry:
                        del pending[code, work, (first, end)]
                        recovered += 1
                        update("Monthly observations recovered", f"{base['title']} · {first} – {end}")
                if (retry or phase is schedule[-1]) and last >= date(2025, 12, 31):
                    if any(folder == work for _, folder, _ in pending):
                        continue
                    try:
                        validate_and_publish(root, work, target, base, grid, calibration, fire_catalog, last, report)
                    except PendingBatch as error:
                        # A source may need rechecking if its cached file changed before validation.
                        defer(error)
    progress(stage="Checking prepared monthly maps", batchProgress=counts())
    return products(root, ids)
