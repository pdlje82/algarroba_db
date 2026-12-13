"""Exercise the monthly download order against isolated, tiny 30 m observations."""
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

from archive import read_record, write_record
from geodata import NODATA
from ndvi_monthly import SOURCE_BITS, merge_day
from ndvi_monthly_sources import (
    DIRECTORY, REPORTS, _cache_folder, _landsat_records, _write_observation,
    open_monthly_source, prepare_monthly_sources,
)


class MonthlyWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = {"bounds": [-3, 36, -2, 37], "boundary": {}, "layers": []}
        self.grid = {"bounds": (500000, 4100000, 500090, 4100030), "width": 3, "height": 1,
                     "mask": np.ones((1, 3), dtype=bool)}
        native = {**self.grid, "width": 9, "height": 3, "mask": np.ones((3, 9), dtype=bool)}
        self.enterContext(patch("ndvi_monthly_sources._native_grid",
                                return_value=(native, np.zeros_like(native["mask"]), "test")))
        self.first, self.through = date(2021, 1, 1), date(2021, 1, 31)
        self.events = []

    def observation(self, day, values):
        folder = self.root / REPORTS
        folder.mkdir(parents=True, exist_ok=True)
        return _write_observation(self.root, folder / f"{day}.tif", self.grid, np.array([values], np.float32),
                                  {"date": day, "family": "hls", "sourceIds": ["HLS.L30.test"],
                                   "platforms": ["landsat-hls"]})

    def prepare(self, **kwargs):
        return prepare_monthly_sources(self.root, self.base, self.grid, self.first, self.through,
                                       lambda **event: self.events.append(event), **kwargs)

    def test_selective_repair_survives_changed_hls_coverage_and_offline_run(self):
        hls = [self.observation(f"2021-01-0{i}", [0.2, NODATA, 0.4]) for i in (1, 2)]
        day = "2021-01-10"

        def band(item, name, grid, receive):
            self.assertEqual(grid["bounds"], (500030, 4100000, 500060, 4100030))
            return np.full((3, 3), {"red": 0.2, "nir": 0.6, "scl": 4}[name], np.float32)

        with (patch("ndvi_monthly_sources._hls", return_value=(hls, "saved")),
              patch("ndvi_monthly_sources._landsat_inventory", return_value=[]),
              patch("ndvi_monthly_sources.candidates", return_value={day: [{"id": "S2A_test"}]}) as catalogue,
              patch("ndvi_monthly_sources.read_asset", side_effect=band) as download):
            records, report = self.prepare()
            self.assertTrue(report["backfillComplete"])
            self.assertEqual(report["downloadPlan"]["plan"]["sentinelSelected"], 1)
            self.assertEqual(read_record(self.root / REPORTS / "monthly-download-plan.json"),
                             report["downloadPlan"])
            self.assertEqual([s["workflowStep"] for s in self.events if "workflowStep" in s][0], "baseline")
            self.assertLess(next(i for i, e in enumerate(self.events) if e["stage"] == "Checking observed monthly coverage"),
                            next(i for i, e in enumerate(self.events) if e["stage"] == "Checking selected Sentinel-2 originals"))
            recovered = next(row for row in records if row["date"] == day)
            self.assertEqual(recovered["purpose"], "coverage")
            with open_monthly_source(self.root, recovered) as raster:
                np.testing.assert_allclose(raster.ReadAsArray(), [[NODATA, 0.5, NODATA]], atol=1e-6)
            # The month is still thin. Keep the recovered day and avoid rereading any bands.
            repeated, report = self.prepare()
            self.assertEqual(report["downloadPlan"]["plan"]["sentinelSelected"], 0)
            self.assertIn(recovered, repeated)
            # A new HLS observation removes the need to check this month.
            hls.append(self.observation("2021-01-20", [0.1, 0.2, 0.3]))
            again, report = self.prepare()
            self.assertEqual(report["downloadPlan"]["plan"]["sparseMonths"], 0)
            self.assertIn(recovered, again)
            offline, _ = self.prepare(backfill=False)
            self.assertIn(recovered, offline)
            catalogue.assert_called_once()
            self.assertEqual(download.call_count, 3)

    def test_same_day_original_can_only_add_missing_cells(self):
        daily = [{"family": "hls", "sourceIds": ["HLS.S30.test"], "pixels": [0.35, np.nan]},
                 {"family": "sentinel-2", "pixels": [0.8, 0.45]}]
        values, flags = merge_day(daily, lambda row: np.array(row["pixels"], np.float32),
                                  {"sentinel-2": (1.0, 0.05)}, "hls")
        np.testing.assert_allclose(values, [0.35, 0.5])
        np.testing.assert_array_equal(flags, [SOURCE_BITS["hls"], SOURCE_BITS["sentinel-2"]])

    def test_failed_hls_does_not_trigger_bulk_originals(self):
        with (patch("ndvi_monthly_sources.earthdata_token", return_value="test"),
              patch("ndvi_monthly_sources.prepare_observations", side_effect=TimeoutError()),
              patch("ndvi_monthly_sources._landsat_inventory") as landsat,
              patch("ndvi_monthly_sources._sentinel") as sentinel):
            rows, report = self.prepare()
            self.assertFalse(rows)
            self.assertFalse(report["backfillComplete"])
            self.assertTrue(report["blockers"])
            landsat.assert_not_called()
            sentinel.assert_not_called()

    def test_cached_scene_inventory_and_only_requested_landsat_downloads(self):
        scenes = [{"id": f"test{i}", "platform": f"landsat-{family}", "assets": {}, "date": day}
                  for i, (family, day) in enumerate([(7, "2016-12-01"), (7, "2017-01-04"),
                                                    (8, "2017-01-08"), (9, "2021-01-10")])]
        folder = self.root / DIRECTORY / "landsat"
        folder.mkdir(parents=True)
        write_record(folder / "catalog-2016-01-01-2021-12-31.json", {"boundary": {}, "items": scenes})
        path = _cache_folder(self.root, self.base, self.grid)
        args = (self.root, self.base, self.grid, path, date(2016, 12, 1), self.through, lambda **_: None, True, [])
        deferred, completed = {}, {}
        data = np.zeros((1, 3), dtype=np.uint16)
        with (patch("ndvi_monthly_sources.catalog") as catalogue,
              patch("ndvi_monthly_sources.cropped_bands", return_value=(data,)) as fetch,
              patch("ndvi_monthly_sources.surface_ndvi", return_value=data.astype(np.float32))):
            baseline, _ = _landsat_records(*args, deferred=deferred)
            self.assertEqual([row["date"] for row in baseline], ["2016-12-01"])
            self.assertEqual(len(deferred), 3)
            key = ("2017-01-08", "landsat-8")
            _landsat_records(*args, requested={key: deferred[key]}, purposes={key: "coverage"})
            second, _ = _landsat_records(*args, deferred={}, completed=completed)
            self.assertEqual(completed, {key: "coverage"})
            self.assertEqual(len(second), 2)
            catalogue.assert_not_called()
            self.assertEqual([call.args[0]["id"] for call in fetch.call_args_list], ["test0", "test2"])
