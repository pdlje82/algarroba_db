"""Spatial sampling checks for the ecology inspector and fire summaries."""
from pathlib import Path
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal, ogr
    import eco_inspect as inspector
    from geodata import make_raster, transform_geometry
except ImportError as error:
    raise unittest.SkipTest("QGIS Python and GDAL required.") from error


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / "values").mkdir()
        self.grid = {"mask": np.ones((4, 4), dtype=bool), "width": 4, "height": 4,
                     "bounds": (540000, 4080000, 540120, 4080120)}

    def file(self, values):
        ds = make_raster(self.grid["bounds"], np.asarray(values, np.float32))
        path = self.root / "values/test.tif"
        with gdal.Translate(str(path), ds, format="GTiff"):
            pass
        return {"values": {"path": "values/test.tif"}, "captured": "2021-12-31"}

    def test_precise_point_and_invalid_geometries(self):
        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint_2D(540012, 4080116)
        pair = transform_geometry(point, 25830, 4326)
        query = {"type": "Point", "coordinates": [pair.GetX(), pair.GetY()]}
        indices, position = inspector._selection(query, self.grid)
        self.assertEqual(list(indices), [0])
        samples = {"point": inspector.Samples(self.grid, indices, position)}
        frame = self.file(np.arange(144).reshape(12, 12))
        _, date, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(date, "2021-12")
        self.assertEqual(result["point"], 1)
        self.grid["mask"][0, 0] = False
        for invalid in [query, {"type": "Point", "coordinates": [float("nan"), 37]},
                        {"type": "Polygon", "coordinates": [[[-2, 37], [-2.5, 37], [-2.5, 36.5]]]},
                        {"type": "LineString", "coordinates": [[-2, 37], [-2.5, 37]]}]:
            with self.assertRaises(ValueError):
                inspector._selection(invalid, self.grid)

    def test_fine_grid_uses_all_nine_samples_and_excludes_missing_cells(self):
        frame = self.file(np.arange(144).reshape(12, 12))
        samples = {"a": inspector.Samples(self.grid, np.array([0])),
                   "b": inspector.Samples(self.grid, np.array([15]))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(result, {"a": 13, "b": 130})
        data = np.full((12, 12), -9999, np.float32)
        data[1, 0] = 4
        frame = self.file(data)
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-height", frame)
        self.assertEqual(result, {"a": 4, "b": None})

    def test_rain_is_area_weighted(self):
        frame = self.file([[4, 20], [3, 10]])
        samples = {"a": inspector.Samples(self.grid, np.array([0, 1, 4, 2]))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "eco-rain", frame)
        self.assertEqual(result["a"], 8)

    def test_gaps_and_uncalibrated_months_do_not_count_as_observations(self):
        arr = np.zeros((6, 4, 4), np.float32)
        arr[0, 0] = [.1, .2, .3, .4]
        arr[1, 0] = [1, 2, 3, 1]
        arr[5, 0] = [4, 4, 4, inspector.UNCALIBRATED]
        frame = self.file(arr)
        samples = {"a": inspector.Samples(self.grid, np.arange(4))}
        _, _, result = inspector._sample_frame(self.root, self.grid, samples, "ndvi-monthly-fused", frame)
        self.assertEqual(result["a"], {"ndvi": .1, "includingEstimates": .2, "coverage": 25})

    def test_fire_masks_must_belong_to_local_analysis_and_fit_grid(self):
        source = self.root / inspector.DATA
        source.mkdir(parents=True)
        for filename, indices in (("bad.npz", [-1]), ("too-large.npz", [16]), ("../other.npz", [1])):
            path = source / filename
            np.savez(path, burned=np.array(indices))
            mock = {"fires": {"test": {"masks": path.relative_to(self.root).as_posix()}}}
            with self.assertRaises(ValueError):
                inspector._fire_samples(self.root, self.grid, mock)
