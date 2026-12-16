"""Exercise the optional ERA5-Land reader offline, with a sparse in-memory Icechunk store."""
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
    import orbit_reader as orbit
except ImportError as error:
    raise unittest.SkipTest("NumPy required.") from error

REQUEST = dict(first="2026-12-09", through="2026-12-11", bounds=[-3.2, 36.7, -2.3, 37.2])
META = dict(frontier={"time": "2026-12-11T00:00:00"}, consolidated_until={"time": "2026-10-01T00:00:00"})


class OrbitDates(unittest.TestCase):
    def test_following_midnight_must_be_present(self):
        through, consolidated, (hours, rows, columns) = orbit.selection(REQUEST, META)
        self.assertEqual(through, date(2026, 12, 9))
        self.assertEqual(consolidated, date(2026, 9, 29))
        self.assertEqual(orbit.last_day("2026-12-11T01:00:00Z"), date(2026, 12, 10))
        self.assertEqual(hours.stop - hours.start, 25)
        self.assertEqual((rows, columns), (slice(528, 534), slice(1768, 1778)))

    def test_reject_unsafe_requests_and_incomplete_day(self):
        for changes in (dict(url="http://example.invalid"), dict(bounds=[-3.25, 36.7, -2.3, 37.2]),
                        dict(first="2026-12-10")):
            with self.subTest(changes), self.assertRaises(ValueError):
                orbit.selection({**REQUEST, **changes}, META)


class OrbitReader(unittest.TestCase):
    def setUp(self):
        try:
            import icechunk
            import zarr
        except ImportError:
            self.skipTest("Run with the optional Orbit environment.")
        self.storage = icechunk.in_memory_storage()
        self.repo = icechunk.Repository.create(self.storage)
        self.repo.set_metadata(META)
        self.session = self.repo.writable_session("main")
        self.root = zarr.open_group(store=self.session.store, mode="a")
        _, _, self.indices = orbit.selection(REQUEST, META)
        length = self.indices[0].stop
        for key, (family, standard, dtype, units, scale, offset, missing) in orbit.FIELDS.items():
            group = self.root.create_group("time/" + family)
            for name, values, attrs in (
                ("time", np.arange(length), dict(units="hours since 1950-01-02 00:00:00", calendar="proleptic_gregorian")),
                ("latitude", np.arange(900, -901, -1) / 10, dict(units="degrees_north")),
                ("longitude", np.arange(-1800, 1800) / 10, dict(units="degrees_east")),
            ):
                group.create_array(name, data=values, dimension_names=(name,), attributes=attrs)
            attrs = dict(units=units, standard_name=standard, scale_factor=scale, add_offset=offset, _FillValue=missing)
            if key == "tp":
                attrs.update(cell_methods="time: sum (interval: 1 hour)",
                             comment="Hourly de-accumulated: covers the hour ending at t.")
            field = group.create_array(key, shape=(length, 1801, 3600), chunks=(64, 4, 8), attributes=attrs,
                                       dtype=dtype, fill_value=missing, dimension_names=("time", "latitude", "longitude"))
            values = np.full((25, 6, 10), 123, dtype=dtype)
            values[:, 0, 0] = missing
            values[-1, -1, -1] = 234
            field[self.indices] = values

    def test_command_saves_native_cells_and_converts_packed_values_once(self):
        snapshot = self.session.commit("Test data")
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        request, output = directory / "request.json", directory / "out.npz"
        request.write_text(json.dumps(REQUEST))
        with patch("icechunk.s3_storage", return_value=self.storage) as storage:
            orbit.main(request, output)
        self.assertTrue(storage.call_args.kwargs["anonymous"])
        with np.load(output, allow_pickle=False) as data:
            self.assertEqual(str(data["snapshot"]), snapshot)
            self.assertEqual(str(data["through"]), "2026-12-09")
            self.assertEqual(str(data["consolidated"]), "2026-09-29")
            np.testing.assert_array_equal(data["latitude"], np.arange(372, 366, -1) / 10)
            np.testing.assert_array_equal(data["longitude"], np.arange(-32, -22) / 10)
            self.assertEqual(data["tp"].shape, (25, 6, 10))
            self.assertAlmostEqual(data["tp"][-1, -1, -1], .00234)
            self.assertAlmostEqual(data["t2m"][0, 1, 1], 274.38)
            for key in ("t2m", "tp"):
                self.assertTrue(np.isnan(data[key][:, 0, 0]).all())

    def test_reject_accumulated_rain_or_misaligned_time(self):
        group = self.root["time/pressure_precipitation"]
        group["tp"].attrs["comment"] = "Running accumulation"
        with self.assertRaisesRegex(ValueError, "hourly"):
            orbit.variable(group, "tp", self.indices)
        group = self.root["time/2m_temperature"]
        group["time"][-1] = 0
        with self.assertRaisesRegex(ValueError, "time grid"):
            orbit.variable(group, "t2m", self.indices)


if __name__ == "__main__":
    unittest.main()
