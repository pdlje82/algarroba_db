"""Publish the terrain and aerial surveys on the approved mainland grid.

The terrain work reads the numeric IGN checkpoints, independent of the shaded
map, the camera and the separate 30 m analysis filters.
"""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import sqlite3

import numpy as np
from osgeo import gdal
from PIL import Image

from alhama import GROUP_TERRAIN, GROUP_VEGETATION, frame, layer
from archive import read_manifest
from geodata import (ANALYSIS_CRS, ASPECT, DEM, MIN_ZOOM, NODATA, SLOPE, crs, cutline_mask,
                     display_tiles, keep_values, normalized_bounds, ramp_legend, raster_painter)
from reference_maps import ELEVATION, PNOA_CURRENT, PNOA_HISTORIC, RELIEF, blocks
from regional import fetch
from regional_terrain import current
from terrain_dem import _read_block


TERRAIN = (
    ("elevation", "Elevation", DEM, "m"),
    ("hillshade", "Shaded relief", RELIEF, ""),
    ("slope", "Slope", SLOPE, "°"),
    ("aspect", "Slope aspect", ASPECT, "°"),
)


def _revision(region, inputs):
    digest = sha256(region["cutline"].ExportToWkb())
    digest.update(repr((region["utm"], inputs)).encode())
    return digest.hexdigest()[:16]


def _grid(region, cell):
    bounds = normalized_bounds(region["utm"], cell)
    west, south, east, north = bounds
    mask = cutline_mask(region["cutline"], bounds, (east - west) // cell, (north - south) // cell)
    if not mask.any():
        raise ValueError("No mainland pixels in the study boundary.")
    return bounds, mask


def _save(writer, asset, dataset, spec, region, title, stage, done, total, palette=None):
    """Stream tiles in strips, retaining the original numeric or RGBA raster for export."""
    rgb = palette is None
    zoom = 14 if rgb else 13
    stage(f"Saving {title.lower()} for analysis", done, total)
    spec.update(asset=asset, minZoom=MIN_ZOOM, maxZoom=zoom, values=keep_values(writer.target, asset, dataset))
    paint = raster_painter(dataset, palette, rgb=rgb)

    def tiles():
        last = None
        for tile in display_tiles(region["bounds"], zoom, paint, imagery=rgb, strip_rows=3):
            if tile[0] != last:
                last = tile[0]
                stage(f"Rendering {title.lower()} · zoom {last} of {zoom}", done, total)
            yield tile

    with writer.write_asset(asset, spec) as write:
        write(tiles())
    return spec


def _elevation(paths, bounds, mask, stage):
    """Average 5 m heights to 20 m with a full neighbour ring for the derivatives."""
    if not paths:
        raise ValueError("Prepare regional terrain first. The saved 5 m IGN heights are missing.")
    for i, path in enumerate(paths):
        if i % 25 == 0:
            stage(f"Checking saved IGN heights · {i} of {len(paths)} blocks", 0, len(TERRAIN))
        try:
            extent = tuple(map(int, path.stem.split("-")[1:]))
            with gdal.Open(str(path)) as part:
                _read_block(part, extent, 5)
        except (RuntimeError, ValueError, AttributeError) as error:
            raise ValueError(f"Repair regional terrain. Cannot read IGN height block {path.name}.") from error
    stage(f"Averaging {len(paths)} saved IGN height blocks to 20 m", 0, len(TERRAIN))
    west, south, east, north = bounds
    height, width = mask.shape
    with gdal.BuildVRT("", [str(path) for path in paths], srcNodata=NODATA, VRTNodata=NODATA, strict=True) as tiles:
        source = gdal.Warp("", tiles, format="MEM", dstSRS=f"EPSG:{ANALYSIS_CRS}",
                           outputBounds=(west-20, south-20, east+20, north+20),
                           width=width+2, height=height+2, resampleAlg="average",
                           dstNodata=NODATA, outputType=gdal.GDT_Float32)
    for row in range(0, height, 256):
        inside = mask[row:row+256]
        missing = source.ReadAsArray(0, row, width+2, len(inside)+2) == NODATA
        if any(np.any(inside & missing[y:y+len(inside), x:x+width]) for y in range(3) for x in range(3)):
            raise ValueError("Repair regional terrain. The saved 5 m heights do not cover the full mainland.")
    return source


def _terrain_grid(source, key, title, unit, mask):
    """Calculate across block and municipality boundaries before applying the study mask."""
    surface = source if key == "elevation" else gdal.DEMProcessing("", source, key, format="MEM")
    band = surface.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    height, width = mask.shape
    grid = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Float32)
    x, dx, _, y, _, dy = source.GetGeoTransform()
    grid.SetGeoTransform((x+dx, dx, 0, y+dy, 0, dy))
    grid.SetProjection(source.GetProjection())
    output = grid.GetRasterBand(1)
    output.SetDescription(title)
    output.SetUnitType(unit)
    output.SetNoDataValue(NODATA)
    count = 0
    for row in range(0, height, 256):
        inside = mask[row:row+256]
        cells = band.ReadAsArray(1, row+1, width, len(inside), buf_type=gdal.GDT_Float32)
        valid = inside & np.isfinite(cells)
        if nodata is not None:
            valid &= cells != nodata
        cells[~valid] = NODATA
        count += int(valid.sum())
        output.WriteArray(cells, 0, row)
    return grid, count


