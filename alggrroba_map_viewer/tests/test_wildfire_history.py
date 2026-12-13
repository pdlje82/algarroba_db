"""Regression tests for the historical map and wildfire overlay contracts."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wildfire_data import archive_for_asset, extend_saved_series, notice_seconds, SETTINGS


class WildfireSettingsTests(unittest.TestCase):
    def test_notice_duration_accepts_a_setting_and_recovers_from_invalid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / SETTINGS
            self.assertEqual(notice_seconds(root), 4)
            path.write_text(json.dumps({"wildfireNoticeSeconds": 1.5}), encoding="utf-8")
            self.assertEqual(notice_seconds(root), 1.5)
            path.write_text("{", encoding="utf-8")
            self.assertEqual(notice_seconds(root), 4)
            path.write_text(json.dumps({"wildfireNoticeSeconds": -1}), encoding="utf-8")
            self.assertEqual(notice_seconds(root), 4)

    def test_history_extends_the_saved_layer_without_replacing_its_existing_assets(self):
        saved = {"id": "ndvi-3day-saved", "frames": [{"asset": "ndvi-3day-saved-2017-01-01"}], "note": "Three-day NDVI."}
        historical = {"end": "2016-12-31", "overlap": {"pairs": []},
                      "layers": [{"frames": [{"asset": "ndvi-history-2016-12-01"}],
                                  "note": "Monthly Landsat.", "sourceUrl": "https://www.usgs.gov"}]}
        merged = extend_saved_series(saved, historical)
        self.assertEqual(merged["id"], saved["id"])
        self.assertEqual(merged["frames"][1:], saved["frames"])
        self.assertTrue(merged["mixedCadence"])
        self.assertEqual(archive_for_asset(merged["frames"][0]["asset"])[0], "andarax.ndvi-history.sqlite")
        self.assertIsNone(archive_for_asset(saved["frames"][0]["asset"]))


class LandsatObservationTests(unittest.TestCase):
    def test_surface_reflectance_scaling_and_pixel_quality_masks(self):
        try:
            import numpy as np
            from osgeo import gdal
        except ImportError as error:
            self.skipTest(f"Run the raster tests with QGIS Python. {error}")
        from geodata import NODATA
        from landsat_history import surface_ndvi

        quality = np.array([[64, 64 | 8, 64 | 16, 64 | 32, 64, 65535, 64, 64]], dtype=np.uint16)
        saturation = np.array([[0, 0, 0, 0, 8, 0, 0, 0]], dtype=np.uint16)
        red = np.array([[12000] * 6 + [0, 12000]], dtype=np.uint16)
        nir = np.full((1, 8), 18000, dtype=np.uint16)
        study = np.array([[True] * 7 + [False]])
        result = surface_ndvi([quality, saturation, red, nir], study)
        expected = ((18000 - 12000) * .0000275) / ((18000 + 12000) * .0000275 - .4)
        self.assertAlmostEqual(float(result[0, 0]), expected, places=6)
        np.testing.assert_array_equal(result[0, 1:], [NODATA] * 7)

    def test_month_uses_clear_source_days_and_keeps_unsupported_pixels_empty(self):
        try:
            import numpy as np
            from osgeo import gdal
        except ImportError as error:
            self.skipTest(f"Run the raster tests with QGIS Python. {error}")
        from datetime import date
        from geodata import NODATA
        from landsat_history import ORIGIN, monthly_values

        grid = {"bounds": (500000, 4100000, 500090, 4100030), "mask": np.array([[True, True, False]])}
        first, last = date(2014, 3, 1), date(2014, 3, 31)
        observations = [
            (first, np.array([[.2, NODATA, NODATA]]), []),
            (last, np.array([[.6, NODATA, NODATA]]), []),
        ]
        dataset, cells = monthly_values(grid, observations, first, last)
        self.assertEqual(cells, 1)
        result = dataset.ReadAsArray()
        np.testing.assert_allclose(result[0], [[.4, NODATA, NODATA]])
        np.testing.assert_array_equal(result[1], [[2, 0, NODATA]])
        self.assertEqual(result[2, 0, 0], (first - ORIGIN).days)
        self.assertEqual(result[3, 0, 0], (last - ORIGIN).days)
