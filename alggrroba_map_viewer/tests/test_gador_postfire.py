"""Do not promote a landmark or reconstructed overlap to a treatment area."""
import json
from pathlib import Path
import sys
import unittest

VIEWER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VIEWER))


class PostfireDataTests(unittest.TestCase):
    def test_records_are_dated_to_works_and_traceable(self):
        data = json.loads((VIEWER / "data/gador-postfire.geojson").read_text(encoding="utf-8"))
        hill, overlap = data["features"]
        self.assertEqual(hill["geometry"]["type"], "Point")
        self.assertEqual(hill["properties"]["start"], "2016-11-01")
        self.assertEqual(hill["properties"]["evidence"], "location")
        self.assertIn("openstreetmap.org", hill["properties"]["mapUrl"])
        props = overlap["properties"]
        self.assertEqual(props["start"], "2022-04-01")
        self.assertEqual(props["evidence"], "context")
        self.assertEqual(len(props["forests"]), 3)
        self.assertIn("EMSR370", props["fireSource"])
        self.assertIn("REDIAM", props["mapSource"])


try:
    from osgeo import ogr
except ImportError:
    ogr = None


@unittest.skipUnless(ogr, "Requires QGIS Python")
class PostfireReconstructionTests(unittest.TestCase):
    def test_only_affected_parts_of_named_forests_are_used(self):
        import gador_postfire as model
        from geodata import rectangle, transform_geometry

        def strip(left, right):
            return rectangle((525000+left, 4080000, 525000+right, 4080100))

        burn = transform_geometry(strip(0, 400), 25830, 4326)
        fires = {"features": [{"id": "terque-2019-07-13", "geometry": json.loads(burn.ExportToJson()),
                 "properties": {"sourceRecordId": "EMSR370_AOI01_GRA", "sourceUrl": "https://example.org"}}]}
        # The three named forests overlap. A fourth, unnamed forest also burned.
        parcels = [{"properties": {"codigo_ja": code, "nombre": name},
                    "geometry": json.loads(strip(x, x+150).ExportToJson())}
                   for x, (code, name) in zip([-50, 50, 150, 300],
                                              [*model.FORESTS.items(), ("other", "Other")])]
        forests = {"features": parcels, "crs": {"properties": {"name": "EPSG:25830"}}}
        result = model.terque(forests, fires)
        self.assertEqual(result["properties"]["areaHa"], 3)
        self.assertEqual(result["properties"]["evidence"], "context")
        parcels.pop(1)
        with self.assertRaisesRegex(ValueError, "Missing"):
            model.terque(forests, fires)

    def test_a_renamed_hill_requires_review(self):
        import gador_postfire as model
        with self.assertRaisesRegex(ValueError, "landmark"):
            model.alhama({"elements": [{"type": "node", "id": model.HILL, "tags": {"name": "Other"}}]})
