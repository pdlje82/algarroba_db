"""Tiny offline Landsat crops. An unreadable scene must not poison a day's cache."""

from datetime import date
import errno
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run Landsat tests with QGIS Python.") from error

from landsat_gap_screen import PublicAssetSigner
from landsat_history import BANDS, scene_band
from ndvi_monthly_sources import _hls, _landsat_inventory, prepare_monthly_sources


def scene(name):
    return {"id": name, "platform": "landsat-7", "date": "2008-01-19",
            "assets": {band: name + "/" + band for band in BANDS}}


class LandsatRetryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.grid = {"mask": np.ones((1, 2), bool), "bounds": (500000, 4100000, 500060, 4100030),
                     "height": 1, "width": 2}
        self.events = []
        self.reads = []
        self.failures = 0
        self.enterContext(patch("ndvi_monthly_sources._hls", return_value=([], "saved")))
        self.enterContext(patch("ndvi_monthly_sources._sentinel", return_value=([], {})))
        self.enterContext(patch("ndvi_monthly_sources._landsat_inventory", return_value=[scene("a"), scene("b")]))
        self.enterContext(patch("ndvi_monthly_sources._supplements", return_value=([], [], 0, {})))
        self.enterContext(patch("landsat_history.scene_band", side_effect=self.read))
        self.wait = self.enterContext(patch("landsat_history.sleep"))

    def read(self, href, grid, signer):
        self.reads.append(href)
        if href == "b/red" and self.failures:
            self.failures -= 1
            raise RuntimeError("HTTP response code: 502 at https://localhost/?sig=private")
        return np.full((1, 2), {"qa_pixel": 64, "qa_radsat": 0, "red": 10000, "nir08": 14000}[href.split("/")[1]],
                       np.uint16)

    def prepare(self):
        return prepare_monthly_sources(self.root, {"boundary": {}}, self.grid,
                                       date(2008, 1, 1), date(2008, 1, 31),
                                       lambda **event: self.events.append(event), regional=True)

    def test_retries_only_the_failed_band_and_redacts_provider_urls(self):
        self.failures = 2
        records, report = self.prepare()
        self.assertTrue(report["backfillComplete"])
        self.assertFalse(report["failedLandsatScenes"])
        self.assertEqual(records[0]["sourceIds"], ["a", "b"])
        self.assertEqual(self.reads.count("b/red"), 3)
        self.assertEqual(self.reads.count("b/qa_pixel"), 1)
        self.assertEqual(self.reads.count("b/qa_radsat"), 1)
        events = [e for e in self.events if e["stage"] == "Retrying Landsat image"]
        self.assertEqual(len(events), 2)
        self.assertIn("HTTP 502", events[0]["detail"])
        self.assertNotIn("private", json.dumps(self.events))

    def test_failed_sibling_is_reported_once_and_repaired_on_resume(self):
        self.failures = 3
        partial, report = self.prepare()
        self.assertFalse(report["backfillComplete"])
        self.assertEqual(report["failedLandsatScenes"], ["b"])
        self.assertIn("HTTP 502", report["landsatFailures"]["b"])
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(partial[0]["sourceIds"], ["a"])
        self.assertEqual(self.wait.call_count, 2)
        self.reads.clear()
        complete, report = self.prepare()
        self.assertTrue(report["backfillComplete"])
        self.assertEqual(complete[0]["sourceIds"], ["a", "b"])
        self.assertNotEqual(partial[0]["path"], complete[0]["path"])
        self.assertTrue(self.reads and all(h.startswith("b/") for h in self.reads))
        self.reads.clear()
        self.assertEqual(self.prepare()[0], complete)
        self.assertFalse(self.reads)

    def test_storage_and_invalid_local_cache_stop_immediately(self):
        with patch("landsat_history.np.savez_compressed", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                self.prepare()
        with patch("ndvi_monthly_sources.cropped_bands", side_effect=ValueError("Invalid cached data")):
            with self.assertRaisesRegex(ValueError, "Invalid cached"):
                self.prepare()
        self.wait.assert_not_called()

    def test_inventory_and_hls_storage_errors_are_fatal(self):
        begin, end = date(2021, 1, 1), date(2021, 1, 31)
        blockers = []
        with patch("ndvi_monthly_sources.catalog", side_effect=PermissionError("read-only catalogue")):
            with self.assertRaises(PermissionError):
                _landsat_inventory(self.root, {"boundary": {}}, begin, end, lambda **_: None, True, blockers)
        with patch("ndvi_monthly_sources.prepare_observations", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(OSError):
                _hls(self.root, {}, self.grid, begin, end, lambda **_: None, True, blockers, prefer_mirror=True)
        self.assertFalse(blockers)


class SignedAssetTests(unittest.TestCase):
    def test_expired_access_releases_only_the_failed_url_and_refreshes_token(self):
        href = "https://landsat.blob.core.windows.net/container/band.tif"
        signer = PublicAssetSigner()
        with (patch("landsat_gap_screen.fetch", side_effect=['{"token":"expired"}', '{"token":"valid"}']),
              patch("landsat_history.gdal.Open", side_effect=RuntimeError("HTTP response code: 403")),
              patch("landsat_history.gdal.VSICurlPartialClearCache") as clear):
            with self.assertRaises(RuntimeError):
                scene_band(href, {}, signer)
            clear.assert_called_once_with("/vsicurl/" + href + "?expired")
            self.assertEqual(signer.sign(href), href + "?valid")
            signer.invalidate(href + "?expired")
            self.assertEqual(signer.sign(href), href + "?valid")
