"""Checks for held-out sensor calibration and source provenance."""

from datetime import date
import unittest

try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Run monthly calibration checks with NumPy.") from error

from ndvi_monthly_calibration import apply_calibration, calibrate_sources


class MonthlyCalibrationTests(unittest.TestCase):
    def test_links_older_missions_to_hls_through_validated_bridges(self):
        observations = []
        values = []

        def add(family, day, pixels, source_ids=()):
            observations.append({"date": day.isoformat(), "family": family, "sourceIds": source_ids,
                                 "sample": len(values)})
            values.append(pixels)

        scenes = np.linspace(0.1, 0.75, 96, dtype=np.float32)
        for year in (2009, 2010, 2011):
            for month in (2, 8):
                day = date(year, month, 5)
                add("landsat-5", day, scenes)
                add("landsat-7", day.replace(day=7), 0.98 * scenes + 0.018)
        for year in (2014, 2015, 2016):
            for month in (2, 8):
                day = date(year, month, 5)
                add("landsat-7", day, scenes)
                add("landsat-8", day.replace(day=7), 0.95 * scenes + 0.045)
        for year in (2020, 2021, 2022):
            for month in (2, 8):
                day = date(year, month, 5)
                add("landsat-8", day, scenes)
                add("hls", day, 0.99 * scenes + 0.029, ["HLS.L30.T30SWF.example"])
                add("sentinel-2", day, scenes)
        transforms, report = calibrate_sources(observations, lambda entry: values[entry["sample"]])
        self.assertEqual(report["reference"], "hls")
        self.assertEqual(report["sourceTransforms"]["landsat-5"]["path"],
                         ["landsat-5", "landsat-7", "landsat-8", "hls"])
        self.assertEqual(report["unlinkedFamilies"], [])
        self.assertEqual(report["sourceTransforms"]["sentinel-2"]["path"],
                         ["sentinel-2", "landsat-8", "hls"])
        for bridge in report["bridges"]:
            if bridge["status"] == "validated":
                self.assertEqual(bridge["heldOutBy"], "whole years")
                self.assertEqual(bridge["foldSizes"], [2, 2, 2])
        expected = 0.99 * (0.95 * (0.98 * scenes + 0.018) + 0.045) + 0.029
        np.testing.assert_allclose(apply_calibration(scenes, transforms["landsat-5"]),
                                   expected, atol=1e-6)

    def test_insufficient_overlap_is_reported_without_forcing_a_correction(self):
        scene = np.linspace(0.2, 0.6, 32, dtype=np.float32)
        observations = [
            {"date": "2013-12-01", "family": "landsat-8", "sourceIds": ["LC08-example"]},
            {"date": "2013-12-01", "family": "hls", "sourceIds": ["HLS.L30.T30SWF.example"]},
        ]
        transforms, report = calibrate_sources(observations, lambda _: scene)
        self.assertNotIn("landsat-8", transforms)
        self.assertEqual(report["unlinkedFamilies"], ["landsat-8"])
        self.assertEqual(report["bridges"][0]["matchedDates"], 1)

    def test_calibration_keeps_nodata_and_clips_to_the_ndvi_range(self):
        values = np.array([-.8, -.2, .5, 1, -9999, np.nan], dtype=np.float32)
        result = apply_calibration(values, (1.2, 0.2))
        np.testing.assert_allclose(result, [-.76, -.04, .8, 1, -9999, np.nan], atol=1e-6)


if __name__ == "__main__":
    unittest.main()
