"""Exercise the public reference and the offline build without contacting IGN."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_manifest
from mtn25 import ARCHIVE, attach_reference

try:
    import mtn25_region as regional
    from PIL import Image
    from geodata import rectangle
except ImportError:
    regional = None


def original():
    layers = [{"id": layer, "frames": [{"asset": layer}]} for layer in ("topography", "ndvi")]
    return dict(base="topography", defaultLayer="ndvi", bounds=[-3.1, 36.9, -2.7, 37],
                revision="old", layers=layers, layerCatalog=layers.copy())


class Reference(unittest.TestCase):
    def test_retired_layer_stays_out_of_andarax_even_without_mtn25(self):
        manifest = original()
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(attach_reference(Path(folder), manifest))
        for key in ("layers", "layerCatalog"):
            self.assertEqual(["ndvi"], [layer["id"] for layer in manifest[key]])
        self.assertEqual(manifest["base"], "ndvi")
        self.assertEqual(manifest["defaultLayer"], "ndvi")

    def test_legacy_and_new_references_preserve_primary_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with ArchiveWriter(root / ARCHIVE) as writer:
                frame = {"asset": "ign"}
                with writer.write_asset("ign", frame) as write:
                    write([(7, 63, 49, "image/png", b"fixture")])
                writer.publish(dict(title="IGN", base="mtn25", bounds=[-4, 36, -1, 38], boundary={},
                                    coverage=[], start="", end="", revision="new",
                                    layers=[{"id": "mtn25", "frames": [frame]}]))
            for preferred in ("topography", "ndvi"):
                manifest = original()
                manifest["defaultLayer"] = preferred
                attach_reference(root, manifest)
                self.assertEqual("mtn25", manifest["base"])
                self.assertEqual("ndvi" if preferred == "ndvi" else "mtn25", manifest["defaultLayer"])
                self.assertEqual(["ndvi", "mtn25"], [layer["id"] for layer in manifest["layers"]])


@unittest.skipIf(regional is None, "Needs the QGIS preparation environment")
class RegionalReference(unittest.TestCase):
    def test_failed_validation_reuses_extract_and_preserves_old_map(self):
        x, y = 516096, 4085760
        bounds = (x, y, x + regional.STEP, y + regional.STEP)
        area = rectangle((x+1800, y+1800, x+3800, y+3800))
        data = BytesIO()
        Image.new("RGB", (regional.SIZE, regional.SIZE), (82, 140, 123)).save(data, format="PNG")
        base = dict(start="2017-01-01", end="2026-01-01")
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(StringIO()), \
                patch.object(regional, "plan", return_value=(area, ["a", "b"], [bounds], "abcdef12345")), \
                patch.object(regional, "fetch", return_value=data.getvalue()) as request:
            root = Path(folder)
            target = root / ARCHIVE
            with ArchiveWriter(target) as writer:
                with writer.write_asset("old", {"asset": "old"}) as write:
                    write([(7, 63, 49, "image/png", b"fixture")])
                writer.publish(dict(title="Old", base="mtn25", bounds=[-4, 36, -1, 38], boundary={},
                                    coverage=[], **base, revision="old",
                                    layers=[{"id": "mtn25", "frames": [{"asset": "old"}]}]))
            with patch.object(regional, "verify_tiles", side_effect=ValueError("incomplete")):
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    regional.build(root, target, base)
            self.assertEqual(read_manifest(target)["revision"], "old")
            self.assertEqual(len(list(root.rglob("*.tif"))), 1)
            regional.build(root, target, base)
            manifest = read_manifest(target)
            self.assertEqual(manifest["municipalityIds"], ["a", "b"])
            self.assertTrue(manifest["layers"][0]["regionalReference"])
            self.assertGreaterEqual(manifest["checkedTiles"], 9)
            self.assertEqual(list(root.rglob("*.tif")), [])
            regional.build(root, target, base)
            request.assert_called_once()
