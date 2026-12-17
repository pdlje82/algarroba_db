"""Isolated forecast import tests. No network connection or archive is required."""
from datetime import datetime, timedelta, timezone
import gzip
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import fog_forecast as forecast
except ImportError as error:
    raise unittest.SkipTest("Forecast tests need NumPy.") from error

START = datetime(2026, 12, 17, 1, tzinfo=timezone(timedelta(hours=1)))
FIRST = START - timedelta(hours=1)
BOUNDS = (-2.46, 36.83, -2.44, 36.85)
PLACES = [(36.84, -2.45), (37.05, -2.62)]


def record(model, lat, lon):
    fields = forecast._variables(model)
    hourly = {key: [10.] * 49 for key in fields}
    hourly["time"] = [int(FIRST.timestamp()) + 3600*i for i in range(49)]
    hourly["wind_speed_10m"][:3] = [2, 0, 3]
    hourly["wind_direction_10m"][:3] = [90, None, 180]
    for level, height in zip(forecast.LEVELS, (103, 804, 1500, 3000, 4200)):
        hourly[f"geopotential_height_{level}hPa"] = [height] * 49
    hourly["shortwave_radiation"][-1] = None
    hourly["geopotential_height_925hPa"][2] = None
    return dict(latitude=lat, longitude=lon, elevation=540, utc_offset_seconds=0,
                hourly_units=dict(fields, time="unixtime"), hourly=hourly)


class ForecastTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(forecast, "_SENT", []))
        self.stage = Mock()

    def fetch(self, model="ukmo", points=PLACES, cancelled=lambda: False):
        with patch.object(forecast, "_points", return_value=points):
            return forecast.fetch(model, BOUNDS, START, self.stage, cancelled)

    def test_explicit_native_models_units_and_wind(self):
        for model, name in (("icon", "icon_eu"), ("ukmo", "ukmo_global_deterministic_10km")):
            rows = [record(model, *point) for point in PLACES]
            response = BytesIO(gzip.compress(json.dumps(rows).encode()))
            response.headers = {"Content-Encoding": "gzip"}
            with patch.object(forecast, "urlopen", return_value=response) as http:
                result = self.fetch(model)
            query = parse_qs(urlsplit(http.call_args.args[0].full_url).query)
            self.assertEqual(query["models"], [name])
            self.assertEqual(query["start_hour"], ["2026-12-16T23:00"])
            self.assertEqual(query["end_hour"], ["2026-12-18T23:00"])
            self.assertEqual(query["elevation"], ["nan,nan"])
            self.assertEqual(query["cell_selection"], ["nearest"])
            self.assertEqual(result["height"].shape, (2,))
            self.assertEqual(result["t"].shape, (2, 49))
            np.testing.assert_allclose(result["u"][0, :3], [-2, 0, 0], atol=1e-6)
            np.testing.assert_allclose(result["v"][0, :3], [0, 0, 3], atol=1e-6)
            self.assertTrue(np.isnan(result["solar"][:, -1]).all())
            self.assertEqual(np.isnan(result["visibility"]).all(), model == "icon")
            for key in forecast.PROFILE:
                self.assertEqual(result[key].shape, (2, 49, 5))
                self.assertTrue(np.isnan(result[key][:, :, 0]).all())
                self.assertTrue(np.isnan(result[key][:, 2, 1]).all())
                self.assertTrue(np.isfinite(result[key][:, :, 2:]).all())

    def test_keep_only_distinct_model_centres_across_batches(self):
        row = record("icon", 36.815857, -2.437488)
        with patch.object(forecast, "BATCH", 1), patch.object(forecast, "_request", return_value=row):
            values = self.fetch("icon", [(36.84, -2.45), (36.83, -2.44)])
        self.assertEqual(values["t"].shape, (1, 49))
        self.assertAlmostEqual(values["lat"][0], 36.815857, places=4)
        self.assertEqual(self.stage.call_args.args[1:], (2, 2))

    def test_reject_incomplete_or_misaligned_responses(self):
        for problem in ("timezone", "timestamp", "units", "coordinate", "truncated", "empty"):
            row = record("ukmo", *PLACES[0])
            if problem == "timezone":
                row["utc_offset_seconds"] = 3600
            elif problem == "timestamp":
                row["hourly"]["time"][0] += 3600
            elif problem == "units":
                row["hourly_units"]["wind_speed_10m"] = "km/h"
            elif problem == "coordinate":
                row["longitude"] = 0
            elif problem == "truncated":
                row["hourly"]["temperature_2m"].pop()
            else:
                row["hourly"]["cloud_cover"] = [None] * 49
            with self.subTest(problem), patch.object(forecast, "_request", return_value=row):
                with self.assertRaises(ValueError):
                    self.fetch(points=PLACES[:1])

    def test_bounded_grid_includes_surroundings(self):
        for model in forecast.MODELS:
            points = forecast._points(model, BOUNDS)
            ys, xs = zip(*points)
            self.assertLess(min(xs), BOUNDS[0])
            self.assertGreater(max(xs), BOUNDS[2])
            self.assertLess(min(ys), BOUNDS[1])
            self.assertGreater(max(ys), BOUNDS[3])
        with self.assertRaises(ValueError):
            forecast._points("icon", (-5, 36, -1, 39))

    def test_cancel_before_network_and_during_rate_limit_wait(self):
        with patch.object(forecast, "urlopen") as http:
            with self.assertRaises(InterruptedError):
                self.fetch(cancelled=lambda: True)
            forecast._SENT.append((forecast.time.monotonic(), 540))
            with self.assertRaises(InterruptedError):
                self.fetch(cancelled=Mock(side_effect=[False, True]))
            http.assert_not_called()

    def test_rate_limit_stops_without_retrying(self):
        error = HTTPError(forecast.API, 429, "Rate limited", {}, None)
        with patch.object(forecast, "urlopen", side_effect=error) as http:
            with self.assertRaisesRegex(RuntimeError, "429"):
                self.fetch()
        self.assertEqual(http.call_count, 1)
