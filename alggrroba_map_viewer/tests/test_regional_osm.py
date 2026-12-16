"""Verify municipal MVT boundaries and publication without a large source download."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import preparation_lock, read_record, write_record
import eco_api
import eco_worker
import regional_jobs as jobs
import regional_osm
import terrain
from test_terrain_osm import DATA

try:
    import terrain_osm as osm
    from shapely.geometry import LineString, Point, box, mapping
except ImportError:
    osm = None


@unittest.skipIf(osm is None, "Run regional tile tests with QGIS Python.")
class RegionalOsmTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.areas = {"34010404013": box(-2.65, 36.95, -2.61, 37),
                      "34010404088": box(-2.61, 36.95, -2.57, 37)}

    def test_crossing_features_and_border_ties(self):
        road = LineString([(-2.64, 36.97), (-2.58, 36.97)])
        along = LineString([(-2.61, 36.96), (-2.61, 36.99)])
        records = [("study-roads", road, "", 0), ("study-places", Point(-2.61, 36.97), "Town", 1),
                   ("study-water", along, "", 0), ("places", Point(-2.66, 36.97), "Context", 1)]
        rows = list(osm._municipal_features(records, self.areas))
        roads = [row for row in rows if row[0] == "study-roads"]
        self.assertEqual(len(roads), 2)
        self.assertAlmostEqual(sum(row[1].length for row in roads), road.length)
        self.assertEqual([code for group, *_, code in rows if group == "study-water"], ["34010404013"])
        self.assertEqual([code for group, *_, code in rows if group == "study-places"], ["34010404013"])
        self.assertEqual(rows[-1][-1], None)
        for group, geom, _, _, code in rows:
            if code:
                self.assertTrue(self.areas[code].covers(geom))

    def test_municipal_archive_is_distinct_reusable_and_atomic(self):
        folder = self.root / "regional"
        folder.mkdir()
        data = [{"properties": {"id": code, "proposed": True}, "geometry": mapping(area)}
                for code, area in self.areas.items()]
        data.append({"properties": {"id": "ignored", "proposed": False}, "geometry": mapping(box(-3,36,-2,37))})
        write_record(folder / "municipalities.geojson", {"features": data})
        local = self.root / "fixture.osm"
        local.write_text(DATA, encoding="utf-8")
        report = lambda **kwargs: None
        with patch.object(osm, "_download", return_value=local) as extract:
            meta = regional_osm.build(self.root, report)
            self.assertTrue(meta["regional"] and meta["municipal"])
            self.assertEqual(meta["ids"], sorted(self.areas))
            self.assertEqual(meta["marginMetres"], 20_000)
            self.assertEqual(regional_osm.build(self.root, report), meta)
            extract.assert_called_once()
            self.assertEqual(regional_osm.build(self.root, report, refresh=True), meta)
            self.assertTrue(extract.call_args.args[-1])
            target = regional_osm.current(self.root)
            self.assertNotEqual(target, terrain.directory(self.root, target.name))
            with closing(sqlite3.connect(target / ("osm-" + meta["revision"] + ".sqlite"))) as db:
                tiles = list(db.execute("SELECT z,x,y,data FROM tiles"))
            self.assertEqual(len(tiles), meta["tileCount"])
            z, x, y, blob = tiles[0]
            url = meta["tiles"][0].format(z=z, x=x, y=y)
            self.assertEqual(terrain.terrain_tile(self.root, terrain.TILE_PATH.fullmatch(url))[0], blob)
            with patch.object(terrain, "area", return_value=({}, self.root)):
                self.assertEqual(terrain.terrain_status(self.root)["osm"], meta)
            for name in [b"nationalcode", b"Inside", *[n.encode() for n in self.areas]]:
                self.assertTrue(any(name in row[-1] for row in tiles))
            extract.return_value = self.root / "updated.osm"
            with patch.object(osm, "_encode", side_effect=ValueError("incomplete")):
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    regional_osm.build(self.root, report, refresh=True)
            self.assertEqual(terrain.published(target,"osm"), meta)

    def test_overlay_refresh_preserves_the_active_monthly_import_and_previous_tiles(self):
        source = self.root / "regional" / "municipalities.geojson"
        source.parent.mkdir()
        write_record(source, {"features": [{"properties": {"id": code, "proposed": True},
                                            "geometry": mapping(area)} for code, area in self.areas.items()]})
        local = self.root / "fixture.osm"
        local.write_text(DATA, encoding="utf-8")
        request = {"jobs": ["regionalOsm"]}
        self.assertIn("blocked", eco_api.preview(self.root, request))
        with self.assertRaises(ValueError):
            eco_api.selection(self.root, {**request, "url": "https://example.com"})
        with self.assertRaises(ValueError):
            eco_api.selection(self.root, {"jobs": ["regionalOsm", "trees"]})
        state = dict(job="monthly", state="running", batchProgress={"ready": 595, "total": 1344})
        write_record(self.root / jobs.STATUS, state)
        with preparation_lock(self.root / jobs.LOCK), patch.object(osm, "_download", return_value=local) as get, \
                patch("regional_jobs.shutil.disk_usage") as space:
            space.return_value.free = jobs.RESERVE + 5_000_000_000
            previous = regional_osm.build(self.root, lambda **kwargs: None)
            self.assertEqual(jobs.status(self.root)["osmRefresh"]["state"], "idle")
            self.assertNotIn("blocked", eco_api.preview(self.root, request))
            with preparation_lock(regional_osm.current(self.root) / "osm-worker"):
                self.assertIn("blocked", eco_api.preview(self.root, request))
            self.assertIn("up to date", eco_worker.prepare(self.root, request)["stage"])
            updated = self.root / "next.osm"
            updated.write_text(DATA, encoding="utf-8")
            def newer(root, report, refresh):
                self.assertTrue(refresh)
                self.assertEqual(jobs.status(root)["osmRefresh"]["state"], "running")
                self.assertEqual(terrain.published(regional_osm.current(root), "osm"), previous)
                return updated
            get.side_effect = newer
            self.assertEqual(eco_worker.prepare(self.root, request)["state"], "complete")
            status = jobs.status(self.root)
            self.assertEqual(status["osmRefresh"]["stage"], "OpenStreetMap updated")
            self.assertEqual(status["batchProgress"], state["batchProgress"])
            self.assertEqual(read_record(self.root / jobs.STATUS), state)
            self.assertEqual(terrain.published(regional_osm.current(self.root), "osm")["extract"], updated.name)
            space.return_value.free = jobs.RESERVE
            with self.assertRaisesRegex(ValueError, "less than 50 GB"):
                eco_worker.prepare(self.root, request)

    def test_invalid_key_does_not_change_fallback(self):
        (self.root / regional_osm.INDEX.parent).mkdir(parents=True)
        write_record(self.root / regional_osm.INDEX, {"key": "../elsewhere"})
        self.assertIsNone(regional_osm.current(self.root))
