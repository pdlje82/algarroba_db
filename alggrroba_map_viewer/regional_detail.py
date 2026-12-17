"""On-demand detailed observations for a bounded interval on the original timeline."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from archive import ArchiveWriter, preparation_lock, read_manifest, read_record, write_record
from ndvi_extras import with_extra_observations
from ndvi_series import MAX_SPAN, MIRROR_START, REPORTS, START, archive_name, layer_id, ready_series, report_name
from regional_ndvi import BLOCK, CODE, FOLDER, mainland_blocks

FILES = {"hls": archive_name("hls"), "sentinel-2": "regional-sentinel-2.sqlite", "ndmi": "regional-ndmi.sqlite"}


def products(root, ids):
    result = []
    for code in sorted(set(ids)):
        if not CODE.fullmatch(code):
            raise ValueError("Invalid municipality.")
        folder = Path(root) / FOLDER / code
        plan = mainland_blocks(read_record(folder / "blocks.json"))
        for key in plan:
            if not BLOCK.fullmatch(key):
                raise ValueError("Invalid regional detail block.")
            for source, name in FILES.items():
                target = folder / key / name
                if not target.is_file():
                    continue
                manifest = read_manifest(target)
                if manifest.get("regionalKey") == plan[key]:
                    result.append({"id": code, "key": key, "path": target, "manifest": manifest, "source": source,
                                   "complete": True, "blockCount": len(plan)})
    return result


def selection(root, source, first, through):
    first, through = date.fromisoformat(str(first)), date.fromisoformat(str(through))
    if source not in FILES or not START <= first <= through <= date.today() or (through - first).days >= 366:
        raise ValueError("Choose up to 366 days since January 2017 for Sentinel-2 NDVI, NDMI or three-day HLS.")
    original = read_manifest(root / "andarax.sqlite")
    if source == "hls":
        base = ready_series(root, "hls", original)
        prefix = layer_id(source)
    elif source == "ndmi":
        # Supplementary NDVI dates do not necessarily have moisture maps.
        base, prefix = original, "ndmi"
    else:
        base = with_extra_observations(root, original)
        prefix = "ndvi"
    layer = next((item for item in base.get("layers", []) if item["id"] == prefix), {})
    frames = [frame for frame in layer.get("frames", []) if str(first) <= frame["captured"] <= str(through)]
    if not frames:
        raise ValueError("No matching dates on the original timeline. Choose another period or update the base layer.")
    return layer, sorted(frames, key=lambda frame: frame["captured"])


def _hls(writer, base, grid, windows, report):
    from earthdata import TOKEN_REQUIRED, earthdata_token
    from ndvi_observations import prepare_observations, signature
    from ndvi_reconstruction import validate
    from ndvi_regular import calibrate, render_series

    work = writer.target.parent
    start, end = date.fromisoformat(windows[0]["periodStart"]), date.fromisoformat(windows[-1]["periodEnd"])
    # Bracket both ends of a selected interval, but don't require an older
    # credential to render the first public windows of 2020.
    earliest = START if start < MIRROR_START else MIRROR_START
    left = max(earliest, start - timedelta(days=MAX_SPAN))
    right = min(date.today(), end + timedelta(days=MAX_SPAN))
    auth = earthdata_token() if left < MIRROR_START else None
    if left < MIRROR_START and not auth:
        raise ValueError(TOKEN_REQUIRED)
    dates = prepare_observations(work, base, "hls", grid, left, right, report, auth)
    if start >= MIRROR_START and start - timedelta(days=MAX_SPAN) < MIRROR_START:
        # The public catalogue starts in 2020. A completed monthly import
        # can already have the preceding December's verified NASA crops.
        from ndvi_monthly_sources import _cached_hls
        prior = _cached_hls(work, base, grid, start - timedelta(days=MAX_SPAN), MIRROR_START - timedelta(days=1))
        dates = [(date.fromisoformat(day), {**row, "raster": row["path"], "hlsProvider": "saved"})
                 for day, row in sorted(prior.items())] + dates
    dated = [(d, meta["raster"]) for d, meta in dates if meta.get("raster")]
    errors, validation = calibrate(work, dated, base, grid) if dated else validate([], [])
    (work / REPORTS).mkdir(parents=True, exist_ok=True)
    audit = {
        "start": str(start), "end": str(end), "source": "NASA Earthdata" if auth else "public HLS mirror",
        "sourceDates": [{"date": str(d), **meta} for d, meta in dates], "validation": validation,
    }
    frames = render_series(writer, dated, dates, grid, base, layer_id("hls"), errors, start, end, report)
    if [row["captured"] for row in frames] != [row["captured"] for row in windows]:
        raise ValueError("The original HLS timeline has changed. Refresh its dates before extending this interval.")
    # A weaker repeat may leave some older frames in place. Keep their source
    # and validation reports, without duplicating identical attempts.
    write_record(work / REPORTS / f"detail-hls-{start}-{end}-{signature(audit)}.json", audit)
    return frames


def _keep_previous(old, new):
    """A missing listing or a partial refresh must not erase published evidence."""
    if new is None:
        return True
    before, after = old.get("ndviQuality"), new.get("ndviQuality")
    if before and after:
        # Do not silently replace measured pixels with interpolated ones,
        # even when both HLS maps have the same total coverage.
        return after["observed"] < before["observed"] or after["missing"] > before["missing"]
    return (new.get("coverage", 0) < old.get("coverage", 0)
            or set(new.get("sourceIds", [])) < set(old.get("sourceIds", [])))


def _sentinel(writer, base, grid, windows, report, key):
    from ndvi_monthly_sources import _native_grid, _projection
    from regional import candidates, coverage_score, grid_for, scene_assets
    from satellite_progress import SatelliteProgress

    work = writer.target.parent
    if key == "ndmi":
        # Re-rasterize the actual cutline. A shared 30 m block need not
        # contain an integral number of 20 m cells in either direction.
        native = grid_for({"utm": grid["bounds"], "cutline": _projection(base["boundary"])}, 20)
        if not native["mask"].any():
            return []
        grids = {20: native}
    else:
        native, _ignored, _version = _native_grid(work, base, grid)
        grids = {10: native}
    left, right = date.fromisoformat(windows[0]["captured"]), date.fromisoformat(windows[-1]["captured"])
    report(stage="Checking the Sentinel-2 catalogue", detail=f"{left} – {right}")
    scenes = candidates(base["bounds"], left, right, (key,))
    frames = []
    with SatelliteProgress(work) as transfer:
        for index, frame in enumerate(windows):
            day = frame["captured"]
            report(stage="Reading original Sentinel-2 imagery", total=len(windows), done=index, detail=day,
                   progressUnit="observation dates checked")
            items = scenes.get(day, [])
            if not items:
                continue
            checkpoint = "regional-" + day
            saved = writer.checkpoint(key, checkpoint)
            source_ids = [item["id"] for item in items]
            if saved and saved["sourceIds"] == source_ids:
                if saved.get("asset"):
                    frames.append(saved)
                continue
            transfer.new_window(day, day)
            # Moisture uses a fixed date and the very same 20 m grid for
            # selection and rendering. Count clear pixels during the mosaic.
            score = None if key == "ndmi" else coverage_score(items, native, transfer.bytes_received)
            result = None
            if score is None or score:
                result = scene_assets(writer, day, score, items, grids, base, (key,), transfer,
                                      allow_empty_ndmi=key == "ndmi")[key]
            if result:
                frames.append(result)
            else:
                result = {"sourceIds": source_ids, "coverage": 0}
            if not (saved and saved.get("asset") and _keep_previous(saved, result)):
                writer.checkpoint(key, checkpoint, result)
    return frames


def build(root, ids, source, first, through, progress):
    from osgeo import gdal
    from regional import merge_ranges
    from regional_ndvi_worker import study_blocks

    gdal.UseExceptions()
    if not ids or not all(CODE.fullmatch(code) for code in ids):
        raise ValueError("Choose at least one municipality.")
    root = Path(root)
    layer, selected = selection(root, source, first, through)
    # A new acquisition may be inserted into an older original NDMI window.
    # Record only dates actually checked, including clouds and absent listings.
    checked = ([[f["captured"], f["captured"]] for f in selected] if source == "ndmi"
               else [[str(first), str(through)]])
    # Count the actual mainland cutlines before opening imagery. Some towns
    # need no extension and others span more than one satellite grid.
    blocks = list(study_blocks(root, sorted(set(ids)), require_calibration=source != "ndmi"))
    requested = {f["captured"] for f in selected}
    published = dict(ready=0, total=len(blocks), dates=len(requested), withMaps=0)
    if not blocks:
        progress(stage="No additional blocks required", blockProgress=published)
    for code, work, base, grid, _profile in blocks:
        def report(**event):
            event["detail"] = " · ".join(filter(None, (base["title"], work.name, event.get("detail"))))
            event["blockProgress"] = published.copy()
            progress(**event)

        target = work / FILES[source]
        with preparation_lock(target):
            previous = read_manifest(target) if target.is_file() else {}
            rows = {r["captured"]: r for r in previous["layers"][0]["frames"]} if previous else {}
            covered = merge_ranges([*previous.get("coverage", []), *checked])
            with ArchiveWriter(target, append=target.is_file(), resume=not target.is_file()) as writer:
                if source == "hls":
                    frames = _hls(writer, base, grid, selected, report)
                else:
                    frames = _sentinel(writer, base, grid, selected, report, layer["id"])
                refreshed = {f["captured"]: f for f in frames}
                retained = {day for day in requested & rows.keys() if _keep_previous(rows[day], refreshed.get(day))}
                rows.update({day: row for day, row in refreshed.items() if day not in retained})
                warnings = (set(previous.get("retainedDates", [])) - requested) | retained
                layer_entry = {k: v for k, v in layer.items() if k not in ("frames", "ndviSeries", "coverage")}
                layer_entry.update(frames=[rows[day] for day in sorted(rows)], coverage=covered)
                revision = uuid4().hex[:16]
                if source == "hls":
                    name = report_name(source, revision)
                    batches = sorted(p.name for p in (work / REPORTS).glob("detail-hls-*.json"))
                    write_record(work / REPORTS / name, {"coverage": covered, "validationReports": batches})
                    layer_entry["ndviSeries"] = {"report": name, "days": 3, "maxSpan": MAX_SPAN}
                writer.publish({key: base[key] for key in ("title", "bounds", "boundary")} | {
                    "revision": revision, "regionalKey": base["revision"], "layers": [layer_entry],
                    "base": layer["id"], "defaultLayer": layer["id"], "coverage": covered,
                    "start": covered[0][0], "end": covered[-1][1],
                    "retainedDates": sorted(warnings), "preparedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                })
            # Only advance after the archive has been published successfully.
            # Cloudy and absent dates count as checked, never as new imagery.
            published["ready"] += 1
            published["withMaps"] += len(requested & rows.keys())
            if retained:
                report(stage="Kept saved maps after an incomplete refresh", retainedFrames=len(retained),
                       detail=f"{len(retained)} dates · {min(retained)} – {max(retained)}")
            else:
                report(stage="Regional block saved")
    return products(root, ids)
