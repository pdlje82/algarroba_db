"""Offline checks for regional summer ecology, run using QGIS Python."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from osgeo import gdal
    from shapely import box
except ImportError as error:
    raise unittest.SkipTest("Run the regional summer tests with QGIS Python.") from error

import fog_ecology as fog


class SummerRegions(unittest.TestCase):
    def test_fractional_area_accounts_for_holes_and_subpixel_regions(self):
        polygon = box(4, 4, 27, 24).difference(box(11, 12, 14, 17))
        transform = (0, 10, 0, 30, 0, -10)
        window, weights = fog._window(polygon, transform, 4, 5)
        self.assertEqual(window, (0, 0, 3, 3))
        self.assertAlmostEqual(weights.sum(), polygon.area)
        self.assertAlmostEqual(weights[1, 1], 85)
        window, weights = fog._window(box(21, 21, 22, 23), transform, 4, 5)
        self.assertEqual(window, (2, 0, 1, 1))
        self.assertAlmostEqual(weights.sum(), 2)

    def test_real_native_values_weighted_once_across_towns(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            archive = root / "test.sqlite"
            archive.touch()
            values = root / "values"
            values.mkdir()
            ds = gdal.GetDriverByName("GTiff").Create(str(values / "map.tif"), 3, 1, 1, gdal.GDT_Int16)
            ds.SetGeoTransform((0, 20, 0, 20, 0, -20))
            ds.SetProjection(fog.crs(fog.ANALYSIS_CRS).ExportToWkt())
            band = ds.GetRasterBand(1)
            band.SetScale(.0001)
            band.SetNoDataValue(-9999)
            band.WriteArray(np.array([[2000, 8000, -9999]], dtype=np.int16))
            band = ds = None
            polygon = box(10, 0, 50, 20)
            day = "2021-06-07"
            frame = ("values/map.tif", day, None, [])
            dates = {day: frame, (day, "asset"): frame}
            with patch.object(fog, "_archives", return_value=[(archive, None)]), \
                    patch.object(fog, "_dates", return_value=({}, None, dates, {})), \
                    patch.object(fog, "project", return_value=polygon), \
                    patch.object(fog, "_sample", wraps=fog._sample) as sample:
                result = fog._vegetation(root, ["A", "B"], polygon, "ndmi", ["2021-06"])
            self.assertEqual(sample.call_count, 1)
            value, coverage = result["2021-06"]
            self.assertAlmostEqual(value, .6)
            self.assertAlmostEqual(coverage, 75.)

    def test_clip_to_active_towns_excludes_inactive_and_boundary_only(self):
        notes = {"features": [{"id": "test", "geometry": box(-3, 36.8, -2.6, 37).__geo_interface__}]}
        towns = {"A": box(-3, 36, -2.9, 38), "B": box(-2.6, 36, -2.4, 38)}
        with patch.object(fog, "read_notes", return_value=notes), \
                patch.object(fog, "active", return_value=list(towns)), \
                patch.object(fog, "mainland_towns", return_value=towns):
            codes, geometry = fog._region(None, "test")
            self.assertEqual(codes, ["A"])
            self.assertAlmostEqual(fog.shape(geometry).area, .02)
            with self.assertRaises(ValueError):
                fog._region(None, "unknown")

    def test_complete_summers_only_and_missing_months_remain_unknown(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            archive = root / fog.ARCHIVE
            archive.parent.mkdir(parents=True, exist_ok=True)
            archive.touch()
            months = ["2022-06", "2022-07", "2022-08"]
            rain = {"series": [{"date": month + "-01", "rain": i, "coverage": 95.}
                               for i, month in enumerate(months)]}
            ndvi = dict(zip(months, [(.1, 100.), (.4, 99.), (.7, 100.)]))
            ndmi = {months[0]: (.5, 90.), months[2]: (.1, 60.)}
            with patch.object(fog, "_region", return_value=(["A"], {})), \
                    patch.object(fog, "project", return_value=box(0, 0, 1000, 1000)), \
                    patch.object(fog, "spatial_history", return_value=rain), \
                    patch.object(fog, "_vegetation", side_effect=[ndvi, ndmi]):
                result = fog.ecology(root, dict(region="test", first="2021-06-02", last="2023-08-30"))
            self.assertEqual(result["areaKm2"], 1.)
            row, = result["years"]
            self.assertEqual(row["year"], 2022)
            self.assertEqual(row["rain"], 3)
            self.assertAlmostEqual(row["ndvi"], .4)
            self.assertIsNone(row["ndmi"])
            self.assertEqual(row["coverage"], {"rain": 95., "ndvi": 99., "ndmi": 0.})
