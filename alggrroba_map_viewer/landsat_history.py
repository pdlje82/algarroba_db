"""Build observed Landsat NDVI on the approved Andarax study grid."""

from calendar import monthrange
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
from time import sleep
from urllib.error import HTTPError
from urllib.request import build_opener, Request
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from alhama import frame, layer
from archive import ArchiveWriter, read_manifest, read_record, write_record
from download_failure import DownloadFailed, InvalidSourceFile, describe_download_failure
from geodata import ANALYSIS_CRS, NDVI, NODATA, geometry_bounds, make_raster, pack_raster, ramp_legend, transform_geometry
from import_products import GROUP_VEGETATION
from landsat_gap_screen import PublicAssetSigner, clear_quality
import landsat_look
import provider_status as providers
from ndvi_observations import from_saved, resample, signature
from ndvi_reconstruction import median_clear, valid
from regional import grid_for, normalized_difference
from satellite_inventory import LANDSAT_COLLECTION, PLANETARY, pages
from satellite_progress import log_message
from wildfire_data import DIRECTORY, HISTORY, HISTORY_LAYER

START = date(2008, 1, 1)
END = date(2016, 12, 31)
ORIGIN = date(2007, 1, 1)
VERSION = "landsat-c2-l2-monthly-v1"
PLATFORMS = ("landsat-5", "landsat-7", "landsat-8", "landsat-9")
BANDS = ("qa_pixel", "qa_radsat", "red", "nir08")
SOURCE = "USGS Landsat Collection 2 Level-2 surface reflectance"
SOURCE_URL = "https://www.usgs.gov/landsat-missions/landsat-collection-2-level-2-science-products"
MAX_ZOOM = 12
WORKERS = 6
LANDSAT_PROVIDER = "Microsoft Planetary Computer"
_REMOTE_ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, HTTPException)


def andarax_grid(base):
    cutline = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    return grid_for({"utm": geometry_bounds(cutline), "cutline": cutline}, 30)


def catalog(root, base, first, last):
    path = root / DIRECTORY / "landsat" / f"catalog-{first}-{last}.json"
    saved = read_record(path)
    if saved.get("boundary") == base["boundary"]:
        return saved["items"]
    with_fallback = providers.enabled()
    try:
        with providers.attempt("microsoft", "catalogue"):
            result = _read_catalogue(base, first, last)
    except _REMOTE_ERRORS as error:
        providers.check_storage(error)
        if not with_fallback:
            raise
        try:
            with providers.attempt("usgs", "catalogue", fallback=True):
                result = _read_catalogue(base, first, last, usgs=True)
        except _REMOTE_ERRORS as other:
            providers.check_storage(other)
            reason = describe_download_failure(other, "USGS Landsat") or "USGS could not supply a Landsat catalogue."
            raise DownloadFailed("Microsoft Landsat catalogue unavailable. " + reason) from None
    path.parent.mkdir(parents=True, exist_ok=True)
    write_record(path, {"boundary": base["boundary"], "items": result})
    log_message(f"Found {len(result)} Landsat scenes from {first} through {last}.")
    return result


def _read_catalogue(base, first, last, *, usgs=False):
    study = ogr.CreateGeometryFromJson(json.dumps(base["boundary"]))
    items = {}
    body = {"collections": [LANDSAT_COLLECTION], "bbox": base["bounds"],
            "datetime": f"{first}T00:00:00Z/{last}T23:59:59Z", "limit": 100}
    if usgs:
        body["collections"] = [landsat_look.COLLECTION]
    for item in pages(landsat_look.CATALOGUE if usgs else PLANETARY + "/stac/v1/search", body):
        if usgs:
            item = landsat_look.normalize(item, BANDS)
        properties = item["properties"]
        stamp, platform = properties.get("datetime"), properties.get("platform")
        if not stamp or platform not in PLATFORMS or not item["geometry"]:
            continue
        footprint = ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))
        if not study.Intersects(footprint):
            continue
        assets = item["assets"]
        if not all(name in assets for name in BANDS):
            continue
        scene = {"id": item["id"], "date": stamp[:10], "datetime": stamp, "platform": platform,
                 "assets": {name: assets[name]["href"] for name in BANDS}}
        items[scene["id"]] = scene
    return sorted(items.values(), key=lambda item: (item["date"], item["id"]))


@contextmanager
def archive_writer(target):
    # An interrupted first build keeps its completed tiles in the staging archive.
    with ArchiveWriter(target, resume=True, append=target.is_file()) as writer:
        yield writer


def scene_band(href, grid, signer):
    try:
        signed = signer.sign(href)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        # The signing service already retries its own network requests.
        providers.check_storage(error)
        if providers.enabled() and isinstance(error, HTTPError) and error.code == 429:
            raise  # Keep Retry-After intact until the monitor sets its cooldown.
        reason = describe_download_failure(error, LANDSAT_PROVIDER)
        raise DownloadFailed(reason or "Could not obtain access to the Landsat image.") from None
    return _remote_band(signed, grid, signer)


