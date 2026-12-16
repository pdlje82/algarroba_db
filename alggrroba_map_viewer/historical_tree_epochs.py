"""Reproducible, cropped structural inputs for 30 m historical tree evidence."""
from datetime import datetime
from http.client import IncompleteRead
from io import BytesIO
import json
import math
from pathlib import Path
import re
import struct
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile, BadZipFile

import numpy as np
from osgeo import gdal

from archive import data_directory, preparation_lock, write_record
from earthdata import earthdata_token
from eco_structure_crops import FOLDER as STRUCTURE, _memory_tiff, _range, save_tif
from geodata import ANALYSIS_CRS, NODATA, cutline_mask, geometry_bounds, make_raster, rectangle, transform_geometry
from historical_tree_sources import FOLDER, GFCC_YEARS, GLAD_YEARS
from regional import fetch
from regional_tree_mask import footprint

CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
DAAC = "https://data.lpdaac.earthdatacloud.nasa.gov/lp-prod-protected/GFCC30TC.003"
GFCC = "https://doi.org/10.5067/MEaSUREs/GFCC/GFCC30TC.003"
GLAD = "https://glad.umd.edu/users/Potapov/Europe_TCH/Tree_Height/"
CLMS = "https://land.copernicus.eu/en/products/high-resolution-layer-forests-and-tree-cover?tab=tree_cover_density"
TCD = re.compile(r"(?:CLMS_HRLVLCC_)?TCD_S?(20\d\d)_R?0?(10|20)m(?:_.*)?\.tiff?", re.I)


def _grid(root):
    bounds, shape = footprint(root)
    west, south, east, north = bounds
    mask = cutline_mask(shape, bounds, (east - west) // 30, (north - south) // 30)
    return bounds, mask, geometry_bounds(transform_geometry(shape, ANALYSIS_CRS, 4326))


def _get_zip(scene):
    if not re.fullmatch(r"GFCC30TC_p\d{3}r\d{3}_TC_(2010|2015)", scene):
        raise ValueError("Invalid NASA tree-cover scene.")
    token = earthdata_token()
    if not token:
        raise ValueError("NASA tree cover requires a saved Earthdata login token.")
    request = Request(f"{DAAC}/{scene}/{scene}.zip")
    # Keep the bearer on the initial LP DAAC request only, never on a redirect.
    request.add_unredirected_header("Authorization", "Bearer " + token)
    for attempt in range(4):
        try:
            with urlopen(request, timeout=100) as response:
                body = response.read(150_000_001)
            if len(body) > 150_000_000 or not body.startswith(b"PK"):
                raise ValueError(f"Check the Earthdata login. No NASA archive for {scene}.")
            return ZipFile(BytesIO(body))
        except (URLError, TimeoutError, IncompleteRead, ConnectionError, BadZipFile) as exc:
            if attempt == 3 or isinstance(exc, HTTPError) and exc.code not in (429, 500, 502, 503, 504):
                raise ValueError(f"Earthdata could not supply {scene} (status {getattr(exc, 'code', 'unavailable')}).") from None
            sleep(2 ** (attempt + 1))


def _band(archive, name, bounds, mask):
    if archive.getinfo(name).file_size > 350_000_000:
        raise ValueError("Unexpected NASA tree cover band size.")
    with _memory_tiff(archive.read(name)) as source:
        if source.RasterCount != 1 or source.GetGeoTransform()[1:3] != (30, 0):
            raise ValueError("Unexpected NASA tree cover grid.")
        with gdal.Warp("", source, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}",
                       dstNodata=NODATA, resampleAlg="near", outputType=gdal.GDT_Float32,
                       outputBounds=bounds, width=mask.shape[1], height=mask.shape[0]) as dst:
            return dst.ReadAsArray()


def _source_dates(index):
    """Dates come from the companion Landsat index. An epoch alone cannot date a pixel."""
    dates = {}
    for row in index.decode("ascii").splitlines():
        match = re.fullmatch(r"(\d+):p\d{3}r\d{3}_(\d{8})", row.strip())
        if not match:
            raise ValueError("Unexpected NASA tree cover date index.")
        dates[int(match[1])] = datetime.strptime(match[2], "%Y%m%d").date().isoformat()
    return dates


