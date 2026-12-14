"""Numerical checks for the viewer's live, native-grid rainfall analysis."""
from datetime import date
from math import isnan, nan
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rain_live
from rain_periods import ANNUAL, PRESETS


class RainSlopeTests(unittest.TestCase):
    def test_decadal_slope_and_interval_with_ties_and_irregular_dates(self):
        # scipy.stats.theilslopes(amount, year, alpha=.95) in mm/decade.
        cases = [
            ([15, 15, 15, 15, 15, 18, 18, 18, 18, 21, 24, 24], (7.5, 30 / 7, 11.25)),
            ([19, 12, 10, 11, 5, 6, 9, 10, 4, 0], (-100 / 7, -25, -10 / 3)),
            ([20, 12, None, 8, 2, 6, 40, None, 9, 10, 14, None, 9, None, None, 2, None, 30],
             (0, -12, 16)),
            ([40] * 65, (0, 0, 0)),
        ]
        for values, expected in cases:
            with self.subTest(len=len(values)):
                pairs = [(1961 + i, value) for i, value in enumerate(values) if value is not None]
                for actual, target in zip(rain_live.slope(pairs), expected, strict=True):
                    self.assertAlmostEqual(actual, target)

    def test_live_interval_agrees_with_scipy_over_the_full_archive(self):
        try:
            from scipy.stats import theilslopes
        except ImportError:
            self.skipTest("QGIS Python with SciPy required for cross-check.")
        pairs = [(1961 + i, (i * 13 + i * i) % 17) for i in range(65)]
        for length in (10, 11, 18, 30, 65):
            with self.subTest(length=length):
                samples = pairs[:length]
                years, amounts = zip(*samples)
                estimate = theilslopes(amounts, years, alpha=.95)
                expected = (estimate.slope, estimate.low_slope, estimate.high_slope)
                for actual, target in zip(rain_live.slope(samples), expected, strict=True):
                    self.assertAlmostEqual(actual, 10 * target)


class RainLiveTests(unittest.TestCase):
    def calculate(self, data, mode, months=ANNUAL, trend=(1961, 2025), annual=None):
        def totals(version, selected):
            if selected == months:
                return data
            self.assertEqual(selected, ANNUAL)
            self.assertIsNotNone(annual)
            return annual

        with patch.object(rain_live, "totals", side_effect=totals):
            return rain_live.compute((self.id(), 1, 1), mode, months, trend,
                                     (1961, 1990), (1991, 2020))

    def test_relative_change_uses_each_cells_mean_within_the_requested_years(self):
        data = {1961 + i: [100 + 2 * i, 500 - 3 * i, 0., nan] for i in range(65)}
        data[1961][0] = 9000.  # outside the selected period
        window = (2008, 2025)
        absolute = self.calculate(data, "trend", trend=window)
        relative = self.calculate(data, "relative", trend=window)
        self.assertEqual(list(absolute["values"][:3]), [20., -30., 0.])
        for field in ("values", "lower", "upper"):
            self.assertAlmostEqual(relative[field][0], 2000 / 211, places=5)
            self.assertAlmostEqual(relative[field][1], -3000 / 333.5, places=5)
        self.assertTrue(isnan(relative["values"][2]))
        self.assertTrue(isnan(relative["values"][3]))

    def test_confidence_respects_direction_and_minimum_sample_count(self):
        data = {1961 + i: [100 + i, 200 - i, 55., i if i < 9 else nan] for i in range(65)}
        data[1973][0] += 8000.  # one exceptional year
        result = self.calculate(data, "confidence")
        self.assertEqual(list(result["values"][:3]), [1, -1, 0])
        self.assertTrue(isnan(result["values"][3]))
        for mode in ("trend", "relative"):
            plain = self.calculate(data, mode)
            dimmed = self.calculate(data, mode + "dim")
            self.assertEqual(dimmed["uncertain"][:3], [False, False, True])
            self.assertEqual(plain["values"][:3], dimmed["values"][:3])
            self.assertNotIn("uncertain", plain)

    def test_calendar_winter_share_differs_from_cross_year_winter_total(self):
        source = {date(year, month, 1): [float(month), 0.] for year in (1961, 1962) for month in range(1, 13)}
        source[date(1962, 12, 1)][0] = 100.
        version = (self.id(), 1, 1)
        with patch.object(rain_live, "_monthly", return_value=source):
            winter = rain_live.compute(version, "total", (12, 1, 2), (1962, 1962), (1961, 1961), (1962, 1962))
            self.assertEqual(winter["values"][0], 15.)
            with self.assertRaisesRegex(ValueError, "1961"):
                rain_live.compute(version, "total", (12, 1, 2), (1961, 1961), (1961, 1961), (1962, 1962))
            share = rain_live.compute(version, "share", (1, 2, 12), (1961, 1962), (1961, 1961), (1962, 1962))
            self.assertAlmostEqual(share["earlier"][0], 100 * 15 / 78)
            self.assertAlmostEqual(share["later"][0], 100 * 103 / 166)
            self.assertTrue(isnan(share["values"][1]))

    def test_climate_change_compares_complete_means_and_excludes_later_years(self):
        data = {year: [240., 260.] if year <= 1990 else [225., 290.] for year in range(1961, 2026)}
        data[2025][0] = 9000.
        data[1973][1] = nan
        result = self.calculate(data, "difference")
        self.assertEqual(result["earlier"][0], 240.)
        self.assertEqual(result["later"][0], 225.)
        self.assertEqual(result["values"][0], -15.)
        self.assertTrue(isnan(result["values"][1]))

    def test_summer_share_can_rise_even_when_summer_rainfall_falls(self):
        annual = {year: [300. if year <= 1990 else 160., 0.] for year in range(1961, 2026)}
        summer = {year: [60. if year <= 1990 else 48., 0.] for year in annual}
        result = self.calculate(summer, "share", PRESETS["summer"][1], annual=annual)
        self.assertAlmostEqual(result["earlier"][0], 20.)
        self.assertAlmostEqual(result["later"][0], 30.)
        self.assertAlmostEqual(result["values"][0], 10.)  # percentage points
        self.assertTrue(isnan(result["values"][1]))

    def test_share_divides_period_means_instead_of_averaging_annual_ratios(self):
        annual = {year: [400. if year % 2 else 100.] for year in range(1961, 2021)}
        summer = {year: [50.] for year in annual}
        result = self.calculate(summer, "share", PRESETS["summer"][1], annual=annual)
        self.assertAlmostEqual(result["earlier"][0], 20.)  # 50 / 250
        self.assertAlmostEqual(result["later"][0], 20.)
        self.assertAlmostEqual(result["values"][0], 0.)
