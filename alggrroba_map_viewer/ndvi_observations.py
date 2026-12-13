"""Read and cache dated clear NDVI observations on Andarax's 30 m grid."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import json
import os
from urllib.parse import urlsplit
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from download_failure import DownloadFailed, describe_download_failure
from geodata import ANALYSIS_CRS, NODATA, crs, make_raster, raster_bounds
from landsat_gap_screen import PublicAssetSigner
from ndvi_extras import with_extra_observations
from ndvi_fill import observations
from ndvi_reconstruction import median_clear, valid
from ndvi_series import MIRROR_START, REPORTS, START
from regional import normalized_difference
from satellite_import import read_record, write_record
from satellite_inventory import PLANETARY, pages
from satellite_progress import log_message

NASA = "https://cmr.earthdata.nasa.gov/stac/LPCLOUD/search"
PC = PLANETARY + "/stac/v1/search"
HLS_URL = "https://hls.gsfc.nasa.gov/data-products/"
HLS_NIR = {"L30": "B05", "S30": "B8A"}
HLS_VERSION = "hls-v2-ndvi-1"
SAVED_VERSION = "sentinel-average-6-of-9-v1"


def source_start(source, earthdata):
    return MIRROR_START if source == "hls" and not earthdata else START


def signature(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def clear_hls_pixels(quality):
    # Fmask bits 1–5 mark clouds, adjacency, shadows, snow/ice and water.
    return ((quality & 0x3e) == 0) & ((quality & 0xc0) != 0xc0)


def resample(source, grid, *, nodata=NODATA, factor=1):
    return gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=grid["bounds"],
                     width=grid["width"] * factor, height=grid["height"] * factor,
                     dstNodata=nodata, resampleAlg="near").ReadAsArray()


def open_local(root, value):
    path = (root / value["path"]).resolve()
    if not path.is_relative_to((root / "values").resolve()) or path.suffix != ".tif":
        raise ValueError(f"Invalid source raster {path.name}.")
    return gdal.Open(str(path))


def from_saved(root, entry, grid):
    with open_local(root, entry["values"]) as source:
        pixels = resample(source, grid, factor=3)
    blocks = pixels.reshape(grid["height"], 3, grid["width"], 3)
    clear = valid(blocks)
    count = clear.sum(axis=(1, 3))
    total = np.sum(blocks, axis=(1, 3), where=clear, dtype=np.float32)
    result = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
    # A handful of valid subpixels should not stand in for the whole 30 m cell.
    np.divide(total, count, where=grid["mask"] & (count >= 6), out=result)
    return result


@contextmanager
def remote_band(asset, signer, earthdata):
    address = urlsplit(asset)
    if earthdata and (address.netloc != "data.lpdaac.earthdatacloud.nasa.gov" or address.scheme != "https"):
        raise ValueError("Unexpected Earthdata band address.")
    provider = "NASA Earthdata" if earthdata else "Microsoft Planetary Computer"
    # Keep SAS strings and access tokens out of errors and job logs.
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    options = {}
    if earthdata:
        # LP DAAC's signed redirects can reject HEAD even when range GETs succeed.
        options = {
            "GDAL_HTTP_HEADERS": f"Authorization: Bearer {earthdata}",
            "CPL_VSIL_CURL_USE_HEAD": "NO",
            "CPL_VSIL_CURL_AUTHORIZATION_HEADER_ALLOWED_IF_REDIRECT": "IF_SAME_HOST",
        }
    try:
        path = asset if earthdata else signer.sign(asset)
        with gdal.config_options(options, thread_local=True), gdal.Open("/vsicurl/" + path) as source:
            yield source
    except (OSError, RuntimeError) as error:
        detail = describe_download_failure(error, provider, earthdata=bool(earthdata))
        raise DownloadFailed(detail or f"{provider} did not supply a readable HLS image. Retry the download.") from None
    finally:
        gdal.PopErrorHandler()


def hls_day(granules, grid, signer, earthdata):
    # Mosaic overlapping tiles of each platform before combining platforms.
    platforms = {}
    for scene in granules:
        key = scene["kind"], scene["platform"]
        if key not in platforms:
            platforms[key] = np.full(grid["mask"].shape, NODATA, dtype=np.float32)
        platform = platforms[key]
        try:
            with remote_band(scene["assets"]["Fmask"], signer, earthdata) as source:
                clear = grid["mask"] & ~valid(platform) & clear_hls_pixels(resample(source, grid, nodata=255))
            if not clear.any():
                continue
            with remote_band(scene["assets"]["B04"], signer, earthdata) as source:
                red = resample(source, grid).astype(np.float32)
            with remote_band(scene["assets"][HLS_NIR[scene["kind"]]], signer, earthdata) as source:
                nir = resample(source, grid).astype(np.float32)
        except DownloadFailed as error:
            raise DownloadFailed(f"{error} Scene {scene['id']}.") from None
        # Both HLS reflectance bands have the same scale (0.0001) and zero offset.
        values = normalized_difference(nir, red, clear & (red >= 0) & (nir >= 0))
        np.copyto(platform, values, where=valid(values))
    sensor_values = {}
    for kind in HLS_NIR:
        members = [array for (sensor, _), array in platforms.items() if sensor == kind]
        if members:
            sensor_values[kind] = members[0] if len(members) == 1 else median_clear(np.stack(members))
    paired = None
    if len(sensor_values) == 2:
        landsat, sentinel = sensor_values["L30"], sensor_values["S30"]
        common = valid(landsat) & valid(sentinel)
        if common.any():
            difference = landsat[common] - sentinel[common]
            paired = {"pixels": int(common.sum()), "landsatMinusSentinel": round(float(difference.mean()), 5),
                      "meanAbsoluteDifference": round(float(np.abs(difference).mean()), 5)}
    if len(platforms) == 1:
        return next(iter(platforms.values())), paired
    combined = median_clear(np.stack(list(platforms.values())))
    return np.where(np.isfinite(combined), combined, NODATA), paired


def hls_catalogue(base, first, last, earthdata, *, progress=None):
    years = range(first.year, last.year + 1)
    endpoint = NASA if earthdata else PC
    collections = ["HLSL30_2.0", "HLSS30_2.0"] if earthdata else ["hls2-l30", "hls2-s30"]
    # Large NASA STAC pages can fail at the gateway while smaller pages succeed.
    page_size = 24 if earthdata else 100

    def read_year(year):
        study = ogr.CreateGeometryFromJson(json.dumps(base["boundary"]))
        start, end = max(first, date(year, 1, 1)), min(last, date(year, 12, 31))
        query = {"collections": collections, "bbox": base["bounds"], "limit": page_size,
                 "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z"}
        result = {}
        for item in pages(endpoint, query):
            if not study.Intersects(ogr.CreateGeometryFromJson(json.dumps(item["geometry"]))):
                continue
            props = item["properties"]
            acquired = date.fromisoformat(props["datetime"][:10])
            if not start <= acquired <= end:
                continue
            kind = item["id"].split(".")[1]
            assets = {name: item["assets"][name]["href"] for name in ("Fmask", "B04", HLS_NIR[kind])}
            result.setdefault(acquired, []).append({"id": item["id"], "platform": props.get("platform") or kind,
                                                      "kind": kind, "assets": assets})
        return result

    status = {"stage": "Finding HLS acquisitions", "total": len(years), "progressUnit": "HLS catalogue years checked"}
    if progress is not None:
        progress(**status, done=0)
    acquired = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        for checked, (year, result) in enumerate(zip(years, executor.map(read_year, years)), 1):
            acquired.update(result)
            log_message(f"Found {len(result):,} HLS acquisition dates in {year}.")
            if progress is not None:
                progress(**status, done=checked, detail=f"Through {year}")
    return {day: sorted({scene["id"]: scene for scene in items}.values(), key=lambda scene: scene["id"])
            for day, items in acquired.items()}


def save_daily(path, grid, values):
    temporary = path.with_name(f".{uuid4().hex}.tif")
    try:
        raster = make_raster(grid["bounds"], values, names=["Clear daily NDVI"], units=["dimensionless"])
        output = gdal.Translate(str(temporary), raster, format="COG",
                                creationOptions=["COMPRESS=ZSTD", "PREDICTOR=FLOATING_POINT", "OVERVIEWS=NONE"])
        output = None
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_hls_cache(root, metadata, grid, source_ids=None):
    """Check a daily record in the selected HLS version and boundary folder."""
    try:
        record = read_record(metadata)
        if not isinstance(record, dict):
            return None
        scenes = record.get("sourceIds")
        if not isinstance(scenes, list) or not scenes or not all(isinstance(s, str) and s for s in scenes):
            return None
        # NASA and the mirror use the same granule IDs, including the product
        # version. Neither scene order nor duplicate catalogue hits matter.
        ids = sorted(set(scenes))
        if source_ids is not None and ids != sorted(set(source_ids)):
            return None
        count = record.get("clearPixels")
        if type(count) is not int or count < 0:
            return None
        record["sourceIds"] = ids
        if not count:
            return record if "raster" in record and record["raster"] is None else None
        path = metadata.with_suffix(".tif")
        if record.get("raster") != path.relative_to(root).as_posix() or not path.is_file() or path.is_symlink():
            return None
        # A readable header alone is insufficient: an interrupted crop can
        # still have a valid grid but be missing one or more compressed tiles.
        with gdal.quiet_errors(), gdal.OpenEx(str(path), gdal.OF_RASTER, ["GTiff"]) as raster:
            ref = raster.GetSpatialRef()
            if (raster.RasterCount != 1 or raster.RasterXSize != grid["width"] or raster.RasterYSize != grid["height"]
                    or not ref or not ref.IsSame(crs(ANALYSIS_CRS))
                    or not np.allclose(raster_bounds(raster), grid["bounds"], rtol=0, atol=1e-5)):
                return None
            pixels = raster.GetRasterBand(1).ReadAsArray()
        clear = valid(pixels)
        if count != np.count_nonzero(clear) or np.any(clear & ~grid["mask"]):
            return None
        return record
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def prepare_observations(root, base, mode, grid, first, last, progress, earthdata):
    boundary = signature(base["boundary"])
    version = HLS_VERSION if mode == "hls" else SAVED_VERSION
    folder = root / REPORTS / version / boundary
    folder.mkdir(parents=True, exist_ok=True)
    signer = PublicAssetSigner() if mode == "hls" and not earthdata else None
    if mode == "hls":
        # Index once. Older manifests can use a digest of a different ordering
        # of precisely the same scene IDs. Always try the current digest first.
        by_day = {}
        for metadata in folder.glob("????-??-??-*.json"):
            by_day.setdefault(metadata.name[:10], []).append(metadata)
        provider = "NASA Earthdata" if earthdata else "Microsoft Planetary Computer"
        try:
            acquired = hls_catalogue(base, first, last, earthdata, progress=progress)
        except (KeyError, OSError, RuntimeError, ValueError) as error:
            detail = describe_download_failure(error, provider, earthdata=bool(earthdata))
            raise DownloadFailed(detail or f"{provider} did not supply a readable HLS catalogue. Retry the download.") from None
    else:
        acquired = {date.fromisoformat(item["captured"]): item
                    for item in observations(with_extra_observations(root, base))
                    if first <= date.fromisoformat(item["captured"]) <= last}

    def prepare(entry):
        day, items = entry
        identities = sorted({scene["id"] for scene in items}) if mode == "hls" else [items["values"]["path"]]
        path = folder / f"{day}-{signature(identities)}.tif"
        metadata = path.with_suffix(".json")
        if mode == "hls":
            candidates = [metadata, *sorted(by_day.get(str(day), ()))]
            for candidate in dict.fromkeys(candidates):
                if cached := read_hls_cache(root, candidate, grid, identities):
                    return day, cached, True
            values, paired = hls_day(items, grid, signer, earthdata)
            provenance = {"sourceIds": identities, "sensorComparison": paired}
        else:
            cached = read_record(metadata)
            if cached and (not cached["clearPixels"] or path.is_file()):
                return day, cached, True
            values = from_saved(root, items, grid)
            provenance = {"sourceIds": items.get("sourceIds", identities), "inputRaster": items["values"]["path"]}
        pixels = int(np.count_nonzero(valid(values)))
        result = {"raster": path.relative_to(root).as_posix() if pixels else None, "clearPixels": pixels, **provenance}
        if pixels:
            save_daily(path, grid, values)
        write_record(metadata, result)
        return day, result, False

    if not acquired:
        raise ValueError("There are no observations in this date range.")
    ordered = sorted(acquired.items())
    dates = []
    phase = {"stage": "Preparing HLS observations" if mode == "hls" else "Preparing saved Sentinel-2 observations",
             "total": len(ordered),
             "progressUnit": "HLS acquisition dates prepared" if mode == "hls" else "saved Sentinel-2 dates prepared"}
    if mode == "hls":
        phase.update(hlsReused=0, hlsPrepared=0)
    progress(**phase, done=0)
    # Limit the in-flight window. A retry reuses completed dated crops.
    with ThreadPoolExecutor(max_workers=3 if mode == "hls" else 2) as executor:
        for offset in range(0, len(ordered), 12):
            for number, result in enumerate(executor.map(prepare, ordered[offset:offset + 12]), offset + 1):
                day, entry, reused = result
                if mode == "hls":
                    phase["hlsReused" if reused else "hlsPrepared"] += 1
                dates.append((day, entry))
                progress(**phase, done=number, detail=str(day))
                if number == 1 or number % 12 == 0:
                    log_message(f"Prepared {number:,} of {len(ordered):,} observation dates through {day}.")
    return dates
