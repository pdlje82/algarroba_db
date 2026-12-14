"""Daily PTI data, monthly totals and anomaly support with local test fixtures."""
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    import eco_rain as rain
except ImportError as error:
    raise unittest.SkipTest("QGIS Python with GDAL and NumPy required.") from error


class RainTests(unittest.TestCase):
    def test_leap_month_requires_all_days_and_valid_totals_per_cell(self):
        days = [date(2020, 2, d) for d in range(1, 30)] + [date(2020, 3, 1)]
        values = np.ones((30, 2, 2), dtype=float)
        values[:, 0, 1] = 0
        values[28, 1, 0] = -9999
        values[5, 1, 1] = np.nan
        [(day, total)] = rain.monthly_totals(days, values)
        self.assertEqual(day, date(2020, 2, 1))
        np.testing.assert_equal(total, [[29, 0], [np.nan, np.nan]])
        self.assertEqual(list(rain.monthly_totals(days[:28], values[:28])), [])

    def test_anomaly_needs_ten_valid_calendar_totals_and_excludes_later_years(self):
        base = {"bounds": [-3.1, 36.9, -2.6, 37.0], "boundary": "approved"}
        grid = {"width": 16, "height": 8, "bounds": [500000, 4100000, 500480, 4100240],
                "mask": np.ones((8, 16), bool)}
        inputs = []
        for year in range(2016, 2027):
            days = [date(year, 1, day) for day in range(1, 32)]
            data = np.ones((31, 1, 2)) * (2 if year == 2026 else 1)
            if year == 2016:
                data[1, 0, 1] = np.nan
            inputs.append((days, [37.0], [-3.1, -3.075], data))
        self.enterContext(patch.object(rain, "read_manifest", return_value=base))
        self.enterContext(patch.object(rain, "approved_grid", return_value=grid))
        self.enterContext(patch.object(rain, "daily_files", return_value=inputs))
        self.enterContext(patch.object(rain.gdal, "Warp", side_effect=lambda dst, src, **kw: src))
        self.enterContext(patch.object(rain, "ArchiveWriter"))
        self.enterContext(patch.object(rain, "derived_layers", return_value=([], {})))
        pack = self.enterContext(patch.object(rain, "pack_raster",
                                              side_effect=lambda writer, asset, *args, **kw: {"asset": asset}))
        with tempfile.TemporaryDirectory() as directory:
            rain.build_rain(Path(directory), Mock())
        frames = {args[1].rsplit("-", 1)[0]: args[2].ReadAsArray() for args, _ in pack.call_args_list}
        np.testing.assert_equal(frames["eco-rain-2026-01-01"], [[62, 62]])
        np.testing.assert_equal(frames["eco-rain-anomaly-2026-01-01"], [[31, rain.NODATA]])
        np.testing.assert_equal(frames["eco-rain-anomaly-2020-01-01"], [[0, rain.NODATA]])

    def test_offline_rainfall_reuses_covering_local_subset(self):
        base = {"bounds": [-3.1, 36.9, -2.6, 37.0]}
        with tempfile.TemporaryDirectory() as directory, patch.object(rain, "source_end", side_effect=OSError), \
                patch.object(rain, "ncss_file") as fetch, patch.object(rain, "read_subset") as read:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "offline"):
                list(rain.daily_files(root, base, Mock()))
            path = root / "sources/weather/pti/netcdf/pr-2008-01-01-2008-02-29.nc"
            path.parent.mkdir(parents=True)
            path.touch()
            read.return_value = ([], [37.1, 36.5], [-3.3, -2.5], [])
            self.assertEqual(list(rain.daily_files(root, base, Mock())), [read.return_value])
            read.assert_called_once_with(path, "pr", date(2008, 1, 1), date(2008, 2, 29), 0)
            fetch.assert_not_called()

    def test_calendar_boundaries_after_a_missing_month(self):
        days = [date(2019, 1, 1) + timedelta(days=i) for i in range(90)]
        daily = np.array([d.month for d in days], dtype=float)[:, None, None]
        daily[32] = np.nan
        totals = dict(rain.monthly_totals(days, daily))
        self.assertEqual(list(totals), [date(2019, month, 1) for month in (1, 2, 3)])
        self.assertEqual(totals[date(2019, 1, 1)].item(), 31)
        self.assertTrue(np.isnan(totals[date(2019, 2, 1)].item()))
        self.assertEqual(totals[date(2019, 3, 1)].item(), 93)

    def test_partial_regional_coverage_requests_padded_subset(self):
        base = {"bounds": [-3.1, 36.9, -2.6, 37.0]}
        end = date(2008, 1, 31)
        self.enterContext(patch.object(rain, "source_end", return_value=end))
        fetch = self.enterContext(patch.object(rain, "ncss_file"))
        read = self.enterContext(patch.object(rain, "read_subset"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "sources/weather/pti/netcdf/pr-2008-01-01-2008-01-31.nc"
        path.parent.mkdir(parents=True)
        path.touch()
        partial = ([], [37.1, 36.5], [-3.0, -2.5], [])
        complete = ([], [37.1, 36.5], [-3.2, -2.5], [])
        read.side_effect = [partial, complete]
        self.assertEqual(list(rain.daily_files(root, base, Mock())), [complete])
        fetch.assert_called_once()
        _, target, bounds, begin, stop = fetch.call_args.args
        self.assertEqual(target, root / "sources/weather/andarax/pti/netcdf")
        np.testing.assert_allclose(bounds, [-3.125, 36.875, -2.575, 37.025])
        self.assertEqual((begin, stop), (date(2008, 1, 1), end))
        read.assert_called_with(fetch.return_value, "pr", begin, stop, 0)
