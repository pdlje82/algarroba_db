"""Prepare the Andarax three-day NDVI series and its validation report."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache, partial
import json
import shutil
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr

from alhama import GROUP_VEGETATION, frame, layer
from archive import ArchiveWriter, read_manifest
from earthdata import earthdata_token
from geodata import ANALYSIS_CRS, NDVI, NODATA, geometry_bounds, keep_values, make_raster, pack_raster, ramp_legend, transform_geometry
from ndvi_observations import HLS_URL, open_local, prepare_observations, resample, signature, source_start
from ndvi_reconstruction import Reconstruction, periods, season, validate
from ndvi_series import MAX_SPAN, METHOD, PERIOD_DAYS, REPORTS, START, layer_id, report_name
from regional import STAC, grid_for
from satellite_import import write_record
from satellite_progress import log_message

MAX_ZOOM = 12
BANDS = ["NDVI", "Evidence (0 missing, 1 observed, 2 interpolated)", "First source day", "Last source day",
         "Clear observation dates in the window", "Estimated mean absolute error"]
UNITS = ["dimensionless", "class", f"days since {START}", f"days since {START}", "dates", "NDVI"]


def read_crop(root, relative, width=None, height=None):
    with gdal.Open(str(root / relative)) as source:
        if width is None:
            return source.ReadAsArray()
        return source.ReadAsArray(buf_xsize=width, buf_ysize=height).ravel()


def sample_elevation(root, base, grid, width, height):
    # The existing elevation product, when available, may cover only part of Andarax.
    manifests = [base]
    regional = root / "al20.sqlite"
    if regional.is_file():
        manifests.append(read_manifest(regional))
    for manifest in manifests:
        elevation = next((item["frames"][0].get("values") for item in manifest["layers"]
                          if item["id"] == "elevation" and item["frames"]), None)
        if elevation and (root / elevation["path"]).is_file():
            with open_local(root, elevation) as source:
                aligned = resample(source, {**grid, "width": width, "height": height})
            return aligned.ravel()
    return None


def calibrate(root, dated, base, grid):
    width, height = min(96, grid["width"]), min(48, grid["height"])
    samples = np.stack([read_crop(root, item, width, height) for _, item in dated])
    terrain = sample_elevation(root, base, grid, width, height)
    return validate([day for day, _ in dated], samples, terrain)


def frame_raster(grid, array, metadata):
    dataset = make_raster(grid["bounds"], array, names=BANDS, units=UNITS)
    dataset.SetMetadata({key: str(value) for key, value in metadata.items()})
    return dataset


def summarize(evidence, total):
    observed = int(np.count_nonzero(evidence == 1))
    estimated = int(np.count_nonzero(evidence == 2))
    return {"observed": observed, "estimated": estimated, "missing": total - observed - estimated, "areaPixels": total}


def empty_asset(writer, asset, grid, array, metadata):
    cached = writer.asset(asset)
    if cached:
        return cached
    dataset = frame_raster(grid, array, metadata)
    spec = {"asset": asset, "minZoom": 7, "maxZoom": MAX_ZOOM, "values": keep_values(writer.target, asset, dataset)}
    with writer.write_asset(asset, spec, allow_empty=True):
        pass
    return spec


def render_series(writer, dated, dates, grid, base, prefix, errors, start, through, progress):
    allowed = int(np.count_nonzero(grid["mask"]))
    if not allowed:
        raise ValueError("The study area has no 30 m grid cells.")
    available_days = [day for day, _ in dated]
    fingerprints = {day: item["raster"] for day, item in dates}
    read = lru_cache(maxsize=24)(partial(read_crop, writer.target.parent))
    reconstruction = Reconstruction(dated, read, grid["mask"])
    metadata = {"METHOD": METHOD, "SOURCE_DAY_ORIGIN": START, "OUTPUT_STEP_DAYS": PERIOD_DAYS,
                "MAX_OBSERVATION_SPAN_DAYS": MAX_SPAN, "SOURCE_PRODUCT": prefix}
    frames = []
    boundary = base["boundary"]
    blank_asset = f"{prefix}-empty-{signature([METHOD, boundary])}"
    windows = list(periods(start, through))
    phase = {"stage": "Rendering three-day maps", "total": len(windows), "progressUnit": "three-day maps rendered"}
    progress(**phase, done=0)
    for number, (first, last, center) in enumerate(windows, 1):
        window = {"captured": str(center), "periodStart": str(first), "periodEnd": str(last), "interval": "3-day"}
        local_errors = errors[season(center)]
        lower, upper = first - timedelta(days=MAX_SPAN), last + timedelta(days=MAX_SPAN)
        nearby = [fingerprints[day] for day in available_days if lower <= day <= upper]
        key = signature([METHOD, boundary, window, local_errors, nearby])
        asset = f"{prefix}-{first}-{key}"
        found = writer.asset(asset)
        # Even cached periods advance the reconstruction's preceding observations.
        array = reconstruction.estimate(first, last, center, local_errors, render=found is None)
        if found is None:
            if number % 12 == 1 and shutil.disk_usage(writer.target.parent).free < 2 * 1024**3:
                raise ValueError("Disk space is low. Finished three-day maps have been saved for resume.")
            quality = summarize(array[1], allowed)
            spec = frame(str(center), **{key: value for key, value in window.items() if key != "captured"},
                         coverage=round(100 * (1 - quality["missing"] / allowed), 2), ndviQuality=quality)
            if quality["missing"] == allowed:
                blank = empty_asset(writer, blank_asset, grid, array, metadata)
                found = {**blank, **spec}
            else:
                dataset = frame_raster(grid, array, {**metadata, "WINDOW_START": first, "WINDOW_END": last,
                                                     "REFERENCE_DATE": center})
                found = pack_raster(writer, asset, dataset, spec, base["bounds"], MAX_ZOOM, palette=NDVI)
        frames.append(found)
        if number == 1 or number % 12 == 0 or number == len(windows):
            progress(**phase, done=number, detail=str(first))
            log_message(f"Rendered {number:,} of {len(windows):,} three-day maps through {last}.")
    return frames


def build_series(root, target, source, requested_start, through, *, title):
    base = read_manifest(root / "andarax.sqlite")
    earthdata = earthdata_token() if source == "hls" else ""
    earliest = source_start(source, earthdata)
    start = requested_start or earliest
    if start < earliest:
        detail = " Earlier NASA HLS data requires a token in the local earthdata-token.txt file." if source == "hls" and not earthdata else ""
        raise ValueError(f"{title} starts on {earliest}.{detail}")
    if through < start:
        raise ValueError("The last date must be on or after the first date.")
    if target.is_file():
        published = read_manifest(target)
        if str(start) > published["start"] or str(through) < published["end"]:
            raise ValueError("This date range would replace a longer published series. Use the full date range.")
    cutline = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    grid = grid_for({"utm": geometry_bounds(cutline), "cutline": cutline}, 30)
    prefix = layer_id(source)
    status_path = root / REPORTS / f"{source}-progress.json"
    status_path.parent.mkdir(parents=True, exist_ok=True)
    updated = {"start": str(start), "through": str(through), "state": "running", "source": source}

    def progress(**fields):
        updated.update({"done": 0, "total": 0, "detail": None, "progressUnit": None, **fields})
        write_record(status_path, updated)

    progress(stage="Preparing the study grid")
    try:
        dates = prepare_observations(root, base, source, grid, max(earliest, start - timedelta(days=MAX_SPAN)),
                                     through, progress, earthdata)
        dated = [(day, item["raster"]) for day, item in dates if item["raster"]]
        if not dated:
            raise ValueError("The requested observations contain no usable pixels on the study grid.")
        progress(stage="Validating short-gap estimates")
        errors, report = calibrate(root, dated, base, grid)
        source_note = "NASA Harmonized Landsat and Sentinel-2 v2.0" if source == "hls" else "Saved Copernicus Sentinel-2"
        note = ("Median of clear dates in each three-day window. Missing pixels use the nearest clear observations "
                "on either side, within a 28-day span. Gaps without a supported estimate stay empty.")
        if source == "saved":
            note += " Uses the acquisition dates already saved locally."
        provider = ("earthdata" if earthdata else "public-mirror") if source == "hls" else "saved"
        revision = uuid4().hex[:16]
        result = {**report, "method": METHOD, "source": source_note, "sourceArchive": provider,
                  "windowDays": PERIOD_DAYS, "maxSpanDays": MAX_SPAN, "start": str(start), "through": str(through),
                  "sourceDates": [{"date": str(day), **item} for day, item in dates]}
        archive_started = target.is_file()
        with ArchiveWriter(target, append=archive_started, resume=not archive_started) as writer:
            frames = render_series(writer, dated, dates, grid, base, prefix, errors, start, through, progress)
            layer_entry = layer(prefix, title, GROUP_VEGETATION, "satellite", frames, source_note,
                                HLS_URL if source == "hls" else STAC, resolution="30 m", legend=ramp_legend(NDVI), note=note,
                                ndviSeries={"days": PERIOD_DAYS, "maxSpan": MAX_SPAN, "report": report_name(source, revision),
                                            "sourceArchive": provider, "acquisitionDates": len(dates), "testYears": report["testYears"]})
            manifest = {key: base[key] for key in ("title", "bounds", "boundary")} | {
                "start": str(start), "end": str(through), "coverage": [[str(start), str(through)]],
                "base": prefix, "defaultLayer": prefix, "revision": revision, "layers": [layer_entry],
                "preparedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            # Checkpoints persist throughout preparation. Publish the entire time axis together.
            write_record(root / REPORTS / report_name(source, revision), result)
            writer.publish(manifest)
        progress(state="complete", stage="Three-day series ready", done=len(frames), total=len(frames),
                 progressUnit="three-day maps published", detail=str(through), revision=revision)
        log_message(f"Published {len(frames):,} three-day maps from {len(dated):,} dates with clear observations.")
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        progress(state="failed", stage="Preparation stopped", detail=str(error).splitlines()[0][:240])
        raise
