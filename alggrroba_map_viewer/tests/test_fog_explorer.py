"""Whole-path terrain fog fixtures. No network or user map data."""
import calendar
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from archive import read_record, write_record
import fog
import fog_history as history
import fog_jobs as jobs
import fog_physics as physics
from fog_reader import predictions


def terrain():
    n = 3
    x = np.arange(32312, 32312+n)
    y = np.full(n, 25509)
    return dict(height=np.array([50, 150, 500], "f"), inside=np.array([True, True, False]),
                slope=np.full(n, 20, "f"), aspect=np.full(n, 90, "f"), cold=np.ones(n, "f"),
                exposure=np.ones(n, "f"), x=x, y=y, lon=(x+.5)*360/65536-180,
                lat=np.degrees(np.arctan(np.sinh(np.pi*(1-2*(y+.5)/65536)))))


def inputs(n=49):
    cells = terrain()
    out = dict(lat=cells["lat"][:2], lon=cells["lon"][:2], height=np.zeros(2, "f"))
    for name, value in dict(t=10, d=9.5, solar=0, cloud=0, low=0, u=0, v=0).items():
        out[name] = np.full((2, n), value, "f")
    for name, pair in dict(level_z=[102, 202], level_t=[11, 10], level_d=[10, 9], liquid=[.15, .12]).items():
        out[name] = np.broadcast_to(np.array(pair, "f"), (2, n, 2))
    return out


class FogPhysics(unittest.TestCase):
    def test_partitioned_site_reads_and_monthly_map_reads_match(self):
        values = np.arange(1026*5, dtype="u2").reshape(1026,5)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"sample.npz"
            jobs.save(path, history.partition(dict(flags=values)))
            with np.load(path) as source:
                np.testing.assert_array_equal(history._flags(source), values)
                for n in (0, 511, 512, 1025):
                    np.testing.assert_array_equal(history._flags(source, slice(n,n+1)), values[n:n+1])

    def compute(self, weather):
        return physics.compute(weather, terrain(), np.arange(3), lambda: None)

    def test_inversion_and_elevation(self):
        data = self.compute(inputs())
        np.testing.assert_allclose(data["adjustment"][:2, 0], [.5, .5])
        np.testing.assert_allclose(data["liquid"][0, :], .15)
        self.assertTrue(np.isnan(data["liquid"][2]).all())
        flags = data["flags"]
        self.assertEqual(list(flags[:, 0] & physics.EXTRAPOLATED), [0, 0, physics.EXTRAPOLATED])
        self.assertEqual(list(flags[:, 0] & physics.INVERSION), [physics.INVERSION, 0, 0])
        self.assertTrue((physics.select(flags, "radiation")[1] == 1).all())

    def test_interpolate_components_and_keep_missing_distinct(self):
        weather = inputs()
        weather["solar"][:, 1] = np.nan
        weather["u"][0] = -1
        weather["u"][1] = 1
        cells = terrain()
        cells["lon"][2] = cells["lon"][:2].mean()
        data = physics.compute(weather, cells, np.arange(3), lambda: None)
        self.assertAlmostEqual(data["speed"][2, 0], 0, places=5)
        self.assertTrue(np.isnan(data["direction"][2, 0]))
        self.assertFalse(physics.select(data["flags"], "all")[0][2, 0])
        self.assertTrue(physics.select(data["flags"], "orographic")[0][2, 0])
        weather["low"][:, 1] = 80
        valid, code = physics.select(self.compute(weather)["flags"], "all")
        self.assertTrue(valid[0, 0])
        self.assertEqual(code[0, 0], 3)

    def test_agreement_needs_spatial_overlap(self):
        raw = {"icon": {"flags": np.full((3, 48), 56, "u2")},
               "ukmo": {"flags": np.full((3, 48), 56, "u2")}}
        raw["icon"]["flags"][[0, 2], :] |= 1
        raw["ukmo"]["flags"][[1, 2], :] |= 2
        raw["ukmo"]["flags"][0, 1] = 0
        raw["icon"]["flags"][1, 1] = 0
        rows = jobs.forecast_table(dt.datetime(2025, 1, 1), raw, terrain()["inside"])["all"]
        self.assertEqual((rows[0]["both"], rows[0]["either"], rows[0]["coverage"]), (0, 100, 100))
        self.assertIsNone(rows[1]["both"])
        for hour, expected in [(0, [1, 2, 3]), (1, [4, 5, 3])]:
            self.assertEqual(list(predictions(raw, terrain(), "all", "agreement", hour, "frequency")), expected)

    def test_madrid_clock_handles_both_transitions_and_last_hour(self):
        def hours(day, h=24):
            return np.concatenate([t for *_, t in history.periods(dict(first=day, last=day, months=list(range(1,13)), hour=h))])
        self.assertEqual(len(hours("2024-03-31")), 23)
        self.assertEqual(len(hours("2024-10-27")), 25)
        self.assertEqual(len(hours("2024-10-27", 2)), 2)
        self.assertNotEqual(hours("2024-10-27", 27)[0], hours("2024-10-27", 28)[0])
        self.assertEqual(hours("2025-12-31")[-1], 43822)


