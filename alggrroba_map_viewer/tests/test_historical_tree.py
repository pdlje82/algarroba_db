"""Small 30 m grids exercise historical models without modifying detailed maps."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from osgeo import gdal, osr
    from geodata import NODATA, crs, lonlat_bounds, rectangle, transform_geometry
    from eco_structure_crops import save_tif
except ImportError as error:
    raise unittest.SkipTest("QGIS Python is required.") from error

import historical_tree as h
from historical_tree_sources import decode, products
from archive import ArchiveWriter, read_manifest, write_record
from eco_api import PRODUCTS


class Inputs(unittest.TestCase):
    def test_csic_scale_nodata_and_ids(self):
        item = dict(producto="sat", variable="H", region="61", anyo=2008, nodata=65535,
                    bandas=[dict(n=1, nombre="H", escala=.001, offset=0)], crs="EPSG:32630",
                    res_m=30, fichero="ForVar_Sat/CCAA_61_H_XGB_2008.cog")
        self.assertEqual(list(products({"capas":[item, dict(item, region="62"),dict(item, anyo=2007)]})),[item])
        np.testing.assert_allclose(decode(np.array([0,1250,65535,300]), np.array([1,1,1,0], bool), item),
                                   [0,1.25,NODATA,NODATA])
        with self.assertRaises(ValueError):
            list(products({"capas":[dict(item, fichero="../bad.cog")]}))

    def test_structural_sources_priorities_and_unknowns(self):
        x = np.nan
        source = {"csic-canopy":[0,x,x,x,x,x,x], "clms":[90,15,30,x,x,x,x], "gfcc-dated":[80,10,10,30,x,x,x],
                  "csic-height":[2,x,x,x,x,x,x], "glad":[5,5,0,x,x,x,x], "gpw":[2,2,2,2,2,x,x],
                  "summer":[.6]*7}
        source = {k:np.array(v, np.float32) for k,v in source.items()}
        fine = {"height":np.array([3,5,x,x,x,x,x]), "canopy":np.array([40,40,x,x,x,x,x])}
        data, tags, proxy = h._select(2010,source,fine)
        np.testing.assert_allclose(data["canopy"],[0,40,30,30,x,x,x],equal_nan=True)
        np.testing.assert_allclose(data["height"],[2,5,0,x,2,x,x],equal_nan=True)
        self.assertIn(h.PROXY,tags["height"])
        np.testing.assert_array_equal(proxy, [False]*4+[True,False,False])
        score, quality = h.HISTORY.combine(data, h.DEFAULTS)
        self.assertTrue(np.isnan(score[-1]) and np.isnan(quality[-1]))
        self.assertTrue(np.isfinite(score[2]))
        self.assertLessEqual(quality[4],40)
        strict, _ = h.HISTORY.combine(data, h.DEFAULTS, require_all=True)
        self.assertFalse(np.isfinite(strict).any())

    def test_dated_scenes_supersede_the_mixed_epoch(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / h.FOLDER).mkdir(parents=True)
        (root / "andarax.sqlite").touch()
        (root / h.OUTLINE).touch()
        for filename in ("gfcc-2010", "gfcc-dated-2009", "gfcc-2015", "gpw-2013", "csic-canopy-2007"):
            (root/h.FOLDER/(filename+".tif")).touch()
        self.assertEqual(h.available_years(root),[2009,2013,2015])
        self.assertEqual(h.available_years(root, weights=dict(h.DEFAULTS,height=0)),[2009,2015])
        self.assertEqual(h.available_years(root, require_all=True),[])

    def test_10m_requires_five_finite_samples(self):
        a = np.arange(18,dtype=np.float32).reshape(2,9)
        a[0,5:] = np.nan
        a[1,4:] = np.nan
        np.testing.assert_allclose(h._average(a), [2,np.nan], equal_nan=True)


class Publication(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        b = self.bounds = (500010,4099800,501210,4100400)
        boundary = json.loads(transform_geometry(rectangle((b[0]+1,b[1]+1,b[2]-1,b[3]-1)),25830,4326).ExportToJson())
        (self.root / h.FOLDER).mkdir(parents=True)
        write_record(self.root / h.OUTLINE, {"features":[dict(geometry=boundary,properties=dict(proposed=True))]})
        with ArchiveWriter(self.root/"andarax.sqlite") as db:
            db.publish(dict(base="map", title="Fixture", start="2008", end="2023", boundary=boundary,
                            bounds=lonlat_bounds(b),layers=[dict(id="map",frames=[])],coverage=[], revision="a"))
        self.old = self.root / PRODUCTS["trees"]
        self.old.write_bytes(b"untouched")
        self.archive = self.root / PRODUCTS["history"]
        save_tif(self.root / h.FOLDER / "glad-2008.tif", b,np.full((20,40),3.5,np.float32),"GLAD","m")
        fine = np.full((60,120),25,np.float32)
        fine[:3,:3] = np.arange(9).reshape(3,3)*10
        save_tif(self.root / h.SHARED / "canopy/2019/500010-4099800-501210-4100400.tif", b,fine,"Crown","%")
        self.enterContext(patch("historical_tree_sources.urlopen",side_effect=AssertionError("Must remain offline")))

    def test_publish_preview_reuse_and_model_isolation(self):
        h.build(self.root, h.DEFAULTS, Mock())
        manifest = read_manifest(self.archive)
        a,b = manifest["layers"]
        self.assertEqual((a["resolution"], b["resolution"]), (30,30))
        self.assertEqual([f["year"] for f in a["frames"]], [2008,2019])
        self.assertEqual(sorted(manifest["vegetationCheck"]["years"]), ["2008", "2019"])
        self.assertEqual(a["frames"][0]["singleInputCoverage"],100)
        self.assertEqual(a["frames"][0]["completeInputCoverage"],0)
        projection = osr.CoordinateTransformation(crs(25830),crs(4326))
        lonlat = projection.TransformPoint(self.bounds[0]+2,self.bounds[3]-2)[:2]
        back = osr.CoordinateTransformation(crs(4326),crs(25830))
        for frame,value,quality in zip(a["frames"],(50,40),(30,45)):
            year = frame["year"]
            preview = h.sample(self.root, dict(year=year,point=lonlat),back,None)
            inputs = {k:np.array(v,np.float32) for k,v in preview["inputs"].items()}
            score,support = h.HISTORY.combine(inputs,h.DEFAULTS)
            self.assertAlmostEqual(score[0],value,places=4)
            self.assertAlmostEqual(support[0],quality,places=4)
            with gdal.Open(str(self.root/frame["values"]["path"])) as ds:
                self.assertEqual(ds.ReadAsArray()[0,0],value)
                self.assertEqual(ds.GetGeoTransform()[1],30)
        with patch.object(h,"_calculate",side_effect=AssertionError("Should reuse identical years")):
            h.build(self.root,h.DEFAULTS,Mock())
        h.build(self.root,dict(h.DEFAULTS,height=0),Mock())
        self.assertEqual([f["year"] for f in read_manifest(self.archive)["layers"][0]["frames"]],[2019])
        self.assertEqual(self.old.read_bytes(),b"untouched")
        with self.assertRaises(ValueError):
            h.build(self.root,h.DEFAULTS,Mock(),require_all=True)
        self.assertEqual(len(read_manifest(self.archive)["layers"][0]["frames"]),1)
