"""Read the documented Iberian grids by HTTP byte range; never download a country raster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import IncompleteRead
from pathlib import Path
import struct
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import numpy as np
from osgeo import gdal

from geodata import NODATA, make_raster

# Su et al., Scientific Data (2025), Table 3. Zenodo CC BY 4.0.
TREE_IDS = {2017: 15032307, 2018: 15032393, 2019: 15032448, 2020: 15032488, 2021: 15032553}
CHM = "https://zenodo.org/records/13946862/files/CHM_ANDALUCIA_2020_10m.tif"
FOLDER = Path("sources/andarax/eco-structure")


def tree_link(year, batch):
    name = f"Predicted_tree_coverage_ratio_from_GEDI_Sentinel_based_UNET_model_{year}_batch_{batch}.tif"
    return f"https://zenodo.org/records/{TREE_IDS[year]}/files/{name}"


def _range(url, start, stop):
    """Only use end-exclusive byte ranges and reject servers returning a full object."""
    if not 0 <= start < stop or stop - start > 100 * 1024**2:
        raise ValueError("Unexpected length for a remote raster subset.")
    request = Request(url, headers={"Range": f"bytes={start}-{stop - 1}", "User-Agent": "Algarroba-map-viewer/0.1"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=100) as response:
                expected = f"bytes {start}-{stop - 1}/"
                if response.status != 206 or not response.headers.get("Content-Range", "").startswith(expected):
                    raise ValueError("The provider does not support partial raster downloads.")
                data = response.read(stop - start)
                if len(data) != stop - start:
                    raise IncompleteRead(data, stop - start - len(data))
                return data
        except (URLError, TimeoutError, IncompleteRead, ConnectionError) as error:
            if attempt == 4 or isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            delay = 2 ** (attempt + 1)
            if isinstance(error, HTTPError) and error.code == 429:
                delay = max(delay, 30)
            sleep(delay)


@contextmanager
def _memory_tiff(data):
    path = "/vsimem/" + uuid4().hex + ".tif"
    gdal.FileFromMemBuffer(path, data)
    try:
        with gdal.Open(path) as src:
            yield src
    finally:
        gdal.Unlink(path)


def save_tif(path, bounds, values, name, unit):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(uuid4().hex + ".tif")
    try:
        dataset = make_raster(bounds, values.astype(np.float32, copy=False), names=[name], units=[unit])
        with gdal.Translate(str(temp), dataset, creationOptions=["TILED=YES", "COMPRESS=ZSTD", "PREDICTOR=3"]):
            pass
        with gdal.Open(str(temp)) as src:
            if not np.array_equal(src.ReadAsArray(), values):
                raise ValueError("The downloaded vegetation data did not pass the write check.")
        # Windows scanners sometimes keep a freshly verified TIFF open briefly.
        for retry in range(8):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if retry == 7:
                    raise
                sleep(.1 * (retry + 1))
    finally:
        temp.unlink(missing_ok=True)


def _tree_index(url):
    # These specific products are classic, little-endian LZW GeoTIFFs, one strip per 10 m row.
    # GDAL's generic range reader would issue thousands of individual requests.
    head = _range(url, 0, 750000)
    if head[:8] != b"II*\x00\x08\x00\x00\x00":
        raise ValueError("Unsupported tree coverage file layout.")
    tags = {key: (kind, count, value) for key, kind, count, value in
            (struct.unpack_from("<HHII", head, 10 + k * 12) for k in range(struct.unpack_from("<H", head, 8)[0]))}
    rows = tags[257][-1]
    if (tags[278][-1] != 1 or tags[256][-1] != 117920 or tags[273][:2] != (4, rows)
            or tags[279][:2] != (4, rows) or rows > 90020):
        raise ValueError("Unexpected Iberian tree coverage grid.")
    with _memory_tiff(head) as src:
        if (src.GetSpatialRef().GetAuthorityCode(None) != "3042"
                or src.GetGeoTransform() != (-40880., 10., 0., 4895560., 0., -10.)):
            raise ValueError("Unexpected Iberian grid origin.")
    return (head, tags[273][-1], np.frombuffer(head, "<u4", rows, tags[273][-1]),
            np.frombuffer(head, "<u4", rows, tags[279][-1]))


def _store_block(path, values):
    temp = path.with_name(uuid4().hex + ".npy")
    try:
        np.save(temp, values, allow_pickle=False)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _tree_block(job):
    path, url, index, col, width, row, end = job
    if path.is_file():
        return path
    head, pos, offsets, sizes = index
    start = int(offsets[row])
    stop = int(offsets[end - 1]) + int(sizes[end - 1])
    if not (np.all(offsets[row:end] >= start) and np.all(offsets[row:end] + sizes[row:end] <= stop)):
        raise ValueError("The Iberian tree map is not in continuous strips.")
    # Keep metadata and the requested strips in memory, remapping just their offsets.
    # No other rows are read. GDAL handles the original compression and sample type.
    buffer = bytearray(head)
    ptr = np.frombuffer(buffer, "<u4", len(offsets), pos)
    ptr[row:end] = offsets[row:end] - start + len(head)
    with _memory_tiff(bytes(buffer) + _range(url, start, stop)) as src:
        data = src.ReadAsArray(col, row, width, end - row)
    if not np.isfinite(data).all() or data.shape != (end - row, width):
        raise ValueError("Incomplete tree cover crop.")
    _store_block(path, data)
    return path


def su_coverage(root, grid, year, progress):
    """Cropped tree coverage ratio as a percentage, with clipped U-Net overshoot."""
    west, south, east, north = grid["bounds"]
    col, row = round((west + 40880) / 10), round((4895560 - north) / 10)
    width, height = grid["width"], grid["height"]
    folder = root / FOLDER / "su" / f"{year}-{col}-{row}-{width}-{height}"
    target = folder / "cover.tif"
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    if not (78775 <= row < row + height <= 81943 and 0 <= col < col + width <= 117920):
        raise ValueError("Outside the checked Iberian study grid.")
    jobs = []
    # The published batches overlap by 20 rows. Use the centre of that overlap.
    for batch, lo, hi in [(1, row, min(row + height, 81010)), (2, max(row, 81010), row + height)]:
        if hi <= lo:
            continue
        url = tree_link(year, batch)
        index = _tree_index(url)
        for start in range(lo, hi, 112):
            end = min(start + 112, hi)
            jobs.append((folder / f"{batch}-{start}-{end}.npy", url, index, col, width, start, end))
    values = np.full((height, width), NODATA, np.float32)
    with ThreadPoolExecutor(max_workers=3) as executor:
        for i, (job, part) in enumerate(zip(jobs, executor.map(_tree_block, jobs)), 1):
            start, end = job[-2:]
            values[start - row:end - row] = np.load(part, allow_pickle=False)
            progress(stage=f"Reading Iberian tree cover {year}", done=i, total=len(jobs))
    # Water and unmodelled locations have zero padding, without a separate QA band.
    # Preserve the numeric model predictions. Mask only unsupported values.
    valid = np.isfinite(values) & (values >= -.5) & (values <= 1.5)
    if valid.mean() < .95 or np.count_nonzero(values > 0) < .1 * values.size:
        raise ValueError("Unexpected scale or incomplete tree coverage.")
    mapped = np.where(valid, np.clip(values, 0, 1) * 100, NODATA)
    save_tif(target, grid["bounds"], mapped, "Su et al. tree coverage ratio", "%")
    for job in jobs:
        job[0].unlink(missing_ok=True)
    return target
