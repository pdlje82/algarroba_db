"""Exercise regional import backoff and counters without network access."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest
from unittest.mock import patch, Mock
from urllib.error import HTTPError

from download_failure import DownloadFailed
import provider_status as sources


class ProviderTests(unittest.TestCase):
    def row(self, key):
        return next(r for r in sources.snapshot() if r["id"] == key)

    def test_limit_respects_retry_after_without_blocking_same_providers_files(self):
        with patch.object(sources.time, "monotonic", return_value=42) as clock, sources.tracking():
            with self.assertRaises(HTTPError), sources.attempt("microsoft", "catalogue"):
                raise HTTPError("https://example.invalid/?sig=hidden", 429, "busy", {"Retry-After": "240"}, None)
            self.assertFalse(sources.available("microsoft", "catalogue"))
            self.assertTrue(sources.available("microsoft", "image"))
            with self.assertRaises(DownloadFailed), sources.attempt("microsoft", "catalogue"):
                self.fail("A cooled-down request must not run")
            with sources.attempt("usgs", "catalogue", fallback=True):
                self.assertEqual(self.row("usgs")["active"], 1)
            self.assertEqual(self.row("usgs")["fallbacks"], 1)
            self.assertEqual(self.row("microsoft")["errors"], 1)
            self.assertNotIn("hidden", json.dumps(sources.snapshot()))
            clock.return_value += 239
            self.assertEqual(self.row("microsoft")["cooldown"], {"catalogue": 1})
            clock.return_value += 2
            self.assertTrue(sources.available("microsoft", "catalogue"))
        self.assertFalse(sources.enabled())
        self.assertEqual(sources.snapshot(), [])

    def test_repeated_outages_storage_and_run_boundaries(self):
        with sources.tracking():
            with self.assertRaises(PermissionError), sources.attempt("nasa", "image"):
                raise PermissionError("test")
            self.assertEqual(self.row("nasa")["errors"], 0)
            for _ in range(3):
                with self.assertRaises(RuntimeError), sources.attempt("nasa", "image"):
                    raise RuntimeError("HTTP response code: 502 https://bad/?token=hidden")
            self.assertFalse(sources.available("nasa"))
            self.assertNotIn("hidden", json.dumps(sources.snapshot()))
        with sources.tracking():
            self.assertTrue(sources.available("nasa"))
            self.assertEqual(self.row("nasa")["errors"], 0)

    def test_concurrent_reads_and_per_host_transfer_speeds(self):
        def read(_):
            with sources.attempt("usgs", "image", fallback=True):
                sources.received("usgs", 100)
        with patch.object(sources.time, "monotonic", return_value=100) as clock, sources.tracking():
            collector = Mock()
            sources._run.gdal = collector
            files = {"/vsicurl/https://" + host + "/a.tif?sig=private": {"methods":{"GET":{"downloaded_bytes":n}}}
                     for host, n in [("hls2euwest.blob.core.windows.net", 1024),
                                     ("data.lpdaac.earthdatacloud.nasa.gov", 400)]}
            collector.NetworkStatsGetAsSerializedJSON.return_value = json.dumps({"handlers":{"vsicurl":{"files":files}}})
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(read, range(50)))
            clock.return_value += 2
            self.assertEqual(self.row("usgs")["bytesReceived"], 5000)
            self.assertEqual(self.row("usgs")["image"], 50)
            self.assertEqual(self.row("microsoft")["bytesPerSecond"], 512)
            self.assertEqual(self.row("nasa")["bytesPerSecond"], 200)
            self.assertNotIn("private", json.dumps(sources.snapshot()))
            collector.NetworkStatsGetAsSerializedJSON.return_value = "{}"
            self.assertTrue(all(not r["bytesPerSecond"] for r in sources.snapshot(final=True)))

    def test_detached_console_cannot_invalidate_a_successful_download(self):
        from satellite_progress import log_message
        with patch("builtins.print", side_effect=BrokenPipeError("viewer closed")):
            log_message("Found 32 Landsat scenes.")