def _stored_html(signed):
    # Verify a bad Azure blob, not a transient service/login page. Only
    # probe unrecognized files and never forward a signed URL on redirect.
    if not signed.startswith(landsat_look._AZURE):
        return False
    try:
        request = Request(signed, headers={"Range": "bytes=0-31"})
        with build_opener(landsat_look._NoRedirect()).open(request, timeout=15) as result:
            if (result.status != 206 or result.headers.get("x-ms-blob-type") != "BlockBlob"
                    or not result.headers.get("Content-Range", "").startswith("bytes 0-31/")
                    or result.headers.get("Content-Type", "").lower() != "image/tiff"):
                return False
            data = result.read(32)
            providers.received("microsoft", len(data))
            return data.lstrip().lower().startswith((b"<!doctype html", b"<html"))
    except HTTPError as error:
        if error.code == 429:
            raise
    except (OSError, HTTPException, ValueError) as error:
        providers.check_storage(error)
    return False


def _remote_band(signed, grid, signer=None):
    address = "/vsicurl/" + signed
    options = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": "35", "GDAL_HTTP_MAX_RETRY": "0"}
    if signer is None:
        options["CPL_VSIL_CURL_USE_HEAD"] = "NO"
    with gdal.config_options(options, thread_local=True):
        try:
            with gdal.Open(address) as source:
                return resample(source, grid, nodata=65535).astype(np.uint16, copy=False)
        except (OSError, RuntimeError, ValueError) as error:
            # A failed range read can otherwise be cached across all attempts.
            gdal.VSICurlPartialClearCache(address)
            if signer and "not recognized" in str(error).lower() and _stored_html(signed):
                raise InvalidSourceFile("Microsoft stored a web page in place of this Landsat band.") from None
            reason = describe_download_failure(error, LANDSAT_PROVIDER) or ""
            if signer and ("HTTP 401" in reason or "HTTP 403" in reason):
                signer.invalidate(signed)
            raise


def cropped_bands(item, folder, grid, signer, *, on_retry=None):
    # Only the approved grid is kept. Signed URLs never enter the cache or the log.
    path = folder / f"{signature([VERSION, item['id'], item['assets']])}.npz"
    if path.is_file():
        with np.load(path) as saved:
            return [saved[name] for name in BANDS]
    # One retry budget for the entire crop. Retain each successful band when
    # the next range request fails, without persisting an incomplete .npz.
    bands = []
    for attempt in range(3):
        gdal.PushErrorHandler("CPLQuietErrorHandler")
        try:
            for name in BANDS[len(bands):]:
                with providers.attempt("microsoft", "image"):
                    values = scene_band(item["assets"][name], grid, signer)
                bands.append(values)
                if name == "qa_pixel" and not np.any(clear_quality(values) & grid["mask"]):
                    bands.extend(np.full(values.shape, 65535, dtype=np.uint16) for _ in BANDS[1:])
                    break
            break
        except _REMOTE_ERRORS as error:
            providers.check_storage(error)
            reason = describe_download_failure(error, LANDSAT_PROVIDER) or "The Landsat image is unreadable."
            detail = f"{name} · {reason}"
            if attempt == 2 or isinstance(error, DownloadFailed) or not providers.available("microsoft"):
                # The public mirror carries the same USGS processing releases for
                # many Iberian scenes. Never substitute a different acquisition.
                if landsat_look.mirror_band(item, name):
                    try:
                        _finish_from_mirror(item, grid, bands)
                        break
                    except _REMOTE_ERRORS as other:
                        providers.check_storage(other)
                        detail += " " + (describe_download_failure(other, "Digital Earth Africa")
                                         or "Digital Earth Africa could not supply the same band.")
                if providers.enabled() and landsat_look.usgs_configured():
                    _finish_from_usgs(item, grid, bands, detail)
                    break
                if providers.enabled():
                    detail += " USGS file fallback needs a USGS M2M token."
                failure = InvalidSourceFile if isinstance(error, InvalidSourceFile) else DownloadFailed
                raise failure(f"{item['id']} · {detail}") from None
        finally:
            gdal.PopErrorHandler()
        if on_retry:
            on_retry(item["id"], attempt + 2, detail)
        sleep(2 ** attempt)
    temporary = path.with_suffix(f".{uuid4().hex}.npz")
    try:
        np.savez_compressed(temporary, **dict(zip(BANDS, bands, strict=True)))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return bands


