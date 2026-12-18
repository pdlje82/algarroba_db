"""Exercise the regular viewer server without QGIS, Internet or a real map archive."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import CAMERA_FILE, OSM_SETTINGS, ArchiveWriter, preparation_lock, relocate_archive, write_record
from camera_positions import read_positions, store_position
from osm_settings import read_osm_settings
from server import MapServer
import terrain


class TerrainServerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.manifest = dict(title="Test", start="", end="", coverage=[], base="base", revision="test",
                             bounds=[-3, 36, -2, 37], boundary=dict(type="Polygon", coordinates=[]),
                             layers=[dict(id="base", frames=[])])
        with ArchiveWriter(self.root / "andarax.sqlite") as writer:
            writer.publish(self.manifest)
        _, self.folder = terrain.area(self.root)
        self.folder.mkdir(parents=True)
        self.server = self.enterContext(MapServer(0, self.root, self.root))
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def write_tiles(self, kind, value):
        with closing(sqlite3.connect(self.folder / (kind + ".sqlite"))) as db, db:
            db.execute("CREATE TABLE tiles(z,x,y,data)")
            db.execute("INSERT INTO tiles VALUES(7,62,49,?)", (value,))

    def publish(self, kind, value=b"tile"):
        self.write_tiles(kind, value)
        terrain.publish(self.folder, kind, dict(minZoom=7, maxZoom=7))
        return terrain.published(self.folder, kind)["tiles"][0].format(z=7, x=62, y=49)

    def test_named_camera_positions_persist_and_keep_order(self):
        endpoint = self.origin + terrain.ENDPOINT + "/cameras"
        with urlopen(endpoint) as result:
            data = json.load(result)
        self.assertEqual(data["positions"], [])
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        first = dict(name="Terque", center=[-2.59872345, 36.98213123], zoom=12.34, pitch=43.2, bearing=-48.1)
        second = dict(first, name="Gádor", pitch=0, bearing=0, focalLength=18)
        edited = dict(first, name="Andarax", zoom=20, pitch=75, focalLength=120)
        add = dict(action="save", previous=None, position=first)

        def post(**change):
            request = Request(endpoint, json.dumps(change).encode(), headers=headers)
            with urlopen(request, timeout=3) as result:
                response = json.load(result)
            self.assertEqual(response["token"], data["token"])
            return response["positions"]

        with self.assertRaises(HTTPError) as forbidden:
            urlopen(Request(endpoint, method="POST", headers=headers), timeout=3)
        self.assertEqual(forbidden.exception.code, 403)
        headers["X-Map-Import-Token"] = data["token"]
        with preparation_lock(self.root / CAMERA_FILE):
            with self.assertRaises(HTTPError) as busy:
                post(**add)
            self.assertEqual(busy.exception.code, 409)
        self.assertEqual(post(**add), [first])
        self.assertEqual(post(action="save", previous=None, position=second), [first, second])
        self.assertEqual(post(action="save", previous=first, position=edited), [edited, second])
        stale_view = dict(edited, focalLength=35)
        for stale in (dict(action="delete", previous=stale_view), dict(action="save", previous=first, position=first)):
            with self.assertRaises(HTTPError) as conflict:
                post(**stale)
            self.assertEqual(conflict.exception.code, 409)
        with urlopen(endpoint) as result:
            self.assertEqual(json.load(result)["positions"], [edited, second])
        self.assertEqual(post(action="delete", previous=edited), [second])
        self.assertEqual(post(action="delete", previous=second), [])
        self.assertEqual(read_positions(self.root), [])

    def test_camera_validation_and_relocation(self):
        view = dict(name="Terque", center=[-2.6, 37], zoom=7, pitch=0, bearing=180)
        change = dict(action="save", previous=None, position=view)
        store_position(self.root, change)
        for invalid in [dict(name="  "), dict(name=" new ITEM "), dict(name="  TERQUE "), dict(name="x"*81),
                        dict(zoom=6), dict(zoom=21), dict(bearing=181), dict(pitch=True), dict(pitch=76), dict(center=[0, 100]),
                        dict(center=[float("nan"), 37]), dict(extra=0)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                store_position(self.root, dict(change, position=dict(view, **invalid)))
        for lens in [17, 121, 24.5, True, "36", None]:
            with self.subTest(lens=lens), self.assertRaisesRegex(ValueError, "focal length"):
                store_position(self.root, dict(change, position=dict(view, name="Other", focalLength=lens)))
        with self.assertRaises(ValueError):
            store_position(self.root, dict(action="delete", previous=None))
        with tempfile.TemporaryDirectory() as folder, patch("archive.location_setting", return_value=Path(folder) / "location.txt"):
            moved = relocate_archive(self.root, Path(folder) / "maps")
            self.assertEqual(read_positions(moved), [view])
            self.assertEqual(read_positions(self.root), [view])

    def test_osm_preferences_persist_and_relocate(self):
        endpoint = self.origin + terrain.ENDPOINT + "/osm-settings"
        with urlopen(endpoint) as result:
            data = json.load(result)
        self.assertIsNone(data["settings"])
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        settings = dict(enabled=True, places=False, water=True, settlements=True, roads=False,
                        streets=True, paths=False, opacity=48)

        def post(body):
            request = Request(endpoint, json.dumps(body).encode(), headers=headers)
            with urlopen(request, timeout=3) as result:
                self.assertEqual(json.load(result), dict(settings=body, token=data["token"]))

        with self.assertRaises(HTTPError) as forbidden:
            urlopen(Request(endpoint, method="POST", headers=headers), timeout=3)
        self.assertEqual(forbidden.exception.code, 403)
        headers["X-Map-Import-Token"] = data["token"]
        with preparation_lock(self.root / OSM_SETTINGS):
            with self.assertRaises(HTTPError) as busy:
                post(settings)
            self.assertEqual(busy.exception.code, 409)
        post(settings)
        with urlopen(endpoint) as result:
            self.assertEqual(json.load(result)["settings"], settings)
        for invalid in [None, {}, dict(settings, extra=True), dict(settings, places=1), dict(settings, roads="yes"),
                        dict(settings, opacity=101), dict(settings, opacity=-1), dict(settings, opacity=True),
                        dict(settings, opacity=4.5)]:
            with self.subTest(invalid=invalid), self.assertRaises(HTTPError) as bad:
                post(invalid)
            self.assertEqual(bad.exception.code, 400)
        self.assertEqual(read_osm_settings(self.root), settings)
        disabled = dict(settings, enabled=False, opacity=0)
        post(disabled)
        with tempfile.TemporaryDirectory() as folder, patch("archive.location_setting", return_value=Path(folder) / "location.txt"):
            moved = relocate_archive(self.root, Path(folder) / "maps")
            self.assertEqual(read_osm_settings(moved), disabled)
            self.assertEqual(read_osm_settings(self.root), disabled)

    def test_revision_routes_and_missing_data(self):
        self.assertEqual(terrain.terrain_status(self.root)["state"], "idle")
        first = self.publish("dem")
        second = self.publish("dem", b"new")
        osm = self.publish("osm")
        self.assertNotEqual(first, second)
        with urlopen(self.origin + first) as result:
            self.assertEqual(result.read(), b"tile")
            self.assertIn("immutable", result.headers["Cache-Control"])
        with urlopen(self.origin + second) as result:
            self.assertEqual(result.read(), b"new")
        with urlopen(self.origin + osm) as result:
            self.assertIn("vector-tile", result.headers["Content-Type"])
        with urlopen(self.origin + osm[:-1] + "8") as result:
            self.assertEqual(result.status, 204)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.origin + first[:-1] + "8")
        self.assertEqual(error.exception.code, 503)

    def test_pause_is_authenticated_and_interruption_is_resumable(self):
        progress = self.folder / "progress.json"
        write_record(progress, dict(state="running", stage="Building", done=3, total=9))
        request = Request(self.origin + terrain.ENDPOINT + "/pause", method="POST")
        with preparation_lock(self.folder / "worker"):
            with self.assertRaises(HTTPError) as forbidden:
                urlopen(request)
            self.assertEqual(forbidden.exception.code, 403)
            self.assertFalse((self.folder / "pause").exists())
            request.add_header("Origin", self.origin)
            request.add_header("X-Map-Import-Token", self.server.import_token)
            with urlopen(request) as result:
                self.assertEqual(result.status, 200)
            self.assertEqual(terrain.terrain_status(self.root)["state"], "pausing")
            with self.assertRaises(terrain.PreparationBusy):
                terrain.control(self.root, "resume")
        self.assertEqual(terrain.terrain_status(self.root)["state"], "paused")

    def test_upgrade_context_only_archive_once_without_refreshing_or_rebuilding_dem(self):
        self.publish("dem")
        old_url = self.publish("osm")
        dem = terrain.published(self.folder, "dem")

        def rebuild(root, folder, boundary, report, *, refresh):
            self.assertFalse(refresh)
            self.write_tiles("osm", b"new")
            return dict(minZoom=7, maxZoom=7, studyOverlay=True)

        with patch.dict("sys.modules", {"terrain_osm": unittest.mock.Mock()}) as modules:
            builder = modules["terrain_osm"].build_osm
            builder.side_effect = rebuild
            if terrain.os.name == "nt":
                with patch.object(terrain.subprocess, "Popen") as process:
                    self.assertEqual(terrain.control(self.root, "start")["state"], "running")
                    process.assert_called_once()
                    self.assertEqual(process.call_args.args[0][-2:], ["OpenMapViewer.cmd", "terrain-3d"])
            terrain.run_preparation(self.root)
            terrain.run_preparation(self.root)
            builder.assert_called_once()
        job = terrain.control(self.root, "start")
        self.assertEqual(job["state"], "ready")
        self.assertTrue(job["osm"]["studyOverlay"])
        self.assertEqual(job["dem"], dem)
        with urlopen(self.origin + old_url) as result:
            self.assertEqual(result.read(), b"tile")
        with urlopen(self.origin + job["osm"]["tiles"][0].format(z=7, x=62, y=49)) as result:
            self.assertEqual(result.read(), b"new")

    def test_refresh_failure_preserves_both_published_maps(self):
        self.publish("dem")
        saved = self.publish("osm")
        with patch.dict("sys.modules", {"terrain_osm": unittest.mock.Mock()}) as modules:
            modules["terrain_osm"].build_osm.side_effect = ValueError("provider offline")
            with self.assertRaisesRegex(ValueError, "provider offline"):
                terrain.run_preparation(self.root, refresh=True)
        job = terrain.terrain_status(self.root)
        self.assertEqual(job["state"], "failed")
        self.assertTrue(job["dem"])
        self.assertEqual(job["osm"]["tiles"][0].format(z=7, x=62, y=49), saved)
        self.assertTrue(job["refresh"])