def _merge(best, cover, error, mask):
    """In overlapping granules keep the valid estimate with least recorded uncertainty."""
    valid = mask & (cover >= 0) & (cover <= 100) & (error >= 0) & np.isfinite(error)
    if best is None:
        best = (np.full(cover.shape, NODATA, np.float32), np.full(error.shape, np.inf, np.float32))
    use = valid & (error < best[1])
    np.copyto(best[0], cover, where=use)
    np.copyto(best[1], error, where=use)
    return best


def _saved_epoch(folder, year):
    target = folder / f"gfcc-{year}.tif"
    sidecar = target.with_suffix(".json")
    if target.exists() and sidecar.exists():
        saved = json.loads(sidecar.read_text())
        if all((folder / f"gfcc-dated-{y}.tif").is_file() for y in saved["datedYears"]):
            return saved


def _gfcc_epoch(folder, year, scenes, bounds, mask, progress):
    target = folder / f"gfcc-{year}.tif"
    if not scenes:
        raise ValueError(f"No NASA tree cover scenes for {year}.")
    best = None
    by_year, details = {}, []
    for i, scene in enumerate(sorted(scenes)):
        progress(stage="NASA tree cover", done=i, total=len(scenes), detail=scene)
        name = scene.removeprefix("GFCC30TC_")
        with _get_zip(scene) as archive:
            cover = _band(archive, name + ".tif", bounds, mask)
            error = _band(archive, name + "_err.tif", bounds, mask)
            best = _merge(best, cover, error, mask)
            dates = {}
            if name + "_idx.txt" in archive.namelist():
                idx = _band(archive, name + "_idx.tif", bounds, mask)
                for code, day in _source_dates(archive.read(name + "_idx.txt")).items():
                    observed = mask & (idx == code) & (cover >= 0) & (cover <= 100) & (error >= 0) & np.isfinite(error)
                    if not observed.any():
                        continue
                    dates[day] = int(observed.sum())
                    actual = int(day[:4])
                    by_year[actual] = _merge(by_year.get(actual), cover, error, observed)
            details.append(dict(scene=scene, dates=dates))
    if not np.any(best[0] != NODATA):
        raise ValueError(f"No valid mainland NASA canopy for {year}.")
    for actual, (values, _) in by_year.items():
        save_tif(folder / f"gfcc-dated-{actual}.tif", bounds, values, f"NASA GFCC observed in {actual}", "%")
    save_tif(target, bounds, best[0], f"NASA GFCC {year} epoch", "%")
    meta = dict(provider="NASA GFCC30TC.003", source=GFCC, epoch=year, datedYears=sorted(by_year),
                granules=details, coverage=round(np.sum(best[0] != NODATA) * 100 / int(mask.sum()), 4),
                quality="Values 0–100 with a valid error. Overlap uses lowest error within each year.")
    write_record(target.with_suffix(".json"), meta)
    return meta


def nasa(root, progress, years=GFCC_YEARS):
    folder = root / FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    bounds, mask, bbox = _grid(root)
    with preparation_lock(folder / "source-gfcc"):
        names = None
        for year in years:
            info = _saved_epoch(folder, year)
            if not info:
                if names is None:
                    data = json.loads(fetch(CMR, {"short_name": "GFCC30TC", "version": "003",
                                                   "bounding_box": ",".join(map(str, bbox)), "page_size": 100}))
                    names = {row["title"] for row in data["feed"]["entry"]}
                scenes = [name for name in names if name.endswith("_" + str(year))]
                info = _gfcc_epoch(folder, year, scenes, bounds, mask, progress)
            progress(stage="NASA tree cover saved", detail=str(year), coverage=info["coverage"], dated=info["datedYears"])