def _finish_from_mirror(item, grid, bands):
    for name in BANDS[len(bands):]:
        link = landsat_look.mirror_band(item, name)
        if not link:
            raise DownloadFailed("No matching Digital Earth Africa band.")
        with providers.attempt("deafrica", "image", fallback=True):
            values = _remote_band(link, grid)
        bands.append(values)
        if name == "qa_pixel" and not np.any(clear_quality(values) & grid["mask"]):
            bands.extend(np.full(values.shape, 65535, dtype=np.uint16) for _ in BANDS[1:])
            break


def _finish_from_usgs(item, grid, bands, detail):
    """Keep earlier bands from the same processing date. No credentials enter crop metadata."""
    remaining = BANDS[len(bands):]
    links = landsat_look.signed_bands([item["assets"][name] for name in remaining])
    try:
        for name in remaining:
            with providers.attempt("usgs", "image", fallback=True):
                values = _remote_band(next(links), grid)
            bands.append(values)
            if name == "qa_pixel" and not np.any(clear_quality(values) & grid["mask"]):
                bands.extend(np.full(values.shape, 65535, dtype=np.uint16) for _ in BANDS[1:])
                break
    except _REMOTE_ERRORS as error:
        providers.check_storage(error)
        reason = describe_download_failure(error, "USGS Landsat") or "USGS could not supply this Landsat band."
        raise DownloadFailed(f"{item['id']} · {detail} {reason}") from None


def surface_ndvi(bands, mask):
    quality, saturation, red, nir = bands
    clear = mask & clear_quality(quality) & (saturation == 0) & (red > 0) & (nir > 0)
    clear &= (red < 65535) & (nir < 65535)
    r = red.astype(np.float32) * np.float32(0.0000275) - np.float32(0.2)
    n = nir.astype(np.float32) * np.float32(0.0000275) - np.float32(0.2)
    ndvi = normalized_difference(n, r, clear & ((n + r) > 0))
    ndvi[~valid(ndvi)] = NODATA
    return ndvi


def scene_ndvi(item, *, folder, grid, signer):
    bands = cropped_bands(item, folder, grid, signer)
    return surface_ndvi(bands, grid["mask"])


def crop_folder(root, base):
    directory = root / DIRECTORY / "landsat" / signature(base["boundary"])
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def daily_observations(items, read, executor):
    """Combine overlapping same-day scenes so a date has one vote in the monthly median."""
    from itertools import groupby

    work = zip(items, executor.map(read, items), strict=True)
    for day, group in groupby(work, key=lambda item: item[0]["date"]):
        usable = [(scene, array) for scene, array in group if np.any(valid(array))]
        if usable:
            raster = usable[0][1] if len(usable) == 1 else median_clear(np.stack([array for _, array in usable]))
            yield date.fromisoformat(day), raster, [source_info(scene) for scene, _ in usable]


def source_info(item):
    return {name: item[name] for name in ("id", "platform", "datetime")}


def month_windows():
    for year in range(START.year, END.year + 1):
        for month in range(1, 13):
            yield date(year, month, 1), date(year, month, monthrange(year, month)[1])


def monthly_values(grid, observations, first, last):
    shape = grid["mask"].shape
    ndvi = np.full(shape, NODATA, dtype=np.float32)
    count = np.zeros(shape, dtype=np.float32)
    first_day = ndvi.copy()
    last_day = ndvi.copy()
    if observations:
        stack = np.stack([array for _, array, _ in observations])
        ndvi = median_clear(stack)
        ndvi[~valid(ndvi)] = NODATA
        for (day, _, _), array in zip(observations, stack, strict=True):
            support = valid(array)
            offset = (day - ORIGIN).days
            first_day[support & (count == 0)] = offset
            last_day[support] = offset
            count[support] += 1
    count[~grid["mask"]] = NODATA
    dataset = make_raster(grid["bounds"], np.stack([ndvi, count, first_day, last_day]),
                          names=["NDVI", "Clear observation dates", "First source day", "Last source day"],
                          units=["dimensionless", "dates", f"days since {ORIGIN}", f"days since {ORIGIN}"])
    dataset.SetMetadata({"METHOD": VERSION, "WINDOW_START": str(first), "WINDOW_END": str(last)})
    return dataset, int(np.count_nonzero(valid(ndvi)))


