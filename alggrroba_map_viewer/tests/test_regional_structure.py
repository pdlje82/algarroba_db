"""Exercise scoped structural products without touching the map archive or the network."""
import json
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import read_manifest, readonly, write_record
from regional_fire_data import REGIONAL_FIRES
import regional_structure as module


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / REGIONAL_FIRES).parent.mkdir(parents=True)
        self.catalog = self.root / REGIONAL_FIRES

    def test_strict_ids_and_scope(self):
        for key in ("eco-height", "regional-tree-../structure", "regional-tree-0000000000000000-height.foo"):
            self.assertIsNone(module.asset_archive(key))
        for ids, event in (([], None), (["unknown"], None), (["one", "two"], None), ([], "missing")):
            with self.assertRaises(ValueError):
                module._scope(self.root, ids, event)

    def test_saved_coverage_and_height_support_both_scope_types(self):
        try:
            import numpy as np
            from osgeo import gdal
        except ImportError:
            self.skipTest("Run with QGIS Python.")
        from eco_structure_crops import FOLDER, save_tif
        from geodata import rectangle, transform_geometry

        r, c = 155, 340
        west, north = 100000 + c*1280, 4290000 - r*1280
        bounds = (west, north-1280, west+1280, north)
        clip = (west+100, north-900, west+900, north-100)
        shape = json.loads(transform_geometry(rectangle(clip), 25830, 4326).ExportToJson())
        area = {"geometry": shape, "properties": {"proposed": True, "id": "A", "name": "Test town"}}
        event = {"geometry": shape, "id": "event", "properties": {"name": "Burn", "start": "2019-01-02", "eventRevision": "v1"}}
        write_record(self.catalog, {"features": [event], "parts": {"event": [{"id": "A"}]}})
        write_record(self.root / "regional/municipalities.geojson", {"features": [area]})
        original = self.root / FOLDER
        source = original / f"chm2020/{r}-{c}.tif"
        save_tif(source, bounds, np.full((128,128), 6, np.float32), "Canopy height", "m")
        save_tif(original / "su/2020-sample/cover.tif", bounds, np.full((128,128), 50, np.float32), "Crown cover", "%")
        before = source.read_bytes()
        with patch("eco_structure_survey.second_height", side_effect=AssertionError("Must reuse the saved tiles")):
            for fire in ("event", None):
                study = module.build(self.root, ["A"], fire, lambda **kwargs: None)
                self.assertEqual(len(study["layers"]), 4)
                for layer in study["layers"]:
                    frame = layer["frames"][0]
                    file = self.root / module.asset_archive(layer["id"])
                    self.assertEqual(read_manifest(file)["scope"]["fire"], fire)
                    self.assertEqual(file, self.root / module.asset_archive(frame["asset"]))
                    self.assertEqual(frame["year"], 2020)
                    self.assertTrue((file.parent / frame["values"]["path"]).is_file())
                    if layer["id"].endswith("-score"):
                        from server import Handler
                        with closing(readonly(file)) as db:
                            z, x, y, tile = db.execute("SELECT z,x,y,data FROM tiles WHERE asset=? LIMIT 1",
                                                       (frame["asset"],)).fetchone()
                        request = Mock()
                        request.server.archives = self.root
                        Handler.get_tile(request, "andarax", study["revision"], frame["asset"], (z, x, y))
                        request.json.assert_not_called()
                        self.assertEqual(request.respond.call_args.args[:2], (200, tile))
                        with gdal.Open(str(file.parent / frame["values"]["path"])) as src:
                            data = src.ReadAsArray()
                        # Crown cover 50%, height 6 m = full height evidence.
                        np.testing.assert_allclose(data[data >= 0], 70)
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse((self.root / "andarax.eco-structure.sqlite").exists())

        def layers(code):
            return module.attach(self.root, {"regional": {"ids": [code]}, "layers": []})["layers"]

        self.assertEqual(len(layers("A")), 8)
        self.assertFalse(layers("B"))
        event["properties"]["eventRevision"] = "v2"
        write_record(self.catalog, {"features": [event]})
        self.assertEqual(len(layers("A")), 4, "A changed fire boundary invalidates only its own analysis.")

    def test_unmatched_evidence_is_never_carried_between_years(self):
        try:
            import numpy as np
            from osgeo import gdal
        except ImportError:
            self.skipTest("Run with QGIS Python.")
        shape = {"type": "Polygon", "coordinates": [[[-2.65, 36.95], [-2.64, 36.95],
            [-2.64, 36.96], [-2.65, 36.96], [-2.65, 36.95]]]}
        area = {"geometry": shape, "properties": {"proposed": True, "id": "B", "name": "Test"}}
        write_record(self.root / "regional/municipalities.geojson", {"features": [area]})

        def missing(root, grid, mask, progress):
            return np.where(mask, np.float32(3), np.float32(-9999))

        with patch("eco_structure_survey.second_height", side_effect=missing) as second:
            study = module.build(self.root, ["B"], None, lambda **kwargs: None)
        # Windows can give TemporaryDirectory a short 8.3 path to the same folder.
        self.assertEqual(second.call_args.args[0], self.root.resolve() / module.ROOT / "shared")
        self.assertEqual(len(study["layers"]), 3)
        for layer in study["layers"]:
            self.assertEqual([frame["year"] for frame in layer["frames"]], [2020])
            if layer["id"].endswith("-support"):
                frame = layer["frames"][0]
                folder = (self.root / module.asset_archive(frame["asset"])).parent
                with gdal.Open(str(folder / frame["values"]["path"])) as src:
                    data = src.ReadAsArray()
                np.testing.assert_allclose(data[data >= 0], 40)
