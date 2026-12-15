"""Compare Landsat clear footprints with gaps in the Andarax Sentinel-2 timeline."""

import csv
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

import numpy as np
from osgeo import gdal

from archive import read_manifest, readonly
from geodata import ANALYSIS_CRS, NODATA, lonlat_bounds, make_raster, subset_grid
from ndvi_composite import open_values, valid_pixels
from ndvi_extra_screen import (
    CHECKPOINT, bounded_results, clear_sentinel, decode_mask, encode_mask,
    read_quality, unpacked, window_groups,
)
from ndvi_extras import LANDSAT_CHECKPOINTS, LANDSAT_FILES, PROGRESS_NAME, REPORT_DIR
from ndvi_fill import observations, signature
from regional import fetch
from satellite_import import START, write_record
from satellite_inventory import PLANETARY, inventory, pages
from satellite_progress import log_message
import provider_status as providers

METHOD = "landsat-qa-pixel-v1"
WORKERS = 6
CELL_KM2 = .0009
QA_PIXEL = "Landsat Collection 2 QA_PIXEL"
FMASK = "NASA HLS L30 Fmask"
REPORT_COLUMNS = (
    "date", "window_start", "window_end", "sentinel_reference", "sentinel_gap_cells_30m",
    "landsat_clear_gap_cells_30m", "landsat_clear_gap_km2", "landsat_pct_of_gap", "landsat_scenes",
    "quality_mask", "assessment",
)


class PublicAssetSigner:
    # One ephemeral SAS per account/container across municipality batches.
    # The dedicated regional process owns this cache and discards it on exit.
    _shared_lock = Lock()
    _shared_tokens = {}

    def __init__(self):
        self.lock = self._shared_lock if providers.enabled() else Lock()
        self.tokens = self._shared_tokens if providers.enabled() else {}

    def sign(self, href):
        url = urlsplit(href)
        if (url.scheme != "https" or not url.netloc.endswith(".blob.core.windows.net")
                or url.query or url.fragment):
            raise ValueError("Unexpected Landsat quality asset address.")
        account = url.netloc.split(".")[0]
        container = url.path.split("/")[1]
        key = account, container
        with self.lock:
            token, expires = self.tokens.get(key, ("", 0))
            if monotonic() >= expires:
                token = json.loads(fetch(f"{PLANETARY}/sas/v1/token/{account}/{container}", timeout=20))["token"]
                self.tokens[key] = (token, monotonic() + 1800)
        return href + "?" + token.lstrip("?")

    def invalidate(self, signed):
        """A concurrent request may already have replaced the rejected token."""
        url = urlsplit(signed)
        key = url.netloc.split(".")[0], url.path.split("/")[1]
        with self.lock:
            cached = self.tokens.get(key)
            if cached and cached[0].lstrip("?") == url.query:
                del self.tokens[key]


def clear_quality(quality):
    return ((quality & 0x3f) == 0) & ((quality & 0x40) != 0)


def clear_hls(signer, item, grid):
    stamp = datetime.fromisoformat(item["properties"]["datetime"])
    delta = timedelta(minutes=2)
    body = {"collections": ["hls2-l30"], "bbox": lonlat_bounds(grid["bounds"]),
            "datetime": f"{(stamp - delta).isoformat()}/{(stamp + delta).isoformat()}", "limit": 50}
    original = item["id"].split("_")
    clear = np.zeros_like(grid["mask"])
    granules = []
    for granule in pages(PLANETARY + "/stac/v1/search", body):
        if granule["properties"]["platform"] != item["properties"]["platform"]:
            continue
        signed = signer.sign(granule["assets"]["Fmask"]["href"])
        with gdal.Open("/vsicurl/" + signed) as source:
            products = (source.GetMetadataItem("LANDSAT_PRODUCT_ID") or "").split(";")
            inputs = [product.strip().split("_") for product in products]
            if not any(product[:1] == original[:1] and product[2:4] == original[2:4] for product in inputs):
                continue
            aligned = gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=grid["bounds"],
                                width=grid["width"], height=grid["height"], dstNodata=255, resampleAlg="near")
            quality = aligned.ReadAsArray()
        clear |= (quality & 0x1f) == 0
        granules.append(granule["id"])
    if not granules:
        raise RuntimeError("The catalogue has no verified HLS quality mask for this acquisition.")
    return clear, granules