def _terrain(writer, region, stage):
    folder = current(writer.target.parent)
    paths = sorted(p for p in (folder / "heights").glob("5-*.tif")
                   if not p.name.endswith(".partial.tif")) if folder else []
    revision = _revision(region, ("terrain-v1", [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in paths]))
    bounds, mask = _grid(region, 20)
    total = int(mask.sum())
    source = None
    layers = []
    for i, (key, title, palette, unit) in enumerate(TERRAIN):
        asset = f"base-terrain-{key}-{revision}"
        prepared = writer.asset(asset)
        if not prepared:
            if source is None:
                source = _elevation(paths, bounds, mask, stage)
            stage(f"Deriving {title.lower()} from 20 m heights", i, len(TERRAIN))
            grid, count = _terrain_grid(source, key, title, unit, mask)
            if count != total and key != "aspect":
                raise ValueError(f"{title} has {total - count:,} missing mainland cells.")
            spec = frame(coverage=round(100*count/total, 5), validCells=count, totalCells=total)
            prepared = _save(writer, asset, grid, spec, region, title, stage, i, len(TERRAIN), palette)
            del grid
        note = "Local 5 m IGN heights averaged to a 20 m mainland grid."
        if key == "aspect":
            note += " Downslope direction clockwise from grid north. Flat cells have no aspect."
        layers.append(layer(key, title, GROUP_TERRAIN, "static", [prepared], "IGN / CNIG · MDT05", ELEVATION,
                            resolution="20 m", note=note, legend=ramp_legend(palette, unit)))
        stage(f"{title} ready", i+1, len(TERRAIN))
    return layers


AERIAL = {
    "aerial": ("al20-pnoa-current", "Aerial photo mosaic", PNOA_CURRENT, "OI.OrthoimageCoverage",
               "", "", "IGN mosaic. Flight dates vary across the map, including the saved portions."),
    "historic": ("al20-ams-series-b", "Historic aerial photograph", PNOA_HISTORIC, "AMS_1956-1957",
                 "1956-01-01", "1956–57 · American Series B",
                 "1956–57 U.S. Army Map Service campaign. The date identifies the survey, not a single flight."),
}


def _saved_photos(target, key, stack):
    """Only take pixels from aligned, lossless copies of the same aerial survey."""
    root = target.parent
    for path in (target, root / "andarax.sqlite", root / "al20.sqlite"):
        if not path.is_file():
            continue
        try:
            manifest = read_manifest(path)
        except (ValueError, sqlite3.Error):
            continue
        for item in manifest["layers"]:
            if item["id"] != key:
                continue
            for record in item["frames"]:
                file = (root / record.get("values", {}).get("path", "")).resolve()
                if not file.is_relative_to(root / "values") or file.suffix != ".tif" or not file.is_file():
                    continue
                try:
                    with gdal.ExceptionMgr(useExceptions=True):
                        source = stack.enter_context(gdal.Open(str(file)))
                        x, dx, a, y, b, dy = source.GetGeoTransform()
                        projection = source.GetSpatialRef()
                        if ((dx, a, b, dy) == (10, 0, 0, -10) and x % 10 == y % 10 == 0
                                and source.RasterCount == 4 and source.GetRasterBand(1).DataType == gdal.GDT_Byte
                                and projection and projection.IsSame(crs(ANALYSIS_CRS))):
                            yield source, int(x), int(y)
                except RuntimeError:
                    # The next matching survey or IGN can replace a damaged crop.
                    continue


def _reuse(sources, extent, inside):
    height, width = inside.shape
    pixels = np.zeros((4, height, width), dtype=np.uint8)
    for source, west, north in sources:
        x, y = (west - extent[0]) // 10, (extent[3] - north) // 10
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + source.RasterXSize, width), min(y + source.RasterYSize, height)
        if right <= left or bottom <= top:
            continue
        dest = pixels[:, top:bottom, left:right]
        missing = inside[top:bottom, left:right] & (dest[3] == 0)
        if not missing.any():
            continue
        try:
            with gdal.ExceptionMgr(useExceptions=True):
                patch = source.ReadAsArray(left - x, top - y, right - left, bottom - top)
        except RuntimeError:
            continue
        np.copyto(dest, patch, where=missing & (patch[3] > 0))
    return pixels


