"""Regional moisture reads only the scenes needed to fill its cutline."""

import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from regional import BANDS_20, NODATA, mosaic


class MoistureMosaicTests(unittest.TestCase):
    def setUp(self):
        self.mask = np.array([[True, False, True]])
        self.grid = {"mask": self.mask, "height": 1, "width": 3}
        self.clear = np.zeros_like(self.mask)
        self.progress = Mock()
        self.read = self.enterContext(patch("regional.read_asset", side_effect=self.band))

    @staticmethod
    def band(scene, name, grid, receive):
        if name == "scl":
            return np.array([[4, 4, 6]])
        if scene == "partial" and name == "swir16":
            return np.array([[.25, .25, NODATA]])
        return np.full((1, 3), .5)

    def test_skip_remaining_scenes_only_after_both_bands_fill_the_cutline(self):
        values, filled = mosaic(["partial", "fill", "extra", "last"], BANDS_20, self.grid,
                                self.progress, clear_union=self.clear)
        np.testing.assert_array_equal(filled, self.mask)
        np.testing.assert_array_equal(self.clear, self.mask)
        np.testing.assert_array_equal(values[1], [[.25, NODATA, .5]])
        self.assertEqual([c.args[0] for c in self.read.call_args_list if c.args[1] == "scl"],
                         ["partial", "fill"])
        self.assertEqual(self.progress.band_read.call_count, 4)
        self.progress.bands_skipped.assert_called_once_with(4)

    def test_greenness_keeps_its_original_classification_reads(self):
        mosaic(["first", "extra"], ("red", "nir"), self.grid, self.progress)
        self.assertEqual([c.args[0] for c in self.read.call_args_list if c.args[1] == "scl"],
                         ["first", "extra"])
        self.progress.bands_skipped.assert_called_once_with(2)
