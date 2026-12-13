"""Checks for same-date original-pixel recovery before monthly compositing."""

from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from ndvi_monthly_sources import _restore_native_day, monthly_backfill_blockers, open_monthly_source
from geodata import NODATA


class MonthlyObservationTests(unittest.TestCase):
    def test_a_clear_original_cell_fills_an_omitted_cutout_before_monthly_estimates(self):
        day = "2019-07-12"
        grid = {"bounds": (500000, 4100000, 500090, 4100030), "width": 3, "height": 1,
                "mask": np.ones((1, 3), dtype=bool)}
        native = {"bounds": grid["bounds"], "width": 9, "height": 3, "mask": np.ones((3, 9), dtype=bool)}
        omitted = np.zeros((3, 9), dtype=bool)
        omitted[:, 3:] = True
        starting = np.full((3, 9), NODATA, dtype=np.float32)
        starting[:, :3] = 0.3

        def original_band(item, name, grid):
            self.assertEqual(item["id"], "S2A_original")
            if name == "scl":
                return np.tile([4, 4, 4, 9, 9, 9], (3, 1))
            return np.full((3, 6), 0.2 if name == "red" else 0.6, dtype=np.float32)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sources" / "andarax" / "daily.tif"
            path.parent.mkdir(parents=True)
            with (patch("ndvi_monthly_sources._raster", side_effect=lambda *args: starting.copy()),
                  patch("ndvi_monthly_sources.read_asset", side_effect=original_band),
                  patch("ndvi_monthly_sources.candidates") as catalogue):
                restored = _restore_native_day(
                    root, path, grid, native, omitted, {"sourceIds": ["S2A_saved"]}, None,
                    day, {day: [{"id": "S2A_original"}]}, True,
                )
                cache_hit = _restore_native_day(
                    root, path, grid, native, omitted, {"sourceIds": ["S2A_saved"]}, None, day, {}, False,
                )
                catalogue.assert_not_called()
            self.assertEqual(restored, cache_hit)
            self.assertEqual(restored["restoredPixels"], 1)
            self.assertEqual(restored["clearPixels"], 2)
            self.assertTrue(restored["cutoutChecked"])
            self.assertEqual(restored["sourceIds"], ["S2A_original", "S2A_saved"])
            with open_monthly_source(root, restored) as raster:
                np.testing.assert_allclose(raster.ReadAsArray(), [[0.3, 0.5, NODATA]], atol=1e-6)

    def test_historical_hls_backfill_reports_missing_authentication(self):
        with patch.dict(os.environ, {"EARTHDATA_TOKEN": ""}):
            blockers = monthly_backfill_blockers(date(2008, 1, 1), date(2019, 12, 31))
            self.assertEqual(len(blockers), 1)
            self.assertIn("EARTHDATA_TOKEN", blockers[0])
            self.assertEqual(monthly_backfill_blockers(date(2020, 1, 1), date(2020, 1, 31)), [])
            self.assertEqual(monthly_backfill_blockers(date(2008, 1, 1), date(2012, 12, 31)), [])
