"""Missing source pixels must not invent a temperature, flow or fog event."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fog_physics as fog


class FogPairing(unittest.TestCase):
    def setUp(self):
        zero = np.zeros(2, dtype="f")
        self.weather = dict(lon=zero.copy(), lat=np.array([36, 37], "f"), height=zero.copy())
        for field in ("u", "v", "low", "cloud", "solar", "t", "d"):
            self.weather[field] = np.zeros((2, 3), "f")
        self.cells = {k: np.zeros(1, "f") for k in ("lon", "lat", "height", "cold", "exposure", "slope", "aspect")}
        self.cells["lat"][:] = 36.5

    def compute(self):
        return fog.compute(self.weather, self.cells, np.arange(1), lambda: None)

    def test_dew_point_must_travel_with_temperature_and_model_ground(self):
        w = self.weather
        w["t"][1] = 20
        w["d"][1] = 15
        w["d"][0, 1] = np.nan
        result = self.compute()
        # Pairing 10°C from both stations with a 15°C dew point from one
        # would yield artificial saturation in the first hour.
        np.testing.assert_allclose(result["spread"], [[5, 2.5]])
        self.assertFalse(fog.select(result["flags"], "radiation")[1].any())
        w["height"][0] = 1000
        result = self.compute()
        self.assertEqual(result["adjustment"][0, 0], 0)
        self.assertFalse(result["flags"][0, 0] & fog.EXTRAPOLATED)
        w["height"][0] = np.nan
        w["d"][0] = 0
        np.testing.assert_allclose(self.compute()["spread"], [[5, 5]])

    def test_no_complete_pair_or_zero_weight_means_unknown(self):
        self.weather["d"][0] = np.nan
        self.weather["t"][1] = np.nan
        result = self.compute()
        self.assertTrue(np.isnan(result["humidity"]).all())
        self.assertFalse((result["flags"] & fog.AIR_VALID).any())
        self.assertFalse(fog.select(result["flags"], "all")[0].any())
        self.assertTrue((result["flags"] & fog.WIND_VALID).all())
        self.cells["lat"][:] = 36
        self.weather["t"][1] = 0
        self.assertTrue(np.isnan(self.compute()["spread"]).all())

    def test_wind_and_sky_need_pairs_and_a_common_air_column(self):
        w = self.weather
        w["u"][0, 1] = np.nan
        w["v"][1, 1] = np.nan
        w["cloud"][0, 2] = np.nan
        w["solar"][1, 2] = np.nan
        result = self.compute()
        self.assertTrue(np.isnan(result["speed"][0, 0]))
        self.assertFalse((result["flags"][0, 0] & fog.WIND_VALID))
        self.assertFalse(fog.select(result["flags"], "radiation")[0].any())
        self.assertTrue(fog.select(result["flags"], "orographic")[0][0, 1])
        w["t"][0] = np.nan
        w["low"][1] = np.nan
        w["solar"][1] = 0
        w["cloud"][0] = 0
        w["cloud"][1] = np.nan
        result = self.compute()
        self.assertFalse(fog.select(result["flags"], "all")[0].any())
        self.assertTrue(np.isfinite(result["cloud"]).all())

    def test_shift_in_available_neighbours_is_not_cooling(self):
        w = self.weather
        w["t"][1] = [20, 20, 19]
        w["d"][1] = [19, 19, 18]
        w["d"][0] = [np.nan, -1, -1]
        w["u"][:] = 4
        w["low"][:] = 40
        result = self.compute()
        valid, hits = fog.select(result["flags"], "advection")
        np.testing.assert_array_equal(valid, [[False, True]])
        np.testing.assert_array_equal(hits, [[0, 2]])

    def test_discarded_surface_cannot_invent_an_inversion_or_liquid(self):
        w = self.weather
        self.cells["height"][:] = 50
        w["d"][0] = np.nan
        for key, pair in dict(level_t=[10, -1], level_d=[9, -2], level_z=[102, 102],
                              liquid=[.5, .15]).items():
            w[key] = np.broadcast_to(np.array(pair, "f")[:, None, None], (2, 3, 1)).copy()
        result = self.compute()
        np.testing.assert_allclose(result["adjustment"], -.5)
        np.testing.assert_allclose(result["liquid"], .15)
        self.assertFalse((result["flags"] & fog.INVERSION).any())
        w["liquid"][1] = np.nan
        self.assertTrue(np.isnan(self.compute()["liquid"]).all())

    def test_liquid_uses_height_of_contributing_measurements(self):
        w = self.weather
        self.cells["height"][:] = 100
        for key, pair in dict(level_t=[1, 3], level_d=[0, 2], level_z=[52, 252],
                              liquid=[np.nan, .1]).items():
            w[key] = np.broadcast_to(np.array(pair, "f")[:, None, None], (2, 3, 1))
        result = self.compute()
        # The only liquid record lies 150 m above target, beyond the 100 m
        # tolerance. Both temperature levels remain valid.
        self.assertTrue(np.isnan(result["liquid"]).all())
        np.testing.assert_allclose(result["adjustment"], 2 * 100 / 150)
        self.assertTrue((result["flags"] & fog.INVERSION).all())


if __name__ == "__main__":
    unittest.main()
