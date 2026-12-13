"""Checks for same-date original-pixel recovery before monthly compositing."""

from datetime import date, datetime, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

try:
    import numpy as np
    from osgeo import gdal
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import read_record, write_record
from earthdata import TOKEN_FILE, TOKEN_REQUIRED
from geodata import NODATA
from ndvi_monthly import build_monthly
from ndvi_monthly_sources import _hls, _restore_native_day, monthly_backfill_blockers, open_monthly_source
from satellite_import import series_status


class MonthlyObservationTests(unittest.TestCase):
    def test_a_clear_original_cell_fills_an_omitted_cutout_before_monthly_estimates(self):
        day = "2019-07-12"
        grid = {"bounds": (500000, 4100000, 500090, 4100030), "width": 3, "height": 1,
                "mask": np.ones((1, 3), dtype=bool)}
        native = {"bounds": grid["bounds"], "width": 9, "height": 3, "mask": np.ones((3, 9), dtype=bool)}
        omitted = np.zeros((3, 9), dtype=bool)
        omitted[:, 3:] = True
        starting = np.full((3, 9), NODATA, dtype=np.float32)
        starting[:, :3] = 0.3

        transfer = Mock()

        def original_band(item, name, grid, receive):
            receive(32)
            self.assertEqual(item["id"], "S2A_original")
            if name == "scl":
                return np.tile([4, 4, 4, 9, 9, 9], (3, 1))
            return np.full((3, 6), 0.2 if name == "red" else 0.6, dtype=np.float32)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sources" / "andarax" / "daily.tif"
            path.parent.mkdir(parents=True)
            with (patch("ndvi_monthly_sources._raster", side_effect=lambda *args: starting.copy()),
                  patch("ndvi_monthly_sources.read_asset", side_effect=original_band),
                  patch("ndvi_monthly_sources.candidates") as catalogue):
                restored = _restore_native_day(
                    root, path, grid, native, omitted, {"sourceIds": ["S2A_saved"]}, None,
                    day, {day: [{"id": "S2A_original"}]}, True, transfer=transfer,
                )
                cache_hit = _restore_native_day(
                    root, path, grid, native, omitted, {"sourceIds": ["S2A_saved"]}, None, day, {}, False, transfer=transfer,
                )
                catalogue.assert_not_called()
            transfer.new_window.assert_called_once_with(day, day)
            transfer.capture.assert_called_once_with(day, 3)
            self.assertEqual(transfer.bytes_received.call_count, 3)
            self.assertEqual(transfer.band_read.call_count, 3)
            self.assertEqual(restored, cache_hit)
            self.assertEqual(restored["restoredPixels"], 1)
            self.assertEqual(restored["clearPixels"], 2)
            self.assertTrue(restored["cutoutChecked"])
            self.assertEqual(restored["sourceIds"], ["S2A_original", "S2A_saved"])
            with open_monthly_source(root, restored) as raster:
                np.testing.assert_allclose(raster.ReadAsArray(), [[0.3, 0.5, NODATA]], atol=1e-6)

    def test_monthly_worker_reports_the_first_band_and_retry_before_publishing_a_month(self):
        day = "2017-02-15"
        base = {"boundary": {}, "bounds": [-3, 36, -2, 37], "layers": [{"id": "ndvi", "frames": [
            {"captured": day, "values": {"path": "values/saved.tif"}},
        ]}]}
        grid = {"bounds": (500000, 4100000, 500030, 4100030), "width": 1, "height": 1,
                "mask": np.ones((1, 1), dtype=bool)}
        native = {**grid, "width": 3, "height": 3, "mask": np.ones((3, 3), dtype=bool)}
        snapshots = []

        def track(path, fields):
            write_record(path, fields)
            if path.name == "monthly-progress.json":
                snapshots.append(read_record(path))

        with (TemporaryDirectory() as directory,
              patch("ndvi_monthly.read_manifest", return_value=base),
              patch("ndvi_monthly.approved_grid", return_value=grid),
              patch("ndvi_monthly.monthly_backfill_blockers", return_value=[]),
              patch("ndvi_monthly.write_record", side_effect=track),
              patch("ndvi_monthly_sources._native_grid", return_value=(native, native["mask"], "test")),
              patch("ndvi_monthly_sources.candidates", return_value={day: [{"id": "S2A_test"}]}),
              patch("ndvi_monthly_sources.read_asset", side_effect=TimeoutError("https://test.invalid/?secret")),
              patch("ndvi_monthly_sources._landsat_records", return_value=([], [])),
              patch("ndvi_monthly_sources._hls", return_value=([], "saved"))):
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "still need original imagery"):
                build_monthly(root, root / "monthly.sqlite", date(2017, 2, 28))

        first_band = next(item for item in snapshots if (item.get("activity") or {}).get("scene"))
        self.assertEqual((first_band["done"], first_band["total"]), (0, 1))
        self.assertEqual(first_band["activity"]["date"], day)
        self.assertIn("mask", first_band["activity"]["label"])
        self.assertEqual(datetime.fromisoformat(first_band["updatedAt"]).tzinfo, timezone.utc)
        checked = next(item for item in snapshots if item["done"] == 1
                       and item["stage"] == "Checking selected Sentinel-2 originals")
        self.assertEqual(checked["activity"]["retryDates"], 1)
        self.assertEqual(checked["activity"]["lastRetryDate"], day)
        self.assertEqual(snapshots[-1]["state"], "blocked")
        self.assertIsNone(snapshots[-1]["activity"])
        self.assertNotIn("secret", str(snapshots))

    def test_historical_hls_backfill_reports_missing_authentication(self):
        with (TemporaryDirectory() as directory,
              patch.dict(os.environ, {"LOCALAPPDATA": directory, "EARTHDATA_TOKEN": ""})):
            blockers = monthly_backfill_blockers(date(2008, 1, 1), date(2019, 12, 31))
            self.assertEqual(blockers, [TOKEN_REQUIRED])
            self.assertEqual(monthly_backfill_blockers(date(2020, 1, 1), date(2020, 1, 31)), [])
            self.assertEqual(monthly_backfill_blockers(date(2008, 1, 1), date(2012, 12, 31)), [])

    def test_local_token_is_loaded_on_demand_and_is_excluded_from_import_status(self):
        first, through = date(2017, 1, 1), date(2017, 1, 31)
        with (TemporaryDirectory() as profile,
              TemporaryDirectory() as archive,
              patch.dict(os.environ, {"LOCALAPPDATA": profile, "EARTHDATA_TOKEN": ""}),
              patch("ndvi_monthly_sources.prepare_observations", return_value=[]) as prepare):
            root = Path(archive)
            path = Path(profile) / "Algarroba" / TOKEN_FILE
            path.parent.mkdir()
            path.write_text("", encoding="utf-8")
            self.assertFalse(series_status(root, "monthly", {})["earthdata"])

            path.write_text("test.earthdata.file\r\n", encoding="utf-8-sig")
            self.assertEqual(monthly_backfill_blockers(first, through), [])
            ready = series_status(root, "monthly", {})
            self.assertTrue(ready["earthdata"])
            self.assertNotIn("test.earthdata.file", str(ready))
            with patch.dict(os.environ, {"EARTHDATA_TOKEN": "test.environment.fallback"}):
                _, provider = _hls(root, {"boundary": {}}, {}, first, through, lambda **_: None, True, [])
            self.assertEqual(provider, "NASA Earthdata")
            self.assertEqual(prepare.call_args.args[-1], "test.earthdata.file")

            path.write_text("multiple test words\n", encoding="utf-8")
            self.assertEqual(monthly_backfill_blockers(first, through), [TOKEN_REQUIRED])
            with patch.dict(os.environ, {"EARTHDATA_TOKEN": "test.environment.fallback"}):
                self.assertEqual(monthly_backfill_blockers(first, through), [])
