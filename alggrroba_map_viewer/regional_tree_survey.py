"""Resume IGN's first vegetation-height survey for the approved mainland.

The IGN WCS GetCapabilities abstract explicitly identifies mdsn_v025 as
first-coverage LiDAR. Only use the AND SE flight area, dated Dec 2014 –
Jan 2015 at https://pnoa.ign.es/pnoa-lidar/primera-cobertura. The neighbouring
AND NE block was flown earlier, and a WCS tile alone does not date a pixel.
"""
from pathlib import Path
import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from http.client import IncompleteRead
from xml.etree import ElementTree

import numpy as np
from osgeo import gdal, ogr

from archive import checksum, preparation_lock, read_record, write_record
from eco_structure_survey import WCS, _wcs_tile
from geodata import ANALYSIS_CRS, NODATA, crs, rectangle
from provider_status import _retry_after
from regional_jobs import space
from regional_runtime import APPROVED
from regional_survey_status import LOCK, MOSAIC, PILOT, REPORT, TILES, progress_info, status
from regional_tree_mask import footprint, read_mask

FLIGHT = Path(__file__).parent / "data/ign-and-se.json"
BOUNDARY = Path("regional/municipalities.geojson")
# The original two wildfire sites use 3 km windows aligned to this 10 m grid.
X, Y, STEP = 523590, 4086810, 300


def _layout(root):
    areas = read_record(root / BOUNDARY).get("features", [])
    if set(APPROVED) != {f["properties"]["id"] for f in areas if f["properties"].get("proposed")}:
        raise ValueError("Prepare all approved municipal boundaries before acquiring IGN heights.")
    bounds, land = footprint(root)
    flight = read_record(FLIGHT)
    if not rectangle(flight["clipBounds"]).Contains(land):
        raise ValueError("The study area extends outside the checked IGN flight index.")
    outline = ogr.CreateGeometryFromJson(json.dumps(flight["geometry"]))
    region = land.Intersection(outline)
    if region.IsEmpty():
        raise ValueError("No land inside the IGN Andalucía southeast survey.")
    mask = read_mask(region, bounds)
    count = int(read_mask(land, bounds).sum())
    west, south, east, north = bounds
    stride = STEP * 10
    start_x = X + (west - X) // stride * stride
    start_y = Y - (Y - north) // stride * stride
    windows = []
    for y in range(start_y, south, -stride):
        for x in range(start_x, east, stride):
            # Local and mosaic offsets differ on windows that straddle the grid edge.
            row, col = (north - y) // 10, (x - west) // 10
            top, left = max(0, row), max(0, col)
            use = mask[top:row+STEP, left:col+STEP]
            if use.any():
                path = root / TILES / f"{x}-{y}-{STEP}.tif"
                if not path.is_file() and (root / PILOT / path.name).is_file():
                    path = root / PILOT / path.name
                windows.append((path, x, y, top, left, top-row, left-col, use))
    if not windows:
        raise ValueError("No usable IGN survey windows in this study area.")
    return bounds, count, windows


def plan(root):
    root = Path(root)
    _, _, windows = _layout(root)
    saved = sum(path.is_file() for path, *_ in windows)
    return dict(total=len(windows), saved=saved, missing=len(windows)-saved,
                estimatedBytes=(len(windows)-saved)*5_800_000, ready=status(root)["ready"])


def _request(url, query, *, timeout):
    request = Request(url + "?" + urlencode(query, doseq=True),
                      headers={"User-Agent": "Algarroba-map-viewer/0.1"})
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(8_000_001)
        if response.status != 200 or len(raw) > 8_000_000:
            raise ValueError("Unexpected IGN coverage response.")
        if response.headers.get("Content-Length") and len(raw) != int(response.headers["Content-Length"]):
            raise ConnectionError("The IGN coverage response was interrupted.")
        return raw


def _first_coverage(report):
    query = {"SERVICE": "WCS", "VERSION": "2.0.1", "REQUEST": "GetCapabilities"}
    doc = _retry(lambda: ElementTree.fromstring(_request(WCS, query, timeout=30)), report)
    abstract = " ".join(n.text or "" for n in doc.findall(".//{*}Abstract")).casefold()
    ids = {n.text for n in doc.findall(".//{*}CoverageId")}
    if "mdsn_v025" not in ids or "1ª cobertura" not in abstract or "vegetación" not in abstract:
        raise ValueError("Verify the first IGN LiDAR edition before importing heights.")


def _retry(action, report):
    # Only one request at a time. Honour Retry-After even when the regional
    # monthly satellite monitor is running in a different process.
    for attempt in range(5):
        try:
            return action()
        except (URLError, TimeoutError, ConnectionError, IncompleteRead, ElementTree.ParseError,
                RuntimeError, ValueError) as error:
            code = error.code if isinstance(error, HTTPError) else None
            if (code and code not in (408, 429, 500, 502, 503, 504)) or attempt == 4:
                raise
            delay = max(_retry_after(error), (30 if code == 429 else 3) * 2**attempt)
            reason = f"HTTP {code}" if code else type(error).__name__
            report("Waiting for IGN", f"{reason} · retry in {delay} s")
            time.sleep(delay)


