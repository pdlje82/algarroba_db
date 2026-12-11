import contextlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_manifest
from server import MapServer, TRANSPARENT


class ArchiveTests(unittest.TestCase):
    def manifest(self, frame):
        return {
            "title": "Test region", "start": "2017-01-01", "end": "2017-01-02", "bounds": [-3, 36, -2, 37],
            "boundary": {"type": "Polygon", "coordinates": []}, "base": "map", "coverage": [],
            "revision": "test-1",
            "layers": [{"id": "map", "frames": [{"asset": frame, "values": {"path": "values/test.tif"}}]}],
        }

    def test_interrupted_frame_keeps_published_archive_and_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("existing", {"asset": "existing"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("existing"))
            with ArchiveWriter(path) as stage:
                with self.assertRaises(RuntimeError):
                    with stage.write_asset("interrupted", {"asset": "interrupted"}):
                        raise RuntimeError("interruption")
            self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "existing")
            with ArchiveWriter(path, resume=True) as stage:
                self.assertIsNone(stage.asset("interrupted"))
                with stage.write_asset("new", {"asset": "new"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                stage.publish(self.manifest("new"))
            self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "new")

    def test_append_keeps_old_manifest_until_new_assets_are_published(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("existing", {"asset": "existing"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("existing"))
            with ArchiveWriter(path, append=True) as writer:
                with writer.write_asset("new", {"asset": "new"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "existing")
                self.assertFalse(path.with_suffix(".partial").exists())
                writer.publish(self.manifest("new"), verify=False)
                self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "new")

    def test_local_tile_and_authorized_value_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("data", {"asset": "data"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("data"))
            (root / "values").mkdir()
            (root / "values" / "test.tif").write_bytes(b"lossless archive fixture")
            with MapServer(0, root, root) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                endpoint = f"http://127.0.0.1:{server.server_port}/api/archives/"
                try:
                    with contextlib.closing(urlopen(endpoint.rstrip("/"), timeout=3)) as result:
                        self.assertEqual(json.load(result)["archives"][0]["title"], "Test region")
                    with contextlib.closing(urlopen(endpoint + "area/tiles/test-1/data/7/62/49", timeout=3)) as result:
                        self.assertEqual(result.read(), TRANSPARENT)
                    with contextlib.closing(urlopen(endpoint + "area/values/map/data", timeout=3)) as result:
                        self.assertEqual(result.read(), b"lossless archive fixture")
                    with self.assertRaises(HTTPError) as failure:
                        urlopen(endpoint + "area/values/map/other", timeout=3)
                    self.assertEqual(failure.exception.code, 404)
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
