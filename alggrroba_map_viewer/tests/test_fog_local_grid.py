"""Local fog terrain, including synthetic original GeoTIFFs in the GIS environment."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import write_record
import fog_local_grid as local
from regional_terrain import INDEX

try:
    from osgeo import gdal, osr
    from pyproj import Transformer
    from shapely import box
    from shapely.geometry import mapping
    from shapely.ops import transform
except ImportError:
    gdal = None


class LocalTerrain(unittest.TestCase):
    def test_estimate_and_limits_without_gis(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shape = dict(type="Polygon", coordinates=[[(-3, 37), (-2.999, 37), (-3, 37.001), (-3, 37)]])
        cost = local.estimate(root, shape, 5)
        self.assertIn("IGN", cost["blocked"])
        self.assertAlmostEqual(cost["cells"], 197, delta=1)
        self.assertEqual(local.estimate(root, shape, 30)["cells"], 5)
        with self.assertRaisesRegex(ValueError, "5 m or 30 m"):
            local.estimate(root, shape, 1)
        shape["coordinates"][0][1] = (-2, 37)
        self.assertIn("smaller", local.estimate(root, shape, 5)["blocked"])
        with self.assertRaises(InterruptedError):
            local._check(lambda: True)

    def test_physical_distances_and_aspect(self):
        # Elevation rises by 1 m per 5 m eastwards. Downslope faces west.
        slope, aspect = local._gradient(np.tile(np.arange(5, dtype="f"), (5, 1)), np.array([2]), np.array([2]))
        np.testing.assert_allclose(slope, np.degrees(np.arctan(.2)), atol=1e-5)
        np.testing.assert_allclose(aspect, 270)
        centre = np.array([400])
        dem = np.full((801, 801), 100., "f")
        dem[400, 406] += 12  # 30 m east, steeper than 35 m in 100 m
        dem[400, 800] += 150  # 2 km east, one of 32 relief samples
        cold, open_sky, partial = local._relief(dem, centre, centre, dem[centre, centre], lambda: False)
        np.testing.assert_allclose(open_sky, 7/8)
        np.testing.assert_allclose(cold, 1/32)
        self.assertEqual(partial, 0)


@unittest.skipIf(gdal is None, "Use QGIS Python to check native terrain and municipality clipping.")
class LocalGrid(unittest.TestCase):
    def setUp(self):
        osr.UseExceptions()
        gdal.UseExceptions()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = "a" * 20
        self.folder = self.root / INDEX.parent / key
        (self.folder / "heights").mkdir(parents=True)
        write_record(self.root / INDEX, dict(key=key))
        write_record(self.folder / "dem.json", dict(studyResolution=5))
        meta = dict(source="IGN MDT05", resolution=30, epsg=25830, revision="test-terrain",
                    bounds=[499860, 4080000, 500160, 4080300], width=10, height=10, missing=65535)
        write_record(self.folder / "terrain.json", meta)
        np.tile(np.array([312, 120, 450], dtype="<u2"), (10, 10, 1)).tofile(self.folder / "terrain.bin")
        inverse = Transformer.from_crs(25830, 4326, always_xy=True).transform

        def polygon(west, south, east, north):
            return mapping(transform(inverse, box(west, south, east, north)))

        # The western half of the polygon is active. The eastern half is excluded.
        self.geometry = polygon(499950, 4080100, 500050, 4080200)
        town = polygon(499850, 4080000, 500000, 4080300)
        write_record(self.root / "regional/municipalities.geojson",
                     dict(features=[dict(properties=dict(id="01"), geometry=town)]))

    def tile(self, west, cell=5):
        east = west + 150
        file = self.folder / "heights" / f"5-{west}-4080000-{east}-4080300.tif"
        projection = osr.SpatialReference()
        projection.ImportFromEPSG(25830)
        with gdal.GetDriverByName("GTiff").Create(str(file), 30, 60, 1, gdal.GDT_Float32) as src:
            src.SetProjection(projection.ExportToWkt())
            src.SetGeoTransform((west, cell, 0, 4080300, 0, -cell))
            band = src.GetRasterBand(1)
            band.SetDescription("IGN MDT05")
            band.SetUnitType("m")
            band.WriteArray(np.tile(100 + (west-499850)//5 + np.arange(30, dtype="f"), (60, 1)))

    def build(self, metres, stop=lambda: False):
        return local.grid(self.root, self.geometry, ["01"], metres, lambda *args: None, stop)

    def test_original_heights_across_tile_edge_and_reference(self):
        self.tile(499850)
        self.tile(500000)
        cost = local.estimate(self.root, self.geometry, 5)
        self.assertEqual((cost["blocked"], cost["terrainRevision"]), ("", "test-terrain"))
        cells, info = self.build(5)
        self.assertEqual(info["cells"], 200)
        self.assertEqual(len(info["provenance"]["tiles"]), 2)
        self.assertTrue(cells["inside"].all())
        self.assertTrue((cells["x"] < 500000).all())
        np.testing.assert_equal(cells["height"], 100 + (cells["x"]-499850)//5)
        np.testing.assert_allclose(cells["aspect"], 270)
        json.dumps(info, allow_nan=False)
        west, south, east, north = info["bounds"]
        self.assertEqual(east-west, info["width"]*5)
        self.assertEqual(north-south, info["height"]*5)
        self.assertTrue(np.all((cells["x"]-west) % 5 == 2.5))
        self.assertTrue(np.all((north-cells["y"]) % 5 == 2.5))
        import fog_grid
        regular = fog_grid.grid(self.root, self.geometry, ["01"], lambda *args: None)
        coarse, _ = self.build(30)
        for key in ("lon", "lat", "height", "aspect", "slope", "exposure", "cold"):
            np.testing.assert_array_equal(coarse[key], regular[key][regular["inside"]])

    def test_rejects_missing_or_misregistered_source_without_upsampling(self):
        with self.assertRaisesRegex(ValueError, "original 5 m"):
            self.build(5)
        self.tile(499850, cell=30)
        with self.assertRaisesRegex(ValueError, "Cannot verify"):
            self.build(5)
        with self.assertRaises(InterruptedError):
            self.build(5, lambda: True)


if __name__ == "__main__":
    unittest.main()
