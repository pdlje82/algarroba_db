"""Regression checks for the three-day raster and HLS masks."""

from datetime import date, timedelta
import json
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from ndvi_observations import NASA, clear_hls_pixels, hls_catalogue, remote_band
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

    def test_protected_hls_uses_range_gets_without_forwarding_authentication(self):
        asset = "https://data.lpdaac.earthdatacloud.nasa.gov/some-band.tif"
        with (patch("ndvi_observations.gdal.config_options") as configure,
              patch("ndvi_observations.gdal.Open") as open_band):
            with remote_band(asset, None, "test-earthdata-token") as dataset:
                self.assertIs(dataset, open_band.return_value.__enter__.return_value)
        configure.assert_called_once_with({
            "GDAL_HTTP_HEADERS": "Authorization: Bearer test-earthdata-token",
            "CPL_VSIL_CURL_USE_HEAD": "NO",
            "CPL_VSIL_CURL_AUTHORIZATION_HEADER_ALLOWED_IF_REDIRECT": "IF_SAME_HOST",
        }, thread_local=True)
        open_band.assert_called_once_with("/vsicurl/" + asset)

    def test_nasa_catalogue_uses_small_pages_and_includes_later_results(self):
        boundary = {"type": "Polygon", "coordinates": [[[-3, 36], [-2, 36], [-2, 37], [-3, 37], [-3, 36]]]}
        base = {"boundary": boundary, "bounds": [-3, 36, -2, 37]}
        next_page = NASA + "?page=2&limit=24"

        def item(day, kind, nir):
            return {
                "id": f"HLS.{kind}.T30SWF.2017{day:03}T104413.v2.0",
                "geometry": boundary,
                "properties": {"datetime": f"2017-01-{day:02}T10:44:13Z"},
                "assets": {band: {"href": f"https://example.com/{band}.tif"} for band in ("Fmask", "B04", nir)},
            }

        def fetch_page(url, *, body, timeout):
            if url == NASA:
                self.assertEqual(body["limit"], 24)
                self.assertEqual(body["datetime"], "2017-01-01T00:00:00Z/2017-12-31T23:59:59Z")
                return json.dumps({"features": [item(3, "L30", "B05")], "links": [{"rel": "next", "href": next_page}]})
            self.assertEqual(url, next_page)
            self.assertIsNone(body)
            return json.dumps({"features": [item(4, "S30", "B8A")], "links": []})

        progress = []
        with patch("satellite_inventory.fetch", side_effect=fetch_page) as fetch:
            acquired = hls_catalogue(base, date(2017, 1, 1), date(2017, 12, 31), True,
                                     progress=lambda **fields: progress.append(fields))

        self.assertEqual([(item["done"], item["total"], item["progressUnit"]) for item in progress],
                         [(0, 1, "HLS catalogue years checked"), (1, 1, "HLS catalogue years checked")])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(list(acquired), [date(2017, 1, 3), date(2017, 1, 4)])
        self.assertEqual(acquired[date(2017, 1, 4)][0]["assets"]["B8A"], "https://example.com/B8A.tif")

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
