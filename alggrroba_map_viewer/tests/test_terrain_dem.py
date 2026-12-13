"""Tiny reference grids exercise the complete DEM worker without network access."""
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from PIL import Image
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run terrain tests with QGIS Python.") from error

import terrain_dem as dem
from geodata import NODATA, WORLD, make_raster, rectangle, transform_geometry


def decoded(blob):
    with Image.open(BytesIO(blob)) as tile:
        data = np.asarray(tile).astype(np.float32)
    return data[:, :, 0] * 256 + data[:, :, 1] + data[:, :, 2] / 256 - 32768


def synthetic(extent, cell):
    west, south, east, north = extent
    return np.full(((north - south) // cell, (east - west) // cell), 512 if cell == 5 else 256,
                   dtype=np.float32)


class TerrainTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_lossless_terrarium_across_channel_boundaries(self):
        values = np.array([[-12.25, 0, 255.996, 256, 3497.125]], dtype=np.float32)
        np.testing.assert_allclose(decoded(dem._encode(values)), values, atol=1/512)

    def test_source_geometry_and_nodata_validation(self):
        bounds = 534000, 4092000, 534080, 4092080
        data = np.zeros((4, 4), dtype=np.float32)
        self.assertEqual(dem._read_block(make_raster(bounds, data), bounds, 20).max(), 0)
        data[1, 2] = NODATA
        with self.assertRaisesRegex(ValueError, "Missing"):
            dem._read_block(make_raster(bounds, data), bounds, 20)
        with self.assertRaisesRegex(ValueError, "grid"):
            dem._read_block(make_raster(bounds, data), bounds, 5)

    def test_reuse_fetches_only_missing_extent_and_resumes_offline(self):
        bounds = 534000, 4092000, 534080, 4092080
        saved = self.root / "saved.tif"
        local = np.full((4, 4), 545, dtype=np.float32)
        local[1:3, 2:] = NODATA
        with gdal.Translate(str(saved), make_raster(bounds, local), format="GTiff"):
            pass
        with patch.object(dem, "_download", side_effect=synthetic) as fetch:
            path, status, count = dem._prepare_block(self.root, saved, 20, bounds)
            self.assertEqual((status, count), ("downloaded", 12))
            fetch.assert_called_once_with((534040, 4092020, 534080, 4092060), 20)
            with gdal.Open(str(path)) as src:
                values = src.ReadAsArray()
            np.testing.assert_array_equal(values, np.where(local == NODATA, 256, local))
            self.assertEqual(dem._prepare_block(self.root, None, 20, bounds)[1], "resumed")
            self.assertEqual(fetch.call_count, 1)

    def test_pause_resume_and_seamless_pyramid(self):
        study = rectangle((534400, 4090600, 535800, 4091500))
        boundary = json.loads(transform_geometry(study, 25830, 4326).ExportToJson())
        folder = self.root / "work"
        self.enterContext(patch.object(dem, "CONTEXT_METRES", 300))
        fetch = self.enterContext(patch.object(dem, "_download", side_effect=synthetic))

        def pause(stage, done, total, detail=""):
            if stage.startswith("Building") and done == 1:
                raise InterruptedError

        with self.assertRaises(InterruptedError):
            dem.build_dem(self.root, folder, boundary, pause)
        self.assertFalse((folder / "dem.sqlite").exists())
        self.assertTrue((folder / "dem.partial").is_file())
        fetch.reset_mock()
        metadata = dem.build_dem(self.root, folder, boundary, lambda *args: None)
        fetch.assert_not_called()
        self.assertEqual(metadata["encoding"], "terrarium")
        self.assertEqual(len(metadata["context"]["coordinates"]), 1)
        with closing(sqlite3.connect(folder / "dem.sqlite")) as db:
            zooms = sorted(z for (z,) in db.execute("SELECT DISTINCT z FROM tiles"))
            self.assertEqual(zooms, list(range(5, 16)))
            for (blob,) in db.execute("SELECT data FROM tiles"):
                grid = decoded(blob)
                self.assertEqual(grid.shape, (256, 256))
                self.assertGreaterEqual(grid.min(), 256)
                self.assertLessEqual(grid.max(), 512)
            # Sample across the study boundary on the same scanline. At 1x the
            # 5 m surface is untouched inside. The exterior transition is gradual.
            heights = []
            for east in range(534100, 534500, 10):
                proj = transform_geometry(rectangle((east, 4091000, east+1, 4091001)), 25830, 3857)
                west, _, south, _ = proj.GetEnvelope()
                x, y = (int(value * 256 * (1 << 15) / (2 * WORLD))
                        for value in (WORLD + west, WORLD - south))
                tile = db.execute("SELECT data FROM tiles WHERE z=15 AND x=? AND y=?",
                                  (x // 256, y // 256)).fetchone()
                heights.append(decoded(tile[0])[y % 256, x % 256])
            self.assertEqual((heights[0], heights[-1]), (256, 512))
            self.assertLess(np.abs(np.diff(heights)).max(), 35)
