"""Resume the approved mainland's 10 m canopy and height inputs independently of NDVI.

Run with QGIS Python. Zenodo's LZW coverage files are compressed by full Iberian
row. Each requested row is decoded once, then only missing local cells are kept.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import time

import numpy as np
from osgeo import gdal, ogr

from archive import data_directory, preparation_lock, read_record, write_record
from eco_structure_crops import FOLDER, TREE_IDS, _tree_block, _tree_index, save_tif, tree_link
from geodata import NODATA, cutline_mask, geometry_bounds, rectangle, transform_geometry
from regional_runtime import APPROVED
from regional_structure import ROOT, _grid, _recent_height

SHARED = ROOT / "shared"
YEARS = (2020, 2021, 2019, 2018, 2017)
STEP = 96


def outlines(root):
    features = read_record(root / "regional/municipalities.geojson")["features"]
    shapes = {f["properties"]["id"]: f["geometry"] for f in features if f["properties"]["id"] in APPROVED}
    if set(shapes) != set(APPROVED):
        raise ValueError("Prepare the approved municipal boundaries before downloading tree data.")
    return shapes


def heights(root):
    with preparation_lock(root / SHARED / "source-height"):
        for code, shape in outlines(root).items():
            _, grid, excluded = _grid(shape)
            for attempt in range(6):
                try:
                    data = _recent_height(root, grid, lambda **info: None)
                    break
                except (OSError, RuntimeError) as exc:
                    if attempt == 5:
                        raise
                    print(code, type(exc).__name__, "retrying missing tiles", flush=True)
                    time.sleep(min(240, 15 * 2**attempt))
            print(code, int(np.isfinite(data).sum()), "height cells,", round(excluded, 2), "ha outside survey", flush=True)
        height_mosaic(root)


def height_mosaic(root):
    """Provide one fast, window-readable source instead of opening thousands of tiles."""
    sources = []
    for folder in (root, root / SHARED):
        sources.extend(str(path) for path in (folder / FOLDER / "chm2020").glob("*-*.tif")
                       if all(part.isdigit() for part in path.stem.split("-")))
    if not sources:
        raise ValueError("No height survey tiles available.")
    dest = root / SHARED / "height-2020.tif"
    temp = dest.with_suffix(".tmp")
    with gdal.BuildVRT("", sources, srcNodata=NODATA, VRTNodata=NODATA) as tiles:
        with gdal.Translate(str(temp), tiles, format="GTiff", creationOptions=[
                "TILED=YES", "COMPRESS=ZSTD", "PREDICTOR=3", "SPARSE_OK=TRUE"]):
            pass
    temp.replace(dest)


def strips(shapes):
    # The southern edge of the mainland excludes Alborán, outside this survey.
    mainland = rectangle((100000, 3986000, 622000, 4290000))
    merged = ogr.Geometry(ogr.wkbGeometryCollection)
    for shape in shapes.values():
        feature = transform_geometry(ogr.CreateGeometryFromJson(json.dumps(shape)), 4326, 25830)
        merged.AddGeometry(feature.Intersection(mainland))
    west, south, east, north = geometry_bounds(merged)
    r0, r1 = int((4895560 - north) // 10), int(np.ceil((4895560 - south) / 10))
    c0, c1 = int((west + 40880) // 10), int(np.ceil((east + 40880) / 10))
    if not (0 <= r0 < r1 <= 87320 and 0 <= c0 < c1 <= 117920):
        raise ValueError("Study area outside the checked Iberian canopy grids.")
    for batch, lo, hi in [(1, r0, min(81010, r1)), (2, max(r0, 81010), r1)]:
        for row in range(lo, hi, STEP):
            end = min(row + STEP, hi)
            x, y = 10 * c0 - 40880, 4895560 - 10 * row
            box = (x, y - 10 * (end-row), x + 10 * (c1-c0), y)
            mask = cutline_mask(merged, box, c1-c0, end-row)
            columns = np.flatnonzero(mask.any(axis=0))
            if len(columns):
                a, b = int(columns[0]), int(columns[-1])+1
                yield batch, row, end, c0+a, (x+10*a, box[1], x+10*b, y), mask[:, a:b].copy()


def missing(mask, bounds, original):
    out = mask.copy()
    west, _, _, north = bounds
    for x, y, width, height in original:
        row, col = (north-y)//10, (x-west)//10
        out[max(0, row):max(0, row+height), max(0, col):max(0, col+width)] = False
    return out


def plan(root, year, rows):
    original = []
    for path in (root / FOLDER / "su").glob(f"{year}-*/cover.tif"):
        with gdal.Open(str(path)) as src:
            x, _, _, y, _, _ = src.GetGeoTransform()
            original.append((round(x), round(y), src.RasterXSize, src.RasterYSize))
    folder = root / SHARED / "canopy" / str(year)
    folder.mkdir(parents=True, exist_ok=True)
    for batch, row, end, col, bounds, mask in rows:
        path = folder / ("-".join(map(str, bounds)) + ".tif")
        if path.is_file():
            continue
        take = missing(mask, bounds, original)
        if take.any():
            yield path, batch, row, end, col, bounds, take


def fetch(job, indices):
    path, batch, row, end, col, bounds, take = job
    url, index = indices[batch]
    raw = _tree_block((path.with_suffix(".npy"), url, index, col, take.shape[1], row, end))
    values = np.load(raw, allow_pickle=False)
    valid = np.isfinite(values) & (values >= -.5) & (values <= 1.5)
    if values.shape != take.shape or valid[take].mean() < .95:
        raise ValueError("Unexpected canopy units or incomplete Iberian strip.")
    # Zero is a possible observation. Retain the source's zero-padding caveat.
    mapped = np.where(valid & take, np.clip(values, 0, 1)*100, NODATA)
    save_tif(path, bounds, mapped, "Su et al. tree coverage ratio", "%")
    raw.unlink(missing_ok=True)
    return path


def download(root, years=YEARS):
    from regional_jobs import space
    directory = root / SHARED / "canopy"
    directory.mkdir(parents=True, exist_ok=True)
    status = directory / "status.json"
    with preparation_lock(directory / "source-canopy"):
        rows = list(strips(outlines(root)))
        finished = []
        year = done = total = 0

        def update(state, detail):
            write_record(status, dict(state=state, year=year, done=done, total=total, years=finished,
                                      detail=detail, updated=datetime.now(timezone.utc).isoformat(timespec="seconds")))
            print(state, year, done, "/", total, detail, flush=True)

        try:
            for year in years:
                if year not in TREE_IDS:
                    raise ValueError("Unknown canopy survey year.")
                budget = space(root, 1_000_000_000)
                if budget["blocked"]:
                    raise ValueError(budget["blocked"])
                done = 0
                total = len(list(plan(root, year, rows)))
                update("running", "Checking saved canopy strips")
                for attempt in range(6):
                    pending = list(plan(root, year, rows))
                    if not pending:
                        break
                    done = total - len(pending)
                    try:
                        indices = {}
                        for batch in sorted({job[1] for job in pending}):
                            url = tree_link(year, batch)
                            indices[batch] = (url, _tree_index(url))
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            # Bounded batches allow a throttled provider to recover.
                            for start in range(0, len(pending), 4):
                                for _ in pool.map(lambda job: fetch(job, indices), pending[start:start+4]):
                                    done += 1
                                    update("running", "Saving 10 m canopy estimates")
                        break
                    except (OSError, RuntimeError, ValueError, EOFError) as exc:
                        if attempt == 5:
                            raise
                        delay = min(300, 30 * 2**attempt)
                        update("retrying", f"{type(exc).__name__}. Retrying missing strips in {delay} s.")
                        time.sleep(delay)
                finished.append(year)
                update("running", "Canopy year complete")
            update("complete", "All requested canopy years saved")
        except Exception as exc:
            update("failed", str(exc).splitlines()[0][:200])
            raise


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product", choices=["height", "canopy", "both"])
    parser.add_argument("--data-dir", type=Path, default=data_directory())
    args = parser.parse_args()
    gdal.UseExceptions()
    (args.data_dir / SHARED).mkdir(parents=True, exist_ok=True)
    if args.product != "canopy":
        heights(args.data_dir)
    if args.product != "height":
        download(args.data_dir)
