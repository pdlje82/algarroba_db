"""Read the original 10 m NDVI grid for area extensions and supplemental screening."""

import numpy as np
from osgeo import gdal

from geodata import ANALYSIS_CRS


def open_values(root, entry, grid):
    path = (root / entry["path"]).resolve()
    if not path.is_relative_to((root / "values").resolve()) or path.suffix != ".tif":
        raise ValueError(f"Invalid NDVI analysis path {entry['path']}.")
    west, _, _, north = grid["bounds"]
    source = gdal.Open(str(path))
    if ((source.RasterYSize, source.RasterXSize) != grid["mask"].shape
            or source.GetGeoTransform() != (west, 10, 0, north, 0, -10)
            or source.GetSpatialRef().GetAuthorityCode(None) != str(ANALYSIS_CRS)):
        raise ValueError(f"{path.name} does not match the approved 10 m NDVI grid.")
    return source


def read_values(root, entry, grid):
    with open_values(root, entry, grid) as source:
        return source.ReadAsArray()


def valid_pixels(pixels):
    return np.isfinite(pixels) & (pixels >= -1) & (pixels <= 1)
