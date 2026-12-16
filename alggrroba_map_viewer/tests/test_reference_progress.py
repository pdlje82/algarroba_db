"""Report reference downloads separately from stored satellite frames."""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import regional
    import regional_vectors
except ImportError as error:
    raise unittest.SkipTest("QGIS Python required.") from error


class ReferenceProgressTests(unittest.TestCase):
    def test_slow_rediam_request_splits_once_and_stops_on_a_persistent_outage(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        events = []
        with patch.object(regional_vectors, "fetch", side_effect=TimeoutError) as fetch:
            with self.assertRaisesRegex(ValueError, "REDIAM land-cover service"):
                regional_vectors.download_land_cover(root, [0, 0, 10, 10], stage=events.append)
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(any("smaller" in s for s in events))
        self.assertFalse(list(root.rglob("subsets*.json")))

    def test_orchard_strips_cover_all_six_land_cover_years_without_a_new_request(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = root / "sources/reference/rediam-land-cover"
        directory.mkdir(parents=True)
        def strip(file, bounds, name):
            (directory / file).write_text(json.dumps({"bounds": bounds, "parts": [name]}))
            (directory / name).touch()
        strip("subsets.json", [0, 0, 6, 12], "a.gpkg")
        east = "subsets-andarax-context-east.json"
        strip(east, [6, 1, 12, 11], "b.gpkg")
        with patch.object(regional_vectors, "fetch", side_effect=AssertionError("Must stay offline")):
            files = regional_vectors.download_land_cover(root, [1, 2, 11, 10], area="andarax")
        self.assertEqual([p.name for p in files], ["a.gpkg", "b.gpkg"])
        self.assertFalse(regional_vectors._saved_surveys(directory, "andarax", [1, 0, 11, 10]))
        strip(east, [6.01, 1, 12, 11], "b.gpkg")
        self.assertFalse(regional_vectors._saved_surveys(directory, "andarax", [1, 2, 11, 10]))
        strip(east, [6, 1, 12, 11], "b.gpkg")
        (directory / "a.gpkg").unlink()
        self.assertFalse(regional_vectors._saved_surveys(directory, "andarax", [1, 2, 11, 10]))

    def test_weather_only_progress_and_source_reuse(self):
        args = SimpleNamespace(terrain=False, terrain_layer=[], aerial=False, aerial_layer=[], soils=False,
                               watercourses=False, land_cover=False, weather=[], weather_provider=["pti", "pti"],
                               data_dir=Path("data"))
        writer = SimpleNamespace(target=Path("data/andarax.sqlite"))
        events = []
        end = date(2026, 12, 16)
        with patch("weather_sources.download_weather", return_value="saved") as fetch, \
                patch("weather.weather_layers", return_value=[{}, {}, {}]) as draw:
            layers = regional.prepare_reference_layers(args, writer, {}, end, stage=events.append)
        fetch.assert_called_once_with(args.data_dir, "pti", end, area="andarax", stage=events.append)
        draw.assert_called_once_with(writer, ["saved"], {}, end)
        self.assertIn("pti", events[0])
        self.assertIn("3 reference layers", events[-1])
        self.assertEqual(len(layers), 3)

    def test_land_cover_subdivision_preserves_nonempty_subsets_and_cached_index(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        area = [0, 0, 10, 10]
        events = []
        def hits(n):
            return f'<FeatureCollection numberOfFeatures="{n}"/>'.encode()
        response = b"SQLite format 3\x00test"
        dataset = Mock()
        dataset.GetLayer.return_value.GetFeatureCount.return_value = 10
        with patch.object(regional_vectors, "fetch", side_effect=[hits(5000), hits(10), response, hits(0),
                                                                  hits(0), hits(10), response]) as fetch, \
                patch.object(regional_vectors.ogr, "Open", return_value=dataset):
            paths = regional_vectors.download_land_cover(root, area, stage=events.append)
            self.assertEqual(len(paths), 2)
            self.assertNotEqual(*paths)
            self.assertTrue(any("subsets ready 1" in s for s in events))
            self.assertEqual(regional_vectors.download_land_cover(root, area, stage=events.append), paths)
            self.assertEqual(fetch.call_count, 7)
