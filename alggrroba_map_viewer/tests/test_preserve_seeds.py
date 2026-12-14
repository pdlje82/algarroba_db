"""Early-2017 NDVI seed preservation. Uses temporary archives and QGIS Python."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

try:
    import numpy as np
    from osgeo import gdal, osr
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, read_record
from preserve_seeds import DESTINATION, NODATA, preserve_seeds


class SeedPreservationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.stem = "andarax.ndvi-filled"
        self.folder = self.root / "values" / self.stem
        self.folder.mkdir(parents=True)
        self.destination = self.root / DESTINATION
        self.source = self.folder / "ndvi-seed-current.tif"
        transform = [495000.0, 10.0, 0.0, 4095000.0, 0.0, -10.0]
        with gdal.GetDriverByName("GTiff").Create(str(self.source), 3, 2, 2, gdal.GDT_Float32) as src:
            ref = osr.SpatialReference()
            ref.ImportFromEPSG(25830)
            src.SetProjection(ref.ExportToWkt())
            src.SetGeoTransform(transform)
            src.GetRasterBand(1).WriteArray(np.array([[.25, 0, NODATA], [-.5, .2, 1]], dtype=np.float32))
            src.GetRasterBand(2).WriteArray(np.array([[15, 15, NODATA], [28, 45, 50]], dtype=np.float32))
            src.GetRasterBand(2).SetUnitType("days since 2017-01-01")
            src.GetRasterBand(2).SetDescription("Source day")
        self.seed = {
            "localPixels": 2, "filledPixels": 5,
            "values": {"path": self.source.relative_to(self.root).as_posix(), "transform": transform,
                       "crs": "25830", "shape": [2, 3]},
            "extraDates": [{"date": "2017-01-16", "pixels": 2, "sourceIds": ["scene-A"]},
                           {"date": "2017-01-29", "pixels": 1, "sourceIds": ["scene-B"]}],
        }
        self.archive = self.root / (self.stem + ".sqlite")

    def publish(self):
        earlier = self.folder / "ndvi-seed-previous.tif"
        earlier.write_bytes(self.source.read_bytes())
        historic = {**self.seed, "values": {**self.seed["values"], "path": earlier.relative_to(self.root).as_posix()}}
        with ArchiveWriter(self.archive) as writer:
            writer.checkpoint("ndvi-seed", "first", historic)
            writer.checkpoint("ndvi-seed", "later", self.seed)
            writer.publish({"layers": [{"frames": [], "gapFill": {"seed": self.seed}}]})

    def test_saves_all_versions_but_exports_published_supplemental_pixels_only_once(self):
        self.publish()
        (self.folder / "ndvi-seed-unindexed.tif").write_bytes(self.source.read_bytes())
        report = preserve_seeds(self.root)
        self.assertEqual(report["dates"], ["2017-01-16", "2017-01-29"])
        self.assertEqual(report["pixels"], 3)
        self.assertEqual(report["backups"], 3)
        manifest = read_record(self.root / report["manifest"])
        self.assertEqual(manifest["backups"][1]["checkpoints"], ["first"])
        self.assertEqual(manifest["backups"][0]["seed"], self.seed)
        for record in manifest["backups"]:
            self.assertEqual((self.destination / record["path"]).read_bytes(), self.source.read_bytes())
        for record in manifest["observations"]:
            with gdal.Open(str(self.destination / record["path"])) as ds:
                self.assertEqual(ds.GetMetadataItem("PARTIAL"), "YES")
                self.assertEqual(ds.GetRasterBand(1).GetNoDataValue(), NODATA)
                self.assertEqual(json.loads(ds.GetMetadataItem("SOURCE_IDS")), record["sourceIds"])
                expected = np.full((2, 3), NODATA, np.float32)
                if record["date"] == "2017-01-16":
                    expected[0, :2] = [.25, 0]
                else:
                    expected[1, 0] = -.5
                np.testing.assert_array_equal(ds.ReadAsArray(), expected)
        self.assertEqual(report, preserve_seeds(self.root))
        self.archive.unlink()
        for source in self.folder.iterdir():
            source.unlink()
        self.assertEqual(report, preserve_seeds(self.root))
        (self.destination / manifest["backups"][0]["path"]).write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            preserve_seeds(self.root)

    def test_wrong_date_counts_block_retirement_before_publishing(self):
        self.seed["extraDates"][1]["date"] = "2017-01-30"
        self.publish()
        with self.assertRaisesRegex(ValueError, "source-day count"):
            preserve_seeds(self.root)
        self.assertFalse((self.destination / "manifest.json").exists())

    def test_missing_original_fails_closed(self):
        self.publish()
        self.source.unlink()
        with self.assertRaisesRegex(ValueError, "Missing seed"):
            preserve_seeds(self.root)

    def test_no_legacy_data_is_a_no_op(self):
        self.source.unlink()
        self.assertEqual(preserve_seeds(self.root)["backups"], 0)
        self.assertFalse(self.destination.exists())
