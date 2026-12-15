"""Create display tiles and retain their georeferenced source values."""

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import numpy as np
from osgeo import gdal, gdal_array, ogr, osr
from PIL import Image, ImageColor

gdal.UseExceptions()
ogr.UseExceptions()
gdal.SetConfigOption("GDAL_HTTP_TIMEOUT", "45")
gdal.SetConfigOption("GDAL_HTTP_CONNECTTIMEOUT", "12")
gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "2")
gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
gdal.SetConfigOption("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "NO")
gdal.SetConfigOption("CPL_VSIL_CURL_CACHE_SIZE", str(64 * 1024**2))
gdal.SetCacheMax(192 * 1024**2)

TILE_SIZE = 256
WORLD = 20037508.342789244
DISPLAY_CRS = 3857
ANALYSIS_CRS = 25830
NODATA = -9999
MIN_ZOOM = 7

NDVI = [
    (-1, "#454a65"), (0, "#b28560"), (.2, "#e5d29d"), (.4, "#b4bc70"),
    (.6, "#739b58"), (.8, "#3e7647"), (1, "#174633"),
]
NDMI = [
    (-1, "#8d452f"), (-.4, "#c98f64"), (0, "#e8d6a4"),
    (.3, "#8bb9a8"), (.6, "#478a90"), (1, "#305b80"),
]
RAIN = [(0, "#e1ddc2"), (2, "#b9d1c5"), (10, "#74b8c5"), (25, "#3d82b3"), (60, "#273f77")]
TEMP = [(-12, "#314b82"), (0, "#6698c2"), (10, "#bedbd3"), (20, "#eed7a0"), (30, "#d08b53"), (42, "#9d3e35")]
DEM = [(0, "#d1c7a6"), (500, "#a7ad78"), (1000, "#8b8564"), (2000, "#c1a790"), (3500, "#eee3d7")]
SLOPE = [(0, "#e0d9b8"), (15, "#d2b37b"), (30, "#a77a57"), (45, "#714d49"), (75, "#432d42")]
ASPECT = [(0, "#8dbc9f"), (90, "#ddc66d"), (180, "#b87a67"), (270, "#7774a6"), (360, "#8dbc9f")]
RUNOFF = [(2, "#b8d4db"), (10, "#78b4c9"), (50, "#4b8db0"), (500, "#295881"), (3000, "#263e65")]


def crs(epsg):
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(epsg)
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return ref


def transform_geometry(geometry, source, target):
    output = geometry.Clone()
    output.Transform(osr.CoordinateTransformation(crs(source), crs(target)))
    return output


def geometry_bounds(geometry):
    west, east, south, north = geometry.GetEnvelope()
    return west, south, east, north


def rectangle(bounds):
    west, south, east, north = bounds
    line = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)):
        line.AddPoint_2D(x, y)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(line)
    return polygon


def lonlat_bounds(bounds, epsg=ANALYSIS_CRS):
    return list(geometry_bounds(transform_geometry(rectangle(bounds), epsg, 4326)))


def raster_bounds(dataset):
    x, px, rotation, y, tilt, py = dataset.GetGeoTransform()
    if rotation or tilt or px <= 0 or py >= 0:
        raise ValueError("The preparation source must be a north-up raster with a known grid.")
    return x, y + py * dataset.RasterYSize, x + px * dataset.RasterXSize, y


def make_raster(bounds, values, epsg=ANALYSIS_CRS, names=None, units=None, nodata=NODATA):
    if values.ndim == 2:
        values = values[np.newaxis, :, :]
    height, width = values.shape[1:]
    west, south, east, north = bounds
    band_type = gdal_array.NumericTypeCodeToGDALTypeCode(values.dtype.type)
    if band_type is None:
        raise ValueError(f"Unsupported numeric raster type: {values.dtype}.")
    dataset = gdal.GetDriverByName("MEM").Create("", width, height, len(values), band_type)
    dataset.SetGeoTransform((west, (east - west) / width, 0, north, 0, -(north - south) / height))
    dataset.SetProjection(crs(epsg).ExportToWkt())
    for i, values_for_band in enumerate(values, 1):
        band = dataset.GetRasterBand(i)
        band.WriteArray(values_for_band)
        if nodata is not None:
            band.SetNoDataValue(nodata)
        if names:
            band.SetDescription(names[i - 1])
        if units:
            band.SetUnitType(units[i - 1])
    return dataset


