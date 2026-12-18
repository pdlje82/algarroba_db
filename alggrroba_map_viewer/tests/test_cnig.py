"""Isolated CNIG session, job and GIS checks. No external requests or real logins."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from archive import MAP_NOTES, checksum, read_record, write_record
import cnig
import lidar_local as local
import lidar_download as transfer
from server import MapServer

try:
    import numpy as np
    import lidar_worker as gis
except ImportError:
    gis = None


class PrivateSession(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cnig, "PRIVATE", self.home/"private"))
        self.enterContext(patch.object(cnig, "_problem", return_value=""))
        self.enterContext(patch.object(cnig, "_error", ""))
        self.enterContext(patch.object(cnig, "_login", None))

    def test_api_checks_origin_and_rejects_credentials(self):
        server = self.enterContext(MapServer(0, self.home, self.home))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        url = origin + "/api/eco/cnig-"
        headers = {"Origin": origin, "X-Map-Import-Token": server.import_token}
        for data, sent, status in [(b"", {}, 403), (b'{"password":"example"}', headers, 400)]:
            with self.assertRaises(HTTPError) as err:
                urlopen(Request(url+"connect", data, headers=sent), timeout=3)
            self.assertEqual(err.exception.code, status)
        with urlopen(Request(url+"status", b"{}", headers=headers), timeout=3) as response:
            self.assertFalse(json.load(response)["connected"])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_connection_is_encrypted_and_expiry_requires_sign_in(self):
        session = {"cookies": [{"value":"synthetic-cookie-value"}], "origins": [], "guest": False}
        with patch.object(cnig, "_run", return_value={"session": session}):
            cnig.request("cnig-connect")
            cnig._login.join(3)
        status = cnig.request("cnig-status")
        self.assertTrue(status["connected"])
        self.assertNotIn("synthetic-cookie-value", json.dumps(status))
        self.assertNotIn(b"synthetic-cookie-value", (cnig.PRIVATE/"session.bin").read_bytes())
        self.assertEqual(cnig._read(), session)
        with patch.object(cnig, "_run", side_effect=cnig.SignInRequired("expired")) as run:
            for _ in range(2):
                with self.assertRaises(cnig.SignInRequired):
                    cnig.download("test.tif", self.home/"test.part", self.home/"stop")
            run.assert_called_once()
        self.assertFalse(cnig.request("cnig-status")["connected"])
        cnig.request("cnig-disconnect")
        self.assertFalse((cnig.PRIVATE/"session.bin").exists())

    def test_login_cancel_and_duplicate_connect(self):
        def wait(action, cancel, **kw):
            for _ in range(100):
                if cancel.exists():
                    raise ValueError("Cancelled")
                time.sleep(.01)
            self.fail("Login cancellation did not reach the browser")
        with patch.object(cnig, "_run", side_effect=wait) as run:
            self.assertEqual(cnig.request("cnig-connect")["state"], "connecting")
            cnig.request("cnig-connect")
            cnig.request("cnig-cancel")
            cnig._login.join(3)
            self.assertEqual(cnig.request("cnig-status")["state"], "idle")
            run.assert_called_once()


class DownloadJob(unittest.TestCase):
    sheet = "MDT50CM-ETRS89-H30-0999-1-2-COB3-V1.tif"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = self.root/local.BASE
        self.base.mkdir(parents=True)
        self.cache = self.base/"sources"
        shape = dict(type="Polygon", coordinates=[[[-3,37],[-2.9999,37],[-3,37.0001],[-3,37]]])
        self.region = dict(region="region", name="Test polygon", geometry=shape)
        write_record(self.root/MAP_NOTES, dict(features=[dict(id="region", properties={"name":"Test polygon"}, geometry=shape)]))
        self.before = dict(covered=0, cells=15, marginCells=10, marginCovered=0, index=True, key="a"*24,
                           maxBytes=15000, downloadBytes=4000, missing=[self.sheet])
        self.after = dict(self.before, key="b"*24, covered=15, marginCovered=10, missing=[])
        self.task = dict(self.region, key=self.before["key"], covered=0, download=True)
        self.enterContext(patch.object(transfer, "_space"))

    def run_job(self, worker, download):
        with patch("eco_api.worker", side_effect=worker), patch("cnig.download", side_effect=download) as fetch:
            local.request(self.root, "lidar-start", self.task)
            for _ in range(300):
                if not local.preparation_active(self.base/"worker"):
                    break
                time.sleep(.01)
            result = local.request(self.root, "lidar-status", {})
            self.assertNotEqual(result.get("state"), "running")
            return result, fetch

    def fake_transfer(self, name, part, stop):
        self.assertEqual(name, self.sheet)
        self.assertFalse((self.cache/name).exists())
        part.write_bytes(b"synthetic")
        return "123"

    def test_empty_cache_replans_and_keeps_job_key(self):
        def worker(root, mode, task):
            if mode == "lidar-plan":
                return self.after if (self.cache/self.sheet).exists() else self.before
            if mode == "lidar-validate":
                self.assertFalse((self.cache/self.sheet).exists())
                return dict(year="2024", version="V1")
            self.assertEqual(mode, "lidar-build")
            self.assertEqual(task["covered"], 15)
            self.assertEqual(task["key"], self.after["key"])
            self.assertEqual(task["jobKey"], self.before["key"])
            return dict(key=task["key"])
        job, fetch = self.run_job(worker, self.fake_transfer)
        fetch.assert_called_once()
        self.assertEqual(job["state"], "complete", job)
        self.assertEqual(job["key"], self.before["key"])
        self.assertEqual(job["resultKey"], self.after["key"])
        sheet = self.cache/self.sheet
        self.assertEqual(read_record(sheet.with_suffix(".json"))["sha256"], checksum(sheet))
        self.assertFalse(list(self.cache.glob("transfer-*")))

    def test_auth_failure_and_cancel_do_not_publish(self):
        def cancel(name, part, stop):
            part.write_bytes(b"partial")
            stop.touch()
            return "123"
        job, fetch = self.run_job([self.before], cnig.SignInRequired("reconnect"))
        self.assertTrue(job["needsAuth"])
        fetch.assert_called_once()
        job, _ = self.run_job([self.before], cancel)
        self.assertEqual(job["state"], "cancelled")
        self.assertFalse(list(self.cache.iterdir()))

    def test_failed_retry_keeps_both_reasons_and_exact_sheet(self):
        first = "Opening the CNIG catalogue\nThe connection closed without a response (ERR_EMPTY_RESPONSE)."
        last = "Opening the CNIG catalogue\nCNIG reported a server error (HTTP 503)."
        with patch.object(transfer, "time"):
            job, fetch = self.run_job([self.before], [cnig.TransferFailed(first), cnig.TransferFailed(last)])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["error"], last)
        self.assertFalse(job["needsAuth"])
        self.assertEqual(job["transfer"], dict(number=1, total=1, attempt=2, sheet=self.sheet, previousError=first))
        self.assertEqual(job, local.request(self.root, "lidar-status", {}))
        self.assertFalse(list(self.cache.iterdir()))

    def test_previous_job_uses_only_its_own_progress(self):
        label = "Retrying CNIG 1/3 · " + self.sheet
        job = dict(state="failed", key=self.task["key"], error="original error")
        write_record(self.base/"job.json", job)
        write_record(self.base/"progress.json", dict(key="b"*24, label=label))
        self.assertEqual(local._job(self.base), job)
        write_record(self.base/"progress.json", dict(key=job["key"], label=label, error="wrong", state="running"))
        self.assertEqual(local._job(self.base), dict(job, label=label))

    def test_incomplete_margin_requires_explicit_partial_choice(self):
        job, _ = self.run_job([self.before, {}, dict(self.after, marginCovered=9)], self.fake_transfer)
        self.assertEqual(job["state"], "failed")
        self.assertIn("margin", job["error"])
        self.assertTrue((self.cache/self.sheet).exists())

    def test_stale_plan_unsafe_sheet_and_broken_transfer_are_rejected(self):
        for bad in [dict(self.before, key="b"*24), dict(self.before, missing=["../escape.tif"]),
                    dict(self.before, index=False)]:
            job, fetch = self.run_job([bad], self.fake_transfer)
            fetch.assert_not_called()
            self.assertEqual(job["state"], "failed")
        job, _ = self.run_job([self.before, ValueError("invalid sheet")], self.fake_transfer)
        self.assertEqual(job["state"], "failed")
        self.assertFalse(list(self.cache.iterdir()))

    @unittest.skipUnless(gis, "Requires QGIS")
    def test_gdal_accepts_only_the_expected_footprint_and_valid_pixels(self):
        stage = self.cache/"transfer-test"
        stage.mkdir(parents=True)
        task = dict(self.task, sheet=self.sheet, staging=stage.name)
        transform, inside = gis.grid(task["geometry"])
        extent = gis._bounds(transform, inside.shape)
        def raster(value, offset):
            grid = (transform[0]+offset, *transform[1:])
            gis.save(stage, "test", np.full(inside.shape, value, dtype=np.float32), grid)
            (stage/"test.tif").replace(stage/"sheet.part")
        with patch.object(gis, "_index", return_value={self.sheet:("2024",extent)}):
            raster(100., 1.)
            with self.assertRaisesRegex(ValueError, "expected"):
                gis.validate(self.root, task)
            raster(np.nan, 0)
            with self.assertRaisesRegex(ValueError, "No valid"):
                gis.validate(self.root, task)
            raster(200., 0)
            self.assertEqual(gis.validate(self.root, task)["bounds"], extent)
