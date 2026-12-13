from datetime import date
import unittest

try:
    import numpy as np
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from ndvi_monthly_model import (
    LINEAR, NODATA, OBSERVED, SEASONAL, MonthlyObserved, day_number, month_bounds,
    monthly_composite, reconstruct_monthly, validate_monthly,
)
from ndvi_reconstruction import season


def observed(months, values):
    values = np.asarray(values, dtype=np.float32)
    clear = np.isfinite(values) & (values >= -1) & (values <= 1)
    days = np.array([day_number(center) for _, _, center in months])[:, None]
    return MonthlyObserved(values, np.where(clear, days, NODATA), np.where(clear, days, NODATA),
                           clear.astype(np.uint16), np.where(clear, 4, 0).astype(np.uint16))


class MonthlyModelTests(unittest.TestCase):
    def test_unique_clear_days_keep_negative_values_and_provenance(self):
        days = [date(2008, 1, 3), date(2008, 1, 20)]
        result = monthly_composite(days, [[-.5, NODATA], [.1, NODATA]], [[1, 2], [4, 2]])
        np.testing.assert_allclose(result.values, [-.2, NODATA], atol=2e-8)
        np.testing.assert_array_equal(result.count, [2, 0])
        np.testing.assert_array_equal(result.sources, [5, 0])
        np.testing.assert_array_equal(result.first_day, [2, NODATA])
        np.testing.assert_array_equal(result.last_day, [19, NODATA])
        with self.assertRaisesRegex(ValueError, "unique day"):
            monthly_composite(days[:1] * 2, [[.2], [.4]], [[1], [4]])


    def test_partial_month_is_excluded_and_calendar_leap_month_is_complete(self):
        months = month_bounds(date(2008, 1, 1), date(2008, 3, 10))
        assert [end for _, end, _ in months] == [date(2008, 1, 31), date(2008, 2, 29)]


    def test_reconstruction_is_bounded_and_fire_and_validation_gated(self):
        months = month_bounds(date(2008, 1, 1), date(2008, 7, 31))
        series = observed(months, [[.2, .2, .2, NODATA], [NODATA] * 4, [NODATA] * 4,
                                   [.5, .5, .5, .5], [NODATA] * 4, [NODATA] * 4, [NODATA] * 4])
        days = np.array([[NODATA, day_number(date(2008, 2, 5)), NODATA, NODATA]])
        calibration = {f"2008–2012 / {name} / 2": {"linear": .04} for name in ("winter", "spring")}
        result = reconstruct_monthly(months, series, np.array([True, True, False, True]), calibration, days)
        np.testing.assert_array_equal(result.evidence[1:3], [[LINEAR, 0, 0, 0], [LINEAR, 0, 0, 0]])
        assert result.values[0, 0] == series.values[0, 0]
        assert result.evidence[3, 1] == OBSERVED
        assert result.count[1, 0] == 0
        assert result.sources[1, 0] == 4
        assert result.first_day[1, 0] == series.first_day[0, 0]
        assert result.last_day[1, 0] == series.last_day[3, 0]
        self.assertAlmostEqual(result.error[1, 0], .04, places=6)
        assert np.all(result.evidence[4:] == 0)
        assert np.all(reconstruct_monthly(months, series, np.ones(4, bool), {}).evidence[1:3] == 0)


    def test_seasonal_estimate_retains_calendar_signal_and_difference_uses_clear_reference(self):
        months = month_bounds(date(2017, 1, 1), date(2025, 12, 31))
        values = np.array([[.2 if first.month == 6 else .5] for first, _, _ in months], dtype=np.float32)
        target = next(i for i, (start, _, _) in enumerate(months) if start == date(2022, 6, 1))
        alternate = next(i for i, (start, _, _) in enumerate(months) if start == date(2023, 6, 1))
        values[target] = NODATA
        values[alternate] = .37
        series = observed(months, values)
        group = f"2020 onward / {season(months[target][2])} / 1"
        result = reconstruct_monthly(months, series, np.ones(1, bool), {group: {"seasonal": .03}})
        assert result.evidence[target, 0] == SEASONAL
        self.assertAlmostEqual(result.values[target, 0], .2, places=6)
        self.assertAlmostEqual(result.seasonal_difference[target, 0], 0, places=6)
        assert result.values[alternate, 0] == series.values[alternate, 0]
        self.assertAlmostEqual(result.seasonal_difference[alternate, 0], .17, places=6)


    def test_float_staging_flags_and_uncalibrated_observations(self):
        months = month_bounds(date(2008, 1, 1), date(2008, 4, 30))
        series = observed(months, [[.2, .2], [NODATA, NODATA], [.5, .5], [.6, .6]])
        # The archive builder stages all bands in a Float32 memory map.
        series.sources = series.sources.astype(np.float32)
        series.sources[0, 0] = 68
        result = reconstruct_monthly(months, series, np.ones(2, bool),
                                     {"2008–2012 / winter / 1": {"linear": .03},
                                      "2008–2012 / winter / 2": {"linear": .03}},
                                     uncalibrated_flag=64)
        assert result.evidence[0, 0] == OBSERVED
        assert result.sources[0, 0] == 68
        assert result.evidence[1, 0] == 0
        assert result.evidence[1, 1] == LINEAR
        assert result.sources[1, 1] == 4


    def test_candidate_requires_heldout_years_and_reports_matched_samples(self):
        months = month_bounds(date(2008, 1, 1), date(2016, 12, 31))
        trend = np.linspace(.1, .6, len(months), dtype=np.float32)
        series = observed(months, np.repeat(trend[:, None], 40, axis=1))
        calibration, report = validate_monthly(months, series, elevation=np.full(40, 750))
        assert report["testYears"] == [2010, 2013, 2016]
        assert calibration
        assert any("linear" in item for item in calibration.values())
        assert report["heldoutLinearByElevationM"]["500"]["samples"] > 0
        for metrics in report["checkedStrata"].values():
            for subset in ("calibration", "heldout"):
                groups = metrics[subset]
                assert groups["linearMatched"]["samples"] == groups["seasonalMatched"]["samples"]

        short, short_report = validate_monthly(months[:6], observed(months[:6], series.values[:6]))
        assert short_report["testYears"] == []
        assert short == {}
