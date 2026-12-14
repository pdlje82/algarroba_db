"""Run with QGIS Python to exercise the GeoTIFF and SciPy portions too."""
from datetime import date
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rain_periods import PRESETS, complete_periods, defaults, month_label, validate_rain

try:
    import numpy as np
    from eco_rain import monthly_totals
    from rain_maps import period_means, totals, trend_maps
except ImportError:
    np = None


class RainPeriodTests(unittest.TestCase):
    def test_calendar_hydro_and_leap_winter(self):
        dates = [date(y, m, 1) for y in range(2019, 2022) for m in range(1, 13)]
        winter = complete_periods(dates, PRESETS["winter"][1])
        self.assertEqual(list(winter), [2020, 2021])
        self.assertEqual(winter[2020], [date(2019, 12, 1), date(2020, 1, 1), date(2020, 2, 1)])
        hydro = complete_periods(dates, PRESETS["hydro"][1])
        self.assertEqual((hydro[2020][0], hydro[2020][-1]), (date(2019, 10, 1), date(2020, 9, 1)))
        dates.remove(date(2020, 1, 1))
        self.assertNotIn(2020, complete_periods(dates, PRESETS["annual"][1]))
        self.assertNotIn(2020, complete_periods(dates, PRESETS["hydro"][1]))
        self.assertEqual(month_label([11, 12, 1, 2]), "Nov–Feb")
        self.assertEqual(month_label([11, 1, 3]), "Nov, Jan, Mar")

    def test_rain_analysis_preview_uses_only_local_inputs(self):
        from tempfile import TemporaryDirectory
        from eco_api import preview, selection, PRODUCTS
        with TemporaryDirectory() as folder:
            root = Path(folder)
            request = {"jobs": ["rain"], "rain": defaults(range(2008, 2026))}
            self.assertEqual(selection(root, request)["rain"], request["rain"])
            (root / "andarax.sqlite").touch()
            self.assertTrue(preview(root, request).get("blocked"))
            (root / PRODUCTS["rain"]).touch()
            plan = preview(root, request)
            self.assertNotIn("blocked", plan)
            self.assertEqual(plan["downloadBytes"], 0)

    def test_selection_validation(self):
        request = defaults(range(2008, 2026))
        self.assertEqual(request["periodA"], [2008, 2016])
        self.assertEqual(request["periodB"], [2017, 2025])
        self.assertEqual(validate_rain({**request, "months": [10, 12, 3]})["months"], [10, 12, 3])
        for bad in [{"months": m} for m in ([], [0], [13], [1, 2, 2], [12, 11, 1], [True], ["1"])] + [
                {"periodA": [2017, 2020]}, {"periodB": [2020, 2019]}, {"trend": [2020, 2026]},
                {"periodB": [2017, 2025.0]}, {"other": 1}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_rain({**request, **bad})


@unittest.skipIf(np is None, "Install the viewer’s QGIS Python environment for raster tests.")
class RainProductTests(unittest.TestCase):
    def test_complete_days_only(self):
        days = [date(2020, 2, n) for n in range(1, 30)]
        rain = np.ones((29, 3))
        rain[3, 1] = -9999
        rain[4, 2] = np.inf
        self.assertEqual(list(monthly_totals(days[:-1], rain)), [])
        self.assertEqual(list(monthly_totals(days[:-1] + days[:1], rain)), [])
        result = list(monthly_totals(days, rain))
        self.assertEqual(len(result), 1)
        np.testing.assert_equal(result[0][1], [29, np.nan, np.nan])

    def test_nonconsecutive_custom_months_and_invalid_pixels(self):
        days = {date(y, m, 1): np.array([m, m], dtype=float) for y in range(2018, 2022) for m in range(1, 13)}
        days[date(2019, 12, 1)][0] = np.nan
        periods, result = totals(days, (10, 12, 3))
        self.assertEqual(list(periods), [2019, 2020, 2021])
        np.testing.assert_equal(result[2020], [np.nan, 25])
        np.testing.assert_equal(result[2021], [25, 25])

    def test_means_are_later_minus_earlier_with_every_year_required(self):
        data = {2018: [4., 7., 8.], 2019: [6., 5., np.nan], 2020: [7., 2., 4.], 2021: [9., 4., 6.]}
        difference, a, b = period_means(data, [2018, 2019], [2020, 2021])
        np.testing.assert_equal(a, [5, 6, np.nan])
        np.testing.assert_equal(b, [8, 3, 5])
        np.testing.assert_equal(difference, [3, -3, np.nan])
        with self.assertRaisesRegex(ValueError, "2017"):
            period_means(data, [2017, 2019], [2020, 2021])

    def test_decadal_slope_confidence_missing_years_and_outlier(self):
        years = list(range(2008, 2026))
        records = {y: np.array([y*2., 5000. - y, 44., np.nan, y if y >= 2017 else np.nan]) for y in years}
        records[2016][0] += 8000.
        records[2010][1] = np.nan
        values, signal = trend_maps(records, years)
        np.testing.assert_allclose(values[0], [20., -10., 0., np.nan, np.nan], equal_nan=True)
        np.testing.assert_allclose(values[3, :3], [18, 17, 18])
        np.testing.assert_allclose(signal, [1., -1., 0., np.nan, np.nan], equal_nan=True)
        self.assertTrue(values[1, 0] > 0 and values[2, 1] < 0)

    def test_month_choice_changes_trend(self):
        days = {date(y, m, 1): np.array([y-2000 if m == 3 else 2030-y]) for y in range(2008, 2026)
                for m in range(1, 13)}
        for months, slope in [((3,), 10), ((6, 7, 8), -30)]:
            _, summed = totals(days, months)
            values, _ = trend_maps(summed, sorted(summed))
            self.assertEqual(values[0, 0], slope)


if __name__ == "__main__":
    unittest.main()