def reflectance_values(bounds, values, names):
    """Keep Sentinel-2 reflectance at its original 1/10000 quantization."""
    valid = (values != NODATA) & np.isfinite(values)
    if not valid.any():
        raise ValueError("The Sentinel-2 grid has no valid reflectance values.")
    native = values[valid].astype(np.float64)
    scale = 1e-4
    quantized = np.rint(native / scale)
    units = ["surface reflectance"] * len(names)
    # Floating-point arithmetic can differ by one ULP from the exact source grid.
    tolerance = np.finfo(values.dtype).eps * np.maximum(1, np.abs(native)) * 2
    if np.any(np.abs(quantized * scale - native) > tolerance):
        return make_raster(bounds, values, names=names, units=units)
    if quantized.min() >= -32767 and quantized.max() <= 32767:
        dtype, nodata = np.int16, -32768
    else:
        dtype, nodata = np.int32, -2147483648
    encoded = np.full(values.shape, nodata, dtype=dtype)
    encoded[valid] = quantized.astype(dtype)
    dataset = make_raster(bounds, encoded, names=names, units=units, nodata=nodata)
    for index in range(1, dataset.RasterCount + 1):
        dataset.GetRasterBand(index).SetScale(scale)
        dataset.GetRasterBand(index).SetOffset(0)
    return dataset


def normalized_bounds(bounds, pixel_size):
    west, south, east, north = bounds
    return (math.floor(west / pixel_size) * pixel_size, math.floor(south / pixel_size) * pixel_size,
            math.ceil(east / pixel_size) * pixel_size, math.ceil(north / pixel_size) * pixel_size)


def cutline_mask(geometry, bounds, width, height):
    source = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = source.CreateLayer("clip", srs=crs(ANALYSIS_CRS), geom_type=ogr.wkbUnknown)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(geometry)
    layer.CreateFeature(feature)
    raster = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    west, south, east, north = bounds
    raster.SetGeoTransform((west, (east - west) / width, 0, north, 0, -(north - south) / height))
    raster.SetProjection(crs(ANALYSIS_CRS).ExportToWkt())
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    return raster.ReadAsArray().astype(bool)


def subset_grid(grid, mask):
    rows, columns = np.nonzero(mask)
    if not len(columns):
        return None
    west, south, east, north = grid["bounds"]
    dx, dy = (east - west) / grid["width"], (north - south) / grid["height"]
    top, bottom = int(rows.min()), int(rows.max()) + 1
    left, right = int(columns.min()), int(columns.max()) + 1
    subset = np.s_[top:bottom, left:right]
    return subset, {"bounds": (west + left * dx, north - bottom * dy, west + right * dx, north - top * dy),
                    "width": right - left, "height": bottom - top, "mask": mask[subset]}


