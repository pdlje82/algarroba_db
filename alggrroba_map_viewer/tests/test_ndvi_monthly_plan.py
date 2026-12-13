"""Monthly NDVI source planning on synthetic grids, without any imagery requests."""

from collections import Counter
from datetime import date
import unittest

try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from ndvi_monthly_plan import (
    EXTRA_DAYS_PER_MONTH, PAIRS_PER_SEASON, choose_checks, preliminary_months, target_cells,
)


def hls(day, *products):
    return {"date": day, "family": "hls", "sourceIds": [f"HLS.{name}.tile.{day}" for name in products]}


def cached(day, family):
    return {"date": day, "family": family, "path": f"{family}/{day}.tif"}


class PreliminaryCoverageTests(unittest.TestCase):
    def setUp(self):
        self.mask = np.ones((10, 20), dtype=bool)
        self.mask[0, :2] = False  # Non-byte-aligned packing with cells outside the study area.
        self.former = np.zeros_like(self.mask)
        self.clear = np.full(self.mask.shape, -0.1, dtype=np.float32)

    def plan(self, records, through=date(2020, 1, 31)):
        return preliminary_months(date(2020, 1, 1), through, records, self.mask, self.former,
                                  lambda row: row["pixels"], lambda **fields: None)

    def test_only_sparse_complete_months_are_targeted(self):
        records = [dict(hls(day, "S30"), pixels=self.clear) for day in ("2020-01-03", "2020-01-20")]
        summary, targets = self.plan(records, date(2020, 3, 10))
        self.assertEqual(set(summary), {"2020-01", "2020-02"})
        self.assertFalse(summary["2020-01"]["sparse"])
        self.assertEqual(summary["2020-01"]["thinCells"], 0)
        self.assertEqual(summary["2020-02"]["missingCells"], self.mask.sum())
        self.assertEqual(set(targets), {"2020-02"})
        np.testing.assert_array_equal(target_cells(targets["2020-02"], self.mask), self.mask)

    def test_missing_cells_alone_can_trigger_recovery_and_clouds_do_not_count(self):
        self.clear[3, 5:7] = -9999  # Over 1% missing, but fewer than 10% with low support.
        records = [dict(hls(day, "L30"), pixels=self.clear) for day in ("2020-01-02", "2020-01-18")]
        records.append(dict(hls("2020-01-22", "S30"), pixels=np.full_like(self.clear, np.nan)))
        summary, targets = self.plan(records)
        jan = summary["2020-01"]
        self.assertEqual((jan["clearDays"], jan["missingCells"], jan["thinCells"]), (2, 2, 2))
        np.testing.assert_array_equal(target_cells(targets["2020-01"], self.mask), self.clear == -9999)

    def test_small_former_cutout_has_its_own_coverage_threshold(self):
        self.clear[3, 5] = np.nan  # One of 198 cells regionally, one of ten in the expansion.
        records = [dict(hls(day, "L30"), pixels=self.clear) for day in ("2020-01-02", "2020-01-18")]
        self.assertEqual(self.plan(records)[1], {})
        self.former[3, :10] = True
        summary, targets = self.plan(records)
        self.assertEqual(summary["2020-01"]["missingFormerCutoutCells"], 1)
        np.testing.assert_array_equal(target_cells(targets["2020-01"], self.mask), np.isnan(self.clear))

    def test_same_day_native_cells_fill_hls_holes_without_adding_a_day(self):
        partial = self.clear.copy()
        partial[2] = -9999
        records = [
            dict(cached("2020-01-03", "sentinel-2"), pixels=self.clear),
            dict(hls("2020-01-03", "S30"), pixels=partial),
            dict(hls("2020-01-20", "L30"), pixels=partial),
        ]
        summary, targets = self.plan(records)
        jan = summary["2020-01"]
        self.assertEqual((jan["clearDays"], jan["missingCells"], jan["thinCells"]), (2, 0, 20))
        np.testing.assert_array_equal(target_cells(targets["2020-01"], self.mask), partial == -9999)

    def test_two_different_sensors_on_one_date_are_one_observation(self):
        records = [dict(hls("2020-01-03", "S30"), pixels=self.clear),
                   dict(cached("2020-01-03", "landsat-8"), pixels=self.clear)]
        summary, targets = self.plan(records)
        self.assertEqual(summary["2020-01"]["clearDays"], 1)
        np.testing.assert_array_equal(target_cells(targets["2020-01"], self.mask), self.mask)


