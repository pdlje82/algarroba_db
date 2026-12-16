"""Offline tests for dated historical tree sources and the common 30 m grid."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import numpy as np
    from osgeo import gdal
    import historical_tree_epochs as epochs
    from geodata import NODATA, make_raster, rectangle, transform_geometry
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL, Pillow and NumPy required.") from error


class EpochTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.bounds = (510000, 4080000, 510600, 4080600)
        self.mask = np.ones((20, 20), bool)
        self.mask[0] = False

    def test_acquisition_date_is_distinct_from_reference_year(self):
        self.assertEqual(epochs._source_dates(b"1:p199r035_20090326\n2:p198r034_20100314\n"),
                         {1: "2009-03-26", 2: "2010-03-14"})
        with self.assertRaises(ValueError):
            epochs._source_dates(b"2:p198r034_20111335")

    def test_glad_height_retains_zero_clips_mask_and_reuses_saved_year(self):
        x = np.arange(400, dtype=np.float32).reshape(self.mask.shape) % 12
        x[7, 7] = 0
        with patch.object(epochs, "_grid", return_value=(self.bounds, self.mask, ())), \
                patch.object(epochs, "_glad_window", return_value=make_raster(self.bounds, x)) as window:
            for _ in range(2):
                epochs.glad(self.root, lambda **kw: None, [2012])
            window.assert_called_once_with(epochs.GLAD + "Tree_height_2012.tif", ())
        with gdal.Open(str(self.root / epochs.FOLDER / "glad-2012.tif")) as src:
            np.testing.assert_array_equal(src.ReadAsArray(), np.where(self.mask, x, NODATA))

    def test_glad_rejects_unexpected_layout_before_fetching_rows(self):
        with patch.object(epochs, "_range", return_value=b"II*\x00") as read:
            with self.assertRaisesRegex(ValueError, "layout"):
                epochs._glad_window("https://example.org/", self.bounds)
            read.assert_called_once()

    def test_nasa_filters_special_codes_invalid_errors_and_prefers_lower_uncertainty(self):
        mask = np.array([True, True, True, True, True, False])
        a = epochs._merge(None, np.array([0, 200, 220, 100, 9, 6]), np.array([6, 4, 5, 6, 9, 2]), mask)
        b = epochs._merge(a, np.array([85, 50, 25, 30, 44, 8]), np.array([7, -1, np.nan, 7, 4, 3]), mask)
        np.testing.assert_array_equal(b[0], [0, NODATA, NODATA, 100, 44, NODATA])

    def test_nasa_offline_reuse_requires_all_dated_outputs(self):
        directory = self.root / epochs.FOLDER
        directory.mkdir(parents=True)
        (directory / "gfcc-2010.tif").touch()
        epochs.write_record(directory / "gfcc-2010.json", dict(datedYears=[2009], coverage=50))
        self.assertIsNone(epochs._saved_epoch(directory, 2010))
        (directory / "gfcc-dated-2009.tif").touch()
        with patch.object(epochs, "_grid", return_value=(self.bounds, self.mask, ())), \
                patch.object(epochs, "fetch") as fetch:
            epochs.nasa(self.root, lambda **kw: None, years=[2010])
            fetch.assert_not_called()

    def test_no_credentials_for_unexpected_scene(self):
        with patch.object(epochs, "earthdata_token") as token:
            with self.assertRaises(ValueError):
                epochs._get_zip("https://example.org")
            token.assert_not_called()

    def test_tcd_product_and_resolution(self):
        for name, year in (("TCD_2012_020m_E30N10_03035_V3_0.tif", 2012),
                           ("TCD_2015_020m_eu_03035_v1.tif", 2015),
                           ("CLMS_HRLVLCC_TCD_S2024_R10m_E31N16_03035_V01_R00.tif", 2024),
                           ("CLMS_HRLVLCC_TCDCL_S2024_R10m_E31N16_03035_V01_R00.tif", None),
                           ("TCD_2015_100m_E30N10.tif", None), ("TCD_2013_020m.tif", None)):
            self.assertEqual(epochs._tcd_year(Path(name)), year)

    def _tile(self, year, size, offset, value):
        shape = transform_geometry(rectangle(self.bounds), 25830, 3035)
        x, y = shape.Centroid().GetPoint()[:2]
        x, y = round(x/size)*size + offset, round(y/size)*size
        bounds = x, y-600, x+600, y+600
        arr = np.full((1200//size, 600//size), value, np.uint8)
        folder = self.root / epochs.STRUCTURE / 'copernicus'
        folder.mkdir(exist_ok=True, parents=True)
        path = folder / f"TCD_{year}_0{size}m_{offset}.tif"
        with make_raster(bounds, arr, epsg=3035, nodata=255) as ds:
            with gdal.Translate(str(path), ds, format="GTiff"):
                pass
        return path

    def test_copernicus_seams_mask_zeroes_and_no_effect_on_existing_tiles(self):
        for year, size in [(2012, 20), (2024, 10)]:
            west = self._tile(year, size, -600, 0)
            east = self._tile(year, size, 0, 90)
            result = epochs._tcd_crop([west, east], year, self.bounds, self.mask)
            self.assertTrue(np.all(result[0] == NODATA))
            self.assertEqual(result[self.mask].min(), 0)
            self.assertAlmostEqual(result[self.mask].max(), 90, places=4)
            self.assertTrue(np.any((result > 0) & (result < 90)))
            self.assertEqual(len(list(west.parent.glob(f"*_{year}_*.tif"))), 2)

    def test_copernicus_unclassified_stays_blank_and_result_reuses_local_tiles(self):
        self._tile(2015, 20, -600, 254)
        self._tile(2015, 20, 0, 50)
        with patch.object(epochs, "_grid", return_value=(self.bounds, self.mask, ())), \
                patch.object(epochs, "_tcd_crop", wraps=epochs._tcd_crop) as crop:
            for _ in range(2):
                epochs.copernicus(self.root, lambda **kw: None)
            crop.assert_called_once()
        with gdal.Open(str(self.root / epochs.FOLDER / "clms-2015.tif")) as src:
            self.assertEqual(src.GetGeoTransform(), (510000., 30., 0., 4080600., 0., -30.))
            values = src.ReadAsArray()
        self.assertTrue(np.all(values[:, :3] == NODATA))
        np.testing.assert_allclose(values[self.mask & (values != NODATA)], 50, atol=.0001)


if __name__ == "__main__":
    unittest.main()
