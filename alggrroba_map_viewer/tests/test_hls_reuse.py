"""Cross-provider cache reuse for daily HLS observations, without network access."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import write_record
from geodata import NODATA, make_raster
from ndvi_observations import HLS_VERSION, prepare_observations, read_hls_cache, save_daily, signature
from ndvi_series import REPORTS


class HlsReuseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = {"boundary": {"type": "Polygon", "coordinates": []}}
        self.grid = {"width": 3, "height": 2, "bounds": (500000, 4100000, 500090, 4100060),
                     "mask": np.array([[True, True, True], [True, True, False]])}
        self.pixels = np.array([[.25, .6, .3], [NODATA, .4, NODATA]], dtype=np.float32)
        self.day = date(2020, 1, 1)
        self.scenes = ["HLS.S30.T30SVF.2020001T105441.v2.0", "HLS.S30.T30SWF.2020001T105441.v2.0"]
        self.folder = self.root / REPORTS / HLS_VERSION / signature(self.base["boundary"])
        self.folder.mkdir(parents=True)
        self.events = []

    def store(self, ids, *, clear=True):
        path = self.folder / f"{self.day}-{signature(ids)}.tif"
        if clear:
            save_daily(path, self.grid, self.pixels)
        record = {"sourceIds": ids, "clearPixels": 4 if clear else 0,
                  "raster": path.relative_to(self.root).as_posix() if clear else None}
        write_record(path.with_suffix(".json"), record)
        return path, record

    def prepare(self, catalogue, token=None):
        items = {day: [{"id": scene} for scene in scenes] for day, scenes in catalogue.items()}
        with (patch("ndvi_observations.hls_catalogue", return_value=items),
              patch("ndvi_observations.hls_day", return_value=(self.pixels, None)) as download):
            result = prepare_observations(self.root, self.base, "hls", self.grid, min(items), max(items),
                                          lambda **event: self.events.append(event), token)
        return result, download

    def test_mirror_and_nasa_share_valid_crops_and_count_reuse_separately(self):
        old = [*reversed(self.scenes), self.scenes[1]]
        path, _ = self.store(old)
        other = date(2020, 1, 3)
        catalogue = {self.day: self.scenes, other: ["HLS.L30.T30SWF.2020003T105024.v2.0"]}
        result, download = self.prepare(catalogue, token="test")
        download.assert_called_once()
        self.assertEqual(self.root / result[0][1]["raster"], path)
        self.assertEqual(result[0][1]["sourceIds"], self.scenes)
        self.assertEqual([(e["done"], e["hlsReused"], e["hlsPrepared"]) for e in self.events],
                         [(0, 0, 0), (1, 1, 0), (2, 1, 1)])
        again, download = self.prepare({**catalogue, self.day: old})
        download.assert_not_called()
        self.assertEqual(again, result)
        self.assertEqual(self.events[-1]["hlsReused"], 2)

    def test_zero_clear_cache_hit_and_partial_or_different_scene_lists(self):
        self.store(self.scenes[::-1], clear=False)
        result, download = self.prepare({self.day: self.scenes})
        download.assert_not_called()
        self.assertIsNone(result[0][1]["raster"])
        self.assertEqual(self.events[-1]["hlsReused"], 1)
        for ids in [self.scenes[:1], [*self.scenes, "HLS.S30.T30SWG.2020001T105441.v2.0"],
                    [scene.replace("v2.0", "v2.1") for scene in self.scenes]]:
            with self.subTest(scenes=ids):
                _, download = self.prepare({self.day: ids})
                download.assert_called_once()

    def test_changed_outline_never_reuses_previous_day_record(self):
        self.store(self.scenes)
        self.base = {"boundary": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}}
        _, download = self.prepare({self.day: self.scenes})
        download.assert_called_once()

    def test_missing_corrupt_or_mislabelled_crops_are_rebuilt(self):
        path, record = self.store(self.scenes)
        metadata = path.with_suffix(".json")
        for damage in (lambda: path.unlink(), lambda: path.write_bytes(b"bad raster"),
                       lambda: metadata.write_text("{", encoding="utf-8"),
                       lambda: write_record(metadata, {**record, "sourceIds": self.scenes[:1]}),
                       lambda: write_record(metadata, {**record, "raster": "../other.tif"}),
                       lambda: write_record(metadata, {**record, "clearPixels": 1})):
            damage()
            result, download = self.prepare({self.day: self.scenes})
            download.assert_called_once()
            self.assertEqual(read_hls_cache(self.root, metadata, self.grid), result[0][1])

    def test_dimensions_extent_crs_and_boundary_mask_must_match(self):
        path, _ = self.store(self.scenes)
        metadata = path.with_suffix(".json")
        for grid in [{**self.grid, "width": 2}, {**self.grid, "bounds": (500030, 4100000, 500120, 4100060)},
                     {**self.grid, "mask": np.zeros_like(self.grid["mask"])}]:
            self.assertIsNone(read_hls_cache(self.root, metadata, grid))
        wrong = make_raster(self.grid["bounds"], self.pixels, epsg=32630)
        with gdal.Translate(str(path), wrong, format="GTiff"):
            pass
        self.assertIsNone(read_hls_cache(self.root, metadata, self.grid))


if __name__ == "__main__":
    unittest.main()
