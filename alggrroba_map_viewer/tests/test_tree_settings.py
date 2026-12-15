"""Tree editor consistency settings, using temporary inputs only."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eco_api as api
import eco_worker

try:
    import numpy as np
    import eco_trees as trees
except ImportError:
    trees = None


def layer(key, *years):
    return {"id": "eco-" + key, "frames": [{"captured": f"{year}-07-01"} for year in years]}


class TreeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("andarax.sqlite", api.PRODUCTS["dynamics"], api.PRODUCTS["structure"]):
            (self.root / name).touch()
        self.body = {"jobs": ["trees"], "requireAll": True}
        self.base = {"boundary": "approved", "bounds": [-3, 36, -2, 37]}
        self.records = {
            "dynamics": {**self.base, "revision": "d", "fires": {}, "layers": [
                layer(key, 2019, 2020) for key in ("summer", "amplitude", "stability")]},
            "structure": {**self.base, "revision": "s", "layers": [
                layer("canopy", 2019, 2020), layer("height", 2014, 2020)]},
        }
        self.enterContext(patch.object(api, "product", side_effect=self.product))
        self.enterContext(patch("eco_api.shutil.disk_usage")).return_value.free = 100_000_000_000

    def product(self, root, key):
        return self.records.get(key, {})

    def test_require_all_is_boolean_and_tree_specific(self):
        for invalid in (1, 0, "yes", None, []):
            with self.assertRaises(ValueError):
                api.selection(self.root, {**self.body, "requireAll": invalid})
        with self.assertRaises(ValueError):
            api.selection(self.root, {**self.body, "jobs": ["rain"]})
        for strict in (True, False):
            value = api.selection(self.root, {**self.body, "requireAll": strict})
            self.assertIs(api.selection(self.root, value)["requireAll"], strict)

    def test_preview_checks_common_years_only_for_selected_indicators(self):
        self.assertEqual(api.preview(self.root, self.body)["treeYears"], [2020])
        weights = {**api.DEFAULTS, "height": 0}
        self.assertEqual(api.preview(self.root, {**self.body, "weights": weights})["treeYears"], [2019, 2020])
        self.records["structure"]["layers"].pop()
        self.assertIn("No year", api.preview(self.root, self.body)["blocked"])
        with self.assertRaisesRegex(ValueError, "No year"):
            api.start(self.root, self.body)
        self.assertNotIn("blocked", api.preview(self.root, {"jobs": ["trees"]}))
        self.assertNotIn("blocked", api.preview(self.root, {**self.body, "jobs": ["structure", "trees"]}))

    def test_legacy_and_published_settings(self):
        self.records["trees"] = {**self.base, "revision": "t", "weights": api.DEFAULTS, "layers": []}
        for strict in (False, True):
            if strict:
                self.records["trees"]["requireAll"] = True
            manifest = {**self.base, "layers": []}
            api.attach(self.root, manifest)
            self.assertIs(manifest["eco"]["requireAll"], strict)

    @unittest.skipUnless(trees, "Requires QGIS Python")
    def test_pixel_requires_even_small_weights_but_ignores_disabled_ones(self):
        w = {**dict.fromkeys(api.DEFAULTS, 0), "canopy": 99, "height": .0000001}
        cells = {"canopy": np.array([50., 50., np.nan]), "height": np.array([3.5, np.nan, 3.5])}
        score, quality = trees.combine(cells, w, require_all=True)
        np.testing.assert_allclose(score, [50., np.nan, np.nan], atol=.01)
        np.testing.assert_allclose(quality, [100., np.nan, np.nan], atol=.01)
        self.assertTrue(np.isfinite(trees.combine(cells, w)[0]).all())
        cells.pop("height")
        self.assertTrue(np.isnan(trees.combine(cells, w, require_all=True)[0]).all())
        w["height"] = 0
        np.testing.assert_equal(trees.combine(cells, w, require_all=True)[0], [50., 50., np.nan])

    @unittest.skipUnless(trees, "Requires QGIS Python")
    def test_worker_skips_missing_years_and_preserves_review_samples_and_previous_map(self):
        self.enterContext(patch.object(trees, "read_manifest", return_value=self.base))
        self.enterContext(patch.object(trees, "product", side_effect=self.product))
        self.enterContext(patch.object(trees, "approved_grid", return_value={
            "bounds": [500000, 4100000, 500060, 4100030], "mask": np.ones((1, 2), bool)}))
        cells = np.full((3, 6), .4, np.float32)
        self.enterContext(patch.object(trees, "read_grid", return_value=cells))
        self.enterContext(patch.object(trees, "_pattern"))
        self.enterContext(patch.object(trees, "pack_raster", return_value={}))
        sample = self.enterContext(patch.object(trees, "sample_points", return_value=None))
        writer = self.enterContext(patch.object(trees, "ArchiveWriter")).return_value.__enter__.return_value
        eco_worker.prepare(self.root, {"jobs": ["trees"]})
        normal = writer.publish.call_args.args[0]
        self.assertEqual([f["year"] for f in normal["layers"][0]["frames"]], [2014, 2019, 2020])
        self.assertFalse(normal["requireAll"])
        sample.assert_called_once()
        sample.reset_mock()
        eco_worker.prepare(self.root, self.body)
        strict = writer.publish.call_args.args[0]
        self.assertNotEqual(strict["revision"], normal["revision"])
        self.assertTrue(strict["requireAll"])
        self.assertEqual([f["year"] for f in strict["layers"][0]["frames"]], [2020])
        self.records["structure"]["layers"][-1] = layer("height", 2019, 2020)
        eco_worker.prepare(self.root, self.body)
        sample.assert_not_called()
        writer.publish.reset_mock()
        cells[:] = np.nan
        with self.assertRaisesRegex(ValueError, "No pixel"):
            eco_worker.prepare(self.root, self.body)
        writer.publish.assert_not_called()
