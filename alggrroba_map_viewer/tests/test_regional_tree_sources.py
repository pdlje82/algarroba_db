"""Tiny, offline 10 m crops. Never access a real survey provider or user archive."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import preparation_lock, read_record, write_record
from eco_api import post, status

try:
    import numpy as np
    from osgeo import gdal
except ImportError as exc:
    raise unittest.SkipTest("QGIS Python with NumPy and GDAL required.") from exc

import regional_tree_sources as sources
from geodata import NODATA, rectangle, transform_geometry


def polygon(bounds):
    return json.loads(transform_geometry(rectangle(bounds), 25830, 4326).ExportToJson())


class RegionalTreeSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.shared = self.root / sources.SHARED
        self.shared.mkdir(parents=True)
        self.status = self.shared / "canopy/status.json"
        self.enterContext(patch("eco_structure_crops.urlopen", side_effect=AssertionError("Unexpected network read")))
        self.space = self.enterContext(patch("regional_jobs.space", return_value={"blocked": None}))
        self.enterContext(patch.object(sources, "APPROVED", ["A"]))
        # An approved 4 x 4 cell crop straddles the two files' overlap. A
        # neighbouring preview municipality should never enter the download.
        area = {"properties": {"id": "A"}, "geometry": polygon((493591, 4085441, 493629, 4085479))}
        neighbour = {"properties": {"id": "B"}, "geometry": polygon((493640, 4085440, 493670, 4085450))}
        write_record(self.root / "regional/municipalities.geojson", {"features": [area, neighbour]})

    def test_strips_trim_each_side_and_stop_at_survey_boundary(self):
        shapes = {"north": polygon((493591, 4085461, 493619, 4085479)),
                  "south": polygon((493611, 4085441, 493629, 4085459)),
                  "island": polygon((500000, 3985900, 500020, 3985920))}
        top, bottom = sources.strips(shapes)
        self.assertEqual(top[:5], (1, 81008, 81010, 53447, (493590, 4085460, 493620, 4085480)))
        self.assertEqual(bottom[:5], (2, 81010, 81012, 53449, (493610, 4085440, 493630, 4085460)))
        np.testing.assert_equal(top[-1], np.ones((2, 3), bool))
        np.testing.assert_equal(bottom[-1], np.ones((2, 2), bool))

    def test_overlapping_original_crops_leave_only_masked_uncovered_cells(self):
        bounds = (500000, 4089950, 500060, 4090000)
        mask = np.ones((5, 6), bool)
        mask[0, 5] = False
        original = [(499990, 4090010, 3, 3), (500040, 4089970, 4, 4),
                    (500020, 4089990, 1, 2), (499000, 4091000, 5, 5)]
        expected = mask.copy()
        expected[:2, :2] = expected[3:, 4:] = expected[1:3, 2] = False
        np.testing.assert_equal(sources.missing(mask, bounds, original), expected)
        self.assertEqual(mask.sum(), 29, "Another year's plan needs the original mask")

    def test_retries_only_missing_strips_then_reuses_all_without_remote_index(self):
        original = self.root / sources.FOLDER / "su/2020-pilot/cover.tif"
        sources.save_tif(original, (493600, 4085440, 493620, 4085480),
                         np.full((4, 2), 34, np.float32), "Tree cover", "%")
        before = original.read_bytes()
        rows = []

        def block(job):
            path, url, _, col, width, row, end = job
            self.assertEqual((col, width, end-row), (53447, 4, 2))
            self.assertIn(f"batch_{1 if row == 81008 else 2}.tif", url)
            rows.append(row)
            if row == 81010 and rows.count(row) == 1:
                raise TimeoutError("Transient failure")
            np.save(path, np.array([[0, .9, .8, .25], [.5, .2, .4, 1.1]], np.float32))
            return path

        with patch.object(sources, "_tree_block", side_effect=block), \
                patch.object(sources, "_tree_index", return_value=None) as index, \
                patch.object(sources.time, "sleep") as pause:
            sources.download(self.root, years=(2020,))
            pause.assert_called_once()
            self.assertCountEqual(rows, [81008, 81010, 81010])
            report = read_record(self.status)
            self.assertEqual((report["state"], report["years"], report["done"], report["total"]),
                             ("complete", [2020], 2, 2))
            files = list((self.status.parent / "2020").glob("*.tif"))
            self.assertEqual(len(files), 2)
            for path in files:
                with gdal.Open(str(path)) as dataset:
                    np.testing.assert_equal(dataset.ReadAsArray(),
                                            [[0, NODATA, NODATA, 25], [50, NODATA, NODATA, 100]])
            stored = {path: path.stat().st_mtime_ns for path in files}
            index.reset_mock()
            sources.download(self.root, years=(2020,))
            index.assert_not_called()
            self.assertEqual(stored, {path: path.stat().st_mtime_ns for path in files})
            self.assertEqual(original.read_bytes(), before)

    def test_eligibility_and_storage_checked_before_network_access(self):
        with patch.object(sources, "APPROVED", ["A", "absent"]):
            with self.assertRaisesRegex(ValueError, "boundaries"):
                sources.outlines(self.root)
        with self.assertRaisesRegex(ValueError, "Unknown canopy"):
            sources.download(self.root, years=(1999,))
        self.space.return_value = {"blocked": "Insufficient space"}
        with self.assertRaisesRegex(ValueError, "Insufficient space"):
            sources.download(self.root, years=(2020,))
        self.assertEqual(read_record(self.status)["state"], "failed")

    def test_status_separates_download_progress_from_prepared_layers(self):
        self.status.parent.mkdir()
        record = {"state": "retrying", "year": 2019, "years": [2020, 2021], "done": 4,
                  "total": 16, "detail": "Retrying missing strips"}
        write_record(self.status, record)
        with preparation_lock(self.shared / "source-height"), preparation_lock(self.status.parent / "source-canopy"):
            report = status(self.root)
        self.assertEqual(report["state"], "idle")
        self.assertTrue(report["treeSources"]["heightDownloading"])
        self.assertFalse(report["treeSources"]["heightReady"])
        self.assertEqual(report["treeSources"]["canopy"], record)
        self.assertFalse(status(self.root)["treeSources"]["heightDownloading"])
        self.assertEqual(status(self.root)["treeSources"]["canopy"]["state"], "paused")

    def test_resume_only_accepts_interrupted_canopy_tasks(self):
        self.status.parent.mkdir()
        with patch("eco_api.Thread") as thread, patch("eco_api._CANOPY_RUNS", {}):
            for state in ("complete", "running", "retrying"):
                write_record(self.status, {"state": state})
                with preparation_lock(self.status.parent / "source-canopy"), self.assertRaises(ValueError):
                    post(self.root, "tree-canopy-resume", {})
            thread.assert_not_called()
            write_record(self.status, {"state": "failed"})
            with self.assertRaises(ValueError):
                post(self.root, "tree-canopy-resume", {"path":"invalid"})
            self.assertEqual(post(self.root, "tree-canopy-resume", {})["canopy"]["state"], "running")
            with self.assertRaises(ValueError):
                post(self.root, "tree-canopy-resume", {})
            thread.return_value.start.assert_called_once()

    def test_mosaic_joins_original_and_regional_height_tiles_without_replacing_either(self):
        paths = []
        for i, folder in enumerate((self.root, self.shared)):
            x = 100000 + (340+i)*1280
            y = 4290000 - 155*1280
            path = folder / sources.FOLDER / f"chm2020/155-{340+i}.tif"
            data = np.full((128, 128), i*3, np.float32)
            data[0, 0] = NODATA
            sources.save_tif(path, (x, y-1280, x+1280, y), data, "Vegetation height", "m")
            paths.append((path, path.read_bytes()))
        sources.height_mosaic(self.root)
        with gdal.Open(str(self.shared / "height-2020.tif")) as dataset:
            joined = dataset.ReadAsArray()
            self.assertEqual(joined.shape, (128, 256))
            self.assertEqual(dataset.GetRasterBand(1).GetNoDataValue(), NODATA)
            np.testing.assert_equal(joined[0, [0, 127, 128, 129]], [NODATA, 0, NODATA, 3])
        sources_status = status(self.root)["treeSources"]
        self.assertTrue(sources_status["heightReady"])
        self.assertEqual(sources_status["heightTiles"], 2)
        for path, before in paths:
            self.assertEqual(path.read_bytes(), before)