class FogPublication(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key = jobs.scope(self.root, "")[0]
        self.folder = self.root/jobs.BASE/self.key
        self.folder.mkdir(parents=True)
        self.cells = terrain()
        jobs.save(self.folder/"terrain.npz", self.cells)

    def test_forecast_atomic_fallback_and_map(self):
        def refresh():
            jobs.predict(self.folder, self.cells, lambda *a: None, lambda: False, lambda: None)
        with patch("fog_forecast.fetch", side_effect=[inputs(), ValueError("unavailable")]):
            refresh()
        data = read_record(self.folder/"forecast.json")
        self.assertFalse(data["models"]["ukmo"]["available"])
        self.assertIsNone(data["byType"]["all"][0]["both"])
        with patch("fog_forecast.fetch", side_effect=ValueError("test")):
            with self.assertRaises(ValueError):
                refresh()
        self.assertEqual(data, read_record(self.folder/"forecast.json"))
        asset = f"fog-f2-{self.key}-{data['revision']}-all-icon-frequency-0"
        self.assertEqual(self.pixel(asset), [100])
        notes = fog.pixel(self.root, dict(asset=asset, lon=self.cells["lon"][0], lat=self.cells["lat"][0]))["fogDetails"]
        self.assertIn("inversion", notes[-1])
        self.assertTrue(fog.tile(self.root, asset, 8, 32312//256, 25509//256))
        with self.assertRaises(ValueError):
            self.pixel(asset[:-1]+"48")

    def pixel(self, asset):
        return fog.pixel(self.root, dict(asset=asset, lon=self.cells["lon"][0], lat=self.cells["lat"][0]))["values"]

    def test_history_resume_roi_first_and_calendar(self):
        def months(root):
            for year in range(2021, 2026):
                for m in range(1, 13):
                    yield f"{year}-{m:02}", inputs(calendar.monthrange(year, m)[1]*24+1)
        def stage(message, done, total):
            if "surroundings" in message and not done:
                self.assertTrue(read_record(self.folder/"history.json")["ready"])
        def rebuild(check):
            jobs.reconstruct(self.root, self.folder, self.cells, stage, lambda: False, check)
        def stop():
            if len(list(self.folder.glob("*/core-*.npz"))) == 2:
                raise InterruptedError()
        with patch("fog_cerra.status", return_value=dict(ready=True, revision="stub")), \
                patch("fog_cerra.months", months), patch("fog_jobs.RESERVE", 0):
            with self.assertRaises(InterruptedError):
                rebuild(stop)
            preview = jobs.published(self.folder, "stub")
            self.assertTrue(preview["partial"])
            # Cancellation landed after the second file was written but
            # before its publication. The previous index is still usable.
            self.assertEqual(preview["months"], 1)
            self.assertEqual(preview["last"], "2021-01-31")
            self.assertFalse(preview["contextReady"])
            early = f"fog-h2-{self.key}-{preview['revision']}-all-frequency-20210101-20210131-fff-24-900-1500"
            self.assertEqual(self.pixel(early), [100])
            with self.assertRaisesRegex(ValueError, "2021-01-31"):
                self.pixel(early.replace("20210131", "20210331"))
            saved = next(self.folder.glob("*/core-*.npz"))
            before = saved.stat().st_mtime_ns
            rebuild(lambda: None)
            self.assertEqual(before, saved.stat().st_mtime_ns)
        info = read_record(self.folder/"history.json")
        self.assertTrue(info["contextReady"])
        asset = f"fog-h2-{self.key}-{info['revision']}-all-frequency-20210101-20251231-fff-24-900-1500"
        self.assertEqual(self.pixel(asset), [100])
        self.assertEqual(self.pixel(asset.replace("frequency", "duration")), [43823])
        self.assertEqual(self.pixel(asset.replace("frequency", "dominant")), [1])
        self.assertAlmostEqual(self.pixel(asset.replace("frequency", "liquid"))[0], .15, places=5)
        self.assertEqual(self.pixel(asset.replace("20210101-20251231-fff-24", "20240331-20240331-fff-28")), [100])
        opts = dict(first="2021-01-01", last="2025-12-31", type="all")
        profile = history.profile(self.folder, info, self.cells, opts, None)
        self.assertEqual(profile["hours"], 43823)
        self.assertEqual(profile["duration"], 43823)
        self.assertEqual(profile["years"][3]["validHours"], 8784)
        json.dumps(profile, allow_nan=False)
        with patch("fog_cerra.status", return_value=dict(ready=True, revision="stub")):
            self.assertEqual(fog.profile(self.root, dict(opts, source="cerra", lon=self.cells["lon"][0],
                                                        lat=self.cells["lat"][0]))["height"], 50)
        # A truncated month must be repaired even though the path still exists.
        bad = saved.parent/"core-2022-05.npz"
        untouched = saved.parent/"core-2022-06.npz"
        stamp = untouched.stat().st_mtime_ns
        bad.write_bytes(b"partial")
        self.assertFalse(jobs.published(self.folder, "stub"))
        with patch("fog_cerra.status", return_value=dict(ready=True, revision="stub")), \
                patch("fog_cerra.months", months), patch("fog_jobs.RESERVE", 0), \
                patch("fog_physics.compute", wraps=physics.compute) as compute:
            rebuild(lambda: None)
            self.assertEqual(compute.call_count, 1)
            self.assertEqual(untouched.stat().st_mtime_ns, stamp)
            self.assertTrue(jobs.published(self.folder, "stub")["contextReady"])
            # A size-preserving error is detected by the checksum on resume.
            raw, before = bad.read_bytes(), bad.stat()
            bad.write_bytes(b"x" + raw[1:])
            os.utime(bad, ns=(before.st_atime_ns, before.st_mtime_ns))
            rebuild(lambda: None)
            self.assertEqual(compute.call_count, 2)
            self.assertEqual(bad.read_bytes(), raw)
        (saved.parent/"ring-2022-05.npz").unlink()
        core = jobs.published(self.folder, "stub")
        self.assertTrue(core["ready"])
        self.assertFalse(core["contextReady"])
        self.assertEqual(self.pixel(asset.replace(info["revision"], core["revision"])), [100])
        saved.unlink()
        self.assertFalse(jobs.published(self.folder, "stub"))

    def test_invalid_identifier_and_disk_guard(self):
        with self.assertRaises(ValueError):
            jobs.scope(self.root, "../")
        with patch("fog_jobs.RESERVE", 10**22):
            self.assertTrue(jobs.plan(self.root, {})["estimate"]["blocked"])