def monthly_frame(writer, base, grid, first, last, scenes, read, executor):
    key = signature([VERSION, base["boundary"], [item["id"] for item in scenes]])
    asset = f"ndvi-history-{first}-{key}"
    if cached := writer.asset(asset):
        return cached
    observations = list(daily_observations(scenes, read, executor))
    dataset, observed = monthly_values(grid, observations, first, last)
    total = int(grid["mask"].sum())
    spec = frame(str(first + (last - first) // 2), periodStart=str(first), periodEnd=str(last),
                 interval="month", coverage=round(100 * observed / total, 2), dataSource=SOURCE,
                 sourceDates=[str(day) for day, _, _ in observations],
                 acquisitions=[item for _, _, items in observations for item in items],
                 ndviQuality={"observed": observed, "estimated": 0, "missing": total - observed, "areaPixels": total})
    if not observed:
        from geodata import keep_values

        empty = {**spec, "asset": asset, "minZoom": 7, "maxZoom": MAX_ZOOM,
                 "values": keep_values(writer.target, asset, dataset)}
        with writer.write_asset(asset, empty, allow_empty=True):
            pass
        return empty
    return pack_raster(writer, asset, dataset, spec, base["bounds"], MAX_ZOOM, palette=NDVI)


def overlap_check(root, base, grid, read, executor):
    # One near-contemporaneous same-month pair per month. Landsat 8 avoids Landsat 7 scan-line artifacts.
    from ndvi_extras import with_extra_observations
    from ndvi_fill import observations

    first, last = date(2017, 1, 1), date(2017, 12, 31)
    source = with_extra_observations(root, base)
    originals = [item for item in observations(source) if str(first) <= item["captured"] <= str(last)]
    if not originals:
        return {"pairs": [], "method": "Landsat 8 and clear Sentinel-2 acquisitions within three days"}
    scenes = [item for item in catalog(root, base, first, last) if item["platform"] == "landsat-8"]
    pairs = []
    for month in range(1, 13):
        candidates = []
        for sentinel in originals:
            sentinel_day = date.fromisoformat(sentinel["captured"])
            if sentinel_day.month != month:
                continue
            for scene in scenes:
                days = abs((sentinel_day - date.fromisoformat(scene["date"])).days)
                if days <= 3:
                    candidates.append((days, -sentinel.get("coverage", 0), scene["id"], scene, sentinel))
        for _, _, _, scene, sentinel in sorted(candidates, key=lambda item: item[:3]):
            landsat = executor.submit(read, scene).result()
            s2 = from_saved(root, sentinel, grid)
            paired = valid(landsat) & valid(s2)
            cells = int(paired.sum())
            if cells >= 0.1 * grid["mask"].sum():
                difference = landsat[paired] - s2[paired]
                pairs.append({"landsat": scene["date"], "sentinel": sentinel["captured"], "pairedCells": cells,
                              "mean": round(float(difference.mean()), 4), "median": round(float(np.median(difference)), 4)})
                break
    return {"pairs": pairs, "mean": round(float(np.mean([item["mean"] for item in pairs])), 4) if pairs else None,
            "method": "Landsat 8 minus Sentinel-2 NDVI within three days at paired clear 30 m pixels", "adjusted": False}


def build_history(root, base, grid, progress):
    folder = crop_folder(root, base)
    read = partial(scene_ndvi, folder=folder, grid=grid, signer=PublicAssetSigner())
    windows = list(month_windows())
    outputs = []
    items = []
    progress(stage="Preparing monthly Landsat NDVI", done=0, total=len(windows))
    with archive_writer(root / HISTORY) as writer, ThreadPoolExecutor(max_workers=WORKERS) as executor:
        for index, (first, last) in enumerate(windows, 1):
            if first.month == 1:
                if shutil.disk_usage(root).free < 2 * 1024**3:
                    raise ValueError("Disk space is low. Completed months are stored for resume.")
                items = catalog(root, base, first, date(first.year, 12, 31))
            progress(stage="Preparing monthly Landsat NDVI", done=index - 1, total=len(windows), detail=str(first)[:7])
            scenes = [item for item in items if str(first) <= item["date"] <= str(last)]
            product = monthly_frame(writer, base, grid, first, last, scenes, read, executor)
            outputs.append(product)
            log_message(f"Prepared Landsat month {index}/108 · {first:%Y-%m} · {product['coverage']:.1f}% clear coverage.")
        progress(stage="Checking the Landsat to Sentinel-2 transition", done=len(windows), total=len(windows))
        validation = overlap_check(root, base, grid, read, executor)
        note = ("Monthly median of clear observed Landsat dates at 30 m. Cloud, shadow, snow, saturated pixels and "
                "scan-line gaps are masked. Unsupported pixels stay blank. Earlier and later missions can differ in response.")
        product = layer(HISTORY_LAYER, "Historical Landsat NDVI", GROUP_VEGETATION, "satellite", outputs,
                        SOURCE, SOURCE_URL, note=note, resolution=30, legend=ramp_legend(NDVI, "NDVI"))
        writer.publish({"title": "Andarax historical Landsat NDVI", "layers": [product], "base": HISTORY_LAYER,
                        "boundary": base["boundary"], "bounds": base["bounds"], "coverage": [[str(START), str(END)]],
                        "start": str(START), "end": str(END), "overlap": validation,
                        "revision": signature([VERSION, [item["asset"] for item in outputs], validation])})
        return validation