def keep_values(archive, asset, dataset):
    """Use versioned, lossless GeoTIFFs for analysis independently of the visible map."""
    entries = []
    for index in range(1, dataset.RasterCount + 1):
        band = dataset.GetRasterBand(index)
        entries.append({
            "name": band.GetDescription() or f"Band {index}",
            "dataType": gdal.GetDataTypeName(band.DataType),
            "unit": band.GetUnitType(),
            "nodata": band.GetNoDataValue(),
            "scale": band.GetScale(),
            "offset": band.GetOffset(),
        })
    # Hash georeferencing and pixel bytes so updates never replace a file in a published manifest.
    digest = sha256(repr((dataset.GetGeoTransform(), dataset.GetProjection(), entries)).encode())
    for index in range(1, dataset.RasterCount + 1):
        band = dataset.GetRasterBand(index)
        for start in range(0, dataset.RasterYSize, 256):
            digest.update(band.ReadRaster(0, start, dataset.RasterXSize, min(256, dataset.RasterYSize - start)))
    relative = Path("values") / archive.stem / f"{asset}-{digest.hexdigest()[:16]}.tif"
    target = archive.parent / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tif", delete=False) as temp:
            temporary = Path(temp.name)
        try:
            sample_type = dataset.GetRasterBand(1).DataType
            predictor = "FLOATING_POINT" if sample_type in (gdal.GDT_Float32, gdal.GDT_Float64) else "STANDARD"
            output = gdal.Translate(
                str(temporary), dataset, format="COG",
                creationOptions=["COMPRESS=ZSTD", "LEVEL=6", f"PREDICTOR={predictor}",
                                 "BLOCKSIZE=256", "OVERVIEWS=NONE"],
            )
            output = None
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    ref = dataset.GetSpatialRef()
    return {
        "path": relative.as_posix(),
        "crs": ref.GetAuthorityCode(None) if ref else None,
        "shape": [dataset.RasterYSize, dataset.RasterXSize],
        "transform": list(dataset.GetGeoTransform()),
        "bands": entries,
    }


def tile_extent(bounds_3857, zoom):
    west, south, east, north = bounds_3857
    span = 2 * WORLD / 2**zoom
    x0 = math.floor((west + WORLD) / span)
    x1 = math.ceil((east + WORLD) / span)
    y0 = math.floor((WORLD - north) / span)
    y1 = math.ceil((WORLD - south) / span)
    extent = (x0 * span - WORLD, WORLD - y1 * span, x1 * span - WORLD, WORLD - y0 * span)
    return x0, y0, x1, y1, extent


def ramp_legend(palette, unit=""):
    return [{"text": f"{value:g}{' ' + unit if unit else ''}", "color": color} for value, color in palette]


class IndexedRamp:
    """A fixed display palette with a separate transparent index for NoData."""

    def __init__(self, palette):
        self.points = [value for value, _ in palette]
        if len(self.points) < 2 or any(a >= b for a, b in zip(self.points, self.points[1:])):
            raise ValueError("A display palette needs increasing stops.")
        self.anchors = np.linspace(1, 255, len(self.points))
        rgb = [ImageColor.getrgb(color) for _, color in palette]
        channels = [np.rint(np.interp(np.arange(256), self.anchors, channel)).astype(np.uint8) for channel in zip(*rgb)]
        self.palette = np.stack(channels, axis=1).tobytes()

    def bins(self, values, nodata=NODATA):
        valid = np.isfinite(values) & (values != nodata)
        indexes = np.zeros(values.shape, dtype=np.uint8)
        indexes[valid] = np.rint(np.interp(values[valid], self.points, self.anchors)).astype(np.uint8)
        return indexes

    def image(self, indexes):
        output = Image.fromarray(indexes, "P")
        output.putpalette(self.palette)
        output.info["transparency"] = 0
        return output



def warp(dataset, extent, width, height, *, rgb=False):
    if rgb:
        return gdal.Warp(
            "", dataset, format="MEM", dstSRS=f"EPSG:{DISPLAY_CRS}", width=width, height=height,
            outputBounds=extent, srcBands=[1, 2, 3] if dataset.RasterCount >= 3 else [1],
            dstAlpha=True, outputType=gdal.GDT_Byte, resampleAlg="bilinear",
        )
    return gdal.Warp(
        "", dataset, format="MEM", dstSRS=f"EPSG:{DISPLAY_CRS}", width=width, height=height,
        outputBounds=extent, srcBands=[1], dstNodata=NODATA, outputType=gdal.GDT_Float32, resampleAlg="near",
    )


def raster_painter(dataset, palette, *, rgb=False):
    if not rgb and not palette:
        raise ValueError("Numeric display layers need a palette.")
    ramp = None if rgb else IndexedRamp(palette)

    def paint(extent, width, height):
        output = warp(dataset, extent, width, height, rgb=rgb).ReadAsArray()
        if rgb:
            if len(output) == 2:
                output = output[[0, 0, 0, 1], :, :]
            return Image.fromarray(output.transpose(1, 2, 0), "RGBA")
        return ramp.image(ramp.bins(output))
    return paint


