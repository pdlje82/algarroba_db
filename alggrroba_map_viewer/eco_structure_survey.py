"""Dated IGN lidar vegetation survey subsets, land use and review orthophotos."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from io import BytesIO
import json
from uuid import uuid4

import numpy as np
from osgeo import gdal, ogr
from PIL import Image

from archive import read_manifest, read_record
from eco_structure_crops import CHM, FOLDER, _memory_tiff, _range, save_tif
from geodata import ANALYSIS_CRS, NODATA, cutline_mask, raster_bounds, transform_geometry
from ndvi_monthly import approved_grid
from reference_maps import PNOA_HISTORIC
from regional import fetch
from wildfire_catalog import ALHAMA, TERQUE
from wildfire_data import CATALOG

WCS = "https://wcs-mds.idee.es/mds"
SAMPLE_YEARS = (2008, 2010, 2013, 2016, 2019, 2022)


def grid_and_mask(base):
    grid = approved_grid(base)
    grid["height"] *= 3
    grid["width"] *= 3
    polygon = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(base["boundary"])), 4326, ANALYSIS_CRS)
    grid["mask"] = cutline_mask(polygon, grid["bounds"], grid["width"], grid["height"])
    return grid


def study_mask(root, grid, areas=None):
    """Both buffered fires plus any additional WGS84 GeoJSON polygons selected by the user."""
    events = read_record(root / CATALOG).get("features", [])
    pilots = [e for e in events if e["id"] in (ALHAMA, TERQUE)]
    result = np.zeros_like(grid["mask"])
    fire_ids = {e["id"] for e in events}
    for feature in pilots + list(areas or []):
        geo = feature["geometry"]
        if geo.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError("Choose a polygon for the vegetation-height import.")
        shape = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(geo)), 4326, ANALYSIS_CRS)
        if shape is None or shape.IsEmpty():
            raise ValueError("Choose a non-empty polygon for the vegetation-height import.")
        if not shape.IsValid():
            shape = shape.MakeValid()
        if feature.get("id") in fire_ids:
            shape = shape.Buffer(2000)
        result |= cutline_mask(shape, grid["bounds"], grid["width"], grid["height"])
    return result & grid["mask"]


def _wcs_tile(path, x, y, size, *, request=None):
    query = {"SERVICE": "WCS", "VERSION": "2.0.1", "REQUEST": "GetCoverage", "COVERAGEID": "mdsn_v025",
             "SUBSET": [f"x({x},{x+size})", f"y({y-size},{y})"], "FORMAT": "image/tiff",
             "SCALESIZE": f"x({size * 4 // 10}),y({size * 4 // 10})"}
    raw = (request or fetch)(WCS, query, timeout=85)
    if not raw.startswith((b"II", b"MM")):
        raise ValueError("IGN did not supply a vegetation-height raster.")
    with _memory_tiff(raw) as image:
        if (image.RasterCount != 1 or image.GetSpatialRef() is None
                or image.GetSpatialRef().GetAuthorityCode(None) not in ("3042", "25830")
                or not np.allclose(raster_bounds(image), (x, y-size, x+size, y), rtol=0, atol=3)
                or image.RasterXSize != size * 4 // 10 or image.RasterYSize != image.RasterXSize):
            raise ValueError("Unexpected MDSnV survey grid.")
        values = image.ReadAsArray().astype(np.float32)
        nodata = image.GetRasterBand(1).GetNoDataValue()
        values[~np.isfinite(values) | (values == nodata) | (values <= 0) | (values > 80)] = NODATA
        # The WCS supplies zeros for unclassified ground. They cannot establish zero tree height.
        save_tif(path, (x, y-size, x+size, y), values, "IGN MDSnV 2014/15", "m")


def first_height(root, grid, mask, progress):
    west, _, _, north = grid["bounds"]
    result = np.full(mask.shape, NODATA, np.float32)
    step = 300
    tasks = []
    for r in range(0, mask.shape[0], step):
        for c in range(0, mask.shape[1], step):
            if mask[r:r+step, c:c+step].any():
                x, y = round(west + c * 10), round(north - r * 10)
                tasks.append((r, c, x, y))

    def tile(info):
        r, c, x, y = info
        path = root / FOLDER / "mdsnv" / f"{x}-{y}-{step}.tif"
        if not path.is_file():
            _wcs_tile(path, x, y, step*10)
        with gdal.Open(str(path)) as src:
            values = src.ReadAsArray()
        if values.shape != (4*step, 4*step):
            raise ValueError("Incomplete IGN height block.")
        return r, c, values.reshape(step, 4, step, 4).max(axis=(1, 3))

    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, (r, c, tile_data) in enumerate(pool.map(tile, tasks), 1):
            crop = result[r:r+step, c:c+step]
            crop[:] = tile_data[:crop.shape[0], :crop.shape[1]]
            progress(stage="IGN vegetation heights 2014/15", done=i, total=len(tasks))
    result[~mask] = NODATA
    return result


@lru_cache(maxsize=1)
def _chm_index():
    # Published 2020 Andalusia laser-derived CHM. Published 128x128 float tiles,
    # BigTIFF, uncompressed. Fetch only rows intersecting the requested footprints.
    header = _range(CHM, 0, 16)
    if not header.startswith(b"II+\x00") or int.from_bytes(header[8:16], "little") != 6364974382:
        raise ValueError("Unexpected Andalucía canopy-height edition.")
    info = _range(CHM, 6364974382, 6366141048)
    tiles = np.frombuffer(info, "<u8", 97104, 6365363194 - 6364974382)
    sizes = np.frombuffer(info, "<u4", 97104, 6364974778 - 6364974382)
    if not np.all(sizes == 128 * 128 * 4) or not np.all(np.diff(tiles) == sizes[:-1]):
        raise ValueError("The Andalucía height grid changed layout.")
    return tiles


def second_height(root, grid, mask, progress):
    west, _, _, north = grid["bounds"]
    r0, c0 = round((4290000-north)/10), round((west-100000)/10)
    r1, c1 = r0 + mask.shape[0], c0 + mask.shape[1]
    if not (0 <= r0 < r1 <= 30400 and 0 <= c0 < c1 <= 52200):
        raise ValueError("Outside Andalucía height coverage.")
    folder = root / FOLDER / "chm2020"
    folder.mkdir(exist_ok=True, parents=True)
    jobs = []
    for r in range(r0//128, (r1+127)//128):
        m = mask[max(0, r*128-r0):(r+1)*128-r0]
        columns = np.flatnonzero(m.any(axis=0))
        if not len(columns):
            continue
        # Request runs of adjacent missing tiles. Distant fires can occupy the
        # same row without needing any of the terrain between their footprints.
        for c in np.unique((c0 + columns)//128).tolist():
            if (folder / f"{r}-{c}.tif").is_file():
                continue
            if jobs and jobs[-1][0] == r and jobs[-1][2] == c:
                jobs[-1] = (r, jobs[-1][1], c+1)
            else:
                jobs.append((r, c, c+1))
    offsets = _chm_index() if jobs else None

    def tiles(job):
        r, lo, hi = job
        start = int(offsets[r*408+lo])
        blob = _range(CHM, start, start + (hi-lo)*65536)
        block = np.frombuffer(blob, "<f4").reshape(hi-lo, 128, 128)
        for c, tile in enumerate(block, lo):
            dest = folder / f"{r}-{c}.tif"
            if dest.is_file():
                continue
            x, y = 100000+c*1280, 4290000-r*1280
            values = np.where(np.isfinite(tile) & (tile >= 0) & (tile < 80), tile, NODATA)
            save_tif(dest, (x, y-1280, x+1280, y), values, "PNOA-LiDAR derived canopy height 2020", "m")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, _ in enumerate(pool.map(tiles, jobs), 1):
            progress(stage="Andalucía laser canopy heights 2020", done=i, total=len(jobs))
    result = np.full(mask.shape, NODATA, np.float32)
    for path in folder.glob("*-*.tif"):
        if not all(s.isdigit() for s in path.stem.split("-")) or path.stem.count("-") != 1:
            continue
        r, c = (int(n)*128 for n in path.stem.split("-"))
        y, x = max(r0, r), max(c0, c)
        end_y, end_x = min(r1, r+128), min(c1, c+128)
        if y >= end_y or x >= end_x or not mask[y-r0:end_y-r0, x-c0:end_x-c0].any():
            continue
        with gdal.Open(str(path)) as src:
            result[y-r0:end_y-r0, x-c0:end_x-c0] = src.ReadAsArray(x-c, y-r, end_x-x, end_y-y)
    result[~mask] = NODATA
    return result


def load_sample(root, lon, lat, year):
    """Return one dated JPEG sample, 120 m across, plus actual acquisition year."""
    if type(year) is not int or year not in SAMPLE_YEARS:
        raise ValueError("Select an available PNOA flight year for the study area.")
    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint_2D(float(lon), float(lat))
    boundary = ogr.CreateGeometryFromJson(json.dumps(read_manifest(root / "andarax.sqlite")["boundary"]))
    if not boundary.Intersects(point):
        raise ValueError("Select a sample inside the approved study area.")
    p = transform_geometry(point, 4326, ANALYSIS_CRS)
    x, y = round(p.GetX()), round(p.GetY())
    path = root / FOLDER / "review" / f"{year}-{x}-{y}.jpg"
    if not path.is_file():
        params = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": f"PNOA{year}",
                  "STYLES": "", "CRS": "EPSG:25830", "BBOX": f"{x-60},{y-60},{x+60},{y+60}",
                  "WIDTH": 480, "HEIGHT": 480, "FORMAT": "image/png", "TRANSPARENT": "TRUE"}
        raw = fetch(PNOA_HISTORIC, params, timeout=35)
        with Image.open(BytesIO(raw)) as im:
            if (im.size != (480, 480) or im.convert("RGBA").getpixel((240, 240))[3] < 255
                    or all(lo == hi for lo, hi in im.convert("RGB").getextrema())):
                raise ValueError(f"No {year} orthophoto at this sample.")
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(uuid4().hex + ".tmp")
            try:
                im.convert("RGB").save(temp, format="JPEG", quality=94)
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
    return path.read_bytes(), year
