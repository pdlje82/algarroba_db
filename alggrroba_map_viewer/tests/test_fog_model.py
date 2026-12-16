"""Synthetic hourly UTC weather and slopes for the educational fog screens."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from fog_model import values, profile
except ImportError as error:
    raise unittest.SkipTest("NumPy required.") from error


def weather(n=24, rows=1, **fields):
    defaults = dict(t=10, d=9, u=0, v=0, low=0, cloud=0, solar=0)
    return {k: np.broadcast_to(np.array(v, np.float32), (rows, n)).copy()
            for k, v in {**defaults, **fields}.items()}


def terrain(n=1, **fields):
    defaults = dict(weather=0, height=500, slope=20, aspect=0, cold=1, exposure=1)
    return {k: np.broadcast_to(np.asarray(v, dtype=int if k == "weather" else np.float32), (n,))
            for k, v in {**defaults, **fields}.items()}


class FogModelTests(unittest.TestCase):
    def test_radiation_thresholds_and_local_pooling(self):
        air = weather(5, d=7.5, solar=[10, 11, 0, 0, 0], cloud=[50, 0, 51, 0, 0], u=[3, 0, 0, 3.1, 0])
        lands = terrain(2, cold=[0, 1])
        np.testing.assert_equal(values(air, lands, dict(type="radiation")), [0, 40])
        np.testing.assert_equal(values(air, lands, dict(quantity="cold")), [0, 100])

    def test_advection_requires_cooling_and_openness(self):
        air = weather(4, t=[12, 11, 11, 10], d=[10, 9.5, 9.5, 8.5], low=35, u=4)
        lands = terrain(2, exposure=[0, 1])
        model = dict(type="advection")
        # No simulated history is borrowed across the start of the archive.
        self.assertTrue(np.isnan(values(air, lands, dict(model, hour=0))).all())
        np.testing.assert_allclose(values(air, lands, model), [0, 200 / 3])
        # A filtered hour still checks the preceding physical hour.
        np.testing.assert_equal(values(air, lands, dict(model, hour=1)), [0, 100])
        np.testing.assert_equal(values(air, lands, dict(model, hour=2)), [0, 0])

    def test_meteorological_bearings_and_windward_slopes(self):
        air = weather(2, v=[-3, 0], low=50, d=7.5)
        lands = terrain(4, height=[1500, 1500, 100, 1500], slope=[30, 30, 30, 0],
                        aspect=[0, 180, 0, 0], exposure=[1, 1, .5, 1])
        np.testing.assert_equal(values(air, lands, dict(type="orographic")), [50, 0, 0, 0])
        np.testing.assert_equal(values(air, lands, dict(quantity="exposure")), [50, 0, 25, 0])
        np.testing.assert_equal(values(air, lands, dict(quantity="lift")), [50, 0, 50, 0])
        np.testing.assert_equal(values(air, lands, dict(quantity="direction")), [0] * 4)
        np.testing.assert_equal(values(air, lands, dict(quantity="speed")), [1.5] * 4)
        self.assertTrue(np.isnan(values(air, lands, dict(quantity="direction", hour=1))).all())
        opposed = weather(2, v=[3, -3])
        self.assertTrue(np.isnan(values(opposed, lands, dict(quantity="direction"))).all())

    def test_multi_hour_direction_counts_moving_hours_and_keeps_single_bearings(self):
        land = terrain()
        air = weather(6, u=[-1, -1, 0, 0, 0, 0], v=[-.75, -1, 0, 0, 0, 10])
        self.assertEqual(values(air, land, dict(quantity="direction"))[0], 45)
        self.assertAlmostEqual(values(air, land, dict(quantity="direction", hour=0))[0], 53.13, places=2)
        self.assertTrue(np.isnan(values(weather(), land, dict(quantity="direction"))[0]))
        air["v"][0, :2] = np.nan
        self.assertEqual(values(air, land, dict(quantity="direction"))[0], 180)

    def test_overlapping_mechanisms_and_hourly_to_profile_agreement(self):
        # All three tests pass in hour 1. Hour 2 favours advection and
        # radiation. The final hour has light, calm night-time cooling.
        air = weather(4, t=[13, 12, 11, 10], d=[12, 11, 10, 9],
                      low=35, cloud=45, v=[0, -2.5, 2.5, 0])
        land = terrain()
        combined = profile(air, land, {})
        self.assertEqual(combined["hours"], 3)
        self.assertEqual(combined["monthly"][0], [1, 1, 1])
        self.assertEqual(combined["dominant"], "orographic")
        self.assertEqual(combined["duration"], 3.)
        self.assertEqual(combined["rose"], [1, 0, 0, 0, 1, 0, 0, 0])
        self.assertEqual(combined["calm"], 1)
        self.assertEqual(values(air, land, dict(quantity="dominant"))[0], 3)
        for kind, count in (("all", 3), ("radiation", 4), ("advection", 2), ("orographic", 1)):
            opts = dict(type=kind)
            summary = profile(air, land, opts)
            self.assertEqual(summary["hours"], count)
            self.assertEqual(sum(summary["monthly"][0]), count)
            self.assertAlmostEqual(values(air, land, opts)[0], count * 100 / summary["validHours"], places=5)
            self.assertEqual(summary["duration"], values(air, land, dict(opts, quantity="duration"))[0])
            json.dumps(summary, allow_nan=False)

    def test_episodes_do_not_span_missing_or_excluded_hours(self):
        air = weather(7, d=[9, 9, np.nan, 9, 1, 9, 9])
        model = dict(type="radiation", quantity="duration")
        self.assertAlmostEqual(values(air, terrain(), model)[0], 5 / 3, places=5)
        self.assertEqual(profile(air, terrain(), model)["validHours"], 6)
        air = weather((31 + 28 + 31) * 24)
        self.assertEqual(values(air, terrain(), dict(model, months=[1, 3]))[0], 31 * 24)
        self.assertEqual(values(air, terrain(), dict(model, months=[1, 2]))[0], 59 * 24)

    def test_leap_year_and_daily_profile_use_valid_clock_bins(self):
        air = weather(43824)
        opts = dict(type="radiation", first="2024-02-28", last="2024-03-01", months=[2], hour=0)
        # One of two midnight observations in February was dry.
        start = (365 * 3 + 31 + 27) * 24
        air["d"][0, start] = 0
        self.assertEqual(values(air, terrain(), opts)[0], 50)
        summary = profile(air, terrain(), opts)
        self.assertEqual(summary["validHours"], 72)
        self.assertEqual(summary["hours"], 71)
        self.assertEqual(summary["days"], 3)
        self.assertEqual(summary["month"], 3)  # Higher rate despite fewer total hours
        self.assertEqual(summary["hour"], 1)
        self.assertEqual(summary["wind"], "Calm")
        self.assertIsNone(summary["heat"][0][0])
        self.assertEqual(summary["heat"][1][0], 50)
        self.assertAlmostEqual(summary["daily"][0], 200 / 3)
        self.assertEqual(summary["monthly"][0], [None] * 3)
        self.assertIsNone(summary["summerHours"])
        self.assertIsNone(summary["years"][0]["orographicSummerHours"])

    def test_ecological_summer_lift_independent_of_selected_mechanism(self):
        air = weather(43824, v=-4, low=80, cloud=85)
        summary = profile(air, terrain(), dict(type="radiation"))
        self.assertEqual(summary["validHours"], 43824)
        self.assertEqual(summary["summerHours"], 0)
        self.assertEqual(len(summary["years"]), 5)
        for row in summary["years"]:
            self.assertEqual(row["orographicSummerHours"], 92 * 24)
            self.assertEqual(row["summerHours"], 0)
            self.assertEqual(row["validHours"], 8784 if row["year"] == 2024 else 8760)
        air["low"][0, 24 * 180] = np.nan
        partial = profile(air, terrain(), dict(type="orographic", last="2021-08-31"))
        self.assertEqual(partial["summerHours"], 92 * 24 - 1)
        self.assertIsNone(partial["years"][0]["orographicSummerHours"])

    def test_no_events_and_missing_data_are_distinct(self):
        air = weather(48, rows=2, d=1)
        air["t"][1] = np.nan
        land = terrain(2, weather=[0, 1])
        np.testing.assert_equal(values(air, land, {}), [0., np.nan])
        np.testing.assert_equal(values(air, land, dict(quantity="dominant")), [0., np.nan])
        self.assertTrue(np.isnan(values(air, land, dict(quantity="duration"))).all())
        for index in (0, 1):
            summary = profile(air, terrain(weather=index), {})
            self.assertEqual(summary["hours"], None if index else 0)
            for key in ("month", "hour", "wind", "duration", "dominant"):
                self.assertIsNone(summary[key])
            json.dumps(summary, allow_nan=False)

    def test_atmospheric_maps_and_hypothetical_cloud_deck(self):
        air = weather(2, t=20, d=[10, 20], low=[20, 80])
        self.assertAlmostEqual(values(air, terrain(), dict(quantity="humidity"))[0], 76.27, delta=.05)
        self.assertEqual(values(air, terrain(), dict(quantity="spread"))[0], 5)
        self.assertEqual(values(air, terrain(), dict(quantity="cloud"))[0], 50)
        lands = terrain(5, height=[799, 800, 900, 1000, 1001])
        scenario = dict(quantity="immersion", base=800, top=1000)
        np.testing.assert_equal(values({}, lands, scenario), [0, 100, 100, 100, 0])


if __name__ == "__main__":
    unittest.main()
