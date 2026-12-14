"""Exercise vegetation and fire methods with controlled monthly observations."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import eco_dynamics as eco
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL, SciPy and NumPy required.") from error


def monthly(first, last):
    return [f"{year}-{month:02}" for year in range(first, last + 1) for month in range(1, 13)]


class DynamicsTests(unittest.TestCase):
    def test_calendar_and_winter_statistics_use_observed_support(self):
        data = np.tile(np.arange(12, dtype=np.float32)[:, None] / 12, (1, 4))
        data[6:8, 1] = np.nan
        data[:4, 2] = np.nan
        data[:, 3] = np.nan
        summary = eco.annual(data, np.array([.8, .8, .8, np.nan]))
        self.assertAlmostEqual(summary["annual"][0], 5.5 / 12)
        self.assertAlmostEqual(summary["amplitude"][0], 8.8 / 12)
        self.assertAlmostEqual(summary["summer"][0], 7 / 12)
        self.assertAlmostEqual(summary["winter"][0], 1 / 12)
        self.assertTrue(np.all(np.isnan(summary["annual"][1:])))
        np.testing.assert_allclose(summary["quality"], np.array([12, 10, 8, 0]) / 12 * 100, rtol=1e-5)

    def test_three_year_windows_mask_fire_and_keep_estimates_separate(self):
        years = monthly(2010, 2012)
        direct = np.full((len(years), 2), .4, np.float32)
        direct[12:17, 1] = np.nan
        estimates = np.full_like(direct, .4)
        outputs = {}
        eco._annual_maps([direct, estimates], years, [(2011, np.array([0]))],
                         lambda k, y, bands: outputs.update({(k, y): bands}), lambda **_: None)
        observed, filled = outputs["median", 2012]
        self.assertTrue(np.isnan(observed).all())
        self.assertTrue(np.isnan(filled[0]))
        self.assertAlmostEqual(filled[1], .4)

    def test_robust_slope_resists_an_outlier_and_requires_eight_years(self):
        years = np.arange(2008, 2018)
        data = np.column_stack([(years - 2008) * .03] * 2)
        data[4, 0] = 1
        data[:3, 1] = np.nan
        slope = eco.theil_sen(data, years)
        self.assertAlmostEqual(slope[0], .3)
        self.assertTrue(np.isnan(slope[1]))

    def test_matching_excludes_repeated_target_and_previously_burned_control(self):
        from unittest.mock import patch, MagicMock
        shape = MagicMock()
        mask = np.array([[False, False, True, True, True]])
        dates = monthly(2010, 2015)
        values = np.full((len(dates), 5), .4)
        with patch.object(eco, "cutline_mask", return_value=mask):
            matched, controls = eco._pairs(values, dates, "2015-03", np.zeros((5, 4)), shape,
                                            {"bounds": [], "width": 5, "height": 1}, np.arange(5),
                                            np.array([1, 2, 1, 0, 0]), np.array([0, 1]),
                                            np.array([4, 4, 4, 8, 4]))
        self.assertEqual(list(matched), [0])
        self.assertEqual(list(controls), [4])

    def test_fire_baseline_precedes_ignition_and_is_season_specific(self):
        dates = monthly(2008, 2015)
        data = np.array([[int(d[5:7]) / 12] for d in dates])
        data[dates.index("2013-04"):] = 0
        data[dates.index("2008-05"), 0] = 0
        baseline = eco.baseline(data, dates, "2013-04")
        np.testing.assert_allclose(baseline[:, 0], np.arange(1, 13) / 12)
        self.assertTrue(np.isnan(eco.baseline(data, dates, "2009-01")).all())

    def test_synchronous_controls_correct_wet_year_and_exclude_fire_month(self):
        dates = monthly(2008, 2015)
        data = np.full((len(dates), 2), .4, np.float32)
        reference = np.full_like(data, .3)
        data[dates.index("2012-01"):dates.index("2013-01")] = .45
        reference[dates.index("2012-01"):dates.index("2013-01")] = .5
        maps = {}
        rows, recovered = eco.recover(data, reference, dates, "2011-07", maps.__setitem__)
        self.assertIsNone(rows[dates.index("2011-07")]["recovery"])
        self.assertIsNone(rows[dates.index("2011-07")]["control"])
        self.assertEqual(rows[dates.index("2012-04")]["expected"], .6)
        np.testing.assert_allclose(maps[2012], [75, 75], atol=1e-5)
        self.assertEqual(recovered, 2014)
        self.assertNotIn(2011, maps)

    def test_sparse_and_low_baselines_do_not_generate_recovery_claims(self):
        dates = monthly(2008, 2016)
        data = np.full((len(dates), 2), .05, np.float32)
        data[:, 1] = .5
        rows, year = eco.recover(data, None, dates, "2013-02", None)
        self.assertIsNone(year)
        self.assertEqual(rows[-1]["pairedCoverage"], 50)
        self.assertIsNone(rows[-1]["recovery"])

    def test_mask_cache_preserves_matched_indices_and_repeated_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = eco._cache_masks(root, np.array([9, 15, 20, 32]), "pilot-1",
                                    np.array([0, 1, 2]), np.array([0, 2]), np.array([3, 3]))
            with np.load(root / file) as rows:
                self.assertEqual(list(rows["control"]), [32, 32])
                self.assertEqual(list(rows["matched"]), [9, 20])
            with self.assertRaises(ValueError):
                eco._cache_masks(root, None, "../invalid", None, None, None)
