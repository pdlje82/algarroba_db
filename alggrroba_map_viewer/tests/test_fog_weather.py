"""Synthetic weather responses exercise UTC alignment, meteorology and resumption offline."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import numpy as np
except ImportError:
    np = None
else:
    import fog_weather as weather


@unittest.skipIf(np is None, "Run with QGIS Python.")
class FogWeatherTests(unittest.TestCase):
    def test_native_era5(self):
        params = parse_qs(urlparse(weather.request_url(37, -2.5)).query)
        self.assertEqual(params["models"], ["era5"])
        self.assertEqual(params["cell_selection"], ["nearest"])
        self.assertEqual(params["elevation"], ["nan"])
        self.assertEqual(len(weather.TIMES), 43824)
        self.assertTrue(np.all(np.diff(weather.TIMES) == 3600))

    def test_utc_alignment_units_and_wind(self):
        rows = {name: [1.] * len(weather.TIMES) for name in weather.VARIABLES}
        rows["time"] = weather.TIMES.tolist()
        rows["wind_speed_10m"][:3] = [3., 2., 0.]
        rows["wind_direction_10m"][:3] = [90., 0., None]
        rows["temperature_2m"][4] = None
        payload = dict(latitude=37, longitude=-2.5, utc_offset_seconds=0,
                       hourly=rows, hourly_units=dict(weather.VARIABLES))
        actual = weather.decode(payload, 37, -2.5)
        np.testing.assert_allclose(actual["u"][:3], [-3., 0., 0.], atol=1e-6)
        np.testing.assert_allclose(actual["v"][:3], [0., -2., 0.], atol=1e-6)
        self.assertTrue(np.isnan(actual["t"][4]))
        with self.assertRaisesRegex(ValueError, "cell"):
            weather.decode(payload, 37, -2.25)
        rows["time"][40] += 3600
        with self.assertRaisesRegex(ValueError, "UTC"):
            weather.decode(payload, 37, -2.5)
        payload["hourly_units"]["wind_speed_10m"] = "km/h"
        with self.assertRaisesRegex(ValueError, "units"):
            weather.decode(payload, 37, -2.5)

    def test_resume_and_reuse(self):
        cells = [(37., -2.75), (37., -2.5)]
        sample = {key: np.ones(weather.TIMES.shape, np.float32) for key in weather.FIELDS}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(weather, "fetch", side_effect=[sample, RuntimeError("offline"), sample]) as fetch:
            target = Path(tmp) / "regional" / "fog" / "weather.npz"
            target.parent.mkdir(parents=True)
            np.savez(target.parent / "terrain.npz", lat=[37., 37., 37.08], lon=[-2.7, -2.63, -2.44])
            self.assertEqual(weather.points(Path(tmp)), cells)
            with self.assertRaisesRegex(RuntimeError, "offline"):
                weather.prepare(tmp, lambda *args: None)
            self.assertFalse(target.exists())
            for _ in range(2):
                self.assertEqual(weather.prepare(tmp, lambda *args: None), target)
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(sorted(p.name for p in target.parent.glob("*.npz")), ["terrain.npz", "weather.npz"])
            self.assertEqual(weather.load_cells(target, cells)["t"].shape, (2, 43824))
            self.assertIsNone(weather.load_cells(target, cells[::-1]))
            target.write_bytes(b"damaged")
            self.assertIsNone(weather.load_cells(target, cells))

    def test_throttle_persists(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(weather.time, "sleep") as pause:
            for _ in range(5):
                weather.reserve(Path(tmp))
            pause.assert_called_once()
            self.assertGreater(pause.call_args.args[0], 50)
            for _ in range(31):
                weather.reserve(Path(tmp))
            with self.assertRaisesRegex(RuntimeError, "limits"):
                weather.reserve(Path(tmp))

    def test_limit_response_does_not_trigger_retries(self):
        refusal = weather.HTTPError(weather.API, 429, "Too Many Requests", {}, None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(weather, "urlopen", side_effect=refusal) as get:
            with self.assertRaisesRegex(RuntimeError, "429"):
                weather.fetch(Path(tmp), 37., -2.5, lambda *args: None, 0, 1)
            get.assert_called_once()
