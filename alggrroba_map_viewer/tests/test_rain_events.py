"""Daily spell detection and pooling on synthetic native rainfall cells."""

from datetime import date
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from rain_events import event_rows
except ImportError as error:
    raise unittest.SkipTest("NumPy required.") from error


def january(series, weights=None, **options):
    daily = np.zeros((31, len(series)), dtype=np.float32)
    for i, sequence in enumerate(series):
        daily[:len(sequence), i] = sequence
    if weights is None:
        weights = np.ones(len(series))
    return event_rows(date(2020, 1, 1), daily, weights, [1], **options)[0]


class RainEventsTests(unittest.TestCase):
    def test_integer_thresholds_and_end_of_window(self):
        # Every bin boundary is inclusive in the higher bin.
        days = [0.] * 31
        days[0:3] = [.5, 1, 2]
        days[4:11] = [5, 0, 10, 0, 20, 0, 50]
        days[-1] = 100
        row = january([days])
        self.assertFalse(row["partial"])
        self.assertEqual(row["date"], "2020-01-31")
        self.assertEqual(row["binCount"], [1.] * 6)
        self.assertEqual(row["binDepth"], [3, 5, 10, 20, 50, 100])
        self.assertEqual(row["frequency"], 6)
        self.assertEqual(row["wetDays"], 7)
        self.assertEqual(row["total"], 188.5)
        self.assertEqual(row["wetTotal"], 188)
        self.assertEqual(row["depth"], 188 / 6)
        self.assertEqual(row["heavyTotal"], 170)
        self.assertAlmostEqual(row["heavyShare"], 100 * 170 / 188.5)
        self.assertEqual(row["longestDry"], 19)
        self.assertEqual(row["gapCount"], 5)
        self.assertEqual(row["gapDays"], (4 + 19) / 5)

    def test_dry_summer_is_retained_and_no_depth_is_invented(self):
        row = event_rows(date(2026, 6, 1), np.zeros((92, 3)), [1, 3, 4], [6, 7, 8])[0]
        self.assertEqual(row["longestDry"], 92)
        self.assertEqual(row["frequency"], 0)
        self.assertEqual(row["dryArea"], 100)
        self.assertEqual(row["wetDays"], 0)
        self.assertEqual(row["binDepth"], [0.] * 6)
        self.assertEqual(row["binCount"], [0.] * 6)
        for key in ("gapDays", "depth", "heavyShare"):
            self.assertIsNone(row[key])
        json.dumps(row, allow_nan=False)

    def test_day_threshold_merge_then_filter_and_pool_gaps(self):
        # One dry day inside a merged spell. The intervening 1 mm event
        # fails the 5 mm minimum but still counts as a wet day.
        daily = [2, .5, 3, 0, 0, 1, 0, 0, 6]
        row = january([daily], separation=2, minimum=5, heavy=6)
        self.assertEqual(row["frequency"], 2)
        self.assertEqual(row["wetDays"], 4)
        self.assertEqual(row["depth"], 5.5)
        self.assertEqual(row["gapDays"], 5)
        self.assertEqual(row["gapCount"], 1)
        self.assertEqual(row["total"], 12.5)
        self.assertEqual(row["wetTotal"], 11)
        self.assertEqual(row["heavyTotal"], 6)
        self.assertAlmostEqual(row["heavyShare"], 100 * 6 / 12.5)
        self.assertEqual(row["longestDry"], 22)
        other = january([daily], separation=1, minimum=5)
        self.assertEqual(other["frequency"], 1)
        self.assertEqual(other["depth"], 6)
        self.assertIsNone(other["gapDays"])
        self.assertEqual(other["wetDays"], row["wetDays"])
        self.assertEqual(other["longestDry"], row["longestDry"])
        none = january([daily], separation=1, minimum=10)
        self.assertEqual(none["dryArea"], 100)
        self.assertIsNone(none["depth"])

    def test_submillimetre_threshold(self):
        row = january([[.125, .25, .125, 1]], wet=.25, minimum=.25)
        self.assertEqual(row["frequency"], 2)
        self.assertEqual(row["binDepth"], [1.25, 0, 0, 0, 0, 0])
        self.assertEqual(row["wetDays"], 2)

    def test_local_spells_precede_spatial_weighting(self):
        # An area-mean calendar would combine all three days into one spell.
        row = january([[4, 0, 8], [0, 20], []], weights=[2, 1, 1])
        self.assertEqual(row["frequency"], 1.25)
        self.assertEqual(row["dryArea"], 25)
        self.assertEqual(row["wetTotal"], 11)
        self.assertEqual(row["depth"], 11 / 1.25)
        self.assertEqual(row["gapCount"], .5)
        self.assertEqual(row["gapDays"], 1)
        self.assertEqual(row["longestDry"], (2 * 28 + 29 + 31) / 4)
        self.assertEqual(row["binCount"], [.5, .5, 0, .25, 0, 0])
        self.assertEqual(row["binDepth"], [2, 4, 0, 5, 0, 0])
        self.assertAlmostEqual(row["heavyShare"], 100 * 5 / 11)
        json.dumps(row, allow_nan=False)

    def test_missing_day_removes_whole_period_but_only_on_supported_area(self):
        for value in (np.nan, np.inf, -1):
            partial = january([[1, 2], [2, value, 2]])
            self.assertTrue(partial["partial"])
            self.assertIsNone(partial["frequency"])
            self.assertIsNone(partial["longestDry"])
            self.assertIsNone(partial["binCount"])
            json.dumps(partial, allow_nan=False)
            supported = january([[1, 2], [2, value, 2]], weights=[1, 0])
            self.assertFalse(supported["partial"])
            self.assertEqual(supported["depth"], 3)

    def test_custom_months_do_not_bridge_unselected_days(self):
        # Omitted February contributes neither missing days nor a dry gap.
        rain = np.zeros((91, 1))
        rain[30:61] = np.nan
        rain[30] = rain[60] = 5
        row = event_rows(date(2020, 1, 1), rain, [1], [1, 3])[0]
        self.assertEqual(row["frequency"], 2)
        self.assertEqual(row["depth"], 5)
        self.assertEqual(row["longestDry"], 30)
        self.assertIsNone(row["gapDays"])
        continuous = event_rows(date(2020, 1, 1), rain, [1], [1, 2, 3])[0]
        self.assertTrue(continuous["partial"])

    def test_winter_leap_day_and_incomplete_endpoints(self):
        first, end = date(2018, 12, 2), date(2021, 2, 27)
        rain = np.ones(((end - first).days + 1, 1))
        rows = event_rows(first, rain, [1], [12, 1, 2])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["year"], 2020)
        self.assertEqual(rows[0]["date"], "2020-02-29")
        self.assertEqual(rows[0]["depth"], 91)
        self.assertEqual(rows[0]["frequency"], 1)
        self.assertEqual(rows[0]["longestDry"], 0)

    def test_annual_boundary_clips_spells_and_excludes_partial_years(self):
        first = date(2019, 1, 1)
        rain = np.zeros((365 + 366 + 10, 1))
        rain[364:366] = 8
        rows = event_rows(first, rain, [1], range(1, 13))
        self.assertEqual([r["year"] for r in rows], [2019, 2020])
        self.assertEqual([r["depth"] for r in rows], [8, 8])
        self.assertEqual([r["longestDry"] for r in rows], [364, 365])

    def test_unsupported_selection_is_never_zero_rain(self):
        for weights in ([0], [1, 1], [np.nan], [-1]):
            with self.assertRaises(ValueError):
                january([[2]], weights)


if __name__ == "__main__":
    unittest.main()