def webp_encoder():
    driver = gdal.GetDriverByName("WEBP")
    if driver is None:
        raise ValueError("GDAL's WebP driver is required for translucent satellite display tiles.")
    scratch = gdal.GetDriverByName("MEM").Create("", TILE_SIZE, TILE_SIZE, 4, gdal.GDT_Byte)
    interpretation = (gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand, gdal.GCI_AlphaBand)
    for i, channel in enumerate(interpretation, 1):
        scratch.GetRasterBand(i).SetColorInterpretation(channel)
    path = f"/vsimem/map-tile-{uuid4().hex}.webp"

    def encode(tile):
        pixels = np.asarray(tile)
        for i in range(4):
            scratch.GetRasterBand(i + 1).WriteArray(pixels[:, :, i])
        try:
            encoded = driver.CreateCopy(path, scratch, options=["QUALITY=86"])
            if encoded is None:
                raise ValueError("GDAL failed to encode a WebP tile.")
            encoded = None
            return bytes(gdal.VSIGetMemFileBuffer_unsafe(path))
        finally:
            gdal.Unlink(path)
    return encode


def display_tiles(bounds, max_zoom, paint, *, imagery=False, strip_rows=None):
    """Optionally paint a few tile rows at a time for wide high-resolution surveys."""
    metres = geometry_bounds(transform_geometry(rectangle(bounds), 4326, DISPLAY_CRS))
    encode_webp = webp_encoder() if imagery else None
    for zoom in range(MIN_ZOOM, max_zoom + 1):
        x0, y0, x1, y1, extent = tile_extent(metres, zoom)
        rows = strip_rows or (y1 - y0)
        span = 2 * WORLD / 2**zoom
        for y in range(y0, y1):
            if (y - y0) % rows == 0:
                stop = min(y + rows, y1)
                strip = (extent[0], WORLD - stop * span, extent[2], WORLD - y * span)
                image = paint(strip, (x1 - x0) * TILE_SIZE, (stop - y) * TILE_SIZE)
                indexed = image.mode == "P" and image.info.get("transparency") == 0
                if not indexed:
                    image = image.convert("RGBA")
            for x in range(x0, x1):
                left, top = (x - x0) * TILE_SIZE, ((y - y0) % rows) * TILE_SIZE
                tile = image.crop((left, top, left + TILE_SIZE, top + TILE_SIZE))
                alpha = tile if indexed else tile.getchannel("A")
                if not alpha.getbbox():
                    continue
                stream = BytesIO()
                if imagery and not indexed and alpha.getextrema() == (255, 255):
                    tile.convert("RGB").save(stream, format="JPEG", quality=87)
                    mime = "image/jpeg"
                elif imagery and not indexed:
                    yield zoom, x, y, "image/webp", encode_webp(tile)
                    continue
                else:
                    tile.save(stream, format="PNG", compress_level=2,
                              **({"transparency": 0} if indexed else {}))
                    mime = "image/png"
                yield zoom, x, y, mime, stream.getvalue()


def encode_display_tiles(writer, asset, spec, bounds, max_zoom, paint, *, imagery=False):
    saved = writer.asset(asset)
    if saved is not None:
        return saved
    frame = {"asset": asset, "minZoom": MIN_ZOOM, "maxZoom": max_zoom, **spec}
    with writer.write_asset(asset, frame) as write_tiles:
        write_tiles(display_tiles(bounds, max_zoom, paint, imagery=imagery))
    return frame


def pack_raster(writer, asset, source, spec, bounds, max_zoom, *, palette=None, rgb=False, retain=True):
    saved = writer.asset(asset)
    if saved is not None:
        return saved
    dataset = source if isinstance(source, gdal.Dataset) else gdal.Open(str(source))
    if retain:
        spec = {**spec, "values": keep_values(writer.target, asset, dataset)}
    return encode_display_tiles(
        writer, asset, spec, bounds, max_zoom, raster_painter(dataset, palette, rgb=rgb), imagery=rgb,
    )


@contextmanager
def temporary_file(suffix):
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as file:
        path = Path(file.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)