def clear_landsat(signer, item, grid):
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        try:
            signed = signer.sign(item["assets"]["qa_pixel"]["href"])
            quality = read_quality(signed, grid, landsat=True)
            return clear_quality(quality) & grid["mask"], [item["id"]], QA_PIXEL
        except (OSError, RuntimeError, ValueError, KeyError):
            clear, granules = clear_hls(signer, item, grid)
            log_message(f"Used NASA HLS Fmask for {item['id']}.")
            return clear & grid["mask"], granules, FMASK
    except (OSError, RuntimeError, ValueError, KeyError):
        # GDAL's original error can contain the signed address.
        raise RuntimeError(f"Could not read the Landsat quality mask for {item['id']}.") from None
    finally:
        gdal.PopErrorHandler()


def saved_gaps(root, frames, source_grid, grid):
    gaps = grid["mask"].copy()
    for frame in frames:
        with open_values(root, frame["values"], source_grid) as source:
            aligned = gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}",
                                outputBounds=grid["bounds"], width=grid["width"], height=grid["height"],
                                dstNodata=NODATA, resampleAlg="near")
            gaps &= ~valid_pixels(aligned.ReadAsArray())
    return gaps


def reference(root, days, saved, survey, source_grid, grid):
    if saved:
        return "saved NDVI", saved_gaps(root, [*saved, *survey.get("frames", [])], source_grid, grid)
    if survey:
        return "estimated Sentinel-2", decode_mask(survey["remaining30"], grid["mask"].shape)
    if not days:
        return "no Sentinel-2 acquisition", grid["mask"].copy()
    clear, _ = clear_sentinel(next(iter(days.values())), grid)
    clear = unpacked(clear, grid["mask"].shape)
    if np.count_nonzero(clear) < .5 * np.count_nonzero(grid["mask"]):
        clear[:] = False
    return "estimated Sentinel-2", grid["mask"] & ~clear


def assess_window(root, signer, source_grid, grid, entry):
    key, dates, sentinel, saved, survey, fingerprint = entry
    try:
        basis, gaps = reference(root, sentinel, saved, survey, source_grid, grid)
    except (OSError, RuntimeError, ValueError):
        return key, {"failures": list(dates), "issue": f"Sentinel-2 reference unavailable for {key[0]} to {key[1]}."}
    cropped = subset_grid(grid, gaps)
    combined = np.zeros_like(gaps)
    gap_cells = int(np.count_nonzero(gaps))
    records, failures = [], []
    for day, items in dates.items():
        cells = 0
        scene_ids = []
        methods = set()
        try:
            if cropped is not None:
                clip_index, clip = cropped
                day_clear = np.zeros_like(clip["mask"])
                for item in items:
                    clear, ids, method = clear_landsat(signer, item, clip)
                    day_clear |= clear
                    scene_ids.extend(ids)
                    methods.add(method)
                combined[clip_index] |= day_clear
                cells = int(np.count_nonzero(day_clear))
        except RuntimeError as error:
            failures.append(day)
            log_message(str(error))
            continue
        records.append(dict(zip(REPORT_COLUMNS[:-1], (day, *key, basis, gap_cells, cells, round(CELL_KM2 * cells, 4),
                                                      round(100 * cells / gap_cells, 2) if gap_cells else 0,
                                                      " ".join(dict.fromkeys(scene_ids)),
                                                      " and ".join(sorted(methods)) or "no Sentinel-2 gap"))))
    return key, {"input": fingerprint, "basis": basis, "records": records, "failures": failures,
                 "gaps": encode_mask(gaps), "clear": encode_mask(combined)}


def update_report(result, records, counts, grid):
    records.extend(result.get("records", ()))
    if "gaps" in result:
        gaps = decode_mask(result["gaps"], grid["mask"].shape)
        clear = decode_mask(result["clear"], grid["mask"].shape)
        counts[0] += gaps
        counts[1] += clear
        if result["basis"] != "no Sentinel-2 acquisition":
            counts[2] += gaps
            counts[3] += clear


def publish_file(source, destination):
    for attempt in range(4):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 3:
                raise
            sleep(.1)


def publish_report(directory, records, counts, grid, through, partial):
    table, map_file = (directory / name for name in LANDSAT_FILES)
    version = uuid4().hex[:8]
    csv_temp = directory / f".landsat-{version}.csv"
    tif_temp = directory / f".landsat-{version}.tif"
    try:
        with csv_temp.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, REPORT_COLUMNS)
            writer.writeheader()
            writer.writerows(sorted(records, key=lambda row: row["date"]))
        values = counts.copy()
        values[:, ~grid["mask"]] = 65535
        dataset = make_raster(grid["bounds"], values,
                              names=["Windows with Sentinel-2 gaps", "Windows with clear Landsat in gaps",
                                     "Sentinel-2 acquisition windows with gaps",
                                     "Sentinel-2 acquisition windows with clear Landsat in gaps"],
                              units=["windows"] * 4, nodata=65535)
        dataset.SetMetadata({"START_DATE": str(START), "END_DATE": str(through), "PARTIAL": str(partial).upper(),
                             "SOURCE": "Landsat 8 and 9 QA_PIXEL or NASA HLS L30 Fmask via Microsoft Planetary Computer",
                             "SAMPLING": "30 m cell centres, one count per twice-weekly window"})
        output = gdal.Translate(str(tif_temp), dataset, format="COG",
                                creationOptions=["COMPRESS=ZSTD", "PREDICTOR=STANDARD", "OVERVIEWS=NONE"])
        output = None
        publish_file(tif_temp, map_file)
        publish_file(csv_temp, table)
    finally:
        csv_temp.unlink(missing_ok=True)
        tif_temp.unlink(missing_ok=True)


