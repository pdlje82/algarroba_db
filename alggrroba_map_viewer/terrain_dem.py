"""Build the offline Andarax terrain from numeric IGN heights, never display colours."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from io import BytesIO
import json
import math
from pathlib import Path
import sqlite3
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr
from PIL import Image

from archive import read_manifest
from geodata import (
    ANALYSIS_CRS, DISPLAY_CRS, NODATA, TILE_SIZE, WORLD, cutline_mask,
    geometry_bounds, make_raster, normalized_bounds, rectangle, tile_extent, transform_geometry,
)
from reference_maps import ELEVATION
from regional import fetch

# MapLibre requests DEM tiles one zoom lower than visible geometry. Include
# a further overview for the distant edge of the map when it is tilted.
MIN_ZOOM = 5
# At 37 degrees north, 256 px XYZ tiles span 3.8 m per pixel at z15.
MAX_ZOOM = 15
BASE_ZOOM = 12  # one 2048x2048 work unit including its three higher zoom levels
CONTEXT_METRES = 20_000
BLOCK = 800
# Match the 8 km x 8 km Alhama source exactly for complete 4 km block reuse.
ORIGIN = (534000, 4086500)


def _windows(geometry, cell):
    """Cover only relevant blocks. Reduce edge requests to the intersection envelope."""
    span = BLOCK * cell
    left, bottom, right, top = geometry_bounds(geometry)
    start_x = ORIGIN[0] + math.floor((left - ORIGIN[0]) / span) * span
    start_y = ORIGIN[1] + math.floor((bottom - ORIGIN[1]) / span) * span
    for south in range(start_y, math.ceil(top), span):
        for west in range(start_x, math.ceil(right), span):
            bounds = (west, south, west + span, south + span)
            area = geometry.Intersection(rectangle(bounds))
            if area.IsEmpty() or area.GetDimension() < 2:
                continue
            extent = normalized_bounds(geometry_bounds(area), cell)
            if extent[2] > extent[0] and extent[3] > extent[1]:
                yield cell, extent


def _saved(root, cell):
    """Only reuse georeferenced, compatible metre values from the original IGN product."""
    area = "alhama" if cell == 5 else "al20"
    path = root / (area + ".sqlite")
    if not path.is_file():
        return None
    layer = next((item for item in read_manifest(path)["layers"]
                  if item["id"] == "elevation" and "MDT05" in item.get("source", "")), None)
    if not layer or not layer["frames"]:
        return None
    values = layer["frames"][0].get("values") or {}
    file = (root / values.get("path", "")).resolve()
    if not file.is_relative_to((root / "values" / area).resolve()) or not file.is_file():
        return None
    with gdal.Open(str(file)) as src:
        band = src.GetRasterBand(1)
        if (src.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
                or src.GetGeoTransform()[1:3] != (cell, 0) or src.GetGeoTransform()[4:] != (0, -cell)
                or band.GetUnitType() not in ("m", "metres") or band.GetScale() not in (1, None)
                or band.GetOffset() not in (0, None)):
            return None
    return file


def _valid(values):
    # Sea level is a valid sample in the coastal margin. IGN returns integer metres.
    return np.isfinite(values) & (values >= -100) & (values <= 4000)


def _download(extent, cell):
    west, south, east, north = extent
    query = {
        "SERVICE": "WCS", "VERSION": "2.0.1", "REQUEST": "GetCoverage",
        "COVERAGEID": "Elevacion25830_5", "FORMAT": "image/tiff",
        "SUBSET": [f"x({west},{east})", f"y({south},{north})"],
    }
    if cell == 20:
        query["SCALEFACTOR"] = ".25"
    data = fetch(ELEVATION, query, timeout=90)
    path = f"/vsimem/andarax-{uuid4().hex}.tif"
    gdal.FileFromMemBuffer(path, data)
    try:
        try:
            with gdal.Open(path) as src:
                values = _read_block(src, extent, cell)
        except (RuntimeError, AttributeError) as error:
            raise ValueError(f"IGN did not supply a readable {cell} m height map for {extent}.") from error
    finally:
        gdal.Unlink(path)
    return values


def _read_block(src, extent, cell):
    west, south, east, north = extent
    if (src.RasterCount != 1 or src.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)
            or src.RasterXSize * cell != east - west or src.RasterYSize * cell != north - south
            or not np.allclose(src.GetGeoTransform(), (west, cell, 0, north, 0, -cell), rtol=0, atol=1e-5)):
        raise ValueError(f"Unexpected IGN elevation grid for {extent} at {cell} m.")
    values = src.ReadAsArray()
    if not _valid(values).all() or np.any(values == src.GetRasterBand(1).GetNoDataValue()):
        raise ValueError(f"Missing or invalid IGN elevation values for {extent} at {cell} m.")
    return values


def _prepare_block(directory, previous, cell, extent):
    """Checkpoint a complete source block after combining local and missing pixels."""
    west, south, east, north = extent
    path = directory / f"{cell}-{west}-{south}-{east}-{north}.tif"
    if path.is_file():
        try:
            with gdal.Open(str(path)) as src:
                _read_block(src, extent, cell)
            return path, "resumed", 0
        except (RuntimeError, AttributeError, ValueError):
            pass  # Reacquire only a damaged checkpoint.
    w, h = (east - west) // cell, (north - south) // cell
    values = np.full((h, w), NODATA, dtype=np.float32)
    if previous:
        with gdal.Open(str(previous)) as src:
            local = gdal.Warp("", src, format="MEM", outputBounds=extent, width=w, height=h,
                              resampleAlg="near", dstNodata=NODATA, outputType=gdal.GDT_Float32)
            values[:] = local.ReadAsArray()
    available = _valid(values)
    count = int(available.sum())
    if not available.all():
        rows, cols = np.nonzero(~available)
        a, b = int(rows.min()), int(rows.max()) + 1
        c, d = int(cols.min()), int(cols.max()) + 1
        missing = west + c * cell, north - b * cell, west + d * cell, north - a * cell
        np.copyto(values[a:b, c:d], _download(missing, cell), where=~available[a:b, c:d])
    if not _valid(values).all():
        raise ValueError(f"Incomplete {cell} m elevation block at {west}, {south}.")
    temporary = path.with_suffix(".partial.tif")
    source = make_raster(extent, values, names=["IGN MDT05"], units=["m"])
    with gdal.Translate(str(temporary), source, format="GTiff",
                        creationOptions=["COMPRESS=ZSTD", "PREDICTOR=3", "TILED=YES"]):
        pass
    temporary.replace(path)
    return path, "saved" if count == w * h else "downloaded", count


def _acquire(root, directory, study, surroundings, report, reuse=None):
    directory.mkdir(parents=True, exist_ok=True)
    windows = [*_windows(study.Buffer(250), 5), *_windows(surroundings, 20)]
    saved = {cell: _saved(root, cell) for cell in (5, 20)}
    if reuse:
        # A VRT reads existing blocks in place. _prepare_block only requests
        # missing samples and verifies any new checkpoints before using them.
        for cell in (5, 20):
            paths = sorted(reuse.glob(f"{cell}-*.tif"))
            paths = [str(p) for p in paths if not p.name.endswith(".partial.tif")]
            if paths:
                vrt = directory / f"reuse-{cell}.vrt"
                with gdal.BuildVRT(str(vrt), paths, srcNodata=NODATA, VRTNodata=NODATA):
                    pass
                saved[cell] = vrt
    parts = {5: [], 20: []}
    report("Checking IGN elevation coverage", 0, len(windows))
    # Keep only two requests in flight so pause never queues the entire region.
    with ThreadPoolExecutor(max_workers=2) as workers:
        for index in range(0, len(windows), 2):
            pair = windows[index:index + 2]
            pending = [workers.submit(_prepare_block, directory, saved[cell], cell, extent)
                       for cell, extent in pair]
            for i, ((cell, _), future) in enumerate(zip(pair, pending), 1):
                file, origin, reused = future.result()
                parts[cell].append(str(file))
                detail = f"{cell} m block {origin}"
                if reused:
                    detail += f" · {reused:,} local samples reused"
                report("Preparing IGN elevation", index + i, len(windows), detail)
    return {cell: gdal.BuildVRT("", files, srcNodata=NODATA, VRTNodata=NODATA)
            for cell, files in parts.items()}


def _blend_mask(study):
    """True 5 m detail throughout the study, then blend to 20 m over the next 140 m."""
    extent = normalized_bounds(geometry_bounds(study.Buffer(250)), 20)
    width = (extent[2] - extent[0]) // 20
    height = (extent[3] - extent[1]) // 20
    inside = cutline_mask(study, extent, width, height).astype(np.uint8)
    source = make_raster(extent, inside, nodata=None)
    distance = make_raster(extent, np.zeros(inside.shape, dtype=np.float32))
    gdal.ComputeProximity(source.GetRasterBand(1), distance.GetRasterBand(1),
                          ["DISTUNITS=GEO", "MAXDIST=200", "NODATA=200"])
    weights = np.clip((180 - distance.ReadAsArray()) / 140, 0, 1)
    return make_raster(extent, weights, nodata=None)


def _surface(parts, mask, extent):
    size = TILE_SIZE << (MAX_ZOOM - BASE_ZOOM)

    # Cap projection approximation at 1/200 of a source pixel (10 cm on the
    # outer grid). Exact per-sample reprojection costs minutes on this region.
    def project(src, empty=NODATA):
        return gdal.Warp("", src, format="MEM", dstSRS="EPSG:3857", outputBounds=extent,
                         width=size, height=size, resampleAlg="bilinear", errorThreshold=0.005,
                         dstNodata=empty, outputType=gdal.GDT_Float32).ReadAsArray()

    coarse = project(parts[20])
    if not _valid(coarse).all():
        raise ValueError(f"Missing 20 m terrain coverage in {extent}.")
    weight = project(mask, 0)
    if weight.any():
        fine = project(parts[5])
        if np.any((weight > 0) & ~_valid(fine)):
            raise ValueError(f"Missing 5 m terrain coverage in {extent}.")
        coarse += (fine - coarse) * weight
    return coarse


def _encode(values):
    # Encode only after resampling scalar heights. Averaging RGB bytes would
    # produce stripes wherever an elevation crosses a 256 m boundary.
    encoded = np.rint(values * 256).astype(np.int32) + 32768 * 256
    rgb = np.stack((encoded >> 16, encoded >> 8, encoded), axis=-1).astype(np.uint8)
    output = BytesIO()
    Image.fromarray(rgb).save(output, format="PNG", compress_level=1)
    return output.getvalue()


def _halve(values):
    return ((values[0::2, 0::2] + values[0::2, 1::2])
            + (values[1::2, 0::2] + values[1::2, 1::2])) * .25


def _tiles(db, workers, z, left, top, values):
    n = TILE_SIZE
    for row in range(0, values.shape[0], n):
        windows = [values[row:row+n, col:col+n] for col in range(0, values.shape[1], n)]
        db.executemany("INSERT OR REPLACE INTO tiles VALUES(?,?,?,?)", (
            (z, left + i, top + row // n, png) for i, png in enumerate(workers.map(_encode, windows))
        ))


def _overview(left, top, values):
    """Replicate the outermost heights at partial parent tiles beyond the visible mask."""
    rows, cols = (size // TILE_SIZE for size in values.shape)
    pad = ((top % 2, (top + rows) % 2), (left % 2, (left + cols) % 2))
    pixels = tuple((start * TILE_SIZE, end * TILE_SIZE) for start, end in pad)
    return left // 2, top // 2, _halve(np.pad(values, pixels, mode="edge"))


def _pyramid(folder, parts, mask, tiles, report):
    """Use one transaction per z12 patch. Resume interrupted pyramid generation."""
    left, top, right, bottom, _ = tiles
    span = 2 * WORLD / (1 << BASE_ZOOM)
    n = TILE_SIZE
    overview = np.empty(((bottom-top)*n, (right-left)*n), dtype=np.float32)
    total = (right - left) * (bottom - top) + BASE_ZOOM - MIN_ZOOM
    stage = "Building offline terrain tiles"
    report(stage, 0, total)
    partial = folder / "dem.partial"
    with closing(sqlite3.connect(partial)) as db, ThreadPoolExecutor(max_workers=3) as encoders:
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS tiles(z INTEGER,x INTEGER,y INTEGER,data BLOB,"
                   "PRIMARY KEY(z,x,y)) WITHOUT ROWID")
        db.execute("CREATE TABLE IF NOT EXISTS patches(x INTEGER,y INTEGER,heights BLOB,"
                   "PRIMARY KEY(x,y)) WITHOUT ROWID")
        done = 0
        for y in range(top, bottom):
            for x in range(left, right):
                saved = db.execute("SELECT heights FROM patches WHERE x=? AND y=?", (x, y)).fetchone()
                if saved:
                    heights = np.frombuffer(saved[0], dtype=np.float32).reshape(n, n)
                else:
                    bounds = (x*span-WORLD, WORLD-(y+1)*span, (x+1)*span-WORLD, WORLD-y*span)
                    heights = _surface(parts, mask, bounds)
                    with db:
                        for z in range(MAX_ZOOM, BASE_ZOOM - 1, -1):
                            offset = z - BASE_ZOOM
                            _tiles(db, encoders, z, x << offset, y << offset, heights)
                            if offset:
                                heights = _halve(heights)
                        db.execute("INSERT INTO patches VALUES(?,?,?)", (x, y, heights.tobytes()))
                i, j = (y-top)*n, (x-left)*n
                overview[i:i+n, j:j+n] = heights
                done += 1
                report(stage, done, total, f"High-resolution patch {x}, {y}")
        with db:
            db.execute("DELETE FROM tiles WHERE z < ?", (BASE_ZOOM,))
            for z in range(BASE_ZOOM-1, MIN_ZOOM-1, -1):
                left, top, overview = _overview(left, top, overview)
                _tiles(db, encoders, z, left, top, overview)
                done += 1
                report(stage, done, total, f"Overview level {z}")
            # Validate every zoom's row count before dropping resume checkpoints.
            for z in range(MIN_ZOOM, MAX_ZOOM + 1):
                x0, y0, x1, y1 = tiles[:4]
                scale = 2 ** (z - BASE_ZOOM)
                expected = ((math.ceil(x1*scale) - math.floor(x0*scale))
                            * (math.ceil(y1*scale) - math.floor(y0*scale)))
                if db.execute("SELECT COUNT(*) FROM tiles WHERE z=?", (z,)).fetchone()[0] != expected:
                    raise ValueError(f"Incomplete terrain archive at zoom {z}.")
            db.execute("DROP TABLE patches")
    partial.replace(folder / "dem.sqlite")


def build_dem(root: Path, folder: Path, boundary: dict, report, *, reuse=None) -> dict:
    """Prepare a resumable, self-contained Terrarium pyramid for one study outline."""
    study = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(boundary)), 4326, ANALYSIS_CRS).Buffer(0)
    if study.IsEmpty() or study.GetArea() <= 0:
        raise ValueError("A valid study boundary is required to build 3D terrain.")
    buffered = study.Buffer(CONTEXT_METRES)
    # Keep disconnected components such as Isla de Alborán separate. Only
    # the rectangular tile pyramid extends over the sea between components.
    region = buffered
    if buffered.GetGeometryName() == "POLYGON":
        region = ogr.Geometry(ogr.wkbPolygon)
        region.AddGeometry(buffered.GetGeometryRef(0))
    context = transform_geometry(region, ANALYSIS_CRS, 4326)
    mercator = transform_geometry(region, ANALYSIS_CRS, DISPLAY_CRS)
    tiles = tile_extent(geometry_bounds(mercator), BASE_ZOOM)
    # Cover entire boundary tiles including a sampling halo to avoid zero-height
    # strips in MapLibre when the camera is angled towards the horizon.
    footprint = rectangle(tiles[4])
    footprint.Segmentize(1000)
    outer = transform_geometry(footprint, DISPLAY_CRS, ANALYSIS_CRS)
    coarse = rectangle(normalized_bounds(geometry_bounds(outer.Buffer(80)), 20))
    with ExitStack() as stack:
        parts = _acquire(root, folder / "heights", study, coarse, report, reuse)
        for data in parts.values():
            stack.enter_context(data)
        _pyramid(folder, parts, _blend_mask(study), tiles, report)
    return {
        "bounds": list(geometry_bounds(context)), "context": json.loads(context.ExportToJson()),
        "minZoom": MIN_ZOOM, "maxZoom": MAX_ZOOM, "tileSize": TILE_SIZE, "encoding": "terrarium",
        "source": "IGN / CNIG · MDT05", "sourceUrl": ELEVATION,
        "studyResolution": 5, "contextResolution": 20, "contextMetres": CONTEXT_METRES,
    }
