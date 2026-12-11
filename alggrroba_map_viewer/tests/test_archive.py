import contextlib
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_manifest
from satellite_import import AL20_HOLD, import_status, run_import, start_import, window_counts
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

    def test_import_counts_cloudy_windows_and_keeps_captures_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "al20.sqlite"
            manifest = self.manifest("data")
            manifest["layers"].extend({"id": key, "coverage": [["2017-01-01", "2017-01-02"]],
                                       "frames": [{"asset": "data", "captured": "2017-01-02"}]}
                                      for key in ("rgb", "ndvi", "ndmi"))
            manifest["sourceIssues"] = [{"from": "2017-01-06", "through": "2017-01-09"}]
            with ArchiveWriter(path) as writer:
                with writer.write_asset("data", {"asset": "data"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.checkpoint("sentinel-2", "2017-01-03/2017-01-05/ndmi-ndvi-rgb", {"frames": {}})
                writer.checkpoint("sentinel-2", "2017-01-06/2017-01-09/ndvi", {"frames": {}})
                writer.publish(manifest)
            self.assertEqual(window_counts(path, read_manifest(path), date(2017, 1, 9)), {
                "totalWindows": 3, "checkedWindows": 2, "publishedWindows": 1,
                "failedWindows": 1, "captures": 1, "latestCapture": "2017-01-02",
            })
            self.assertEqual(window_counts(path, read_manifest(path), date(2017, 1, 9), ("ndvi",))["checkedWindows"], 3)

    def test_import_requires_the_local_viewer_and_calls_the_fixed_start_action(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with MapServer(0, root, root) as server, patch("server.start_import", return_value={"state": "starting"}) as start:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                origin = f"http://127.0.0.1:{server.server_port}"
                endpoint = origin + "/api/import/al20"
                try:
                    with urlopen(endpoint, timeout=3) as response:
                        payload = json.load(response)
                    self.assertEqual(payload["state"], "idle")
                    for headers in ({"Origin": origin},
                                    {"Origin": "https://example.test", "X-Map-Import-Token": payload["token"]}):
                        with self.assertRaises(HTTPError) as forbidden:
                            urlopen(Request(endpoint, method="POST", headers=headers), timeout=3)
                        self.assertEqual(forbidden.exception.code, 403)
                    start.assert_not_called()
                    headers = {"Origin": origin, "X-Map-Import-Token": payload["token"]}
                    with urlopen(Request(endpoint, method="POST", headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["state"], "starting")
                    start.assert_called_once_with(root)
                    start.reset_mock()
                    selection = {"products": ["ndvi", "al20-ams-series-b"]}
                    headers["Content-Type"] = "application/json"
                    payload = json.dumps(selection).encode()
                    with urlopen(Request(endpoint + "/selection", data=payload, headers=headers), timeout=3) as response:
                        self.assertEqual(set(json.load(response)["preferredProducts"]), set(selection["products"]))
                    start.assert_not_called()
                    with urlopen(Request(endpoint, data=payload, headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["state"], "starting")
                    start.assert_called_once_with(root, ("al20-ams-series-b", "ndvi"))
                    with self.assertRaises(HTTPError) as rejected:
                        urlopen(Request(endpoint, data=b'{"products":["invalid"]}', headers=headers), timeout=3)
                    self.assertEqual(rejected.exception.code, 400)
                finally:
                    server.shutdown()
                    thread.join()

    def test_import_reports_recent_log_and_falls_back_when_transfer_sample_is_stale(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.job_is_running", return_value=True):
            root = Path(directory)
            (root / "al20-satellite-job.json").write_text(json.dumps({
                "through": "2017-01-05", "log": "import.log", "transfer": "import.transfer.json",
            }), encoding="utf-8")
            (root / "import.log").write_text("[10:20:30] 2017-01-03 to 2017-01-05: 2017-01-04 · 75% clear\n"
                                             "[10:20:31] Range transfer failed. Retrying.\n", encoding="utf-8")
            transfer = root / "import.transfer.json"
            sample = {"label": "Reading 10 m satellite bands", "bandsRead": 2, "bandsTotal": 12,
                      "bytesReceived": 4096, "bytesPerSecond": 1024, "updatedAt": time.time()}
            transfer.write_text(json.dumps(sample), encoding="utf-8")
            status = import_status(root)
            self.assertEqual(status["activity"]["label"], sample["label"])
            self.assertEqual(status["transfer"]["bytesPerSecond"], 1024)
            self.assertEqual(status["recentLog"][-1], {"time": "10:20:31", "text": "Range transfer failed. Retrying.", "issue": True})
            transfer.write_text(json.dumps({**sample, "updatedAt": 0}), encoding="utf-8")
            status = import_status(root)
            self.assertIsNone(status["transfer"])
            self.assertEqual(status["activity"]["capture"], "2017-01-04")

    def test_boundary_review_keeps_the_al20_import_paused(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.Popen") as launch:
            root = Path(directory)
            (root / AL20_HOLD).touch()
            self.assertEqual(import_status(root)["state"], "review")
            self.assertEqual(start_import(root)["state"], "review")
            launch.assert_not_called()

    def test_worker_requests_only_selected_products(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.run") as command:
            root = Path(directory)
            (root / "al20.sqlite").touch()
            self.assertEqual(run_import(root, "test", date(2017, 1, 5), ("ndvi", "al20-ams-series-b")), 0)
            command.assert_called_once()
            args = command.call_args.args[0]
            self.assertEqual(args[args.index("--satellite-layer") + 1], "ndvi")
            self.assertEqual(args[args.index("--aerial-layer") + 1], "al20-ams-series-b")
            self.assertEqual(args.count("--satellite-layer"), 1)
            self.assertNotIn("--aerial", args)
            self.assertNotIn("--terrain", args)


if __name__ == "__main__":
    unittest.main()
