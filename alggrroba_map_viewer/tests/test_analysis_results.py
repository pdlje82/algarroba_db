"""Inventory tests use synthetic study identities. No archive or weather access."""
import json
from pathlib import Path
import tempfile
import unittest

from analysis_results import catalogue
import lidar_local
import fog_local


class SavedResults(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def publish(self, kind, key, created, region="a"):
        terrain = kind == "terrain"
        path = self.root / (lidar_local.BASE if terrain else fog_local.BASE) / (key * 24)
        path.mkdir(parents=True)
        record = dict(key=path.name, created=created, name="Test polygon", region=region, cells=6,
                      metres=.5 if terrain else 5)
        if terrain:
            record.update(model=lidar_local.MODEL, width=3, height=2, left=10, top=5,
                          range=[1, 5], covered=3, missing=["absent"], hits=[{"score":90}])
            for band in ("flags", "area", "relief", "shade", "height", "depth", "curvature", "slope", "flow"):
                (path / (band + ".tif")).write_bytes(b"test")
        else:
            series = {k:dict(coverage=97, valid=[1,2]) for k in ("all","orographic","advection","radiation")}
            record.update(terrain=dict(epsg=25830,bounds=[0,0,15,10],width=3,height=2),
                          series=series, first="2021-01-01T00",last="2021-01-01T01",hours=2)
            for name in series:
                (path/(name+".png")).write_bytes(b"test")
        (path/"report.json").write_text(json.dumps(record), encoding="utf-8")
        if not terrain:
            sizes = {file.name:file.stat().st_size for file in path.iterdir()}
            (path/"summary.json").write_text(json.dumps(dict(key=path.name,sizes=sizes)), encoding="utf-8")
        return path

    def test_inventory_keeps_both_editions_and_partial_terrain(self):
        self.publish("fog", "a", "2024")
        self.publish("fog", "b", "2025")
        self.publish("terrain", "c", "2026")
        self.publish("terrain", "d", "2023", "b")
        result = catalogue(self.root)
        self.assertEqual(result["skipped"],0)
        terrain, last, first, other = result["runs"]
        self.assertEqual([last["created"],first["created"]],["2025","2024"])
        self.assertEqual(terrain["bounds"],[10,4,11.5,5])
        self.assertEqual(terrain["covered"],3)
        self.assertEqual(terrain["missing"],1)
        self.assertNotEqual(other["region"],terrain["region"])
        self.assertNotIn("hits",terrain)
        self.assertNotIn("series",last)
        self.assertEqual(last["coverage"]["all"],97)

    def test_incomplete_or_corrupt_runs_do_not_hide_good_results(self):
        self.assertEqual(catalogue(self.root),{"runs":[],"skipped":0})
        good = self.publish("terrain", "d", "2024")
        bad = self.publish("terrain", "a", "2025")
        missing = self.publish("fog", "c", "2026")
        draft = self.publish("fog", "b", "2027")
        (draft/"summary.json").unlink()
        (bad/"report.json").write_text("{", encoding="utf-8")
        (missing/"all.png").write_bytes(b"")
        result = catalogue(self.root)
        self.assertEqual(result["skipped"],2)
        self.assertEqual([row["key"] for row in result["runs"]],[good.name])
        (good/"flags.tif").unlink()
        self.assertFalse(catalogue(self.root)["runs"])
