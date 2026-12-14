"""Daily rainfall histories use the monthly grid footprint and require complete days."""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import eco_daily as daily
except ImportError as error:
    raise unittest.SkipTest("QGIS Python and GDAL required.") from error


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.target = self.root / "sources/weather/andarax/pti/netcdf"
        self.target.mkdir(parents=True)
        self.grid = {"mask": np.ones((16, 16), dtype=bool), "width": 16, "height": 16,
                     "bounds": (499760, 4094632, 500240, 4095112)}
        self.base = {"bounds": [-3.003, 36.997, -2.997, 37.003], "boundary": "approved"}
        self.y = np.array([37.0125, 36.9875])
        self.x = np.array([-3.0125, -2.9875])
        self.data = np.array([[[0., 2.], [1., 5.]], [[1., 1.], [1., 1.]], [[2., np.nan], [3., 6.]]])
        self.enterContext(patch.object(daily, "read_manifest", return_value=self.base))
        self.enterContext(patch.object(daily, "approved_grid", return_value=self.grid))
        self.reader = self.enterContext(patch.object(daily, "read_subset", return_value=(
            [date(2008, 1, n) for n in (1, 2, 3)], self.y, self.x, self.data)))
        self.file = self.target / "pr-2008-01-01-2008-01-03.nc"
        self.file.write_bytes(b"fixture")

    def test_calendar_gaps_keep_their_dates_and_drop_partial_spatial_coverage(self):
        (self.target / "pr-2009-01-01-2009-01-03.nc").write_bytes(b"fixture")
        result = daily.daily_history(self.root)
        self.assertEqual((result["start"], result["end"]), ("2008-01-01", "2009-01-03"))
        self.assertEqual(result["series"]["selected"], [2., 1., None] + [None]*363 + [2., 1., None])
        json.dumps(result, allow_nan=False)

    def test_clipped_mask_and_area_weighting(self):
        self.grid["mask"][4, 12] = False  # Exclude north-east, including its missing day.
        self.assertEqual(daily.daily_history(self.root)["series"]["selected"], [2., 1., 11/3])
        geometry = {"type": "Polygon"}
        with patch.object(daily, "_selection", return_value=(np.array([0, 1, 2, 255]), None)) as select:
            result = daily.daily_history(self.root, geometry)
            select.assert_called_once_with(geometry, self.grid)
            self.assertEqual(result["series"]["selected"], [1.25, 1., 3.])

    def test_fire_and_aspect_use_only_selected_cells(self):
        terrain = np.tile([300, 150, 0], (256, 1))
        terrain[-1, 2] = 1800
        self.enterContext(patch.object(daily.eco_terrain, "load", return_value=terrain))
        self.enterContext(patch.object(daily, "_compatible", return_value={"fires": {"fire": {"masks": "saved"}}}))
        self.enterContext(patch.object(daily, "_read_mask", return_value=(np.array([0, 255]),)))
        result = daily.daily_history(self.root, fire_id="fire", compare=True)
        self.assertEqual(result["series"], {"north": [0., 1., 2.], "south": [5., 1., 6.]})
        selected = daily.daily_history(self.root, fire_id="fire", terrain={"directions": [4]})
        self.assertEqual(selected["series"]["selected"], [5., 1., 6.])
        with self.assertRaises(ValueError):
            daily.daily_history(self.root, fire_id="unknown")

    def test_negative_or_missing_daily_values_cannot_count_as_dry(self):
        self.data[0, 0, 0] = -1
        self.assertEqual(daily.daily_history(self.root)["series"]["selected"], [None, 1., None])
        self.assertEqual(daily._means(self.data, [], np.array([])), [None]*3)

    def test_local_subset_must_cover_the_region_and_be_readable(self):
        self.reader.return_value = (range(3), self.y, self.x-.1, self.data)
        with self.assertRaisesRegex(ValueError, "daily PTI-grid"):
            daily.daily_history(self.root)
        self.reader.reset_mock()
        self.file.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "daily PTI-grid"):
            daily.daily_history(self.root)
        self.reader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
