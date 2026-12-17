"""Display choices stay with each saved probe or region."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from map_notes import MAP_NOTES, NoteConflict, read_notes, store_note


POINT = {"type": "Point", "coordinates": [-2.572, 36.955]}
ROI = {"type": "Polygon", "coordinates": [[[-2.58, 36.949], [-2.57, 36.95], [-2.572, 36.956], [-2.58, 36.949]]]}


class ProbeNotesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / MAP_NOTES
        self.legacy = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": "marker", "geometry": POINT, "properties": {"name": "Orchard"}},
            {"type": "Feature", "id": "roi", "geometry": ROI, "properties": {"name": "Slope"}},
        ]}
        self.path.write_text(json.dumps(self.legacy), encoding="utf-8")

    def test_existing_points_remain_intact_until_visibility_is_changed(self):
        original = self.path.read_bytes()
        self.assertEqual(read_notes(self.root), self.legacy)
        self.assertEqual(self.path.read_bytes(), original)
        store_note(self.root, {"action": "edit", "id": "marker", "showValue": False})
        stored = read_notes(self.root)["features"]
        self.assertEqual(stored[0]["properties"], {"name": "Orchard", "showValue": False})
        self.assertEqual(stored[0]["geometry"], POINT)
        self.assertEqual(stored[0]["id"], "marker")
        self.assertEqual(stored[1], self.legacy["features"][1])

    def test_preferences_persist_independently_across_edits(self):
        store_note(self.root, {"action": "add", "id": "new", "name": "Well", "geometry": POINT,
                              "showSymbol": False, "showValue": True})
        store_note(self.root, {"action": "edit", "id": "new", "showValue": False})
        moved = {"type": "Point", "coordinates": [-2.581, 36.995]}
        store_note(self.root, {"action": "edit", "id": "new", "name": "Tank", "geometry": moved})
        point = read_notes(self.root)["features"][-1]
        self.assertEqual(point["geometry"], moved)
        self.assertEqual(point["properties"], {"name": "Tank", "showSymbol": False, "showValue": False})
        store_note(self.root, {"action": "edit", "id": "new", "showSymbol": True})
        self.assertEqual(read_notes(self.root)["features"][-1]["properties"],
                         {"name": "Tank", "showSymbol": True, "showValue": False})
        store_note(self.root, {"action": "remove", "id": "new"})
        with self.assertRaises(NoteConflict):
            store_note(self.root, {"action": "edit", "id": "new", "showSymbol": True})
        self.assertEqual(read_notes(self.root), self.legacy)

    def test_region_visibility_survives_rename_and_redraw_without_changing_probes(self):
        store_note(self.root, {"action": "edit", "id": "roi", "showLabel": False})
        store_note(self.root, {"action": "edit", "id": "roi", "showSymbol": False})
        moved = {"type": "Polygon", "coordinates": [[[-3, 37], [-2, 37], [-3, 38], [-3, 37]]]}
        store_note(self.root, {"action": "edit", "id": "roi", "name": "Slope 2", "geometry": moved})
        point, region = read_notes(self.root)["features"]
        self.assertEqual(point, self.legacy["features"][0])
        self.assertEqual(region["geometry"], moved)
        self.assertEqual(region["properties"], {"name": "Slope 2", "showLabel": False, "showSymbol": False})
        store_note(self.root, {"action": "edit", "id": "roi", "showSymbol": True})
        self.assertEqual(read_notes(self.root)["features"][1]["properties"],
                         {"name": "Slope 2", "showLabel": False, "showSymbol": True})

    def test_invalid_options_cannot_change_saved_data(self):
        original = self.path.read_bytes()
        for field in ("showValue", "showSymbol"):
            for value in (0, 1, None, "false", {}, []):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    store_note(self.root, {"action": "edit", "id": "marker", field: value})
        for payload in [
                {"action": "edit", "id": "roi", "showSymbol": 0},
                {"action": "edit", "id": "roi", "showLabel": "no"},
                {"action": "edit", "id": "marker", "showLabel": True},
                {"action": "edit", "id": "roi", "showValue": True},
                {"action": "add", "id": "new", "name": "Slope", "geometry": ROI, "showValue": True},
                {"action": "add", "id": "new", "name": "Well", "showValue": True},
                {"action": "remove", "id": "marker", "showValue": True},
                {"action": "edit", "id": "marker", "unknown": True}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                store_note(self.root, payload)
        self.assertEqual(self.path.read_bytes(), original)
