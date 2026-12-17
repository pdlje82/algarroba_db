"""Synthetic CERRA profiles. No network, GIS downloads or user archive."""

from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
try:
    from shapely.geometry import box, mapping
except ImportError:
    box = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atmosphere_profile as profile


def block(hours, rows):
    return np.array(hours, dtype=int), np.array(rows, dtype="f4")


class Summaries(unittest.TestCase):
    def test_strict_thresholds_weight_cell_hours_and_cross_madrid_midnight(self):
        # Two terrain cells share the first weather point. The third has
        # only two usable hours. At 23 UTC on 31 January, February begins.
        blocks = [block([741, 742], [[5, 10], [20, np.nan]]),
                  block([743, 744], [[np.nan, 15], [np.nan, 0]])]
        weights = np.array([2., 1.])
        rows, total = profile._summaries(blocks, weights, "month", 10, "above")
        self.assertEqual([r["date"] for r in rows], ["2021-01", "2021-02"])
        self.assertEqual(rows[0], dict(date="2021-01", validHours=2, mean=10, min=5, max=20,
                                       above=1, below=2, exceedance=20))
        self.assertEqual(rows[1]["validHours"], 1)
        self.assertAlmostEqual(rows[1]["exceedance"], 200/3)
        self.assertEqual(total, dict(validHours=3, mean=10, min=0, max=20,
                                     above=3, below=3, exceedance=37.5))
        hourly, _ = profile._summaries(blocks, weights, "hour", 10, "below")
        self.assertAlmostEqual(hourly[0]["exceedance"], 200/3)
        self.assertEqual(hourly[1]["exceedance"], 0)  # equal to the threshold
        self.assertEqual(hourly[2]["validHours"], 0)
        for key in ("mean", "min", "max", "above", "below", "exceedance"):
            self.assertIsNone(hourly[2][key])
        json.dumps(hourly, allow_nan=False)

    def test_periods_pool_valid_cell_hours_across_blocks(self):
        blocks = [block([0], [[10], [40]]), block([1], [[0], [np.nan]]),
                  block([23], [[np.nan], [100]])]
        rows, total = profile._summaries(blocks, np.array([2., 1.]), "day", 1, "below")
        self.assertEqual([row["date"] for row in rows], ["2021-01-01", "2021-01-02"])
        self.assertEqual(rows[0]["mean"], 60/5)
        self.assertEqual(total["mean"], 160/6)
        self.assertAlmostEqual(total["exceedance"], 200/6)
        with self.assertRaisesRegex(ValueError, "No published hours"):
            profile._summaries([], np.ones(2), "month", 0, "above")

    def test_direction_wraps_at_north_and_opposite_winds_cancel(self):
        blocks = [block([0, 1, 2], [[350, 90, 225], [10, 270, np.nan]])]
        rows, result = profile._summaries(blocks, np.ones(2), "hour", 0, "above", direction=True)
        self.assertAlmostEqual(rows[0]["mean"], 0)
        self.assertIsNone(rows[1]["mean"])
        self.assertAlmostEqual(rows[2]["mean"], 225)
        self.assertEqual(result["validHours"], 3)
        for key in ("min", "max", "above", "below", "exceedance"):
            self.assertIsNone(result[key])
        _, weighted = profile._summaries([block([0], [[0], [90]])], np.array([2., 1.]),
                                          "day", 0, "above", direction=True)
        self.assertAlmostEqual(weighted["mean"], 26.565051177)

    def test_madrid_clock_change_keeps_both_autumn_hours_and_skips_spring_gap(self):
        for day, offset, count, expected in (
                (date(2024, 3, 31), 1, 23, []),
                (date(2024, 10, 27), 2, 25, ["02:00 +02:00", "02:00 +01:00"])):
            start = (day-profile.ORIGIN).days*24 - offset
            blocks = [block(range(start, start+count), [range(count)])]
            rows, summary = profile._summaries(blocks, np.ones(1), "hour", 0, "above")
            self.assertEqual([r["date"][11:] for r in rows if r["date"][11:13] == "02"], expected)
            self.assertEqual(len(set(r["date"] for r in rows)), count)
            daily, _ = profile._summaries(blocks, np.ones(1), "day", 0, "above")
            self.assertEqual(daily, [dict(date=day.isoformat(), **summary)])
            self.assertEqual(summary["validHours"], count)


