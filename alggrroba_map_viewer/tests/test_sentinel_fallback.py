"""Offline checks for same-product Sentinel-2 fallback in the monthly worker."""

import json
from urllib.error import HTTPError
import unittest
from unittest.mock import patch, call

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from download_failure import DownloadFailed
import provider_status as providers
import regional
import sentinel_fallback as sentinel


DAY = "2025-01-19"
SAFE = "S2B_MSIL2A_20250119T105259_N0511_R051_T30SWG_20250119T144810.SAFE"
STRIP = "S2B_OPER_MSI_L2A_DS_2BPS_20250119T144810_S20250119T110016_N05.11"
C1 = "S2B_T30SWG_20250119T110016_L2A"
ALT = "S2B_30SWG_20250119_0_L2A"


def scene(key=C1, product=SAFE):
    c1 = key == C1
    bucket = sentinel._COGS["element84" if c1 else "sentinel-cogs"]
    folder = f"{bucket}/30/S/WG/2025/1/{key}"
    return {"id": key, "collection": "sentinel-2-c1-l2a" if c1 else "sentinel-2-l2a",
            "properties": {"datetime": DAY + "T11:10:44Z", "s2:product_uri": product,
                           "s2:datastrip_id": STRIP, "earthsearch:boa_offset_applied": not c1,
                           "grid:code": "MGRS-30SWG", "sat:relative_orbit": 51},
            "assets": {k: {"href": f"{folder}/{v}.tif", "raster:bands": [{"scale": .0001, "offset": -.1}]}
                       for k, v in (("red", "B04"), ("nir", "B08"), ("scl", "SCL"))}}


