"""Offline contract, publication and clipping tests for the site photo overlay."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import read_manifest, readonly, write_record
from map_notes import store_note
import site_aerial as photos

try:
    from osgeo import gdal
    from PIL import Image
except ImportError:
    gdal = None


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store_note(self.root, dict(action="add", id="p", name="Probe", geometry={
            "type": "Point", "coordinates": [-2.7, 36.9]}))
        store_note(self.root, dict(action="add", id="r", name="Region", geometry={
            "type": "Polygon", "coordinates": [[[-2.701, 36.899], [-2.699, 36.899],
                                                [-2.7, 36.901], [-2.701, 36.899]]]}))

    def status(self):
        return photos.request(self.root, "site-aerial-status", {})

    def plan(self, **args):
        return photos.request(self.root, "site-aerial-plan", dict(
            {"id": "p", "period": "1956", "radius": 250}, **args))["plan"]

    def task(self, **args):
        return dict({"id": "p", "period": "1956", "radius": 250, "asset": self.plan(**args)["asset"]}, **args)

    def test_preview_is_offline_and_bounded(self):
        plan = self.plan()
        self.assertAlmostEqual(plan["areaKm2"], .19635, places=4)
        self.assertIsNone(plan["blocked"])
        self.assertNotEqual(self.plan(period="current")["asset"], plan["asset"])
        self.assertNotEqual(self.plan(radius=1000)["asset"], plan["asset"])
        self.assertEqual(self.plan(id="r")["asset"], self.plan(id="r", radius=1000)["asset"])
        self.assertFalse((self.root / photos.FOLDER).exists())
        for invalid in [dict(id="missing"), dict(period="both"), dict(radius=-1), dict(radius=True)]:
            with self.assertRaises(ValueError):
                self.plan(**invalid)
        store_note(self.root, dict(action="edit", id="r", geometry={
            "type": "Polygon", "coordinates": [[[-3, 37], [-2, 37], [-3, 36], [-3, 37]]]}))
        self.assertIn("25 km", self.plan(id="r")["blocked"])
        with self.assertRaisesRegex(ValueError, "smaller site"):
            photos.request(self.root, "site-aerial-start", self.task(id="r"))
        with self.assertRaises(ValueError):
            photos.tile(self.root, "site-aerial-../../sample", 10, 0, 0)

    def test_no_stale_download_after_geometry_edit(self):
        old = self.task()
        store_note(self.root, dict(action="edit", id="p", geometry={"type": "Point", "coordinates": [-2.9, 37]}))
        with self.assertRaisesRegex(ValueError, "site changed"):
            photos.request(self.root, "site-aerial-start", old)

    def test_failed_or_interrupted_jobs_do_not_leave_a_running_download(self):
        folder = self.root / photos.FOLDER
        folder.mkdir(parents=True)
        write_record(folder / "job.json", {"state": "running"})
        self.assertEqual(self.status()["job"]["state"], "failed")
        release = threading.Event()

        def run(root, mode, task):
            release.wait(5)
            raise ValueError("No IGN coverage")

        with patch("eco_api.worker", side_effect=run):
            try:
                result = photos.request(self.root, "site-aerial-start", self.task())
                self.assertEqual(result["job"]["state"], "running")
                with self.assertRaisesRegex(ValueError, "already"):
                    photos.request(self.root, "site-aerial-start", self.task())
            finally:
                release.set()
            for _ in range(100):
                job = self.status()["job"]
                if job["state"] == "failed":
                    break
                time.sleep(.02)
            self.assertEqual(job["error"], "No IGN coverage")
            self.assertFalse(self.status()["maps"])


@unittest.skipUnless(gdal, "Run with QGIS Python.")
class PhotoWorkerTests(unittest.TestCase):
    setUp = SiteTests.setUp
    plan = SiteTests.plan
    task = SiteTests.task
    status = SiteTests.status

    def photograph(self, url, params, *, opacity=255):
        self.assertLessEqual(max(params["WIDTH"], params["HEIGHT"]), 1200)
        data = BytesIO()
        Image.new("RGBA", (params["WIDTH"], params["HEIGHT"]), (126, 84, 36, opacity)).save(data, "PNG")
        return data.getvalue()

    def source(self, asset):
        folder = self.root / photos.FOLDER
        spec = read_manifest(folder / (asset + ".sqlite"))["layers"][0]["frames"][0]
        with gdal.Open(str(folder / spec["values"]["path"])) as dataset:
            alpha = dataset.GetRasterBand(4).ReadAsArray()
        return spec, alpha

    def test_viewer_routes_publish_and_serve_a_selected_site(self):
        from server import open_server
        # A regular archive enables the viewer's tile route.
        (self.root / "andarax.sqlite").touch()
        with open_server(0, self.root, self.root, open_browser=False) as server:
            origin = f"http://127.0.0.1:{server.server_port}"
            def post(action, body):
                request = Request(origin + "/api/eco/site-aerial-" + action, data=json.dumps(body).encode(),
                                  headers={"Content-Type": "application/json", "Origin": origin,
                                           "X-Map-Import-Token": server.import_token})
                with urlopen(request, timeout=10) as response:
                    return json.load(response)

            def worker(root, mode, task):
                self.assertEqual(mode, "site-aerial-build")
                return photos.build(root, task)

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = dict(id="r", period="1956")
                plan = post("plan", body)["plan"]
                self.assertFalse(plan["ready"])
                with patch("regional_base_raster.fetch", side_effect=self.photograph), \
                        patch("eco_api.worker", side_effect=worker), patch("regional_jobs.space", return_value={"blocked": None}):
                    state = post("start", dict(body, asset=plan["asset"]))
                    for _ in range(250):
                        if state["job"]["state"] != "running":
                            break
                        time.sleep(.02)
                        state = post("status", {})
                self.assertEqual(state["job"]["state"], "complete", state["job"])
                asset = state["maps"][0]["asset"]
                self.assertEqual(asset, plan["asset"])
                with closing(readonly(self.root / photos.FOLDER / (asset + ".sqlite"))) as db:
                    z, x, y = db.execute("SELECT z,x,y FROM tiles ORDER BY z DESC LIMIT 1").fetchone()
                with urlopen(f"{origin}/api/archives/andarax/tiles/test/{asset}/{z}/{x}/{y}", timeout=5) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/png")
                    self.assertEqual(response.read(), photos.tile(self.root, asset, z, x, y))
                self.assertTrue(post("plan", body)["plan"]["ready"])
            finally:
                server.shutdown()
                thread.join(3)

    @patch("regional_jobs.space", return_value={"blocked": None})
    def test_probe_region_reuse_clipping_publication_and_reopen(self, space):
        with patch("regional_base_raster.fetch", side_effect=self.photograph) as fetch:
            first = photos.build(self.root, self.task())["asset"]
            self.assertEqual(fetch.call_args.args[1]["LAYERS"], "AMS_1956-1957")
            self.assertEqual(fetch.call_count, 1)
            item = self.status()["maps"][0]
            self.assertEqual((item["id"], item["coverage"], item["radius"]), ("p", 100, 250))
            self.assertTrue(self.plan()["ready"])
            self.assertEqual(self.plan()["bytes"], 0)
            spec, alpha = self.source(first)
            self.assertEqual(alpha[0, 0], 0)
            self.assertEqual(alpha[250, 250], 255)
            self.assertEqual(spec["values"]["transform"][1], 1)
            with closing(readonly(self.root / photos.FOLDER / (first + ".sqlite"))) as db:
                coords = db.execute("SELECT z,x,y FROM tiles ORDER BY z DESC LIMIT 1").fetchone()
            tile = photos.tile(self.root, first, *coords)
            with Image.open(BytesIO(tile)) as image:
                self.assertEqual((image.format, image.size), ("PNG", (256, 256)))
                self.assertTrue(image.getchannel("A").getbbox())
            self.assertIsNone(photos.tile(self.root, first, 10, 0, 0))
            photos.build(self.root, self.task())
            second = photos.build(self.root, self.task(id="r"))["asset"]
            self.assertEqual(fetch.call_count, 1, "The probe copy already contains this entire region")
            spec, alpha = self.source(second)
            self.assertEqual(int((alpha > 0).sum()), spec["reusedCells"])
            self.assertAlmostEqual(float((alpha > 0).mean()), .5, delta=.02)
            photos.build(self.root, self.task(id="r", period="current"))
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(fetch.call_args.args[1]["LAYERS"], "OI.OrthoimageCoverage")
            store_note(self.root, dict(action="edit", id="p", name="Renamed"))
            self.assertIn("Renamed", [m["label"] for m in self.status()["maps"]])
            store_note(self.root, dict(action="edit", id="p", geometry={"type": "Point", "coordinates": [-2.8, 37]}))
            self.assertFalse(self.plan()["ready"])
            self.assertIsNone(next(m for m in self.status()["maps"] if m["asset"] == first)["id"])

    @patch("regional_jobs.space", return_value={"blocked": None})
    def test_interrupted_download_resumes_and_publishes_only_on_success(self, space):
        requests = []

        def fetch(url, params):
            requests.append(params["BBOX"])
            if len(requests) == 2:
                raise ConnectionError("Offline")
            return self.photograph(url, params)

        def worker(root, mode, task):
            self.assertEqual(mode, "site-aerial-build")
            return photos.build(root, task)

        def run():
            result = photos.request(self.root, "site-aerial-start", self.task(radius=1000))
            for _ in range(500):
                if result["job"]["state"] != "running":
                    return result
                time.sleep(.02)
                result = self.status()
            self.fail("Job did not finish")

        with patch("regional_base_raster.fetch", side_effect=fetch), patch("eco_api.worker", side_effect=worker):
            result = run()
            self.assertEqual(result["job"]["state"], "failed")
            self.assertFalse(result["maps"])
            result = run()
            self.assertEqual(result["job"]["state"], "complete")
            self.assertEqual(result["maps"][0]["asset"], result["job"]["asset"])
            self.assertEqual(requests.count(requests[0]), 1)
            self.assertEqual(requests.count(requests[1]), 2)
            self.assertFalse(list((self.root / photos.FOLDER / "work").rglob("*.png")))

    @patch("regional_jobs.space", return_value={"blocked": None})
    def test_blank_block_is_rechecked_once_without_replacing_saved_photos(self, space):
        requests = []

        def fetch(url, params):
            bounds = params["BBOX"]
            requests.append(bounds)
            # Only the first window fails initially. The next one has no coverage.
            blank = len(requests) == 1 or (len(requests) >= 3 and bounds == requests[2])
            return self.photograph(url, params, opacity=0 if blank else 255)

        with patch("regional_base_raster.fetch", side_effect=self.photograph):
            prior = photos.build(self.root, self.task())["asset"]
        path = self.root / photos.FOLDER / (prior + ".sqlite")
        previous = path.read_bytes()
        task = self.task(radius=1000)
        with patch("regional_base_raster.fetch", side_effect=fetch) as provider:
            asset = photos.build(self.root, task)["asset"]
            self.assertEqual(len(set(requests)), 4)
            self.assertEqual(len(requests), 6)
            self.assertEqual(requests[0], requests[1])
            self.assertEqual(requests[2], requests[3])
            spec, alpha = self.source(asset)
            self.assertGreater(spec["reusedCells"], 0)
            self.assertGreater(spec["coverage"], 50)
            self.assertLess(spec["coverage"], 100)
            # A point well inside each of the top two blocks, beyond the
            # reused 250 m circle. Only the real survey gap must stay blank.
            self.assertEqual(alpha[600, 600], 255)
            self.assertEqual(alpha[600, 1500], 0)
            provider.reset_mock()
            photos.build(self.root, task)
            photos.build(self.root, self.task())
            provider.assert_not_called()
        self.assertEqual(path.read_bytes(), previous)

    @patch("regional_jobs.space", return_value={"blocked": None})
    def test_empty_response_can_be_retried(self, space):
        with patch("regional_base_raster.fetch", side_effect=lambda *a: self.photograph(*a, opacity=0)) as fetch:
            with self.assertRaisesRegex(ValueError, "no imagery"):
                photos.build(self.root, self.task())
            self.assertEqual(fetch.call_count, 2)
        self.assertFalse(self.status()["maps"])
        with patch("regional_base_raster.fetch", side_effect=self.photograph) as fetch:
            photos.build(self.root, self.task())
            fetch.assert_called_once()
        self.assertTrue(self.plan()["ready"])


if __name__ == "__main__":
    unittest.main()
