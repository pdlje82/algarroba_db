"""Verify the bundled outlines and the reconstruction without network access."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

VIEWER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VIEWER))


class BundledPlantationTests(unittest.TestCase):
    def test_map_dates_and_inventory_provenance(self):
        data = json.loads((VIEWER / "data/gador-plantations.geojson").read_text(encoding="utf-8"))
        self.assertEqual(data["attribution"]["mask"]["site"], "ES6110008")
        self.assertEqual(len(data["features"]), 5)
        areas, ids = [], []
        for item in data["features"]:
            props = item["properties"]
            self.assertEqual(props["evidence"], "reconstructed")
            self.assertEqual(props["group"], "plantations")
            self.assertEqual(props["start"], "2001-01-01")
            self.assertIn("planting dates unknown", props["period"])
            self.assertEqual(item["geometry"]["type"], "MultiPolygon")
            areas.append(props["areaHa"])
            ids.extend(props["inventoryIds"])
        self.assertAlmostEqual(sum(areas), 7663.74, delta=.02)
        self.assertEqual(len(ids), 220)
        self.assertEqual(len(set(ids)), len(ids))


try:
    from osgeo import ogr
except ImportError:
    ogr = None


@unittest.skipUnless(ogr, "Requires QGIS Python")
class ReconstructionTests(unittest.TestCase):
    def setUp(self):
        import gador_plantations
        self.model = gador_plantations

    def test_classification_clipping_and_dissolve(self):
        from geodata import rectangle
        ds = ogr.GetDriverByName("Memory").CreateDataSource("")
        layer = ds.CreateLayer("stands", geom_type=ogr.wkbPolygon)
        for name in ("TIPESTR", "ID_FORARB", "POLIGON"):
            layer.CreateField(ogr.FieldDefn(name, ogr.OFTInteger))
        # Two adjacent planted stands, one ordinary forest of the same type,
        # then a plantation entirely outside the protected site.
        for i, kind in enumerate([2, 2, 1, 2]):
            feature = ogr.Feature(layer.GetLayerDefn())
            feature["TIPESTR"], feature["ID_FORARB"], feature["POLIGON"] = kind, 24, 11+i
            x = 525000 + i*100
            feature.SetGeometry(rectangle((x, 4080000, x+100, 4080100)))
            layer.CreateFeature(feature)
        result = self.model.reconstruct(layer, rectangle((525050, 4080000, 525280, 4080100)))
        stand, = result["features"]
        self.assertEqual(stand["properties"]["inventoryIds"], [11, 12])
        self.assertEqual(stand["properties"]["areaHa"], 1.5)
        self.assertEqual(len(stand["geometry"]["coordinates"]), 1)

    def test_bundled_boundaries_are_valid_and_disjoint(self):
        from geodata import transform_geometry
        data = json.loads(self.model.OUTPUT.read_text(encoding="utf-8"))
        shapes = []
        for feature in data["features"]:
            shape = ogr.CreateGeometryFromJson(json.dumps(feature["geometry"]))
            self.assertTrue(shape.IsValid())
            west, east, south, north = shape.GetEnvelope()
            self.assertTrue(-3 < west < east < -2.4 and 36.7 < south < north < 37.1)
            projected = transform_geometry(shape, 4326, 25830)
            self.assertAlmostEqual(feature["properties"]["areaHa"], projected.Area()/10000, delta=.03)
            for other in shapes:
                self.assertFalse(projected.Overlaps(other))
            shapes.append(projected)

    def test_offline_never_downloads_or_overwrites_wrong_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(self.model, "urlopen") as network:
            path = Path(folder)
            with self.assertRaises(FileNotFoundError):
                self.model.source(path, self.model.MFE, offline=True)
            cache = path / self.model.MFE[0]
            cache.write_bytes(b"partial")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.model.source(path, self.model.MFE, offline=True)
            self.assertEqual(cache.read_bytes(), b"partial")
            network.assert_not_called()