class OriginalSelectionTests(unittest.TestCase):
    def test_hls_sensor_duplicates_never_trigger_coverage_downloads(self):
        days = ["2022-01-03", "2022-01-04", "2022-01-05"]
        baseline = [hls(days[0], "S30"), hls(days[1], "L30"), hls(days[2], "L30", "S30")]
        pairs = {(day, family) for day in days for family in ("sentinel-2", "landsat-8", "landsat-9")}
        selected = choose_checks(pairs, [], baseline, {"2022-01"})
        self.assertEqual({key for key, reason in selected.items() if reason == "coverage"},
                         {(days[0], "landsat-8"), (days[0], "landsat-9"), (days[1], "sentinel-2")})
        self.assertFalse(any(day == days[2] for day, _ in selected))

    def test_pure_product_calibration_is_bounded_per_season_and_uses_local_pairs_first(self):
        winter = [f"2022-01-{i:02}" for i in range(1, 13)]
        summer = [f"2022-07-{i:02}" for i in range(1, 13)]
        baseline = [hls(day, "S30") for day in winter + summer]
        pairs = {(day, "sentinel-2") for day in winter + summer}
        local = [cached(day, "sentinel-2") for day in winter[:PAIRS_PER_SEASON] + summer[:1]]
        selected = choose_checks(pairs, local, baseline, set())
        self.assertEqual(len(selected), PAIRS_PER_SEASON - 1)
        self.assertTrue(all(day in summer[1:] for day, _ in selected))
        self.assertEqual(set(selected.values()), {"calibration"})
        local.extend(cached(day, family) for day, family in selected)
        self.assertEqual(choose_checks(pairs, local, baseline, set()), {})

    def test_sparse_month_budget_is_stable_across_order_and_resume(self):
        pairs = {(f"2022-{month:02}-{day:02}", family)
                 for month in (1, 2, 3) for day in range(1, 28, 2)
                 for family in ("landsat-8", "sentinel-2")}
        sparse = {"2022-01", "2022-03"}
        first = choose_checks(pairs, [], [], sparse)
        self.assertEqual(set(first.values()), {"coverage"})
        self.assertEqual(Counter((d[:7], family) for d, family in first),
                         {(month, family): EXTRA_DAYS_PER_MONTH for month in sparse
                          for family in ("landsat-8", "sentinel-2")})
        self.assertEqual(choose_checks(set(reversed(sorted(pairs))), [], [], sparse), first)
        local = [cached(day, family) for day, family in first]
        self.assertEqual(choose_checks(pairs, local, [], sparse, completed=first), {})

    def test_completed_cloudy_checks_without_rasters_still_consume_each_budget(self):
        dates = [f"2022-01-{i:02}" for i in range(1, 21)]
        baseline = [hls(day, "S30") for day in dates[:10]]
        pairs = {(day, "sentinel-2") for day in dates}
        completed = {(dates[0], "sentinel-2"): "calibration", (dates[10], "sentinel-2"): "coverage"}
        pending = choose_checks(pairs, [], baseline, {"2022-01"}, completed=completed)
        self.assertTrue(pending.keys().isdisjoint(completed))
        self.assertEqual(Counter(pending.values()), {"calibration": PAIRS_PER_SEASON - 1,
                                                     "coverage": EXTRA_DAYS_PER_MONTH - 1})
        self.assertEqual(choose_checks(pairs, [], baseline, {"2022-01"}, completed=completed | pending), {})

    def test_landsat_7_can_supplement_sparse_modern_months_without_calibration_downloads(self):
        pairs = {("2017-01-03", "landsat-7"), ("2017-02-04", "landsat-7")}
        baseline = [hls(day, "L30") for day, _ in pairs]
        self.assertEqual(choose_checks(pairs, [], baseline, {"2017-01"}),
                         {("2017-01-03", "landsat-7"): "coverage"})