def _windows(missing, x=0, y=0):
    """Tight WMS rectangles. Split large, sparse requests around already saved areas."""
    rows = np.flatnonzero(missing.any(axis=1))
    if not rows.size:
        return
    cols = np.flatnonzero(missing.any(axis=0))
    x += int(cols[0])
    y += int(rows[0])
    area = missing[rows[0]:rows[-1]+1, cols[0]:cols[-1]+1]
    h, w = area.shape
    if area.size > 400000 and np.count_nonzero(area) < .6 * area.size:
        if w > h:
            yield from _windows(area[:, :w//2], x, y)
            yield from _windows(area[:, w//2:], x+w//2, y)
        else:
            yield from _windows(area[:h//2], x, y)
            yield from _windows(area[h//2:], x, y+h//2)
    else:
        yield x, y, w, h


def _decode(contents, width, height):
    with Image.open(BytesIO(contents), formats=["PNG"]) as image:
        if image.size != (width, height):
            raise ValueError("Unexpected aerial photograph dimensions.")
        return np.asarray(image.convert("RGBA")).transpose(2, 0, 1)


def _request(path, endpoint, survey, extent, width, height):
    if path.is_file():
        try:
            return _decode(path.read_bytes(), width, height)
        except (OSError, ValueError):
            pass
    contents = fetch(endpoint, {
        "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap", "LAYERS": survey,
        "STYLES": "", "SRS": "EPSG:25830", "BBOX": ",".join(map(str, extent)),
        "WIDTH": width, "HEIGHT": height, "FORMAT": "image/png", "TRANSPARENT": "TRUE",
    })
    try:
        patch = _decode(contents, width, height)
    except (OSError, ValueError) as error:
        raise ValueError(f"IGN returned an unreadable {survey} photograph for {extent}. Retry this survey.") from error
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(contents)
    tmp.replace(path)
    return patch


def _photo(writer, region, product, stage):
    key, title, endpoint, survey, captured, label, note = AERIAL[product]
    revision = _revision(region, ("photo-v1", survey, 10))
    asset = f"base-{product}-{revision}"
    prepared = writer.asset(asset)
    if not prepared:
        extent, mask = _grid(region, 10)
        height, width = mask.shape
        grid = gdal.GetDriverByName("MEM").Create("", width, height, 4, gdal.GDT_Byte)
        grid.SetGeoTransform((extent[0], 10, 0, extent[3], 0, -10))
        grid.SetProjection(crs(ANALYSIS_CRS).ExportToWkt())
        channels = (gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand, gdal.GCI_AlphaBand)
        for i, channel in enumerate(channels, 1):
            grid.GetRasterBand(i).SetColorInterpretation(channel)
        work = writer.target.parent / "regional" / "imagery" / asset
        windows = [(row, col, w, h, bounds) for row, col, w, h, bounds in blocks(extent, 10, 1600)
                   if mask[row:row+h, col:col+w].any()]
        total = len(windows)
        reused = valid = 0
        checkpoints = []
        with ExitStack() as stack:
            sources = list(_saved_photos(writer.target, key, stack))
            for i, (row, col, w, h, bounds) in enumerate(windows):
                stage(f"{title} · checking saved coverage · block {i+1} of {total}", i, total)
                inside = mask[row:row+h, col:col+w]
                pixels = _reuse(sources, bounds, inside)
                reused += np.count_nonzero(pixels[3])
                missing = inside & (pixels[3] == 0)
                for x, y, dx, dy in _windows(missing):
                    west, north = bounds[0] + x*10, bounds[3] - y*10
                    rect = (west, north - dy*10, west + dx*10, north)
                    path = work / ("-".join(map(str, rect)) + ".png")
                    stage(f"{title} · missing coverage from IGN · block {i+1} of {total}", i, total)
                    patch = _request(path, endpoint, survey, rect, dx, dy)
                    checkpoints.append(path)
                    np.copyto(pixels[:, y:y+dy, x:x+dx], patch, where=missing[y:y+dy, x:x+dx])
                valid += np.count_nonzero(pixels[3])
                grid.WriteArray(pixels, col, row)
        if not valid:
            # An entirely transparent WMS response can be temporary. Do not trap
            # a later retry in the same empty checkpoint.
            for path in checkpoints:
                path.unlink(missing_ok=True)
            raise ValueError(f"IGN supplied no visible cells for {title.lower()}. Check survey coverage.")
        count = int(mask.sum())
        spec = frame(captured, label, coverage=round(100*valid/count, 5), validCells=valid, totalCells=count,
                     reusedCells=reused, fetchedCells=valid-reused, requestedBlocks=len(checkpoints),
                     sourceGapCells=count-valid)
        prepared = _save(writer, asset, grid, spec, region, title, stage, total, total)
        # A committed asset contains both a lossless export and the display tiles.
        # Only partial builds need separate copies of the network responses.
        for path in checkpoints:
            path.unlink(missing_ok=True)
    if prepared["sourceGapCells"]:
        note += " Transparent areas have no usable photograph in the saved surveys or IGN response."
    stage(f"{title} ready", 1, 1)
    return [layer(key, title, GROUP_VEGETATION, "event" if captured else "static", [prepared],
                  "IGN / CNIG · PNOA", endpoint, resolution="10 m", note=note)]


def pack(writer, region, product, stage):
    if product == "terrain":
        return _terrain(writer, region, stage)
    if product in AERIAL:
        return _photo(writer, region, product, stage)
    raise ValueError(f"Unknown regional raster product {product}.")
