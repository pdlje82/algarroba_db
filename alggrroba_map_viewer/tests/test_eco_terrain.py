"""Directional terrain filters and the browser's packed study-grid format."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal
    from geodata import make_raster
    import eco_terrain as terrain
except ImportError as error:
    raise unittest.SkipTest("QGIS Python and GDAL required.") from error


class TerrainFilterTests(unittest.TestCase):
    def test_downslope_bearings_and_padded_differences(self):
        y, x = np.indices((4, 4))
        mask = np.array([[True, True], [False, True]])
        for plane, bearing in ((y, 0), (-x, 900), (-y, 1800), (x, 2700)):
            with self.subTest(bearing=bearing):
                a = terrain.derive(100 + plane*30, mask)
                np.testing.assert_array_equal(a[mask, 2], bearing)
                np.testing.assert_array_equal(a[mask, 1], 450)
                np.testing.assert_array_equal(a[~mask], terrain.MISSING)
        z = np.full((4, 4), 500)
        z[0, 1] = -9999
        a = terrain.derive(z, mask)
        np.testing.assert_array_equal(a[0, 0], terrain.MISSING)
        self.assertEqual(terrain.sectors(a)[1, 1], 8)
        with self.assertRaises(ValueError):
            terrain.derive(z[1:], mask)

    def test_boundary_angles_flat_threshold_and_inclusive_limits(self):
        a = np.array([[100, 50, angle] for angle in (0, 224, 225, 675, 1125, 1575, 2025, 2475, 2925, 3375)]
                     + [[100, 49, 0], [65535] * 3], dtype="<u2")
        np.testing.assert_equal(terrain.sectors(a), [0, 0, 1, 2, 3, 4, 5, 6, 7, 0, 8, -1])
        opts = {"directions": [8], "minElevation": 100, "maxElevation": 100, "maxSlope": 5}
        np.testing.assert_equal(np.flatnonzero(terrain.subsets(a, opts)["roi"]), [10])
        compare = terrain.subsets(a, {**opts, "minSlope": 5}, True)
        np.testing.assert_equal(np.flatnonzero(compare["roi"]), np.arange(10))
        np.testing.assert_equal(np.flatnonzero(compare["north"]), [0, 1, 2, 8, 9])
        np.testing.assert_equal(np.flatnonzero(compare["south"]), [4, 5, 6])
        self.assertFalse(terrain.subsets(a, {"directions": []})["roi"].any())

    def test_mean_bearing_handles_north_wrap_and_flat_cells(self):
        a = np.array([[20, 100, 3590], [40, 100, 10], [60, 10, 1800], [65535] * 3], dtype="<u2")
        self.assertEqual(terrain.summary(a), {"elevation": 40, "slope": 7, "aspect": 0, "cells": 3})
        self.assertIsNone(terrain.summary(a[2:])["aspect"])
        self.assertIsNone(terrain.summary(a[-1:])["elevation"])
        self.assertIsNone(terrain.summary(np.array([[20, 100, 900], [20, 100, 2700]]))["aspect"])

    def test_invalid_parameters_are_rejected(self):
        for opts in ([], {"other": 1}, {"minElevation": 1000, "maxElevation": 999}, {"directions": [-1]},
                     {"directions": [False]}, {"directions": ["N"]}, {"directions": [9]},
                     {"minSlope": -1}, {"maxSlope": 91}, {"minSlope": float("inf")}, {"maxElevation": None}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                terrain.validate(opts)

    def test_build_reuse_and_repair_packed_terrain_from_local_five_metre_tile(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        heights = root / "heights"
        heights.mkdir()
        grid = {"width": 2, "height": 2, "mask": np.array([[True, False], [True, True]]),
                "bounds": [500000, 4100000, 500060, 4100060]}
        self.enterContext(patch.object(terrain, "area", return_value=({"boundary": "fixture"}, root)))
        self.enterContext(patch.object(terrain, "approved_grid", return_value=grid))
        with self.assertRaisesRegex(ValueError, "5 m"):
            terrain.prepare(root)
        values = np.repeat([500, 530, 560, 590], 6)[:, None] * np.ones((24, 24), np.float32)
        raster = make_raster((499970, 4099970, 500090, 4100090), values.astype(np.float32))
        with gdal.Translate(str(heights / "5-test.tif"), raster, format="GTiff"):
            pass
        meta = terrain.prepare(root)
        self.assertEqual(meta["cells"], 3)
        self.assertEqual(meta["bytes"], 24)
        nw, ne, se, sw = meta["corners"]
        self.assertLess(nw[0], ne[0])
        self.assertGreater(ne[1], se[1])
        self.assertLess(sw[0], se[0])
        with patch.object(terrain, "_elevation", side_effect=AssertionError("Should reuse terrain")):
            data = terrain.load(root, grid)
        np.testing.assert_equal(data, [[530, 450, 0], [65535] * 3, [560, 450, 0], [560, 450, 0]])
        (root / terrain.BINARY).write_bytes(b"partial")
        np.testing.assert_equal(terrain.load(root, grid), data)
        with self.assertRaisesRegex(ValueError, "study grids"):
            terrain.load(root, {**grid, "width": 3})
