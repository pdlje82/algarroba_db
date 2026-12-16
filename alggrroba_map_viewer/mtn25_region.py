"""Prepare the 4 m IGN reference on a fixed grid over the approved mainland."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
from PIL import Image

from geodata import ANALYSIS_CRS, geometry_bounds, make_raster, normalized_bounds, rectangle, transform_geometry
from regional import IGN_TOPO, fetch


CELL = 4
SIZE = 1536
MAX_ZOOM = 15
STEP = CELL * SIZE
MARGIN = 1800


def plan(root):
    from regional_runtime import APPROVED
    from regional_terrain import _boundary

    if (root / "regional" / "municipalities.geojson").is_file():
        boundary, ids = _boundary(root)
        area = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(boundary)), 4326, ANALYSIS_CRS)
    else:
        # New installations also have the approved outlines used by the selector.
        from regional_runtime import INDEX
        entries = [m for m in json.loads(INDEX.read_bytes())["municipalities"] if m["proposed"]]
        ids = sorted(m["id"] for m in entries)
        polygons = [part for m in entries for part in m["polygons"]]
        geometry = ogr.CreateGeometryFromJson(json.dumps({"type": "MultiPolygon", "coordinates": polygons}))
        area = geometry.UnionCascaded()
    if ids != sorted(APPROVED):
        raise ValueError("Update the saved municipal boundaries before preparing the regional reference.")
    # Same mainland split as the viewer. Retain the coastal islets and holes.
    area = area.Intersection(rectangle((100000, 4020000, 900000, 5000000)))
    if area.IsEmpty():
        raise ValueError("No approved mainland polygons for IGN topography.")
    mask = area.Buffer(MARGIN)
    west, south, east, north = normalized_bounds(geometry_bounds(mask), STEP)
    blocks = [(x, y, x + STEP, y + STEP) for y in range(south, north, STEP) for x in range(west, east, STEP)
              if mask.Intersects(rectangle((x, y, x + STEP, y + STEP)))]
    revision = sha256(repr(("ign-mtn25-v1", ids, blocks, CELL)).encode()).hexdigest()[:16]
    return area, ids, blocks, revision


def extract(folder, bounds):
    x, y = bounds[:2]
    path = folder / f"{x}-{y}.tif"
    if path.exists():
        with gdal.ExceptionMgr(useExceptions=True):
            try:
                cached = gdal.Open(str(path))
                if ((cached.RasterXSize, cached.RasterYSize, cached.RasterCount) == (SIZE, SIZE, 3)
                        and cached.GetGeoTransform() == (x, CELL, 0, bounds[3], 0, -CELL)):
                    return path
            except RuntimeError:
                pass
            finally:
                cached = None
    data = fetch(IGN_TOPO, {
        "SERVICE": "WMS", "VERSION": "1.1.1", "REQUEST": "GetMap", "LAYERS": "mtn_rasterizado",
        "STYLES": "", "SRS": "EPSG:25830", "BBOX": ",".join(map(str, bounds)),
        "WIDTH": SIZE, "HEIGHT": SIZE, "FORMAT": "image/png",
    })
    with Image.open(BytesIO(data)) as image:
        if image.format != "PNG" or image.size != (SIZE, SIZE):
            raise ValueError(f"Unexpected IGN map format or size at {x},{y}.")
        pixels = np.asarray(image.convert("RGB")).transpose(2, 0, 1)
    dataset = make_raster(bounds, pixels, nodata=None)
    temp = path.with_suffix(".tmp")
    result = gdal.GetDriverByName("GTiff").CreateCopy(str(temp), dataset, options=["TILED=YES", "COMPRESS=DEFLATE"])
    if result is None:
        raise OSError(f"Could not save IGN map at {x},{y}.")
    result.FlushCache()
    result = None
    temp.replace(path)
    return path


def sources(root, blocks):
    folder = Path(root) / "regional" / "mtn25" / "4m"
    folder.mkdir(parents=True, exist_ok=True)
    results, failures = [], []
    print(f"Checking {len(blocks)} IGN extracts at 4 m per pixel.", flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(extract, folder, bounds): bounds for bounds in blocks}
        for index, job in enumerate(as_completed(jobs), 1):
            try:
                results.append(job.result())
            except Exception as exc:
                failures.append((jobs[job], str(exc)))
                print(f"IGN extract {jobs[job]} failed: {exc}", flush=True)
            if index % 10 == 0 or index == len(blocks):
                print(f"Checked {index}/{len(blocks)} IGN extracts, {len(failures)} failed.", flush=True)
    if failures:
        raise OSError(f"Retry the reference build to complete {len(failures)} missing IGN extracts.")
    return sorted(results)


def verify_tiles(writer, asset, area):
    """Require a rendered tile wherever any part of the mainland touches the grid."""
    from geodata import DISPLAY_CRS, MIN_ZOOM, crs, tile_extent

    projected = transform_geometry(area, ANALYSIS_CRS, DISPLAY_CRS)
    vector = ogr.GetDriverByName("Memory").CreateDataSource("")
    shapes = vector.CreateLayer("approved", srs=crs(DISPLAY_CRS), geom_type=ogr.wkbUnknown)
    feature = ogr.Feature(shapes.GetLayerDefn())
    feature.SetGeometry(projected)
    shapes.CreateFeature(feature)
    checked = 0
    for z in range(MIN_ZOOM, MAX_ZOOM + 1):
        left, top, right, bottom, extent = tile_extent(geometry_bounds(projected), z)
        step = (extent[2] - extent[0]) / (right - left)
        grid = gdal.GetDriverByName("MEM").Create("", right - left, bottom - top, 1, gdal.GDT_Byte)
        grid.SetProjection(crs(DISPLAY_CRS).ExportToWkt())
        grid.SetGeoTransform((extent[0], step, 0, extent[3], 0, -step))
        shapes.ResetReading()
        gdal.RasterizeLayer(grid, [1], shapes, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
        expected = {(left + int(x), top + int(y)) for y, x in np.argwhere(grid.ReadAsArray())}
        actual = set(writer.db.execute("SELECT x,y FROM tiles WHERE asset=? AND z=? AND length(data)>0", (asset, z)))
        if not expected or expected - actual:
            raise ValueError(f"IGN coverage check failed at zoom {z}: {len(expected - actual)} missing tiles.")
        checked += len(expected)
    return checked


def build(root, target, base):
    from alhama import GROUP_BASE, frame, layer
    from archive import ArchiveWriter, read_manifest
    from geodata import MIN_ZOOM, display_tiles, lonlat_bounds, raster_painter
    from mtn25 import LAYER, PREFIX, SOURCE, TITLE

    area, ids, blocks, revision = plan(root)
    if target.is_file() and read_manifest(target).get("revision") == revision:
        print(f"The offline {TITLE} map already covers all {len(ids)} approved municipalities.", flush=True)
        return
    paths = sources(root, blocks)
    asset = PREFIX + revision
    west, south, east, north = zip(*blocks)
    bounds = lonlat_bounds((min(west), min(south), max(east), max(north)))
    with ArchiveWriter(target, resume=True) as writer:
        prepared = writer.asset(asset)
        if not prepared:
            # Read a few display rows at a time instead of allocating a multi-gigabyte rectangle.
            mosaic = gdal.BuildVRT("", [str(path) for path in paths], addAlpha=True, strict=True)
            paint = raster_painter(mosaic, None, rgb=True)
            prepared = frame(asset=asset, minZoom=MIN_ZOOM, maxZoom=MAX_ZOOM)
            with writer.write_asset(asset, prepared) as write:
                def tiles():
                    previous = None
                    for tile in display_tiles(bounds, MAX_ZOOM, paint, imagery=True, strip_rows=3):
                        if tile[0] != previous:
                            previous = tile[0]
                            print(f"Rendering IGN topography at zoom {previous}/{MAX_ZOOM}.", flush=True)
                        yield tile
                write(tiles())
                # Roll back the asset on failure so a retry renders the missing tiles.
                checked = verify_tiles(writer, asset, area)
            del paint, mosaic
        else:
            checked = verify_tiles(writer, asset, area)
        print(f"Verified {checked:,} tiles intersecting the approved mainland.", flush=True)
        reference = layer(LAYER, TITLE, GROUP_BASE, "static", [prepared], "IGN / CNIG · MTN25", SOURCE,
                          note=f"Offline topography for the mainland of {len(ids)} approved municipalities.",
                          resolution=f"{CELL} m", referenceMap=True, regionalReference=True, municipalities=len(ids))
        writer.publish({
            "title": TITLE, "bounds": bounds, "base": LAYER, "defaultLayer": LAYER,
            "boundary": json.loads(transform_geometry(area, ANALYSIS_CRS, 4326).ExportToJson()),
            "start": base["start"], "end": base["end"], "coverage": [], "revision": revision,
            "municipalityIds": ids, "extracts": len(blocks), "checkedTiles": checked, "layers": [reference],
        })
    print(f"Published {TITLE} for {len(ids)} municipalities in {target.name}.", flush=True)
    # Keep checkpoints on any failure. A successful publication is the offline copy.
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            print(f"Could not release temporary extract {path.name}: {error}", flush=True)
