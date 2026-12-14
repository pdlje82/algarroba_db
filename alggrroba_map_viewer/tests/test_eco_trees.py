"""Local tree evidence calculations, dated recovery comparisons and review samples."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import eco_trees as trees
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL and NumPy required.") from error


def weights(**values):
    return {**dict.fromkeys(trees.DEFAULTS, 0), **values}


def grid():
    return {"bounds": [500000, 4100000, 500060, 4100030], "mask": np.ones((1, 2), bool),
            "height": 1, "width": 2}


class TreeTests(unittest.TestCase):
    def test_indicator_anchors_clipping_and_missing_values(self):
        for key, low, high in (("canopy", 0, 100), ("height", 1, 6), ("summer", .15, .60),
                               ("amplitude", .5, 0), ("stability", .1, 0)):
            with self.subTest(key=key):
                a = np.array([2*low-high, low, (low+high)/2, high, 2*high-low, np.nan])
                np.testing.assert_allclose(trees.normalise(key, a), [0, 0, .5, 1, 1, np.nan])

    def test_score_renormalizes_and_support_accounts_for_spread_and_missing_weight(self):
        inputs = {"canopy": np.array([100., 100., np.nan, 0.]), "height": np.array([6., 1., 6., np.nan])}
        score, quality = trees.combine(inputs, weights(canopy=75, height=25))
        np.testing.assert_allclose(score, [100, 75, 100, 0])
        np.testing.assert_allclose(quality, [100, 100 * (1 - np.sqrt(.1875)), 25, 75], atol=1e-5)

    def test_selected_structural_indicator_required_unless_explicitly_disabled(self):
        inputs = {"summer": np.array([.6, .375, np.nan]), "height": np.array([6., 6., 6.]),
                  "canopy": np.array([np.nan, 50., 0.])}
        score, support = trees.combine(inputs, weights(canopy=50, summer=50))
        np.testing.assert_allclose(score, [np.nan, 50, 0])
        np.testing.assert_allclose(support, [np.nan, 100, 50])
        score, support = trees.combine({"summer": inputs["summer"]}, weights(height=30, summer=70))
        self.assertTrue(np.isnan(score).all() and np.isnan(support).all())
        score, support = trees.combine(inputs, weights(summer=100))
        np.testing.assert_allclose(score, [100, 50, np.nan])
        np.testing.assert_allclose(support, [100, 100, np.nan])

    def test_native_and_aggregated_grids_require_alignment_and_keep_nodata(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "values").mkdir()
        area = grid()
        for scale in (1, 3):
            values = np.ones((scale, 2 * scale), dtype=np.float32)
            values[0, 0] = trees.NODATA
            file = f"values/test-{scale}.tif"
            raster = trees.make_raster(area["bounds"], values)
            with trees.gdal.GetDriverByName("GTiff").CreateCopy(str(root / file), raster):
                pass
            frame = {"values": {"path": file}}
            output = trees.read_grid(root, frame, area)
            self.assertEqual(output.shape, values.shape)
            self.assertTrue(np.isnan(output[0, 0]))
            self.assertEqual(output[0, 1], 1)
            shifted = {**area, "bounds": [500001, 4100000, 500061, 4100030]}
            with self.assertRaisesRegex(ValueError, "study grid"):
                trees.read_grid(root, frame, shifted)
        with self.assertRaisesRegex(ValueError, "path"):
            trees.read_grid(root, {"values": {"path": "outside.tif"}}, area)

    def test_yearly_scores_use_only_contemporaneous_surveys_and_mask_unselected_area(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        area = grid()
        area["mask"][0, 1] = False
        base = {"bounds": [-3, 36, -2, 37], "boundary": "approved"}
        def item(key, dates):
            return {"id": "eco-" + key, "frames": [{"captured": day, "value": v} for day, v in dates]}

        records = {
            "dynamics": {**base, "revision": "a", "fires": {}, "layers": [
                item("summer", [("2014-12-31", .60), ("2016-12-31", .60), ("2020-12-31", .15)])]},
            "structure": {**base, "revision": "b", "layers": [
                item("height", [("2014-12-31", 1), ("2020-07-01", 6)]),
                item("canopy", [("2019-07-01", 80), ("2020-07-01", 100)])]},
        }
        def read(root, frame, grid):
            shape = (1, 2) if frame["value"] < 1 else (3, 6)
            return np.full(shape, frame["value"], np.float32)

        self.enterContext(patch.object(trees, "read_manifest", return_value=base))
        self.enterContext(patch.object(trees, "approved_grid", return_value=area))
        self.enterContext(patch.object(trees, "product", side_effect=lambda r, key: records.get(key, {})))
        self.enterContext(patch.object(trees, "read_grid", side_effect=read))
        self.enterContext(patch.object(trees, "_pattern"))
        self.enterContext(patch.object(trees, "ArchiveWriter"))
        pack = self.enterContext(patch.object(trees, "pack_raster", return_value={}))
        trees.build(root, weights(height=25, canopy=50, summer=25), Mock())
        scores = {args[3]["year"]: args[2].ReadAsArray() for args, _ in pack.call_args_list
                  if args[1].startswith("eco-score-")}
        self.assertEqual(set(scores), {2014, 2019, 2020})
        for year, expected in ((2014, 50), (2019, 80), (2020, 75)):
            np.testing.assert_array_equal(scores[year][:, :3], expected)
            np.testing.assert_array_equal(scores[year][:, 3:], trees.NODATA)

    def test_canopy_gap_uses_latest_pre_fire_year_and_requires_full_three_by_three_blocks(self):
        area = grid()
        fire = "pilot"
        recovery = [{"fireId": fire, "captured": f"{year}-12-31"} for year in (2019, 2020, 2021, 2022)]
        dynamics = {"fires": {fire: {"start": "2019-07-13"}},
                    "layers": [{"id": "eco-recovery", "frames": recovery}]}
        cover = {year: {"year": year} for year in (2015, 2017, 2018, 2019, 2020, 2021)}
        def read(root, frame, grid):
            if "fireId" in frame:
                return np.array([[90., 80.]])
            year = frame["year"]
            values = np.full((3, 6), {2018: 20., 2020: 10., 2021: 30.}[year])
            if year == 2018:
                values[:, 3:] = 9
            if year == 2021:
                values[0, 0] = np.nan
            return values

        self.enterContext(patch.object(trees, "read_grid", side_effect=read))
        publish = self.enterContext(patch.object(trees, "_publish"))
        trees.discrepancy(None, None, {}, area, dynamics, cover, {})
        gaps = {args[5]: args[6] for args, _ in publish.call_args_list}
        self.assertEqual(set(gaps), {2020, 2021})
        np.testing.assert_equal(gaps[2020], [[40, np.nan]])
        np.testing.assert_equal(gaps[2021], [[np.nan, np.nan]])
        self.assertEqual(publish.call_args.kwargs["fire"], fire)
        publish.reset_mock()
        trees.discrepancy(None, None, {}, area, dynamics, {y: cover[y] for y in (2015, 2019, 2020)}, {})
        publish.assert_not_called()

    def test_sampling_balances_strata_respects_exclusions_and_splits_by_spatial_block(self):
        y, x = np.indices((300, 400))
        scores = ((x // 10) % 5 * 20).astype(float)
        scores[scores == 80] = 100
        scores[:30] = np.nan
        excluded, burned = x < 50, y < 150
        args = (scores, grid(), 2019, excluded, burned, "model")
        review = trees.sample_points(*args)
        self.assertEqual(trees.sample_points(*args), review)
        self.assertEqual(review["model"], "model")
        rows = review["samples"]
        self.assertEqual(len(rows), 300)
        self.assertEqual(len({s["stratum"] for s in rows}), 10)
        blocks, occupied = {}, set()
        for s in rows:
            _, col, row = s["id"].split("-")
            col, row = int(col), int(row)
            self.assertFalse(excluded[row, col])
            self.assertEqual(s["score"], scores[row, col])
            self.assertEqual(s["stratum"].startswith("Burned"), bool(burned[row, col]))
            self.assertNotIn((col // 10, row // 10), occupied)
            occupied.add((col // 10, row // 10))
            block = (col // 100, row // 100)
            self.assertEqual(blocks.setdefault(block, s["holdout"]), s["holdout"])
        self.assertEqual(set(blocks.values()), {True, False})
        self.assertEqual(trees.sample_points(scores, grid(), 2019, x >= 0, burned, "model")["samples"], [])
