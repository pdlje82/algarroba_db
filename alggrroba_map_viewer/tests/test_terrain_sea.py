"""Verify the bundled coastline without reading the user's map archive."""
import json
from pathlib import Path
import unittest

try:
    from shapely.geometry import Point, shape
except ImportError as error:
    raise unittest.SkipTest("Run coastline tests with QGIS Python.") from error


class SeaTests(unittest.TestCase):
    def test_sea_context_preserves_land_and_islands(self):
        path = Path(__file__).resolve().parents[1] / "src" / "mediterranean.json"
        sea = shape(json.loads(path.read_bytes())["geometry"])
        self.assertTrue(sea.is_valid)
        for location, water, land in [
            ("Western coast", (-3.3, 36.6), (-3.52, 36.83)),
            ("Bay of Almería", (-2.45, 36.78), (-2.46, 36.84)),
            ("Eastern coast", (-1.68, 37.14), (-1.75, 37.33)),
            ("Isla de Alborán", (-3.04, 35.94), (-3.03518, 35.93963)),
        ]:
            with self.subTest(location=location):
                self.assertTrue(sea.contains(Point(*water)))
                self.assertFalse(sea.contains(Point(*land)))
