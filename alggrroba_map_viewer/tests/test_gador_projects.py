"""Offline provenance and geometry checks for the Gádor project layer."""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gador_projects as projects


class ProjectTests(unittest.TestCase):
    def test_locations_do_not_claim_planting_boundaries(self):
        data = json.loads(projects.OUTPUT.read_text(encoding="utf-8"))
        self.assertEqual(data["type"], "FeatureCollection")
        rows = {f["properties"]["id"]: f for f in data["features"]}
        self.assertEqual(len(rows), len(data["features"]))
        self.assertEqual([f["properties"]["start"] for f in rows.values()],
                         sorted(f["properties"]["start"] for f in rows.values()))
        pins = {}
        for key, feature in rows.items():
            p = feature["properties"]
            self.assertEqual(p["group"], "projects")
            self.assertTrue(p["name"] and p["source"] and p["period"] and p["detail"])
            self.assertIn(p["url"].split("#")[0], projects.SOURCES.values())
            date.fromisoformat(p["start"])
            if p["evidence"] == "record":
                self.assertIsNone(feature["geometry"])
            else:
                self.assertEqual(p["evidence"], "location")
                self.assertEqual(feature["geometry"]["type"], "Point")
                self.assertIn(p["secondaryUrl"], projects.SOURCES.values())
                pins[key] = feature["geometry"]["coordinates"]
        self.assertEqual(pins, {
            "gador-castala": [-2.924156, 36.884721], "gador-zarba": [-2.649902, 36.915527],
            "gador-milano": [-2.589032, 36.949164], "gador-gatuna": [-2.593592, 36.936708],
        })
        self.assertEqual(rows["gador-north96"]["properties"]["status"], "Contract awarded")
        self.assertEqual(rows["gador-range96"]["properties"]["status"], "Regional total")
        self.assertEqual(rows["gador-alhama"]["properties"]["status"], "Municipal total")

    def test_planting_link_is_distinct_from_parking(self):
        page = ('<a href="https://goo.gl/maps/parque">zona de aparcamiento</a>'
                '<a href="https://goo.gl/maps/zona">Localizar <b>la zona de\nplantación</b></a>')
        redirect = "https://www.google.es/maps/search/36.936708,+-2.593592?shorturl=1"
        self.assertEqual(projects.planting_pin(page, "zona", redirect), [-2.593592, 36.936708])
        for code, url in [("parque", redirect), ("zona", "https://example.org/maps/search/37,-3")]:
            with self.assertRaises(ValueError):
                projects.planting_pin(page, code, url)

    def test_missing_or_changed_sources_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(projects, "fetch") as fetch:
            with self.assertRaises(FileNotFoundError):
                projects.catalogue(Path(folder), offline=True)
            fetch.assert_not_called()
            fetch.return_value = b"Unavailable"
            with self.assertRaisesRegex(ValueError, "alhama.pdf"):
                projects.catalogue(Path(folder))
            self.assertFalse(list(Path(folder).iterdir()))


if __name__ == "__main__":
    unittest.main()
