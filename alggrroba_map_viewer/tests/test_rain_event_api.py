"""Rain event API routing, validation and cache invalidation without a GIS process."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eco_api
import rain_event_api as events
from regional_runtime import PILOT


SETTINGS = dict(months=[6, 7, 8], wet=1, minimum=1, separation=1, heavy=20)
POINT = dict(type="Point", coordinates=[-2.7, 36.91])


class RainEventApiTests(unittest.TestCase):
    def setUp(self):
        events._cached.cache_clear()
        self.addCleanup(events._cached.cache_clear)
        self.root = Path("mock-rain-archive")
        self.request = dict(municipalities=PILOT, settings=SETTINGS)
        self.rain = dict(ready=True, revision="rain-1", ids=PILOT, periods={"daily": {}})
        self.enterContext(patch.object(events, "status", return_value=self.rain))
        self.vegetation = dict(revision="fire-1", fires={"known": {}})
        self.enterContext(patch.object(events, "product", return_value=self.vegetation))
        self.surface = dict(key="same-boundary", revision="terrain-1")
        self.enterContext(patch("archive.read_record", return_value=self.surface))
        self.worker = self.enterContext(patch.object(events, "worker", return_value={"series": {}}))

    def post(self, payload):
        return eco_api.post(self.root, "rain-events", payload)

    def test_bad_types_seasons_and_thresholds_never_start_worker(self):
        for body in (None, "rain", [], {}, {"whole": True}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.post(body)
        for settings in (None, "summer", [], {}, {**SETTINGS, "extra": 0}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.post(dict(self.request, settings=settings))
        invalid = {
            "months": ([], [0], [13], [True], [1, 1], [12, 11, 1], "summer", [1.5]),
            "wet": (0, 101, False, "1", float("nan")),
            "minimum": (-.1, 1001, None, False),
            "separation": (0, -1, 32, True, 1.5),
            "heavy": (.01, float("inf"), 1001, [], True),
        }
        for key, values in invalid.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.post(dict(self.request, settings={**SETTINGS, key: value}))
        self.worker.assert_not_called()

    def test_invalid_or_ambiguous_location_and_terrain(self):
        for fields in ({}, {"whole": False}, {"whole": "true"}, {"fireId": "missing"},
                       {"whole": True, "geometry": POINT}, {"fireId": "known", "municipalities": PILOT},
                       {"geometry": {"type": "Point", "coordinates": [0, 0]}},
                       {"geometry": POINT, "terrain": "north"}, {"geometry": POINT, "compare": 1},
                       {"geometry": POINT, "unknown": True}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.post(dict(fields, settings=SETTINGS))
        for ids in (None, [], PILOT[0], [PILOT[0]] * 2, ["unknown"], [True], [{}]):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                self.post(dict(self.request, municipalities=ids))
        self.worker.assert_not_called()

    def test_missing_daily_data_or_unprepared_municipality(self):
        self.rain["ids"] = PILOT[:1]
        with self.assertRaisesRegex(ValueError, "municipalities"):
            self.post(self.request)
        self.rain.update(ids=PILOT, periods={"monthly": {}})
        with self.assertRaisesRegex(ValueError, "daily"):
            self.post(self.request)
        self.rain.update(ready=False)
        with self.assertRaisesRegex(ValueError, "daily"):
            self.post(self.request)
        self.worker.assert_not_called()

    def test_municipal_cache_matches_reordered_request_and_tracks_rain_revision(self):
        self.assertEqual(self.post(self.request), {"series": {}})
        self.post(dict(self.request, municipalities=PILOT[::-1]))
        self.worker.assert_called_once_with(self.root, "rain-events", dict(self.request, municipalities=sorted(PILOT)))
        self.rain["revision"] = "rain-2"
        self.worker.return_value = {"series": {"selected": {"rows": []}}}
        self.assertEqual(self.post(self.request), self.worker.return_value)
        self.post(dict(self.request, municipalities=PILOT[:1]))
        self.post(dict(self.request, settings=dict(SETTINGS, separation=2)))
        self.assertEqual(self.worker.call_count, 4)

    def test_marker_and_custom_season_forwarded_with_municipal_selection(self):
        settings = dict(months=[11, 12, 2], minimum=0, wet=.1, heavy=30, separation=3)
        body = dict(settings=settings, geometry={**POINT, "unused": "field"}, municipalities=PILOT[:1])
        self.post(body)
        self.worker.assert_called_once_with(self.root, "rain-events", dict(body, geometry=POINT))

    def test_terrain_comparison_and_terrain_revision(self):
        body = dict(self.request, compare=True, terrain={"directions": [0, 4], "minSlope": 15})
        self.post(body)
        self.post(body)
        self.worker.assert_called_once_with(self.root, "rain-events", dict(body, municipalities=sorted(PILOT)))
        self.surface["revision"] = "terrain-2"
        self.post(body)
        self.assertEqual(self.worker.call_count, 2)
        self.post(dict(body, compare=False))
        self.assertEqual(self.worker.call_count, 3)

    def test_fire_revision_and_original_footprint_changes(self):
        body = dict(settings=SETTINGS, fireId="known")
        self.post(body)
        self.post(body)
        self.worker.assert_called_once_with(self.root, "rain-events", body)
        self.vegetation["revision"] = "fire-2"
        self.post(body)
        self.assertEqual(self.worker.call_count, 2)
        whole = dict(settings=SETTINGS, whole=True)
        with patch.object(Path, "stat") as stat:
            stat.return_value.st_mtime_ns = 101
            self.post(whole)
            self.post(whole)
            stat.return_value.st_mtime_ns = 102
            self.post(whole)
        self.assertEqual(self.worker.call_count, 4)

    def test_retry_after_worker_failure(self):
        self.worker.side_effect = [ValueError("Temporary read failure."), {"series": {}}]
        with self.assertRaisesRegex(ValueError, "read"):
            self.post(self.request)
        self.assertEqual(self.post(self.request), {"series": {}})
        self.assertEqual(self.worker.call_count, 2)


if __name__ == "__main__":
    unittest.main()
