"""An offline exercise of the complete municipal terrain job, including two separate pieces."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_record, write_record
from eco_api import DATA
import regional_terrain as regional
import terrain


class RegionalTerrainTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_invalid_key_cannot_redirect_legacy_terrain(self):
        root = self.root
        (root / regional.ROOT).mkdir(parents=True)
        write_record(root / regional.INDEX, {"key": "../../outside"})
        self.assertIsNone(regional.current(root))
        self.assertEqual(regional.surface_directory(root, "v=anything"), root / DATA)

    def test_full_job_and_municipality_filter_reuse(self):
        try:
            import numpy as np
            from osgeo import gdal
        except ImportError:
            self.skipTest("Run with QGIS Python.")
        import terrain_dem as dem
        from geodata import rectangle, transform_geometry, make_raster
        from eco_terrain import MISSING
        root = self.root

        def feature(code, west):
            polygon = transform_geometry(rectangle((west, 4090600, west+500, 4091300)), 25830, 4326)
            return {"properties": {"proposed": True, "id": code}, "geometry": json.loads(polygon.ExportToJson())}

        features = [feature("A", 534400), feature("B", 536000)]
        (root / "regional").mkdir()
        write_record(root / "regional/municipalities.geojson", {"features": features})
        with ArchiveWriter(root / "andarax.sqlite") as db:
            db.publish(dict(bounds=[], boundary=features[0]["geometry"], title="Original", base="base",
                            layers=[dict(id="base", frames=[])], start="", end="", coverage=[], revision="abc"))
        old = terrain.area(root)[1] / "heights"
        old.mkdir(parents=True)
        bounds = 534000, 4090000, 537000, 4092000
        data = np.full((400, 600), 595, dtype=np.float32)
        with gdal.Translate(str(old / "5-test.tif"), make_raster(bounds, data), format="GTiff"):
            pass

        def download(bounds, cell):
            self.assertEqual(cell, 20, "5 m data should come from the original terrain")
            w, s, e, n = bounds
            return np.full(((n-s)//cell, (e-w)//cell), 200, dtype=np.float32)

        self.enterContext(patch.object(dem, "CONTEXT_METRES", 200))
        fetch = self.enterContext(patch.object(dem, "_download", side_effect=download))
        all_cells = regional.build(root, lambda **kwargs: None)
        self.assertTrue(fetch.called)
        folder = regional.current(root)
        meta = terrain.terrain_status(root)["dem"]
        self.assertTrue(meta["regional"])
        self.assertEqual(meta["context"]["type"], "MultiPolygon")
        tile = meta["tiles"][0].format(z=5, x=15, y=12)
        self.assertEqual(terrain.terrain_tile(root, terrain.TILE_PATH.fullmatch(tile))[1], "image/png")
        self.assertFalse((root / DATA / "terrain.bin").is_file())
        with patch("regional_runtime.active", return_value=["A"]):
            part = regional.prepare_surface(root)
        self.assertLess(part["cells"], all_cells["cells"])
        self.assertEqual(regional.surface_directory(root, "v=" + part["revision"]), folder / "selected")
        self.assertEqual(regional.surface_directory(root, "v=" + all_cells["revision"]), folder)
        window = regional.sample(root, part)
        np.testing.assert_equal(window[..., 0][window[..., 0] != MISSING], 595)
        fetch.reset_mock()
        self.assertEqual(regional.build(root, lambda **kwargs: None), all_cells)
        fetch.assert_not_called()
        self.assertEqual(read_record(root / regional.INDEX)["ids"], ["A", "B"])
