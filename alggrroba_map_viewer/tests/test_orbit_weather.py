"""Exercise the current weather input path without external access or live maps."""
import csv
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import eco_api
import eco_worker
import orbit_weather as orbit
from archive import read_record, write_record, preparation_lock, PreparationBusy

try:
    import numpy as np
    import weather
    import weather_sources
except ImportError as error:
    raise unittest.SkipTest("QGIS Python required.") from error


class CurrentWeather(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / orbit.BASE
        self.source.parent.mkdir(parents=True)
        csv_path = self.source.with_suffix(".csv")
        with csv_path.open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(weather.COLUMNS)
            for i in range((orbit.BASE_END - orbit.FIRST).days + 1):
                writer.writerow([orbit.FIRST + timedelta(days=i), -2.3, 37, 24, 0, 23])
        write_record(self.source, dict(provider="era5-land", path=csv_path.name, release="CSIC", dayDefinition="UTC"))
        self.reader = self.enterContext(patch.object(orbit, "READER", Path(sys.executable)))
        self.enterContext(patch("orbit_weather.shutil.disk_usage", return_value=Mock(free=100_000_000_000)))
        helper = self.enterContext(patch.object(orbit, "subprocess", wraps=orbit.subprocess))
        helper.CREATE_NO_WINDOW = 0
        self.command = helper.run
        self.command.side_effect = self.saved
        self.end = date(2022, 1, 2)
        self.rain = 1

    def saved(self, args, **kwargs):
        self.assertIn("-I", args)
        request = read_record(Path(args[-2]))
        self.assertEqual(request["bounds"], [-2.3, 37, -2.3, 37])
        first = date.fromisoformat(request["first"])
        n = 24 * ((self.end - first).days + 1) + 1
        temperature = 273.15 + (np.arange(n) % 24)
        rain = np.full(n, self.rain * .001)
        rain[0] = 100
        rain[-1] = .007
        temperature[-1] = 310
        np.savez(args[-1], t2m=temperature[:, None, None], tp=rain[:, None, None],
                 latitude=[37.0], longitude=[-2.3], snapshot="local", through=str(self.end),
                 consolidated="2022-01-01")
        return Mock(returncode=0)

    def test_prefetch_during_import_then_publish_same_safely_staged_dates(self):
        with preparation_lock(self.root / "andarax.sqlite"):
            report = eco_worker.prepare(self.root, {"jobs": ["era5Inputs"]})
        self.assertEqual(report["state"], "complete")
        self.assertEqual(orbit.status(self.root)["through"], "2022-01-02")
        path = weather_sources.download_weather(self.root, "era5-land", self.end, area="andarax")
        self.assertEqual(path, self.root / orbit.STAGED)
        self.assertEqual(self.command.call_count, 1)
        spec, _, daily, _ = weather.read_daily(path)
        self.assertEqual(spec["overlap"]["rain"]["count"], 1826)
        self.assertIn("EODC", spec["release"])
        np.testing.assert_allclose(daily[self.end][:, 0, 0], [30, 0, 23])
        np.testing.assert_allclose(daily[orbit.BASE_END][:, 0, 0], [24, 0, 23])
        self.assertTrue(self.source.exists())

    def test_entire_history_uses_one_source_and_detects_revised_content(self):
        path = orbit.prepare(self.root, self.end, Mock())
        spec, _, daily, _ = weather.read_daily(path)
        self.assertEqual(spec["comparison"], "CSIC")
        self.assertEqual(min(daily), orbit.FIRST)
        layers = [dict(id="era5-land-" + key,
                       values=dict(path="values/andarax/weather-era5-land-" + spec["sha256"][:16] + ".csv",
                                   dayDefinition=spec["dayDefinition"])) for key in ("rain", "tmin", "tmax")]
        self.assertFalse(orbit.status(self.root, layers)["needsPublication"])
        layers[-1]["values"]["path"] = "previous.csv"
        self.assertTrue(orbit.status(self.root, layers)["needsPublication"])
        for i in range(3):
            self.end += timedelta(days=1)
            orbit.prepare(self.root, self.end, Mock())
        self.assertEqual(len(list(path.parent.glob("orbit-*.csv"))), 2)
        self.assertTrue(self.source.with_suffix(".csv").exists())

    def test_reject_inverted_temperature_pattern(self):
        start = date(2021, 1, 1)
        folder = self.root / orbit.FOLDER.parent / "pti/netcdf"
        folder.mkdir(parents=True)
        (folder / f"tmin-{start}-{orbit.BASE_END}.nc").touch()
        days = [start + timedelta(i) for i in range(365)]
        fine = np.tile(np.arange(12), (365, 4, 1))
        coarse = np.tile([2., 1., 0.], (365, 1, 1))
        with patch("weather_sources.read_subset", return_value=(
                days, 37 + np.arange(4)*.025-.0375, np.arange(12)*.025-.0375, fine)):
            with self.assertRaisesRegex(ValueError, "temperature pattern"):
                orbit._temperature_pattern(self.root, (days, [37], [0, .1, .2], [None, coarse, coarse]))
            checks = orbit._temperature_pattern(self.root, (days, [37], [0, .1, .2], [None, -coarse, coarse]))
            self.assertEqual(checks["tmin"]["correlation"], 1)

    def test_bad_overlap_and_concurrent_write_never_replace_previous_inputs(self):
        orbit.prepare(self.root, self.end, Mock())
        prev = read_record(self.root / orbit.STAGED)
        self.rain = 2
        self.end += timedelta(days=1)
        with self.assertRaisesRegex(ValueError, "overlap"):
            orbit.prepare(self.root, self.end, Mock())
        with preparation_lock(self.root / orbit.STAGED), self.assertRaises(PreparationBusy):
            orbit.prepare(self.root, self.end, Mock())
        self.assertEqual(prev, read_record(self.root / orbit.STAGED))

    def test_partial_hourly_dropout_never_erases_a_previously_valid_land_cell(self):
        when = date(2021, 1, 1)
        fields = np.zeros((3, 1, 1, 2))
        fields[1, 0, 0, 1] = np.nan
        with self.assertRaisesRegex(ValueError, "Incomplete ERA5-Land"):
            orbit._check(([when], [37], [-2.4, -2.3], fields),
                         {when: np.zeros((3, 1, 2))}, [-2.45, 36.95, -2.25, 37.05], when)

    def test_staged_inputs_reopen_only_the_affected_weather_package(self):
        import satellite_import as satellite
        orbit.prepare(self.root, self.end, Mock())
        write_record(satellite.weather_checks_path(self.root, "andarax"),
                     {"era5-land-weather": str(self.end), "pti-weather": str(self.end)})
        report = satellite.import_status(self.root, ["era5-land-weather"], area="andarax", through=self.end)
        self.assertTrue(report["era5Inputs"]["needsPublication"])
        self.assertEqual(report["weatherChecks"], {"pti-weather": str(self.end)})

    def test_refresh_revisits_preliminary_dates_and_rejects_regressions(self):
        orbit.prepare(self.root, self.end, Mock())
        self.end += timedelta(days=1)
        path = orbit.prepare(self.root, self.end, Mock())
        _, _, daily, _ = weather.read_daily(path)
        self.assertEqual(daily[date(2022, 1, 2)][0, 0, 0], 24)
        self.assertEqual(daily[self.end][0, 0, 0], 30)
        self.end -= timedelta(days=1)
        with self.assertRaisesRegex(ValueError, "fewer dates"):
            orbit.prepare(self.root, date(2022, 1, 4), Mock())

    def test_prefetch_rejects_custom_sources_and_other_jobs(self):
        for body in ({"jobs": ["era5Inputs"], "url": "https://example.org"},
                     {"jobs": ["trees", "era5Inputs"]}):
            with self.assertRaises(ValueError):
                eco_api.selection(self.root, body)
        self.command.assert_not_called()