@unittest.skipIf(box is None, "Run with the viewer's QGIS worker for polygon and ecology tests")
class Profiles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lon, lat = np.arange(6)*.02-2.60, np.full(6, 37.)
        world = profile.fog.WORLD
        self.cells = dict(lon=lon, lat=lat, x=((lon+180)*world/360).astype(int),
                          y=((1-np.arcsinh(np.tan(np.deg2rad(lat)))/np.pi)*world/2).astype(int),
                          inside=np.array([True]*5+[False]),
                          height=np.array([100, 500, 750, 900, 1000, 300]),
                          slope=np.array([0, 10, 20, 20, 30, 10]),
                          aspect=np.array([0, 337.5, 22.5, 180, 359, 0]))
        self.point = dict(lon=-2.58, lat=37.)
        features = [dict(id="west", geometry=mapping(box(-2.61, 36.99, -2.55, 37.01))),
                    dict(id="tiny", geometry=mapping(box(-2.57997, 37., -2.57994, 37.00001)))]
        self.enterContext(patch.object(profile, "read_notes", return_value={"features": features}))
        self.scope = "a"*16
        self.asset = f"fog-a2-{self.scope}-0123456789ab-temp-2-grid-mean-0-20210101-20210131-fff-24"
        self.enterContext(patch.object(profile, "scope", return_value=(self.scope, None, ["town"])))
        self.enterContext(patch.object(profile, "terrain", return_value=self.cells))
        info = dict(partial=True, first="2021-01-01", last="2021-02-28")
        self.publication = self.enterContext(patch.object(profile.atmosphere, "_publication",
                                                          return_value=(self.root, info)))
        self.series = self.enterContext(patch.object(profile.atmosphere, "series"))

    def select(self, site=None, **filters):
        return profile._selection(self.root, self.cells, site or {"all": True}, filters, ["town"])

    def analyze(self, **args):
        return profile.analyze(self.root, dict({"asset": self.asset, "site": self.point, "view": "series"}, **args))

    def test_area_filters_trim_terrain_but_probes_ignore_filters(self):
        np.testing.assert_array_equal(self.select(aspect="N")[0], [1, 4])
        np.testing.assert_array_equal(self.select(aspect="NE")[0], [2])
        np.testing.assert_array_equal(self.select(minElevation=500, maxElevation=900,
                                                  minSlope=10, maxSlope=20)[0], [1, 2, 3])
        np.testing.assert_array_equal(self.select({"roiId": "west"}, aspect="N")[0], [1])
        np.testing.assert_array_equal(self.select(self.point, minElevation=1200)[0], [1])
        with patch("regional_base_weather.mainland_towns", return_value={"town": box(-2.55, 36.9, -2.4, 37.1)}):
            np.testing.assert_array_equal(self.select({"municipality": "town"})[0], [3, 4])
        indices, note = self.select({"roiId": "tiny"})
        np.testing.assert_array_equal(indices, [1])
        self.assertIn("interior point", note)

    def test_scope_and_selection_errors_stop_before_reading_hours(self):
        with self.assertRaisesRegex(ValueError, "study area changed"):
            self.analyze(asset=self.asset.replace(self.scope, "b"*16))
        self.publication.assert_not_called()
        for site in ({"all": True, **self.point}, {"municipality": "inactive"}, {"roiId": "gone"},
                     {"lat": 37}, {"lon": -2.5, "lat": 37}, {"lon": np.nan, "lat": 37}):
            with self.subTest(site=site), self.assertRaises(ValueError):
                self.analyze(site=site)
        for filters in (dict(aspect="north"), dict(minElevation=1200), dict(minSlope=30, maxSlope=20),
                        dict(minSlope=True), dict(unknown=0)):
            with self.subTest(filters=filters), self.assertRaises(ValueError):
                self.analyze(site={"all": True}, filters=filters)
        for args in (dict(interval="hour", last="2021-02-01"), dict(last="2021-03-01"), dict(view="future"),
                     dict(interval="week"), dict(threshold=float("inf")), dict(operator="equal")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.analyze(**args)
        self.series.assert_not_called()

    def test_deduplicated_grid_samples_keep_area_weights_and_use_chart_dates(self):
        self.series.return_value = [block([0], [[10], [40]])]
        with patch.object(profile.atmosphere, "_refs", return_value=(np.array([[3], [3], [7]]),)):
            result = self.analyze(site={"roiId": "west"}, threshold=20, interval="hour",
                                  first="2021-01-01", last="2021-01-31")
        self.assertEqual(result["cells"], 3)
        self.assertEqual(result["elevation"], 450)
        self.assertEqual(result["summary"]["mean"], 20)
        self.assertAlmostEqual(result["summary"]["exceedance"], 100/3)
        query, chosen = self.series.call_args.args[-2:]
        np.testing.assert_array_equal(chosen, [0, 2])
        self.assertEqual(query["hour"], 24)
        self.assertEqual(query["months"], list(range(1, 13)))
        self.assertEqual(result["series"][0]["date"], "2021-01-01 01:00 +01:00")
        json.dumps(result, allow_nan=False)

    def test_vertical_profiles_use_the_frame_and_skip_unavailable_levels(self):
        def synthetic(root, cells, opts, selected):
            self.assertEqual((opts["mode"], opts["hour"], opts["aggregation"]), ("blend", 6, "mean"))
            value = {"temp": 12, "humidity": 70, "liquid": np.nan}[opts["field"]]
            return [block([5], [[value]])]

        self.series.side_effect = synthetic
        asset = self.asset.replace("temp-2-grid", "localtemp-2-terrain").replace("fff-24", "fff-6")
        rows = self.analyze(asset=asset, view="vertical")["vertical"]
        self.assertEqual([row["height"] for row in rows], [2, 15, 50, 100, 200, 300, 500])
        self.assertEqual(rows[0], dict(height=2, temp=12, humidity=70, liquid=None))
        self.assertIsNone(rows[-1]["liquid"])
        self.assertEqual(self.series.call_count, len(rows)*3-1)

    def test_ecology_matches_only_whole_months_and_preserves_partial_coverage(self):
        asset = self.asset.replace("grid", "blend")
        self.series.return_value = [block([720, 744], [[1, 2], [3, 4], [5, 6]])]
        data = {"rain": {"2021-02": (0., 1.)}, "ndvi": {"2021-02": (.3, .7)}, "ndmi": {}}
        with patch("fog_ecology.region_months", return_value=data) as source:
            result = self.analyze(asset=asset, view="ecology", site={"roiId": "west"}, interval="hour",
                                  first="2021-01-30", last="2021-02-28")
            source.assert_called_once_with(self.root, "west", ["2021-02"])
        self.assertEqual(result["ecology"], [dict(date="2021-02", rain=0., ndvi=.3, ndmi=None,
                                                  coverage={"rain": 1., "ndvi": .7, "ndmi": 0})])
        with self.assertRaisesRegex(ValueError, "full calendar month"):
            profile._ecology(self.root, self.point, [{"date": "2024-02"}], "2024-02-01", "2024-02-28")
        with patch("fog_prepare.point_months", return_value=[]) as point:
            profile._ecology(self.root, self.point, [{"date": "2024-02"}], "2024-02-01", "2024-02-29")
            point.assert_called_once_with(self.root, (-2.58, 37.), ["2024-02"])

    def test_ecology_requires_unfiltered_points_or_regions(self):
        for args in (dict(site={"all": True}), dict(site={"roiId": "west"}, filters={"aspect": "N"})):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "unfiltered"):
                self.analyze(view="ecology", **args)
        self.series.assert_not_called()


if __name__ == "__main__":
    unittest.main()
