"""Read-only USGS fallback checks with tiny synthetic bands and no credentials."""
from datetime import date
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
from urllib.error import HTTPError

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("QGIS Python required.") from error

from download_failure import DownloadFailed
from landsat_gap_screen import PublicAssetSigner
import landsat_history as history
import landsat_look as usgs
import provider_status as providers


PRODUCT = "LE07_L2SP_199034_20080119_20200913_02_T1"
FOLDER = f"etm/2008/199/034/{PRODUCT}/"
NAMES = ["QA_PIXEL", "QA_RADSAT", "SR_B3", "SR_B4"]
STUDY = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
DAY = date(2008, 1, 19)


def raw_item():
    return {"id": PRODUCT + "_SR", "properties": {"datetime": "2008-01-19T10:00:00Z", "platform": "LANDSAT_7"},
            "geometry": STUDY, "assets": {
                k: {"href": usgs._USGS + FOLDER + PRODUCT + "_" + suffix + ".TIF"}
                for k, suffix in zip(history.BANDS, NAMES)}}


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(providers.tracking())
        self.enterContext(patch("landsat_look._credentials", return_value=("", "")))
        self.enterContext(patch("landsat_gap_screen.PublicAssetSigner._shared_tokens", {}))
        self.base = dict(boundary=STUDY, bounds=[0, 0, 1, 1])
        self.grid = {"mask": np.ones((1, 1), dtype=bool)}
        self.item = usgs.normalize(raw_item(), history.BANDS)
        self.item["assets"] = {key: value["href"] for key, value in self.item["assets"].items()}

    def test_automatic_catalogue_switch_reuses_exact_azure_identity_and_cache(self):
        with patch("landsat_history.pages", side_effect=[RuntimeError("HTTP 429"), [raw_item()]]) as request:
            items = history.catalog(self.root, self.base, DAY, DAY)
            self.assertEqual(items[0]["id"], "LE07_L2SP_199034_20080119_02_T1")
            self.assertEqual(items[0]["platform"], "landsat-7")
            self.assertEqual(items[0]["assets"]["red"], usgs._AZURE + FOLDER + PRODUCT + "_SR_B3.TIF")
            self.assertEqual(request.call_args.args[0], usgs.CATALOGUE)
            self.assertEqual(history.catalog(self.root, self.base, DAY, DAY), items)
            self.assertEqual(request.call_count, 2)
        self.assertFalse(providers.available("microsoft", "catalogue"))
        self.assertTrue(providers.available("microsoft", "image"))
        report = next(s for s in providers.snapshot() if s["id"] == "usgs")
        self.assertEqual(report["fallbacks"], 1)

    def test_different_processing_date_is_not_cached(self):
        item = raw_item()
        item["assets"]["red"]["href"] = item["assets"]["red"]["href"].replace("20200913", "20221110")
        with patch("landsat_history.pages", side_effect=[RuntimeError("HTTP 502"), [item]]):
            with self.assertRaises(DownloadFailed):
                history.catalog(self.root, self.base, DAY, DAY)
        self.assertFalse(list(self.root.rglob("*.json")))

    def test_public_mirror_validates_scene_path_band_and_processing_identity(self):
        href = self.item["assets"]["red"]
        self.assertEqual(usgs.mirror_band(self.item, "red"), usgs._AFRICA + FOLDER + PRODUCT + "_SR_B3.TIF")
        for bad in [href + "?key=private", href.replace("_SR_B3", "_SR_B4"),
                    href.replace("20200913", "20221110", 1), href.replace("199/034", "../034"),
                    href.replace("landsateuwest", "wrong")]:
            self.assertIsNone(usgs.mirror_band({**self.item, "assets": {"red": bad}}, "red"))
        self.assertIsNone(usgs.mirror_band({**self.item, "id": "wrong"}, "red"))

    def test_stored_html_uses_identical_public_bands_and_does_not_pause_microsoft(self):
        def response(*args, **kwargs):
            reader = io.BytesIO(b"<!DOCTYPE html>\n<html>")
            reader.status = 206
            reader.headers = {"Content-Type": "image/tiff", "Content-Range": "bytes 0-31/12351",
                              "x-ms-blob-type": "BlockBlob"}
            return reader
        opener = Mock()
        opener.open.side_effect = response
        reads = []
        def opened(path):
            reads.append(path)
            if "blob.core.windows.net" in path and "SR_B3" in path:
                raise RuntimeError("not recognized as a supported file format")
            return source
        source = unittest.mock.MagicMock()
        clear = np.array([[64]], dtype="uint16")
        with (patch("landsat_history.build_opener", return_value=opener),
              patch("landsat_history.gdal.Open", side_effect=opened),
              patch("landsat_history.gdal.VSICurlPartialClearCache"),
              patch("landsat_history.resample", return_value=clear),
              patch("landsat_gap_screen.fetch", return_value='{"token":"private"}'),
              patch("landsat_history.sleep") as wait):
            history.cropped_bands(self.item, self.root, self.grid, PublicAssetSigner())
            history.cropped_bands(self.item, self.root, self.grid, PublicAssetSigner())
            self.assertEqual(len(reads), 5)
            self.assertEqual(reads[3:], ["/vsicurl/" + usgs.mirror_band(self.item, b) for b in ["red", "nir08"]])
            self.assertTrue(providers.available("microsoft"))
            self.assertEqual(opener.open.call_count, 1)
            wait.assert_not_called()
        rows = {r["id"]: r for r in providers.snapshot()}
        self.assertEqual(rows["deafrica"]["fallbacks"], 2)
        self.assertEqual(rows["microsoft"]["errors"], 1)
        self.assertNotIn("private", json.dumps(rows))

    def test_transient_error_pages_and_tiff_signatures_are_not_skipped(self):
        for code, header in [(200, b"<!DOCTYPE html>"), (206, b"II*\x00")]:
            reader = io.BytesIO(header)
            reader.status = code
            reader.headers = {"Content-Type": "image/tiff", "Content-Range": "bytes 0-31/12351",
                              "x-ms-blob-type": "BlockBlob"}
            opener = Mock()
            opener.open.return_value = reader
            with patch("landsat_history.build_opener", return_value=opener):
                self.assertFalse(history._stored_html(self.item["assets"]["red"]))
                self.assertFalse(history._stored_html("https://example.invalid/x"))
                self.assertEqual(opener.open.call_count, 1)

    def test_image_switch_only_requests_remaining_bands_and_reuses_crop(self):
        clear = np.array([[64]], dtype="uint16")
        remaining = list(self.item["assets"].values())[1:]
        with (patch("landsat_history.scene_band", side_effect=[clear, RuntimeError("HTTP 429")]) as original,
              patch("landsat_look.mirror_band", return_value=None),
              patch("landsat_look.usgs_configured", return_value=True),
              patch("landsat_look.signed_bands", return_value=iter(["temporary"] * 3)) as signed,
              patch("landsat_history._remote_band", return_value=clear) as fallback):
            history.cropped_bands(self.item, self.root, self.grid, None)
            history.cropped_bands(self.item, self.root, self.grid, None)
            self.assertEqual(original.call_count, 2)
            signed.assert_called_once_with(remaining)
            self.assertEqual(fallback.call_count, 3)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_missing_credentials_and_storage_failure_do_not_contact_usgs(self):
        with (patch("landsat_history.scene_band", side_effect=RuntimeError("HTTP 429")),
              patch("landsat_history._remote_band", side_effect=RuntimeError("HTTP 404")),
              patch("landsat_look._post") as post):
            with self.assertRaisesRegex(DownloadFailed, "M2M"):
                history.cropped_bands(self.item, self.root, self.grid, None)
            post.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))
        with patch("landsat_history.pages", side_effect=PermissionError("read only")) as pages:
            with self.assertRaises(PermissionError):
                history.catalog(self.root, self.base, DAY, DAY)
            self.assertEqual(pages.call_count, 1)

    def test_regional_signer_shares_valid_tokens_and_drops_stale_ones(self):
        href = self.item["assets"]["red"]
        first, second = PublicAssetSigner(), PublicAssetSigner()
        with patch("landsat_gap_screen.fetch", side_effect=['{"token":"a"}','{"token":"b"}']) as token:
            stale = first.sign(href)
            self.assertEqual(second.sign(href), stale)
            second.invalidate(stale)
            self.assertEqual(first.sign(href), href + "?b")
            first.invalidate(stale)
            self.assertEqual(second.sign(href), href + "?b")
            self.assertEqual(token.call_count, 2)

    def test_m2m_issues_only_the_requested_band_and_removes_temporary_list(self):
        candidate = {"id": "red-id", "available": True, "entityId": "L2SR_" + PRODUCT + "_SR_B3_TIF",
                     "displayId": PRODUCT + "_SR_B3"}
        result = {"availableDownloads": [{"url": "https://landsatlook.usgs.gov/gen-bundle?key=private"}]}
        with (patch("landsat_look._login", return_value="mocked"),
              patch("landsat_look._post", side_effect=[1, [{"secondaryDownloads": [candidate]}], 1, result]) as post,
              patch("landsat_look._range_source", return_value="ranged")):
            self.assertEqual(list(usgs.signed_bands([self.item["assets"]["red"]])), ["ranged"])
            calls = post.call_args_list
            self.assertEqual([c.args[0] for c in calls],
                             ["scene-list-add", "download-options", "scene-list-remove", "download-request"])
            self.assertEqual(calls[0].args[1]["listId"], calls[2].args[1]["listId"])
            self.assertEqual(calls[-1].args[1]["downloads"], [{"entityId": candidate["entityId"], "productId": "red-id"}])

    def test_signing_limit_preserves_provider_retry_after(self):
        limited = HTTPError("https://example.invalid", 429, "Limited", {"Retry-After": "300"}, None)
        with patch("landsat_gap_screen.fetch", side_effect=limited), patch("landsat_look.mirror_band", return_value=None):
            with self.assertRaisesRegex(DownloadFailed, "HTTP 429"):
                history.cropped_bands(self.item, self.root, self.grid, PublicAssetSigner())
        report = next(s for s in providers.snapshot() if s["id"] == "microsoft")
        self.assertGreater(report["cooldown"]["image"], 290)

    def test_successful_partial_response_and_expired_m2m_session(self):
        reader = io.BytesIO(b"II*\x00\x08\x00\x00\x00")
        reader.status = 206
        reader.headers = {"Content-Range": "bytes 0-7/100"}
        reader.geturl = lambda: "https://landsatlook.usgs.gov/band"
        opener = Mock()
        opener.open.return_value = reader
        with patch("landsat_look.build_opener", return_value=opener), patch("landsat_look._session", "stale"):
            self.assertEqual(usgs._range_source(reader.geturl()), reader.geturl())
            opener.open.side_effect = HTTPError("https://example.invalid", 403, "Expired", {}, None)
            with self.assertRaises(HTTPError):
                usgs._post("download-options", {}, "stale")
            self.assertIsNone(usgs._session)
            self.assertEqual(opener.open.call_args.args[0].host, "m2m.cr.usgs.gov")

    def test_whole_files_wrong_hosts_and_logged_secrets_are_rejected(self):
        reader = io.BytesIO(b"II*\x00")
        reader.status = 200
        opener = Mock()
        opener.open.return_value = reader
        with patch("landsat_look.build_opener", return_value=opener):
            with self.assertRaisesRegex(DownloadFailed, "partial"):
                usgs._range_source("https://landsatlook.usgs.gov/gen-bundle")
        with patch("landsat_look._post", return_value={"availableDownloads": [{"url": "https://other.invalid"}]}):
            with self.assertRaisesRegex(DownloadFailed, "address"):
                usgs._band_url({"id": "id", "entityId": "e"}, "mocked")
        with (patch("landsat_history.scene_band", side_effect=RuntimeError("HTTP 429")),
              patch("landsat_look.mirror_band", return_value=None),
              patch("landsat_look.usgs_configured", return_value=True),
              patch("landsat_look.signed_bands", return_value=iter(["temporary"])),
              patch("landsat_history._remote_band", side_effect=RuntimeError("HTTP 503 https://example?key=private"))):
            with self.assertRaises(DownloadFailed) as err:
                history.cropped_bands(self.item, self.root, self.grid, None)
            self.assertNotIn("private", str(err.exception))
            self.assertNotIn("private", json.dumps(providers.snapshot()))