class SentinelFallbackTests(unittest.TestCase):
    def setUp(self):
        sentinel._match.cache_clear()
        self.addCleanup(sentinel._match.cache_clear)

    def test_rate_limit_defers_earth_search_and_discovers_same_product_at_copernicus(self):
        data = {"features": [{"id": SAFE[:-5], "properties": {
            "datetime": DAY + "T10:52:59Z", "sat:relative_orbit": 51, "eopf:datastrip_id": STRIP}}],
            "links": []}
        limited = HTTPError("https://example.invalid", 429, "", {"Retry-After": "240"}, None)
        with (providers.tracking(), patch("regional.urlopen", side_effect=limited) as primary,
              patch("regional.time.sleep") as wait):
            fetch = regional.fetch
            def metadata(url, *args, **kwargs):
                if url == sentinel._CDSE:
                    return json.dumps(data)
                if url.startswith(sentinel._COGS["element84"]):
                    return json.dumps(scene())
                return fetch(url, *args, **kwargs)
            with patch.object(regional, "fetch", side_effect=metadata), patch("regional._read_asset") as read:
                for _ in range(2):
                    groups = regional.candidates([0, 0, 1, 1], DAY, DAY, ("ndvi",))
                    regional.read_asset(groups[DAY][0], "scl", {})
                self.assertEqual(read.call_args, call(scene(), "scl", {}, ranges_only=True))
            self.assertEqual(primary.call_count, 1)
            wait.assert_not_called()
            rows = {r["id"]: r for r in providers.snapshot()}
            self.assertGreater(rows["element84"]["cooldown"]["catalogue"], 200)
            self.assertEqual(rows["copernicus"]["fallbacks"], 2)
            self.assertEqual(rows["sentinel-cogs"]["catalogue"], 1)
            self.assertEqual(rows["element84"]["image"], 2)

    def test_fallback_uses_its_own_offset_and_bounded_reads(self):
        # Both COGs describe the same 0.18 reflectance. The second COG
        # has already removed 1000 from each stored sample.
        grid = {"width": 1, "height": 1, "bounds": (0, 0, 10, 10)}
        with (providers.tracking(), patch("regional.fetch", return_value=json.dumps(scene(ALT))) as fetch,
              patch.object(gdal, "Open", side_effect=[True, RuntimeError("IReadBlock failed"), True]) as op,
              patch.object(gdal, "Warp") as warp):
            warp.return_value.ReadAsArray.side_effect = [np.array([[2800]]), np.array([[1800]])]
            primary = regional.read_asset(scene(), "red", grid)
            recovered = regional.read_asset(scene(), "red", grid)
            self.assertTrue(all(c.args[0].startswith("/vsicurl/https://") for c in op.call_args_list))
            self.assertEqual(fetch.call_count, 1)
            np.testing.assert_allclose(primary, [[.18]], atol=1e-7)
            np.testing.assert_allclose(recovered, primary, atol=1e-7)

    def test_discovery_uses_the_same_aws_processing_record_as_the_primary_catalogue(self):
        # CDSE can list a newer baseline, e.g. for January 2023.
        new = SAFE.replace("N0511", "N0512")
        with providers.tracking(), patch("regional.fetch", return_value=json.dumps(scene())):
            selected = sentinel._resolve(new, STRIP)
            self.assertEqual(selected, scene())
            with self.assertRaises(DownloadFailed):
                sentinel._match("element84", new, STRIP)

    def test_mismatch_and_unexpected_band_url_do_not_substitute_pixels(self):
        wrong = scene(ALT, SAFE.replace("N0511", "N0510"))
        unsafe = scene(ALT)
        unsafe["assets"]["nir"]["href"] = "https://example.invalid/B08.tif"
        for candidate in (wrong, unsafe):
            with (self.subTest(candidate=candidate["properties"]), providers.tracking(),
                  patch("regional.fetch", return_value=json.dumps(candidate)),
                  patch("regional._read_asset", side_effect=TimeoutError()) as read):
                with self.assertRaises(DownloadFailed):
                    regional.read_asset(scene(), "nir", {})
                self.assertEqual(read.call_count, 1)

    def test_pre_collection_one_discovery_uses_the_archived_legacy_item_only_on_404(self):
        new = SAFE.replace("N0511", "N0512")
        for error in (HTTPError("https://example.invalid", 404, "", {}, None), TimeoutError()):
            with (self.subTest(error=type(error)), providers.tracking(),
                  patch("regional.fetch", side_effect=[error, json.dumps(scene(ALT)), json.dumps(scene(ALT))])):
                if isinstance(error, TimeoutError):
                    with self.assertRaises(DownloadFailed):
                        sentinel._resolve(new, STRIP)
                else:
                    self.assertEqual(sentinel._resolve(new, STRIP), scene(ALT))

    def test_duplicate_overpass_matches_the_correct_processing_record(self):
        wrong = scene(ALT, SAFE.replace("R051", "R094"))
        right = scene(ALT.replace("_0_", "_1_"))
        with (providers.tracking(), patch("regional.fetch", side_effect=[json.dumps(wrong), json.dumps(right)]),
              patch("regional._read_asset", side_effect=[TimeoutError(), 17]) as read):
            self.assertEqual(regional.read_asset(scene(), "nir", {}), 17)
            self.assertEqual(read.call_args, call(right, "nir", {}, ranges_only=True))

    def test_legacy_to_collection_one_fallback_and_local_failures(self):
        with (providers.tracking(), patch("regional.fetch", return_value=json.dumps(scene())) as fetch,
              patch("regional._read_asset", side_effect=[TimeoutError(), 42, PermissionError()]) as read):
            self.assertEqual(regional.read_asset(scene(ALT), "red", {}), 42)
            self.assertEqual(read.call_args, call(scene(), "red", {}, ranges_only=True))
            with self.assertRaises(PermissionError):
                regional.read_asset(scene(), "red", {})
            fetch.assert_called_once()

    def test_moisture_catalogue_and_band_fallback_use_only_matching_infrared_products(self):
        primary, alternate = scene(), scene(ALT)
        for entry in (primary, alternate):
            folder = entry["assets"]["scl"]["href"].rsplit("/", 1)[0]
            entry["assets"] = {"scl": entry["assets"]["scl"], "nir08": {"href": folder + "/B8A.tif"},
                               "swir16": {"href": folder + "/B11.tif"}}
        with (providers.tracking(), patch("regional.stac_items", return_value=[primary]),
              patch("regional.fetch", return_value=json.dumps(alternate)),
              patch("regional._read_asset", side_effect=[TimeoutError(), 19, TimeoutError(), 24]) as read):
            selected = regional.candidates([0, 0, 1, 1], DAY, DAY, ("ndmi",))[DAY]
            self.assertEqual(selected, [primary])
            for name, value in (("nir08", 19), ("swir16", 24)):
                self.assertEqual(regional.read_asset(primary, name, {}), value)
                self.assertEqual(read.call_args, call(alternate, name, {}, ranges_only=True))
        sentinel._match.cache_clear()
        alternate["assets"]["swir16"]["href"] = "https://example.invalid/B11.tif"
        with (providers.tracking(), patch("regional.fetch", return_value=json.dumps(alternate)),
              patch("regional._read_asset", side_effect=TimeoutError()) as read):
            with self.assertRaises(DownloadFailed):
                regional.read_asset(primary, "swir16", {})
            self.assertEqual(read.call_count, 1)

    def test_original_importer_does_not_switch_sources(self):
        with (patch("regional._read_asset", side_effect=TimeoutError()), patch("regional.fetch") as fetch):
            with self.assertRaises(TimeoutError):
                regional.read_asset(scene(), "red", {})
            fetch.assert_not_called()
