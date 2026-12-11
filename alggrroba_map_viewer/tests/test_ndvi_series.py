"""Regression checks for the three-day raster and HLS masks."""

from datetime import date, timedelta
import unittest

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from ndvi_observations import clear_hls_pixels
from ndvi_reconstruction import NODATA, Reconstruction, day_number, periods, validate


class RegularNdviTests(unittest.TestCase):
    def test_only_short_bracketed_gaps_use_the_original_observations(self):
        start = date(2020, 1, 1)
        observations = {
            0: [.25, .2, NODATA, .9],
            2: [.75, NODATA, NODATA, .2],
            7: [.5, .8, NODATA, .5],
            36: [.8, .5, .6, .6],
        }
        dated = [(start + timedelta(days=offset), offset) for offset in observations]
        read = lambda index: np.array([observations[index]], dtype=np.float32)
        model = Reconstruction(dated, read, np.array([[True, True, True, False]]))
        errors = [.02, .03, .04]
        window = list(periods(start, start + timedelta(days=41)))
        first = model.estimate(*window[0], errors)
        np.testing.assert_allclose(first[0, 0], [.5, .2, NODATA, NODATA])
        np.testing.assert_array_equal(first[4, 0], [2, 1, 0, NODATA])
        gap = model.estimate(*window[1], errors)
        np.testing.assert_allclose(gap[0, 0], [.65, .2 + .6 * 4 / 7, NODATA, NODATA])
        np.testing.assert_array_equal(gap[1, 0], [2, 2, 0, NODATA])
        np.testing.assert_array_equal(gap[2, 0, :2], [day_number(start) + 2, day_number(start)])
        np.testing.assert_array_equal(gap[3, 0, :2], [day_number(start) + 7] * 2)
        np.testing.assert_allclose(gap[5, 0, :2], [.02, .02])
        blank = model.estimate(*window[4], errors)
        np.testing.assert_array_equal(blank[1, 0], [0, 0, 0, NODATA])
        final = model.estimate(*window[-1], errors)
        np.testing.assert_array_equal(final[1, 0], [0, 0, 0, NODATA])

    def test_fmask_excludes_contaminated_values_and_fill(self):
        quality = np.array([0, 1, 2, 4, 8, 16, 32, 64, 128, 192, 255], dtype=np.uint8)
        np.testing.assert_array_equal(clear_hls_pixels(quality),
                                      [True, True, False, False, False, False, False, True, True, False, False])

    def test_holdout_years_are_excluded_from_the_error_calibration(self):
        dates = [date(year, 1, day) for year in (2019, 2020, 2021) for day in range(1, 26)]
        pixels = np.array([[day.day / 100, day.day / 50] for day in dates], dtype=np.float32)
        errors, report = validate(dates, pixels)
        self.assertEqual(report["testYears"], [2021])
        self.assertAlmostEqual(errors["winter"][0], 0)
        self.assertEqual(errors["summer"], [NODATA] * 3)
        check = next(row for row in report["checks"] if row["group"] == "test" and row["daysMasked"] == 7)
        self.assertGreater(check["samples"], 0)
        self.assertLess(check["mae"], check["carryForwardMae"])


if __name__ == "__main__":
    unittest.main()
