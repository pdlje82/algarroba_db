"""Exercise municipal clipping, retained studies and an offline before/after build."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import read_manifest, read_record, write_record
from regional_fire_data import (EVENTS, REGIONAL_FIRES, comparison_archive, event_key,
                                regional_fire_status, regional_wildfires)
from wildfire_data import CATALOG


class RegionalFireReadTests(unittest.TestCase):
    def test_strict_asset_routing(self):
        key = event_key("alhama-2014-03-25")
        asset = f"regional-fire-{key}-change-0011223344556677"
        self.assertEqual(comparison_archive(asset), EVENTS / key / "pair.sqlite")
        for bad in (asset + "x", "../" + asset, asset.replace(key, ".."), "wildfire-ndvi-change-test"):
            self.assertIsNone(comparison_archive(bad))

    def test_legacy_only_and_regional_catalogues(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base = {"boundary": {}}
            props = {"id": "test", "studyAreaHa": 14.5, "eventRevision": "old"}
            legacy = {"id": "test", "properties": props, "sourceGeometry": {}}
            (root / CATALOG).parent.mkdir(parents=True)
            write_record(root / CATALOG, {**base, "features": [legacy]})
            self.assertFalse(regional_fire_status(root)["available"])
            data = regional_wildfires(root, base)
            self.assertNotIn("sourceGeometry", data["features"][0])
            self.assertNotIn("parts", data)
            (root / REGIONAL_FIRES).parent.mkdir(parents=True)
            write_record(root / REGIONAL_FIRES, {"features": [{"id": "test", "properties": {**props, "studyAreaHa": 18}}]})
            self.assertEqual(regional_fire_status(root)["count"], 1)
            data = regional_wildfires(root, base)
            self.assertEqual(data["features"][0]["properties"]["studyAreaHa"], 18)
            self.assertEqual(data["analysis"]["test"]["areaHa"], 14.5)
            self.assertEqual(read_record(root / CATALOG)["features"], [legacy])


def rectangle(west, east, south=36.94, north=36.96):
    return {"type": "Polygon", "coordinates": [[[west, south], [east, south],
            [east, north], [west, north], [west, south]]]}


class RegionalFireGISTests(unittest.TestCase):
    def setUp(self):
        try:
            from osgeo import ogr
        except ImportError as error:
            self.skipTest(f"Run with QGIS Python. {error}")
        import regional_fire_catalog as catalogue
        self.catalogue = catalogue
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        path = self.root / "regional" / "municipalities.geojson"
        path.parent.mkdir(parents=True)
        features = [{"geometry": rectangle(x, x + .01),
                     "properties": {"id": code, "name": code, "proposed": code != "C"}}
                    for code, x in [("A", -2.64), ("B", -2.63), ("C", -2.62)]]
        write_record(path, {"features": features})
        self.study, self.areas, names, self.base = catalogue.municipalities(self.root)
        self.assertEqual(set(names), {"A", "B"})

    def test_pilots_survive_deduplication_and_recover_original_unclipped_land(self):
        c = self.catalogue
        shape = rectangle(-2.635, -2.618, 36.945, 36.955)
        for day, expected in (("2014-03-25", c.ALHAMA), ("2019-07-13", c.TERQUE)):
            record = {"geometry": shape, "fields": {"fecha": day}}
            old = c.from_rediam(self.areas["A"], record, int(day[:4]))
            current = c.restore(self.study, old)
            copy = {**current, "id": "other", "properties": {**current["properties"], "id": "other"}}
            self.assertEqual(c.merge_events([current, copy], [old]), [current])
            self.assertEqual(current["id"], expected)
            parts = c.overlaps(current, self.areas)
            self.assertEqual([part["id"] for part in parts], ["B", "A"])
            self.assertTrue(all("geometry" in p and "coordinates" in p for p in parts))
            self.assertGreater(current["properties"]["studyAreaHa"], old["properties"]["studyAreaHa"])
            self.assertGreater(current["properties"]["mappedAreaHa"], current["properties"]["studyAreaHa"])
            self.assertAlmostEqual(sum(part["ha"] for part in parts), current["properties"]["studyAreaHa"], places=2)

    def test_comparison_build_is_local_resumable_and_tied_to_perimeter_revision(self):
        import numpy as np
        import regional_fire_comparison as pair
        event = self.catalogue.from_rediam(self.study, {
            "geometry": rectangle(-2.638, -2.623, 36.945, 36.955),
            "fields": {"fecha": "2014-03-25"}}, 2014)
        key = event["id"]
        target = self.root / REGIONAL_FIRES
        target.parent.mkdir(parents=True)
        write_record(target, {"features": [event]})

        def candidates(source, first, last, platform):
            return [{"date": day, "platform": "landsat-8", "source": "landsat",
                     "id": "test_200034_" + day, "datetime": day + "T10:00:00Z"}
                    for day in ("2014-03-23", "2014-04-08") if str(first) <= day <= str(last)]

        def read(source, scene, grid):
            value = .6 if scene["date"] == "2014-03-23" else .25
            return np.full_like(grid["mask"], value, dtype=np.float32)

        with (patch.object(pair.FireObservations, "candidates", candidates),
              patch.object(pair.FireObservations, "read", read)):
            result = pair.build(self.root, key, lambda **kwargs: None)
        self.assertTrue(result["requestedPilotDates"])
        option = result["options"][0]
        self.assertEqual(option["meanChange"], -.35)
        self.assertEqual(option["pairedPercent"], 100)
        frame = option["frames"]["change"]
        archive = self.root / comparison_archive(frame["asset"])
        self.assertTrue((archive.parent / frame["values"]["path"]).is_file())
        self.assertEqual(read_manifest(archive)["comparisons"][key], result)
        with patch.object(pair, "choose_pair", side_effect=AssertionError("Must use saved pair")):
            self.assertEqual(pair.build(self.root, key, lambda **kwargs: None), result)
        legacy = {"features": [], "comparisons": {key: {"options": [{"id": "original"}]}}}
        with patch("regional_fire_data.wildfire_payload", return_value=legacy):
            data = regional_wildfires(self.root, {})
        self.assertEqual(data["comparisons"][key]["options"], [option, {"id": "original"}])
        self.assertTrue(data["analysis"][key]["regional"])
        event["properties"]["eventRevision"] = "changed"
        write_record(target, {"features": [event]})
        self.assertNotIn(key, regional_wildfires(self.root, {})["comparisons"])