def _read(path, x, y):
    with gdal.Open(str(path)) as ds:
        if (ds.RasterCount != 1 or ds.RasterXSize != STEP*4 or ds.RasterYSize != STEP*4
                or ds.GetGeoTransform() != (x, 2.5, 0, y, 0, -2.5)
                or ds.GetSpatialRef() is None or ds.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)):
            raise ValueError("Incorrect IGN grid in saved height tile.")
        band = ds.GetRasterBand(1)
        if band.GetNoDataValue() != NODATA or band.GetUnitType() != "m":
            raise ValueError("Unknown IGN height units or missing-data code.")
        a = band.ReadAsArray()
    if not np.all((a == NODATA) | ((a > 0) & (a <= 80))):
        raise ValueError("Invalid cached vegetation height.")
    return a.reshape(STEP, 4, STEP, 4).max(axis=(1, 3))


def _build(root, target, bounds, windows, report):
    west, south, east, north = bounds
    width, height = (east-west)//10, (north-south)//10
    checked = False
    valid = 0
    with gdal.GetDriverByName("GTiff").Create(str(target), width, height, 1, gdal.GDT_Float32,
            options=["TILED=YES", "COMPRESS=ZSTD", "PREDICTOR=3", "SPARSE_OK=YES"]) as ds:
        ds.SetProjection(crs(ANALYSIS_CRS).ExportToWkt())
        ds.SetGeoTransform((west, 10, 0, north, 0, -10))
        ds.SetMetadata({"CREDIT": "IGN PNOA-LiDAR · CC BY 4.0", "SURVEY": "AND SE 2014-12 to 2015-01",
                        "SOURCE": WCS, "COVERAGE": "mdsn_v025", "METHOD": "max positive 2.5 m return"})
        band = ds.GetRasterBand(1)
        band.SetUnitType("m")
        band.SetDescription("Vegetation height · Dec 2014 – Jan 2015")
        band.SetNoDataValue(NODATA)
        # Read all reusable tiles first. On interruption the next run sees
        # only validated, atomically saved raw crops, never a partial mosaic.
        for i, (path, x, y, row, col, r, c, use) in enumerate(sorted(windows, key=lambda w: not w[0].is_file())):
            values = None
            if path.is_file():
                try:
                    values = _read(path, x, y)
                except (RuntimeError, ValueError):
                    report("Repairing an invalid IGN tile", path.stem, i)
            if values is None:
                if not checked:
                    report("Verifying the first IGN LiDAR survey", "Andalucía southeast", i)
                    _first_coverage(report)
                    checked = True
                report("Downloading 2014–15 vegetation heights", f"IGN · {path.stem}", i)
                # Never alter a pilot tile, even when repairing damaged data.
                path = root / TILES / path.name
                _retry(lambda: _wcs_tile(path, x, y, STEP*10, request=_request), report)
                values = _read(path, x, y)
            crop = np.where(use, values[r:r+use.shape[0], c:c+use.shape[1]], NODATA)
            valid += int(np.count_nonzero(crop != NODATA))
            band.WriteArray(crop, col, row)
            if i % 16 == 0:
                report("Assembling 2014–15 vegetation heights", f"IGN · {path.stem}", i+1)
    report("Checking the 2014–15 mosaic", "Verifying saved 10 m values", len(windows))
    with gdal.Open(str(target)) as ds:
        measured = 0
        for row in range(0, height, 256):
            block = ds.ReadAsArray(0, row, width, min(256, height-row))
            measured += int(np.count_nonzero(block != NODATA))
        if not valid or measured != valid:
            raise ValueError("The IGN vegetation height mosaic failed verification.")
    return valid


def download(root, progress):
    """Build and atomically publish a regional height crop using cached tiles when possible."""
    root = Path(root).resolve()
    target = root / MOSAIC
    target.parent.mkdir(parents=True, exist_ok=True)
    with preparation_lock(root / LOCK):
        version = checksum(root / BOUNDARY) + checksum(FLIGHT)
        saved = status(root)
        if saved["ready"] and saved.get("version") == version and checksum(target) == saved.get("sha256"):
            progress(stage="Reused IGN 2014–15 vegetation heights", detail=saved["detail"],
                     done=saved["done"], total=saved["total"])
            return saved
        bounds, count, windows = _layout(root)
        total = len(windows)
        done = 0

        def report(stage, detail, current=None):
            nonlocal done
            if current is not None:
                done = current
            write_record(root / REPORT, progress_info(done, total, detail))
            progress(stage=stage, detail=detail, done=done, total=total)

        pending = target.with_suffix(".building.tif")
        try:
            missing = sum(not path.is_file() for path, *_ in windows)
            budget = space(root, missing * 5_800_000 + 400_000_000)
            if budget["blocked"]:
                raise ValueError(budget["blocked"])
            valid = _build(root, pending, bounds, windows, report)
            if version != checksum(root / BOUNDARY) + checksum(FLIGHT):
                raise ValueError("The study boundary changed. Resume to refresh the IGN mosaic.")
            percent = round(100 * valid / count, 4)
            detail = f"IGN first LiDAR survey · {percent:.2f}% of mainland cells have positive vegetation returns."
            result = progress_info(total, total, detail, ready=True, coverage=percent)
            result.update(version=version, sha256=checksum(pending), bytes=pending.stat().st_size,
                          modified=pending.stat().st_mtime_ns)
            pending.replace(target)
            write_record(root / REPORT, result)
            progress(stage="IGN vegetation heights ready", detail=detail, done=total, total=total)
            return result
        except Exception as error:
            detail = f"IGN heights paused ({type(error).__name__}). Resume to reuse saved tiles."
            write_record(root / REPORT, progress_info(done, total, detail))
            raise
        finally:
            pending.unlink(missing_ok=True)
