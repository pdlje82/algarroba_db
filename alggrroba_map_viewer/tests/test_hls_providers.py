"""Regional HLS download fallback preserves exact scene IDs and local reuse."""
from datetime import date
import errno
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

import ndvi_observations as observations
import provider_status as providers
from download_failure import DownloadFailed


DAY = date(2023, 1, 3)
SCENE = "HLS.L30.T30SWG.2023003T105039.v2.0"


def catalogue(provider, scene=SCENE, day=DAY):
    return {day: [{"id": scene, "platform": "L30" if provider == "nasa" else "landsat-9",
                   "kind": "L30", "assets": {"Fmask": provider}}]}


class HlsProviders(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = {"boundary": {"type": "Polygon", "coordinates": []}}
        self.grid = {"width": 2, "height": 2, "bounds": (500000, 4100000, 500060, 4100060),
                     "mask": np.ones((2, 2), dtype=bool)}
        self.result = (np.full((2, 2), .4, dtype=np.float32), None)
        self.token = "sample-private-nasa-token"
        self.auth = self.enterContext(patch.object(observations, "earthdata_token", return_value=self.token))
        self.search = self.enterContext(patch.object(observations, "hls_catalogue"))
        self.read = self.enterContext(patch.object(observations, "hls_day", return_value=self.result))

    def run_batch(self, token=None, day=DAY):
        return observations.prepare_observations(self.root, self.base, "hls", self.grid, day, day,
                                                 lambda **event: None, token)

    def test_expired_signature_is_evicted_before_retry(self):
        signer = Mock()
        signer.sign.return_value = "https://example.test/band.tif?sig=expired"
        with patch.object(gdal, "Open", side_effect=RuntimeError("HTTP 403")), \
                patch.object(gdal, "VSICurlPartialClearCache") as clear:
            with self.assertRaisesRegex(DownloadFailed, "HTTP 403"):
                with observations.remote_band("https://example.test/band.tif", signer, None):
                    self.fail("An expired signature should not yield a raster.")
        signer.invalidate.assert_called_once_with(signer.sign.return_value)
        clear.assert_called_once_with("/vsicurl/" + signer.sign.return_value)

    def test_catalogue_outage_recovers_and_cache_reuses_exact_scene_on_mirror(self):
        self.search.side_effect = [TimeoutError(), catalogue("nasa"), catalogue("microsoft")]
        with providers.tracking():
            result = self.run_batch()
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual(self.read.call_args.args[2:], (None, self.token))
        self.assertEqual(result[0][1]["sourceIds"], [SCENE])
        self.assertEqual(result[0][1]["hlsProvider"], "NASA Earthdata")
        with providers.tracking():
            self.assertEqual(self.run_batch(), result)
        self.assertEqual(self.read.call_count, 1)
        self.assertNotIn(self.token, next(self.root.rglob("*.json")).read_text())

    def test_failed_image_changes_only_asset_locations(self):
        self.search.side_effect = [catalogue("microsoft"), catalogue("nasa")]
        self.read.side_effect = [DownloadFailed("Temporary error."), self.result]
        with providers.tracking():
            capture = self.run_batch()[0][1]
        self.assertEqual(capture["hlsProvider"], "NASA Earthdata")
        scene = self.read.call_args.args[0][0]
        self.assertEqual(scene["id"], SCENE)
        self.assertEqual(scene["platform"], "landsat-9")
        self.assertEqual(scene["assets"], {"Fmask": "nasa"})

    def test_nasa_failure_never_shares_authorization_with_mirror(self):
        self.search.side_effect = [catalogue("nasa"), catalogue("microsoft")]
        self.read.side_effect = [DownloadFailed("Temporary error."), self.result]
        with providers.tracking():
            capture = self.run_batch(self.token)[0][1]
        self.assertEqual(capture["hlsProvider"], "public mirror")
        self.assertIsNone(self.search.call_args.args[3])
        self.assertIsNone(self.read.call_args.args[3])
        self.assertIsInstance(self.read.call_args.args[2], observations.PublicAssetSigner)

    def test_rate_limit_skips_subsequent_mirror_reads_and_reuses_secondary_catalogue(self):
        next_day = date(2023, 1, 4)
        next_scene = SCENE.replace("2023003", "2023004")
        self.search.side_effect = [
            {**catalogue(name), **catalogue(name, next_scene, next_day)} for name in ("microsoft", "nasa")]
        self.read.side_effect = [DownloadFailed("HTTP 429"), self.result, self.result]
        with providers.tracking():
            reader = observations._HlsSources(self.base, DAY, next_day, None)
            for day, items in reader.dates(None).items():
                self.assertEqual(reader.image(day, items, self.grid)[2], "NASA Earthdata")
            self.assertFalse(providers.available("microsoft", "image"))
            self.assertTrue(providers.available("microsoft", "catalogue"))
        self.assertEqual(self.search.call_count, 2)
        self.assertEqual([call.args[3] for call in self.read.call_args_list], [None, self.token, self.token])

    def test_same_day_is_insufficient_without_exact_scene_and_version(self):
        self.search.side_effect = [catalogue("microsoft"), catalogue("nasa", SCENE.replace("v2.0", "v2.1"))]
        self.read.side_effect = DownloadFailed("Unreadable band.")
        with providers.tracking(), self.assertRaisesRegex(DownloadFailed, "matching HLS"):
            self.run_batch()
        self.assertEqual(self.read.call_count, 1)
        self.assertFalse(list(self.root.rglob("*.json")))

    def test_missing_token_older_archive_or_disabled_routing_do_not_contact_second_source(self):
        self.search.side_effect = TimeoutError()
        self.auth.return_value = ""
        with providers.tracking(), self.assertRaises(DownloadFailed):
            self.run_batch()
        self.auth.return_value = self.token
        with providers.tracking(), self.assertRaises(DownloadFailed):
            self.run_batch(self.token, date(2019, 1, 3))
        with self.assertRaises(DownloadFailed):
            self.run_batch()
        self.assertEqual(self.search.call_count, 3)
        self.read.assert_not_called()

    def test_storage_problem_is_fatal_and_never_rerouted(self):
        self.search.return_value = catalogue("microsoft")
        self.read.side_effect = OSError(errno.ENOSPC, "disk full")
        with providers.tracking(), self.assertRaises(OSError):
            self.run_batch()
        self.assertEqual(self.search.call_count, 1)
        self.assertEqual(self.read.call_count, 1)