def _glad_window(url, bbox):
    """Subset the GLAD Europe BigTIFF by contiguous LZW rows, not a 2 GB continent file."""
    header = _range(url, 0, 2_433_000)
    if header[:16] != struct.pack("<2sHHHQ", b"II", 43, 8, 0, 16):
        raise ValueError("Unexpected GLAD tree-height file layout.")
    count = struct.unpack_from("<Q", header, 16)[0]
    if count > 100:
        raise ValueError("Unexpected GLAD tree-height directory.")
    tags = {key: (kind, size, offset) for key, kind, size, offset in
            struct.iter_unpack("<HHQQ", header[24:24 + count*20])}
    if (tags[256][-1], tags[257][-1], tags[258][-1], tags[278][-1]) != (172004, 152004, 8, 1):
        raise ValueError("Unexpected GLAD European tree-height dimensions.")
    if any(tags[tag][:2] != (16, 152004) for tag in (273, 279)):
        raise ValueError("Unsupported GLAD row layout.")
    with _memory_tiff(header) as src:
        if (src.GetSpatialRef().GetAuthorityCode(None) != "4326" or
                src.GetGeoTransform() != (-11.0005, .00025, 0, 72.0005, 0, -.00025)):
            raise ValueError("Unexpected GLAD tree-height origin.")
    west, south, east, north = bbox
    left, top = int((west + 11.0005) * 4000) - 2, int((72.0005 - north) * 4000) - 2
    right, bottom = int((east + 11.0005) * 4000) + 3, int((72.0005 - south) * 4000) + 3
    if not (0 <= left < right <= 172004 and 0 <= top < bottom <= 152004):
        raise ValueError("Requested area outside GLAD Europe.")
    offsets = np.frombuffer(header, "<u8", 152004, tags[273][-1])[top:bottom]
    sizes = np.frombuffer(header, "<u8", 152004, tags[279][-1])[top:bottom]
    # Parallel compression can interleave the physical order of nearby rows.
    start, stop = int(offsets.min()), int((offsets + sizes).max())
    if start < len(header) or stop - start > 2 * int(sizes.sum()):
        raise ValueError("Unexpected GLAD tree-height row ranges.")
    subset = bytearray(header)
    pointers = np.frombuffer(subset, "<u8", 152004, tags[273][-1])
    pointers[top:bottom] = offsets - start + len(subset)
    with _memory_tiff(bytes(subset) + _range(url, start, stop)) as src:
        values = src.ReadAsArray(left, top, right - left, bottom - top)
    if values.shape != (bottom - top, right - left) or values.max() > 100:
        raise ValueError("Unexpected GLAD tree-height values.")
    extent = (left / 4000 - 11.0005, 72.0005 - bottom / 4000,
              right / 4000 - 11.0005, 72.0005 - top / 4000)
    return make_raster(extent, values.astype(np.float32), epsg=4326)


def glad(root, progress, years=GLAD_YEARS):
    """Turubanova et al. 2023. Zero means no modeled height within mainland Spain."""
    folder = root / FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    bounds, mask, bbox = _grid(root)
    with preparation_lock(folder / "source-glad"):
        for i, year in enumerate(years):
            if year not in GLAD_YEARS:
                raise ValueError("Unsupported European height year.")
            path = folder / f"glad-{year}.tif"
            if path.exists():
                continue
            progress(stage="Reading GLAD European tree height", done=i, total=len(years), detail=str(year))
            url = GLAD + f"Tree_height_{year}.tif"
            with _glad_window(url, bbox) as src:
                with gdal.Warp("", src, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=bounds,
                               width=mask.shape[1], height=mask.shape[0], resampleAlg="average", dstNodata=NODATA) as dst:
                    values = dst.ReadAsArray()
            values[~mask] = NODATA
            if not (0 <= values[mask].min() < values.max() <= 100):
                raise ValueError(f"Missing or invalid GLAD tree heights for {year}.")
            save_tif(path, bounds, values, f"GLAD Europe modeled canopy height {year}", "m")
            progress(stage="GLAD European tree height saved", done=i+1, total=len(years), detail=str(year))


def _tcd_year(path):
    match = TCD.fullmatch(path.name)
    if match:
        year, resolution = map(int, match.groups())
        if (year in (2012, 2015) and resolution == 20) or (year >= 2018 and resolution == 10):
            return year


