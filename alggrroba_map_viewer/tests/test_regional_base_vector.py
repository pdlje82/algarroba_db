"""Exercise local regional vector rendering with miniature surveys, no external services."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from osgeo import ogr, gdal
except ImportError:
    raise unittest.SkipTest("QGIS Python required.")

from archive import ArchiveWriter, write_record
from geodata import ANALYSIS_CRS, crs, lonlat_bounds, rectangle, transform_geometry
import regional_base_vector as base


class RegionalVectorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        bounds = (530000, 4100000, 530800, 4100800)
        self.region = dict(utm=bounds, cutline=rectangle(bounds), bounds=lonlat_bounds(bounds), ids=["west","east"])
        features = []
        for i, code in enumerate(self.region["ids"]):
            x = 530000 + 400*i
            polygon = transform_geometry(rectangle((x,4100000,x+400,4100800)), ANALYSIS_CRS, 4326)
            features.append(dict(properties={"id":code}, geometry=json.loads(polygon.ExportToJson())))
        (self.root / "regional").mkdir()
        write_record(self.root / "regional/municipalities.geojson", {"features": features})
        self.events = []
        self.enterContext(patch.object(base, "fetch", side_effect=AssertionError("Unexpected network access")))

    def source(self, name, epsg, fields, records):
        path = self.root / (name + ".gpkg")
        with ogr.GetDriverByName("GPKG").CreateDataSource(str(path)) as ds:
            out = ds.CreateLayer("survey", crs(epsg), ogr.wkbUnknown)
            for field in fields:
                out.CreateField(ogr.FieldDefn(field, ogr.OFTString))
            for geometry, values in records:
                row = ogr.Feature(out.GetLayerDefn())
                for field, value in zip(fields, values):
                    if value is not None:
                        row.SetField(field, value)
                row.SetGeometry(transform_geometry(geometry, ANALYSIS_CRS, epsg))
                out.CreateFeature(row)
        return path

    def pack(self, key, paths):
        target = self.root / ("andarax.regional-" + key + ".sqlite")
        with (patch.object(base, "_sources", return_value=paths),
              patch.object(base, "_open", side_effect=lambda path, _: ogr.Open(str(path))),
              ArchiveWriter(target, resume=True) as db):
            results = base.pack(db, self.region, key, lambda *args: self.events.append(args))
            for item in results:
                for frame in item["frames"]:
                    self.assertTrue(frame["asset"].startswith("base-" + key + "-"))
                    self.assertTrue((self.root / frame["values"]["path"]).is_file())
                    self.assertTrue(db.db.execute("SELECT 1 FROM tiles WHERE asset=?", (frame["asset"],)).fetchone())
            return results

    def test_survey_reuse_only_requests_missing_strips(self):
        folder = self.root / "sources/reference/rediam-land-cover"
        folder.mkdir(parents=True)
        a = folder / "a.gpkg"
        a.touch()
        write_record(folder / "subsets.json", {"bounds":[530100,4100000,530500,4100800], "parts":[a.name]})
        with patch.object(base, "download_land_cover", return_value=[folder / "b.gpkg"]) as download:
            parts = base._sources(self.root, self.region, "land", lambda *args: None)
        self.assertIn(a, parts)
        self.assertEqual(download.call_count, 2)
        self.assertEqual([call.args[1] for call in download.call_args_list], [
            (530000,4100000,530100,4100800), (530500,4100000,530800,4100800)])

    def test_orchards_keep_unknown_distinct_and_resume(self):
        fields = ["OBJECTID", *base.FIELDS.values()]
        records = []
        for i, value in enumerate(["101: OLIVAR", "211: PASTIZAL", "0", None]):
            x = 530000 + 200*i
            records.append((rectangle((x,4099900,x+200,4100900)), [str(i)] + ["211: PASTIZAL"]*5 + [value]))
        path = self.source("land", ANALYSIS_CRS, fields, records)
        results = self.pack("land", [path, path])
        self.assertEqual(results, self.pack("land", [path, path]))
        surveys, orchards = results
        self.assertEqual([row["year"] for row in surveys["frames"]], list(base.FIELDS))
        self.assertEqual(surveys["values"]["featureCount"], 4)
        self.assertEqual(surveys["frames"][0]["coverage"], 100)
        self.assertEqual(surveys["frames"][-1]["coverage"], 50)
        coverage = surveys["frames"][-1]["municipalCoverage"]
        self.assertEqual(coverage["west"], {"cells":3200,"valid":3200})
        self.assertEqual(coverage["east"], {"cells":3200,"valid":0})
        self.assertEqual(orchards["id"], "eco-orchards")
        with gdal.Open(str(self.root / orchards["frames"][0]["values"]["path"])) as raster:
            self.assertEqual(raster.ReadAsArray()[0, ::20].tolist(), [1, 0, 255, 255])
            self.assertEqual(raster.GetRasterBand(1).GetNoDataValue(), 255)

    def test_both_provincial_soil_schemas_retain_sources(self):
        a = self.source("almeria", 23030, ["NOM_D1_90"], [(rectangle((529950,4099900,530400,4100900)), ["Unit A"])])
        b = self.source("granada", 23030, ["NOMDOM1"], [(rectangle((530400,4099900,530900,4100900)), ["Unit B"])])
        soils, = self.pack("soils", [a,b])
        self.assertEqual(soils, self.pack("soils", [a,b])[0])
        self.assertEqual(soils["frames"][0]["coverage"], 100)
        with ogr.Open(str(self.root / soils["values"]["path"])) as ds:
            self.assertEqual([f.GetField("dominant") for f in ds.GetLayer()], ["Unit A","Unit B"])

    def test_watercourse_connections_are_deduplicated_and_clipped(self):
        line = ogr.CreateGeometryFromWkt("LINESTRING(529500 4100100,531000 4100100)")
        source = self.source("water",4326,["id","nombre"],[(line,["A","river"])])
        rivers, = self.pack("rivers",[source,source])
        self.assertEqual(rivers["values"]["featureCount"],1)
        self.assertEqual(rivers["frames"][0]["municipalCoverage"]["west"]["features"],1)
        self.assertNotIn("coverage",rivers["frames"][0])
        with ogr.Open(str(self.root / rivers["values"]["path"])) as ds:
            row = ds.GetLayer().GetNextFeature()
            self.assertEqual(row.GetField("nombre"),"river")
            self.assertAlmostEqual(row.GetGeometryRef().Length(),800,places=2)
