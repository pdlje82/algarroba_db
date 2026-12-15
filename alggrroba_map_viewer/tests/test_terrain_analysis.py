"""Read-only comparison engine tests on synthetic terrain, rain and NDVI pixels."""

from datetime import date
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import terrain_analysis_api as api
from regional_runtime import ITEMS

try:
    import numpy as np
    import terrain_analysis as engine
    import terrain_greenness as ndvi
except ImportError:
    engine = None


CODE = next(iter(ITEMS))
NORTH = {"municipalities": [CODE], "terrain": {"directions": [0]}}
SOUTH = {"municipalities": [CODE], "terrain": {"directions": [4]}}
PAIR = {"kind": "rain", "groups": [NORTH, SOUTH]}


class ComparisonAPITests(unittest.TestCase):
    def test_validate_profile_and_pair(self):
        profile = dict(PAIR, groups=[NORTH], bands=[0, 400, 900, 4001])
        self.assertEqual(api.validate(profile)["groups"], [NORTH])
        for bad in (dict(PAIR, groups=[NORTH]), dict(PAIR, matchElevation="yes"),
                    dict(profile, matchElevation=True), dict(profile, bands=[0, 0, 500]),
                    dict(profile, bands=[0, 399.5]), dict(profile, bands=[0, 4002]),
                    dict(profile, bands=[500, 300]), dict(profile, kind="daily"),
                    dict(profile, kind="dry", limit=0), dict(PAIR, kind="events"),
                    dict(PAIR, groups=[NORTH, {"municipalities": ["unknown"]}])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                api.validate(bad)

    def test_cache_scoped_to_inputs_and_active_municipalities(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "regional").mkdir()
            (root / "regional/municipalities.geojson").touch()
            info = {"ids": [CODE], "periods": {"monthly": 1}, "revision": "rain1"}
            surface = {"revision": "surface1"}
            with patch.object(api, "worker", return_value={"overlap": 20}) as worker, \
                    patch.object(api, "active", return_value=[CODE]) as active, \
                    patch.object(api, "read_record", return_value=surface), \
                    patch.object(api.regional_terrain, "current", return_value=True), \
                    patch.object(api.regional_rain, "status", return_value=info), \
                    patch.object(api, "_ndvi_versions") as vegetation:
                api.history(root, PAIR)["overlap"] = 0
                self.assertEqual(api.history(root, PAIR)["overlap"], 20)
                worker.assert_called_once_with(root, "terrain-analysis", api.validate(PAIR))
                info["revision"] = "rain2"
                api.history(root, PAIR)
                surface["revision"] = "surface2"
                api.history(root, PAIR)
                api.history(root, dict(PAIR, matchElevation=True))
                self.assertEqual(worker.call_count, 4)
                vegetation.assert_not_called()
                active.return_value = []
                with self.assertRaisesRegex(ValueError, "active study area"):
                    api.history(root, PAIR)

    def test_new_ndvi_blocks_invalidate_cached_vegetation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            primary = root / api.archive_name("monthly")
            primary.touch()
            before = list(api._ndvi_versions(root, [CODE]))
            part = root / api.FOLDER / CODE / "mainland" / primary.name
            part.parent.mkdir(parents=True)
            part.touch()
            after = list(api._ndvi_versions(root, [CODE]))
            self.assertNotEqual(before, after)
            part.with_name(part.name + "-wal").touch()
            self.assertNotEqual(after, list(api._ndvi_versions(root, [CODE])))


@unittest.skipUnless(engine, "GIS Python required")
class TerrainAnalysisTests(unittest.TestCase):
    def setUp(self):
        # A and B have opposite elevation mixes. Both share the two native rain pixels.
        samples = np.array([[[450, 100, 0], [455, 100, 0], [950, 200, 0],
                             [450, 100, 1800], [940, 200, 1800], [960, 200, 1800]]], dtype="<u2")
        grid = {"mask": np.ones((1, 6), bool)}
        self.info = {"grid": {"width": 2, "height": 1}, "start": "2020-01-01", "end": "2020-01-31"}
        self.grids = self.start_patch(engine, "_grids", [(CODE, grid)])
        self.start_patch(engine.regional_terrain, "sample", samples)
        self.start_patch(engine.regional_rain, "status", self.info)
        self.start_patch(engine, "_indices", np.array([0, 0, 1, 0, 1, 1]))

    def start_patch(self, obj, name, value):
        mock = patch.object(obj, name, return_value=value)
        self.addCleanup(mock.stop)
        return mock.start()

    def weights(self, support=(True, True), **options):
        selection = engine.Selection(dict(PAIR, **options))
        return engine.rain_weights(Path(), selection, self.info, np.array(support))

    def test_common_elevation_distribution_and_native_overlap(self):
        bands, weights = self.weights()
        np.testing.assert_allclose(weights[:, 0], [[2/3, 1/3], [1/3, 2/3]])
        self.assertEqual(bands[0]["overlap"], 66.67)
        self.grids.assert_called_once()
        bands, weights = self.weights(matchElevation=True)
        np.testing.assert_allclose(weights[:, 0], [.5, .5] * np.ones((2, 2)))
        self.assertEqual(bands[0]["overlap"], 100)
        for group in bands[0]["comparison"].values():
            self.assertEqual((group["rawCells"], group["cells"], group["matchedShare"]), (3, 2, 66.67))
            self.assertEqual(group["terrain"]["slope"], 15)

    def test_support_profile_boundaries_and_empty_bands(self):
        bands, weights = self.weights(support=(True, False), matchElevation=True)
        np.testing.assert_allclose(weights[:, 0], [[1, 0], [1, 0]])
        self.assertEqual(bands[0]["comparison"]["north"]["rainCoverage"], 50)
        bands, _ = self.weights(groups=[NORTH], bands=[0, 450, 455, 950, 4001])
        self.assertEqual([(b["min"], b["max"], b["comparison"]["north"]["cells"]) for b in bands],
                         [(0, 449, 0), (450, 454, 1), (455, 949, 1), (950, 4000, 1)])
        self.assertTrue(all(set(b["comparison"]) == {"north"} for b in bands))
        self.assertIsNone(bands[0]["comparison"]["north"]["terrain"]["elevation"])

    def test_missing_common_elevation_is_explicit(self):
        high = dict(SOUTH, terrain={"directions": [4], "minElevation": 900})
        low = dict(NORTH, terrain={"directions": [0], "maxElevation": 899})
        with self.assertRaisesRegex(ValueError, "No shared"):
            self.weights(groups=[low, high], matchElevation=True)

    def test_partial_strata_respect_both_groups_limits(self):
        limited = dict(SOUTH, terrain={"directions": [4], "maxElevation": 450})
        bands, _ = self.weights(groups=[NORTH, limited], matchElevation=True)
        # A's 455 m pixel cannot vote in B's 400–450 m subrange.
        north = bands[0]["comparison"]["north"]
        self.assertEqual((north["rawCells"], north["cells"], north["terrain"]["elevation"]), (3, 1, 450))

    def query(self, kind, **settings):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE support(mask BLOB)")
        db.execute("INSERT INTO support VALUES (?)", (bytes([1, 1]),))
        db.execute("CREATE TABLE frames(day TEXT, cadence TEXT, amounts BLOB)")
        def insert(day, cadence, values):
            data = zlib.compress(np.array(values, dtype="<f4").tobytes())
            db.execute("INSERT INTO frames VALUES (?, ?, ?)", (f"2020-01-{day:02d}", cadence, data))
        insert(1, "monthly", [0, 9])
        for day in range(1, 32):
            insert(day, "daily", [0, 9] if day == 2 else [0, 0])
        with patch.object(engine, "readonly", return_value=db):
            return engine.analyze(Path(), api.validate(dict(PAIR, kind=kind, **settings)))

    def test_monthly_daily_and_native_spells_are_distinct(self):
        rain = self.query("rain")["comparison"]
        self.assertEqual([x["series"][0]["rain"] for x in rain.values()], [3, 6])
        daily = self.query("daily", matchElevation=True)
        self.assertEqual(daily["series"]["north"][:3], [0, 4.5, 0])
        # Only one rain pixel crossed 5 mm. The group mean never did.
        settings = dict(months=[1], wet=5, minimum=5, separation=1, heavy=20)
        events = self.query("events", matchElevation=True, settings=settings)
        self.assertEqual(events["series"]["north"]["rows"][0]["frequency"], .5)

    def test_maximum_dry_run_requires_complete_year(self):
        days = np.zeros(366)
        days[[100, 200]] = 1
        series = engine._dry_years(date(2020, 1, 1), days, 1, False)
        self.assertEqual(series, [{"date": "2020-12-31", "days": 165, "year": 2020}])
        self.assertEqual(engine._dry_years(date(2020, 1, 1), days[:-1], 1, False), [])
        days[0] = np.nan
        self.assertIsNone(engine._dry_years(date(2020, 1, 1), days, 1, False)[0]["days"])
        self.assertEqual(engine._dry_years(date(2019, 10, 1), np.zeros(366), 1, True)[0]["days"], 366)

    def test_ndvi_uses_common_observed_strata_and_keeps_estimates_separate(self):
        selection = engine.Selection(dict(PAIR, matchElevation=True))
        selection.collect(Path(), lambda *args: None)
        points = [(np.zeros(6, int), np.arange(6), np.array([4, 4, 9, 44, 49, 49]))]
        jobs = [(Path(), {"2020-01-01": {"values": "sample"}}, points)]
        with patch.object(ndvi, "_jobs", return_value=jobs), patch.object(ndvi, "open_local") as read:
            dataset = read.return_value.__enter__.return_value
            dataset.ReadAsArray.return_value = np.array([[[.1, .9, .8, .3, .4, .6]], [[1, 1, 2, 1, 1, 1]],
                                                          [[0, ndvi.UNCALIBRATED, 0, 0, 0, 0]]])
            result = ndvi.greenness(Path(), selection)[0]["comparison"]
            dataset.ReadAsArray.assert_called_once()
        north, south = (g["series"][0] for g in result.values())
        self.assertEqual((north["ndvi"], south["ndvi"]), (.1, .3))
        self.assertEqual((north["includingEstimates"], south["includingEstimates"]), (.45, .4))
        self.assertEqual((north["coverage"], south["coverage"]), (50, 50))

    def test_ndvi_boundary_pixels_are_never_counted_twice(self):
        points = [(np.array([0, 1, 2]), np.array([2, 2, 2]), np.array([0, 1, 2]))]
        grid = {"bounds": (0, 30, 60, 60), "width": 2, "height": 1, "mask": np.array([[True, False]])}
        selected = ndvi._assign(grid, points)
        self.assertEqual(selected[0][2].tolist(), [0])
        self.assertEqual(points[0][2].tolist(), [1, 2])
        self.assertEqual(ndvi._assign(grid, points), [])


if __name__ == "__main__":
    unittest.main()
