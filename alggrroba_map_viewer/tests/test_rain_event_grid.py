"""Exercise spatial selection and calendar gaps using tiny local PTI archives."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from pyproj import Transformer
    from shapely.geometry import box
    import rain_event_grid as events
    from regional_rain import ARCHIVE
    from regional_rain_build import _publish
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with NumPy and Shapely required.") from error


class RainEventGridTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.target = self.root / ARCHIVE
        self.target.parent.mkdir(parents=True)
        self.west = box(-2.5, 37, -2.475, 37.025)
        self.east = box(-2.475, 37, -2.45, 37.025)
        self.point = {"type": "Point", "coordinates": [-2.49, 37.01]}
        self.daily = np.zeros((31, 1, 2), dtype=np.float32)
        # Three consecutive wet days for the area mean. At a local cell,
        # only one or two of the three dates received rain.
        self.daily[:3, 0] = [[4, 0], [0, 6], [8, 0]]
        self.grid = {"north": 37.025, "west": -2.5, "step": .025, "width": 2, "height": 1}

    def publish(self):
        meta = dict(ids=["A", "B"], start="2008-01-01", end="2008-01-31", grid=self.grid)
        weights = {"A": np.array([1., 0]), "B": np.array([0., 1])}
        with closing(sqlite3.connect(self.target)) as db:
            _publish(db, {"A": self.west, "B": self.east}, self.daily, weights, meta, lambda **f: None)

    def history(self, **location):
        selection = location or {"municipalities": ["A", "B"]}
        result = events.analyze(self.root, {**selection, "settings": dict(months=[1])})
        self.assertEqual((result["start"], result["end"]), ("2008-01-01", "2008-01-31"))
        json.dumps(result, allow_nan=False)
        return result["series"]

    def test_detects_local_events_before_averaging_and_clips_to_municipalities(self):
        self.publish()
        group = self.history()["selected"]
        self.assertEqual((group["cells"], group["coverage"]), (2, 100))
        self.assertAlmostEqual(group["rows"][0]["frequency"], 1.5, places=4)
        self.assertAlmostEqual(group["rows"][0]["depth"], 6)
        polygon = box(-2.495, 37.005, -2.47, 37.02).__geo_interface__
        both = self.history(municipalities=["A", "B"], geometry=polygon)["selected"]
        self.assertAlmostEqual(both["rows"][0]["frequency"], 1.8, places=3)
        west = self.history(municipalities=["A"], geometry=polygon)["selected"]
        self.assertAlmostEqual(west["rows"][0]["frequency"], 2, places=3)
        marker = self.history(municipalities=["A"], geometry=self.point)["selected"]
        self.assertEqual(marker["rows"][0]["frequency"], 2)
        with self.assertRaisesRegex(ValueError, "point"):
            self.history(municipalities=["B"], geometry=self.point)
        with self.assertRaisesRegex(ValueError, "intersect"):
            self.history(municipalities=["A"], geometry=box(-3, 37, -2.8, 37.1).__geo_interface__)

    def test_unsupported_coast_reduces_coverage_and_never_appears_dry(self):
        self.daily[:, 0, 1] = np.nan
        self.publish()
        group = self.history()["selected"]
        self.assertEqual(group["cells"], 1)
        self.assertAlmostEqual(group["coverage"], 50, places=2)
        self.assertEqual(group["rows"][0]["dryArea"], 0)
        with self.assertRaisesRegex(ValueError, "No supported"):
            self.history(municipalities=["B"])
        with self.assertRaisesRegex(ValueError, "Prepare rainfall"):
            self.history(municipalities=["A", "unknown"])

    def test_absent_date_and_missing_measurement_invalidate_season(self):
        self.daily[4, 0, 0] = np.nan
        self.publish()
        self.assertTrue(self.history()["selected"]["rows"][0]["partial"])
        self.assertEqual(self.history(municipalities=["B"])["selected"]["rows"][0]["frequency"], 1)
        with closing(sqlite3.connect(self.target)) as db:
            db.execute("DELETE FROM frames WHERE cadence='daily' AND day='2008-01-02'")
            db.commit()
        self.assertTrue(self.history(municipalities=["B"])["selected"]["rows"][0]["partial"])

    def test_original_footprint_and_prepared_fire_use_original_mask(self):
        self.publish()
        # One 30 m centre in each native cell.
        grid = dict(mask=np.array([[True, True]]))
        with (patch.object(events, "read_manifest", return_value={}),
              patch.object(events, "approved_grid", side_effect=lambda base: grid.copy()),
              patch.object(events, "_indices", return_value=np.array([0, 1])) as indices,
              patch.object(events, "_compatible", return_value={"fires": {"fire": {"masks": "saved"}}}),
              patch.object(events, "_read_mask", return_value=(np.array([1]),))):
            self.assertEqual(self.history(whole=True)["selected"]["rows"][0]["frequency"], 1.5)
            indices.return_value = np.array([1])
            self.assertEqual(self.history(fireId="fire")["selected"]["rows"][0]["frequency"], 1)
            np.testing.assert_array_equal(indices.call_args.args[3], [1])
            with self.assertRaisesRegex(ValueError, "wildfire"):
                self.history(fireId="unknown")

    def test_terrain_membership_is_counted_on_the_original_rain_grid(self):
        self.daily[5, 0, 0] = np.nan
        self.publish()
        catalogue = {"features": [{"properties": {"id": key}, "geometry": shape.__geo_interface__}
                                  for key, shape in (("A", self.west), ("B", self.east))]}
        (self.root / "regional/municipalities.geojson").write_text(json.dumps(catalogue))
        with self.assertRaisesRegex(ValueError, "terrain"):
            self.history(municipalities=["A"], compare=True)
        transform = Transformer.from_crs(25830, 4326, always_xy=True)

        def sample(root, grid):
            rows, cols = np.indices(grid["mask"].shape)
            west = events._indices(transform, grid, rows, cols, self.grid).reshape(rows.shape) == 0
            return np.stack((np.where(west, 600, 300), np.full_like(rows, 100), np.where(west, 0, 1800)), axis=-1)

        with (patch.object(events.regional_terrain, "current", return_value=self.root),
              patch.object(events.regional_terrain, "sample", side_effect=sample)):
            groups = self.history(municipalities=["A", "B"], compare=True)
            self.assertTrue(groups["north"]["rows"][0]["partial"])
            self.assertEqual(groups["south"]["rows"][0]["frequency"], 1)
            limited = self.history(municipalities=["A", "B"], terrain={"maxElevation": 500})
            self.assertEqual(limited["selected"]["cells"], 1)
            self.assertEqual(limited["selected"]["rows"][0]["frequency"], 1)
            point = self.history(municipalities=["A"], geometry=self.point, compare=True)
            self.assertEqual(point["south"], {"cells": 0, "rows": [], "coverage": 0})


if __name__ == "__main__":
    unittest.main()
