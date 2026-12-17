"""Synthetic CERRA history for the hourly fog charts. No user archive or network."""
from calendar import monthrange
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

try:
    from shapely import contains_xy
except ImportError:
    contains_xy = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fog
import fog_history
import fog_jobs
import fog_timeline as timeline
from archive import checksum, read_record, write_record
from map_notes import MAP_NOTES


def stamp(path):
    stat = path.stat()
    return dict(sha256=checksum(path), bytes=stat.st_size, mtime=stat.st_mtime_ns)


def polygon(key, x0, y0, x1, y1):
    ring = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
    return dict(id=key, geometry=dict(type="Polygon", coordinates=[ring]))


class Timeline(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(timeline, "archive_status", return_value=({"revision": "stub"}, [], {})))
        self.addCleanup(timeline._month.cache_clear)
        self.addCleanup(timeline.terrain.cache_clear)
        write_record(self.root/MAP_NOTES, dict(features=[
            polygon("west", -2.61, 36.99, -2.55, 37.01),
            polygon("tiny", -2.57997, 37., -2.57994, 37.00001)]))
        self.point = dict(lon=-2.58, lat=37.)

    def publish(self, region="", months=1, n=4):
        folder = self.root/fog_jobs.BASE/fog_jobs.scope(self.root, region)[0]
        key = fog_jobs._cache_key(folder, "stub")
        cache = folder/key
        cache.mkdir(parents=True)
        lon, lat = np.arange(n+1)*.02-2.60, np.full(n+1, 37.)
        inside = np.ones(n+1, bool)
        inside[2] = False  # Interleaved context row, absent from core flags
        world = (256 << 13) if region else fog.WORLD
        x = ((lon+180)*world/360).astype(int)
        y = ((1-np.arcsinh(np.tan(np.deg2rad(lat)))/np.pi)*world/2).astype(int)
        cells = dict(lon=lon, lat=lat, x=x, y=y, inside=inside)
        if region:
            lookup = np.full((1, x.max()-x.min()+1), -1)
            lookup[0, x-x.min()] = np.arange(n+1)
            cells.update(x0=x.min(), y0=y.min(), lookup=lookup)
        fog_jobs.save(folder/"terrain.npz", cells)
        files = {}
        for m in range(1, months+1):
            days = monthrange(2021, m)[1]
            flags = np.full((n, days*24), 56, "u2")  # All usable, no mechanism triggered
            flags[0] = 9    # Positive radiation, no evidence for other tests
            flags[1] = 8    # Negative radiation, unknown union
            if n > 2:
                flags[-1] = 36  # Positive orographic
            if m == 1:
                flags[:, 1] = 0  # Completely missing hour
            path = cache/f"core-2021-{m:02}.npz"
            fog_jobs.save(path, fog_history.partition(dict(flags=flags)))
            files[path.name] = stamp(path)
        write_record(cache/"files.json", files)
        write_record(folder/"history.json", dict(cache=key, source="stub", partial=True, months=months,
                     first="2021-01-01", last=f"2021-{months:02}-{days}", ready=True, contextReady=False))
        return cache

    def analyze(self, day="2021-01-01", **kwargs):
        opts = dict(first=day, last=day, type="all", site={"all": True})
        opts.update(kwargs)
        return timeline.analyze(self.root, opts)

    def test_denominators_include_positive_partial_evidence_and_exclude_missing(self):
        self.publish()
        data = self.analyze()
        json.dumps(data, allow_nan=False)
        self.assertEqual((data["cells"], data["resolution"]), (4, 490))
        self.assertEqual(data["valid"][:3], [3, 0, 3])
        self.assertEqual(data["hits"][:3], [2, 0, 2])
        self.assertEqual(data["utc"], list(range(23)))
        self.assertEqual(data["local"], list(range(1, 24)))
        radiation = self.analyze(type="radiation")
        self.assertEqual(radiation["valid"][:3], [3, 0, 3])
        self.assertEqual(radiation["hits"][:3], [1, 0, 1])
        east = self.analyze(site=dict(lon=-2.52, lat=37.), type="orographic")
        self.assertEqual(east["cells"], 1)
        self.assertEqual(east["hits"][:3], [1, 0, 1])
        with self.assertRaisesRegex(ValueError, "outside"):
            self.analyze(site=dict(lon=-2.56, lat=37.))

    def test_madrid_clock_changes_and_cross_month(self):
        self.publish(months=10)
        for day, size, twos in (("2021-03-28", 23, 0), ("2021-10-31", 25, 2)):
            data = self.analyze(day)
            self.assertEqual(len(set(data["utc"])), size)
            self.assertEqual(sum(hr % 24 == 2 for hr in data["local"]), twos)
        feb = self.analyze("2021-02-01")
        self.assertEqual(feb["utc"], list(range(743, 767)))
        self.assertEqual(len(feb["hits"]), 24)

    def test_point_uses_displayed_grid_or_falls_back_to_core_overview(self):
        self.publish(months=2)
        self.publish("west", n=2)
        self.assertEqual(self.analyze(region="west")["resolution"], 490)
        data = self.analyze(region="west", site=self.point)
        self.assertEqual((data["resolution"], data["cells"]), (30, 1))
        east = self.analyze(region="west", site=dict(lon=-2.52, lat=37.))
        self.assertEqual(east["resolution"], 490)
        self.assertIn("overview", east["note"])
        self.assertEqual(self.analyze(site={"roiId": "west"})["cells"], 2)
        span = self.analyze(region="west", site=self.point, last="2021-02-01")
        self.assertEqual(span["resolution"], 490)
        self.assertIn("incomplete", span["note"])

    @unittest.skipIf(contains_xy is None, "Run with QGIS for polygon sampling.")
    def test_polygon_uses_matching_publication_or_centres_and_labels_small_sample(self):
        self.publish(months=2)
        self.publish("west", n=2)
        roi = dict(roiId="west")
        self.assertEqual(self.analyze(site=roi)["resolution"], 30)
        whole = self.analyze(site=roi, last="2021-02-01")
        self.assertEqual((whole["resolution"], whole["cells"]), (490, 2))
        self.assertIn("full period", whole["note"])
        small = self.analyze(site=dict(roiId="tiny"), region="west", type="radiation")
        self.assertEqual((small["resolution"], small["cells"]), (490, 1))
        self.assertIn("interior point", small["note"])
        self.assertEqual(small["hits"][0], 0)
        self.assertEqual(small["valid"][0], 1)

    def test_blocks_and_file_identity_invalidate_cached_counts(self):
        cache = self.publish(n=514)
        data = self.analyze()
        self.assertEqual((data["valid"][0], data["hits"][0]), (513, 2))
        old = timeline._month.cache_info().hits
        self.analyze("2021-01-02")
        self.assertGreater(timeline._month.cache_info().hits, old)
        path = cache/"core-2021-01.npz"
        fog_jobs.save(path, fog_history.partition(dict(flags=np.zeros((514, 744), "u2"))))
        with self.assertRaises(ValueError):
            self.analyze()
        files = read_record(cache/"files.json")
        files[path.name] = stamp(path)
        write_record(cache/"files.json", files)
        self.assertEqual(self.analyze()["valid"][0], 0)

    def test_reject_unsupported_request_and_unpublished_dates(self):
        self.publish()
        for args in (dict(type="bogus"), dict(first="2020-12-31"), dict(site=dict(lon=1)),
                     dict(site={"all": True, **self.point}), dict(region="../bad")):
            with self.assertRaises(ValueError):
                self.analyze(**args)
        with self.assertRaisesRegex(ValueError, "through 2021-01-31"):
            self.analyze(last="2021-02-02")