def _tcd_crop(paths, year, bounds, mask):
    """Mosaic raw European pixels before warping across tile edges. Zero is observed."""
    resolution = 20 if year in (2012, 2015) else 10
    for path in paths:
        with gdal.Open(str(path)) as src:
            geo = src.GetGeoTransform()
            band = src.GetRasterBand(1)
            if (src.GetDriver().ShortName != "GTiff" or src.RasterCount != 1
                    or band.DataType != gdal.GDT_Byte or band.GetNoDataValue() not in (None, 255)
                    or not src.GetSpatialRef() or src.GetSpatialRef().GetAuthorityCode(None) != "3035"
                    or geo[1:3] != (resolution, 0) or geo[4:] != (0, -resolution)
                    or geo[0] % resolution or geo[3] % resolution):
                raise ValueError(f"Expected original {resolution} m European TCD in EPSG:3035. Check {path.name}.")

    shape = rectangle(bounds)
    shape.Segmentize(1000)
    west, south, east, north = geometry_bounds(transform_geometry(shape, ANALYSIS_CRS, 3035))
    extent = ((math.floor(west/resolution) - 2) * resolution, (math.floor(south/resolution) - 2) * resolution,
              (math.ceil(east/resolution) + 2) * resolution, (math.ceil(north/resolution) + 2) * resolution)
    with gdal.BuildVRT("", list(map(str, paths)), outputBounds=extent,
                       srcNodata=255, VRTNodata=255, strict=True) as src:
        driver = gdal.GetDriverByName("MEM")
        with driver.Create("", src.RasterXSize, src.RasterYSize, 2, gdal.GDT_Byte) as totals:
            totals.SetProjection(src.GetProjection())
            totals.SetGeoTransform(src.GetGeoTransform())
            for row in range(0, src.RasterYSize, 256):
                samples = src.ReadAsArray(0, row, src.RasterXSize, min(256, src.RasterYSize-row))
                valid = samples <= 100
                totals.GetRasterBand(1).WriteArray(np.where(valid, samples, 0), 0, row)
                totals.GetRasterBand(2).WriteArray(valid.astype(np.uint8), 0, row)
            with gdal.Warp("", totals, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}", outputBounds=bounds,
                           width=mask.shape[1], height=mask.shape[0], outputType=gdal.GDT_Float32,
                           resampleAlg="average", errorThreshold=0) as result:
                coverage, fraction = result.ReadAsArray()
    # Keep only cells with at least half the area mapped. Codes 254/255 contribute no observations.
    values = np.full(mask.shape, NODATA, np.float32)
    np.divide(coverage, fraction, where=mask & (fraction >= .5), out=values)
    if not (values != NODATA).any():
        raise ValueError(f"No usable Copernicus tree-cover estimates for {year} in this area.")
    return values


def copernicus(root, progress):
    """Ingest official GeoTIFFs staged under the existing Copernicus input folder."""
    folder = root / FOLDER
    folder.mkdir(exist_ok=True, parents=True)
    bounds, mask, _ = _grid(root)
    directory = (root / STRUCTURE / "copernicus").resolve()
    staged = {}
    for path in sorted(directory.rglob("*")):
        year = _tcd_year(path)
        if year and path.is_file() and path.resolve().is_relative_to(directory):
            staged.setdefault(year, []).append(path)
    if not staged:
        progress(stage="No staged Copernicus TCD GeoTIFFs", detail=str(directory))
        return
    with preparation_lock(folder / "source-clms"):
        for i, (year, paths) in enumerate(sorted(staged.items())):
            target = folder / f"clms-{year}.tif"
            meta = target.with_suffix(".json")
            inputs = {p.relative_to(directory).as_posix(): [p.stat().st_size, p.stat().st_mtime_ns] for p in paths}
            if target.is_file() and meta.is_file() and json.loads(meta.read_text(encoding="utf-8"))["inputs"] == inputs:
                continue
            progress(stage="Resampling European tree cover", done=i, total=len(staged), detail=str(year))
            values = _tcd_crop(paths, year, bounds, mask)
            save_tif(target, bounds, values, f"Copernicus Tree Cover Density {year}", "%")
            write_record(meta, dict(source=CLMS, inputs=inputs, year=year, referencePeriod=year in (2012, 2015),
                                    coverage=round(np.sum(values != NODATA)*100/int(mask.sum()), 4)))
            progress(stage="Copernicus tree cover saved", done=i+1, total=len(staged), detail=str(year))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    parser.add_argument("--source", choices=("all", "gfcc", "glad", "clms"), default="all")
    args = parser.parse_args()
    for provider, action in (("clms", copernicus), ("glad", glad), ("gfcc", nasa)):
        if args.source in ("all", provider):
            action(args.data_dir, lambda **message: print(message, flush=True))