def assess_landsat(root, through, base, writer, windows, known, grid, landsat_grid, current, *, progress_path=None):
    directory = root / REPORT_DIR
    preliminary = {}
    checkpoint_path = directory / LANDSAT_CHECKPOINTS
    if progress_path is None and checkpoint_path.is_file():
        with closing(readonly(checkpoint_path)) as connection:
            preliminary = {key: json.loads(result) for key, result in connection.execute(
                "SELECT key,result FROM progress WHERE job=?", (METHOD,))}
    progress_path = progress_path or directory / PROGRESS_NAME
    catalogue = inventory(root, base, through, landsat=True)
    latest = read_manifest(root / "andarax.sqlite")
    if latest["boundary"] == base["boundary"]:
        known = window_groups({frame["captured"]: frame for frame in observations(latest)}, through)
    jobs = []
    records = []
    unresolved = {}
    totals = np.zeros((4, *landsat_grid["mask"].shape), dtype=np.uint16)
    current.update(landsatTotal=len(catalogue), landsatChecked=0, landsatRetry=0, landsatPending=0)

    for key, days in window_groups(catalogue, through).items():
        window_id = "/".join(key)
        sentinel = windows.get(key, {})
        survey = writer.checkpoint(CHECKPOINT, window_id) or {}
        blocked = len(sentinel) > 1 and not (survey.get("complete") and "remaining30" in survey)
        for day, items in days.items():
            unresolved[day] = {"date": day, "window_start": key[0], "window_end": key[1],
                               "landsat_scenes": " ".join(item["id"] for item in items),
                               "assessment": "awaiting Sentinel-2" if blocked else "queued"}
        if blocked:
            current["landsatPending"] += len(days)
            continue
        saved = list(known.get(key, {}).values())
        fingerprint = sha256(repr((METHOD, signature(saved), signature(survey.get("frames", [])), survey.get("remaining30"),
                                   {day: [item["id"] for item in items] for day, items in sentinel.items()},
                                   {day: [item["id"] for item in items] for day, items in days.items()})).encode()).hexdigest()
        previous = writer.checkpoint(METHOD, window_id) or preliminary.get(window_id, {})
        if previous.get("input") == fingerprint and not previous["failures"]:
            update_report(previous, records, totals, landsat_grid)
        else:
            jobs.append((key, days, sentinel, saved, survey, fingerprint))

    def publish(*, final=False):
        count = len(records)
        current.update(landsatChecked=count, landsatOpportunities=sum(row["landsat_clear_gap_cells_30m"] > 0 for row in records),
                       landsatEstimated=sum(row["sentinel_reference"] == "estimated Sentinel-2" for row in records),
                       landsatCoveredKm2=round(CELL_KM2 * np.count_nonzero(totals[1]), 2))
        partial = not final or count != len(catalogue)
        checked = {row["date"] for row in records}
        report = [dict(row, assessment="checked",
                       quality_mask=row.get("quality_mask", QA_PIXEL if row["sentinel_gap_cells_30m"] else "no Sentinel-2 gap"))
                  for row in records]
        report.extend(row for day, row in unresolved.items() if day not in checked)
        publish_report(directory, report, totals, landsat_grid, through, partial)
        write_record(progress_path, current)
        log_message(f"{count:,}/{len(catalogue):,} Landsat dates checked. {current['landsatOpportunities']:,} can cover gaps.")

    signer = PublicAssetSigner()
    write_record(progress_path, current)
    for index, (key, result) in enumerate(bounded_results(jobs, lambda entry: assess_window(root, signer, grid, landsat_grid, entry), WORKERS), 1):
        writer.checkpoint(METHOD, "/".join(key), result)
        update_report(result, records, totals, landsat_grid)
        current["landsatRetry"] += len(result["failures"])
        for day in result["failures"]:
            unresolved[day]["assessment"] = "source to retry"
        if result.get("issue"):
            log_message(result["issue"])
        if index == 1 or index % 20 == 0:
            publish()
    publish(final=True)
