"""Exercise the regular viewer server without QGIS, Internet or a real map archive."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from archive import ArchiveWriter, preparation_lock, write_record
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

    def publish(self, kind, value=b"tile"):
        with closing(sqlite3.connect(self.folder / (kind + ".sqlite"))) as db, db:
            db.execute("CREATE TABLE tiles(z,x,y,data)")
            db.execute("INSERT INTO tiles VALUES(7,62,49,?)", (value,))
        terrain.publish(self.folder, kind, dict(minZoom=7, maxZoom=7))
        return terrain.published(self.folder, kind)["tiles"][0].format(z=7, x=62, y=49)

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
