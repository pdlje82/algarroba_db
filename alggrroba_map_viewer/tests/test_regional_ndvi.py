"""Regional NDVI tests run against isolated data using QGIS Python."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

try:
    import numpy as np
    from osgeo import gdal, ogr
    from shapely import box, to_wkb, union_all
except ImportError as error:
    raise unittest.SkipTest("Run the raster tests with QGIS Python.") from error

from archive import read_record, write_record
from download_failure import DownloadFailed
import regional_ndvi_worker as worker
from geodata import ANALYSIS_CRS, NODATA, transform_geometry
from ndvi_monthly import build_from_sources
from ndvi_monthly_model import month_bounds
from ndvi_monthly_sources import _write_observation
from ndvi_series import REPORTS, archive_name, report_name, signature
from regional_ndvi import FOLDER, products, native_signature, release_current
from regional_ndvi_worker import blocks, interim, native_frames, phases, source_batch

CODE = "34010404013"
JAN = date(2008, 1, 1), date(2008, 1, 31)
PROFILE = {"reference": "hls", "sourceTransforms": {
    "hls": {"coefficients": [1., 0.]}, "landsat-5": {"coefficients": [1., .05]}}}


def feature(shape):
    polygon = ogr.CreateGeometryFromWkb(to_wkb(shape))
    geom = json.loads(transform_geometry(polygon, ANALYSIS_CRS, 4326).ExportToJson())
    return {"properties": {"id": CODE, "name": "Test town"}, "geometry": geom}


class RegionalNdviTests(unittest.TestCase):
    def setUp(self):
        gdal.UseExceptions()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.work = self.root / FOLDER / CODE / "mainland"
        self.work.mkdir(parents=True)
        self.land = box(540000, 4080000, 543000, 4083000)
        self.existing = box(539000, 4079900, 541500, 4083100)
        self.key, self.base, self.grid = next(blocks(feature(self.land), self.existing))
        write_record(self.work.parent / "blocks.json", {"blocks": {self.key: self.base["revision"]}})
        self.progress = Mock()

    def observation(self):
        path = self.work / "sources/andarax/day.tif"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = np.where(self.grid["mask"], .41, NODATA).astype(np.float32)
        return _write_observation(self.work, path, self.grid, data, {
            "date": "2008-01-15", "family": "landsat-5", "sourceIds": ["LT5-local"]})

    def test_island_and_base_overlap_excluded(self):
        self.assertEqual(self.grid["mask"].sum(), 5000)
        self.assertTrue(all(v % 30 == 0 for v in self.grid["bounds"]))
        island = box(534000, 3980100, 534300, 3980400)
        rows = list(blocks(feature(union_all([self.land, island])), self.existing))
        self.assertEqual([(k, grid["mask"].sum()) for k, _, grid in rows], [("mainland", 5000)])
        with self.assertRaises(ValueError):
            products(self.root, ["../x"])

    def test_existing_offshore_block_is_ignored_without_invalidating_the_mainland(self):
        island = box(534000, 3980100, 534300, 3980400)
        town = feature(union_all([self.land, island]))
        write_record(self.root / "regional/municipalities.geojson", {"features": [town]})
        path = self.work.parent / "blocks.json"
        mainland = next(blocks(town, self.existing))[1]["revision"]
        saved = {"blocks": {"mainland": mainland, "alboran": "old"}}
        write_record(path, saved)
        with patch.object(worker, "baseline", return_value=(self.existing, PROFILE)):
            self.assertEqual([w.name for _, w, *_ in worker.study_blocks(self.root, [CODE])], ["mainland"])
            self.assertEqual(read_record(path), saved)
            self.assertFalse((self.work.parent / "alboran").exists())
            saved["blocks"]["mainland"] = "changed"
            write_record(path, saved)
            with self.assertRaisesRegex(ValueError, "footprint changed"):
                list(worker.study_blocks(self.root, [CODE]))

    def test_schedule_has_no_silent_holes_or_double_votes(self):
        last = date(2026, 11, 30)
        schedule = phases(last)
        self.assertEqual(schedule[0], [JAN])
        self.assertTrue(all(2013 <= start.year <= 2019 for start, _ in schedule[-1]))
        months = [m for phase in schedule for period in phase for m in month_bounds(*period)]
        self.assertEqual(sorted(months), month_bounds(JAN[0], last))

    def test_failed_inventory_is_retried_and_successful_crops_reused(self):
        observation = self.observation()
        with patch("regional_ndvi_worker.prepare_monthly_sources") as prepare:
            prepare.return_value = [], {"backfillComplete": False, "blockers": ["NASA unavailable"]}
            with self.assertRaisesRegex(ValueError, "NASA unavailable"):
                source_batch(self.work, self.base, self.grid, *JAN, self.progress)
            prepare.return_value = [observation], {"backfillComplete": True}
            for _ in range(2):
                result = source_batch(self.work, self.base, self.grid, *JAN, self.progress)
                self.assertEqual(result["records"], [observation])
            self.assertEqual(prepare.call_count, 2)
            (self.work / observation["path"]).unlink()
            source_batch(self.work, self.base, self.grid, *JAN, self.progress)
            self.assertEqual(prepare.call_count, 3)

    def test_sparse_interim_archive_and_verified_release(self):
        record = self.observation()
        for period in (JAN, (date(2008, 3, 1), date(2008, 3, 31))):
            interim(self.work, self.base, self.grid, month_bounds(*period), [record], PROFILE, self.progress)
        item, = products(self.root, [CODE])
        self.assertFalse(item["complete"])
        self.assertEqual(len(item["manifest"]["coverage"]), 2)
        first, third = item["manifest"]["layers"][0]["frames"]
        self.assertEqual(third["ndviQuality"]["missing"], 5000)
        self.assertEqual(first["ndviQuality"]["estimated"], 0)
        with gdal.Open(str(self.work / first["values"]["path"])) as data:
            self.assertEqual(data.RasterCount, 8)
            band = data.ReadAsArray()
            self.assertTrue(np.allclose(band[0][self.grid["mask"]], .46))
            self.assertTrue(np.all(band[1][self.grid["mask"]] == 1))

        fire = {"id": "test-fire", "properties": {"start": "2008-02-01"}, "geometry": self.base["boundary"]}
        (self.work / REPORTS).mkdir(parents=True, exist_ok=True)
        _, _, report = build_from_sources(
            self.work, self.work / archive_name("monthly"), self.base, self.grid,
            month_bounds(JAN[0], date(2008, 3, 31)), [record], {"backfillComplete": True},
            self.work, self.progress, sensor_profile=PROFILE, fire_catalog={"features": [fire], "revision": "fire-a"})
        self.assertEqual(report["fireBreaks"][0]["id"], "test-fire")
        final, = products(self.root, [CODE])
        self.assertTrue(final["manifest"]["monthlyRelease"])
        self.assertFalse(final["manifest"]["hasValidatedEstimates"])
        self.assertEqual(final["manifest"]["fireRevision"], "fire-a")
        self.assertEqual(len(final["manifest"]["layers"][0]["frames"]), 3)

    def run_with_missing_image(self, *, recover):
        second = self.root / FOLDER / "34010404088" / "mainland"
        second.mkdir(parents=True)
        feb = (date(2008, 2, 1), date(2008, 2, 29))
        rows = [(CODE, self.work, self.base, self.grid, PROFILE),
                ("34010404088", second, dict(self.base, title="Next town"), self.grid, PROFILE)]
        calls = []
        failures_left = 1 if recover else 2

        def partial(folder, base, grid, first, last, progress, **kwargs):
            nonlocal failures_left
            calls.append((folder, first))
            if folder == self.work and first == JAN[0] and failures_left:
                failures_left -= 1
                return [], dict(backfillComplete=False, blockers=["Unreadable Landsat crop."],
                                failedLandsatScenes=["LE07_20080119"], landsatFailures={"LE07_20080119": "HTTP 502"})
            return [], {"backfillComplete": True}

        with patch.object(worker, "study_blocks", side_effect=lambda root, ids: [r for r in rows if r[0] in ids]), \
                patch.object(worker, "phases", return_value=[[JAN], [feb]]), \
                patch.object(worker, "prepare_monthly_sources", side_effect=partial), \
                patch.object(worker, "interim") as render, patch.object(worker, "validate_and_publish") as publish:
            worker.prepare(self.root, [CODE, "34010404088"], self.progress, date(2026, 1, 31))
            self.assertEqual(calls, [(self.work, JAN[0]), (second, JAN[0]), (self.work, feb[0]),
                                     (second, feb[0]), (self.work, JAN[0])])
            self.assertEqual(render.call_count, 4 if recover else 3)
            self.assertEqual([call.args[1] for call in publish.call_args_list],
                             [second, self.work] if recover else [second])
            updates = [call.kwargs for call in self.progress.call_args_list if "pendingCount" in call.kwargs]
            issue = updates[0]["pending"][0]
            self.assertEqual(issue["scenes"], ["LE07_20080119"])
            self.assertIn("HTTP 502", issue["reason"])
            self.assertEqual(updates[-1]["pendingCount"], 0 if recover else 1)
            self.assertEqual(updates[-1]["recoveredCount"], int(recover))
            counts = self.progress.call_args.kwargs["batchProgress"]
            self.assertTrue(counts["mainland"])
            self.assertEqual(counts["total"], 4)
            self.assertEqual(counts["ready"], 4 if recover else 3)
            audit = read_record(self.work / "batches/2008-01-01-2008-01-31.json")
            self.assertEqual(audit["complete"], recover)
            if not recover:
                # Restarting after a permanent failure reads only the missing period.
                calls.clear()
                worker.prepare(self.root, [CODE, "34010404088"], self.progress, date(2026, 1, 31))
                self.assertEqual(calls, [(self.work, JAN[0])])
                self.assertEqual(self.progress.call_args.kwargs["batchProgress"]["reused"], 3)

    def test_temporary_download_failure_is_retried_after_other_towns(self):
        self.run_with_missing_image(recover=True)

    def test_persistent_download_failure_blocks_only_that_release(self):
        self.run_with_missing_image(recover=False)

    def test_progress_errors_cannot_be_swallowed_as_provider_failures(self):
        def provider(root, base, grid, first, last, progress, **kwargs):
            try:
                progress(stage="Preparing HLS observations")
            except (RuntimeError, ValueError, OSError):
                return [], dict(backfillComplete=False, blockers=["Provider offline"])
        self.progress.side_effect = ValueError("Regional storage limit")
        with patch.object(worker, "prepare_monthly_sources", side_effect=provider):
            with self.assertRaisesRegex(ValueError, "Regional storage limit"):
                source_batch(self.work, self.base, self.grid, *JAN, self.progress)
        with patch.object(worker, "prepare_monthly_sources", side_effect=ValueError("Invalid grid")):
            with self.assertRaisesRegex(ValueError, "Invalid grid"):
                source_batch(self.work, self.base, self.grid, *JAN, self.progress)
        self.assertFalse((self.work / "batches").exists())

    def test_provider_failure_never_exposes_signed_urls_in_progress(self):
        with patch.object(worker, "prepare_monthly_sources", side_effect=DownloadFailed("https://example/?token=secret")):
            with self.assertRaises(worker.PendingBatch) as error:
                source_batch(self.work, self.base, self.grid, *JAN, self.progress)
        self.assertNotIn("secret", str(error.exception.issue))
        self.assertNotIn("secret", (self.work / "batches/2008-01-01-2008-01-31.json").read_text())

    def test_detail_archive_uses_exact_base_windows_and_does_not_replace_other_dates(self):
        import regional_detail

        observed = self.observation()
        first = date(2020, 5, 1)
        last = date(2020, 5, 3)
        layer = {"id": "ndvi-3day-hls", "frames": []}
        sources = [(first, {"raster": observed["path"], "clearPixels": 5000})]
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("ndvi_observations.prepare_observations", return_value=sources) as read, \
                patch("regional_detail.selection") as selection:
            for start, center, end in [(first, date(2020, 5, 2), last),
                                       (date(2020, 5, 4), date(2020, 5, 5), date(2020, 5, 6))]:
                selection.return_value = layer, [{"periodStart": str(start), "captured": str(center), "periodEnd": str(end)}]
                item, = regional_detail.build(self.root, [CODE], "hls", start, end, self.progress)
            self.assertIsNone(read.call_args.args[-1])
            self.assertEqual(item["source"], "hls")
            frames = item["manifest"]["layers"][0]["frames"]
            self.assertEqual([frame["captured"] for frame in frames], ["2020-05-02", "2020-05-05"])
            self.assertEqual(frames[0]["ndviQuality"]["observed"], 5000)
            self.assertEqual(frames[1]["ndviQuality"]["missing"], 5000)
            self.assertEqual(products(self.root, [CODE]), [])

    def test_detail_hls_recheck_preserves_observations_and_their_audit(self):
        import regional_detail

        first, last = "2021-08-01", "2021-08-03"
        window = {"periodStart": first, "captured": "2021-08-02", "periodEnd": last}
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        good = [(date.fromisoformat(first), {"raster": self.observation()["path"], "clearPixels": 5000})]
        # A partial inventory still gives full coverage through interpolation,
        # but none of the observations in the window made it into the refresh.
        weaker = [(date(2021, 7, 31), good[0][1]), (date(2021, 8, 4), good[0][1])]
        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("regional_detail.selection", return_value=({"id": "ndvi-3day-hls"}, [window])), \
                patch("ndvi_observations.prepare_observations", side_effect=[good, weaker, weaker, good]):
            for attempt in range(4):
                item, = regional_detail.build(self.root, [CODE], "hls", first, last, self.progress)
                frame, = item["manifest"]["layers"][0]["frames"]
                self.assertEqual(frame["ndviQuality"]["observed"], 5000)
                self.assertTrue((self.work / frame["values"]["path"]).is_file())
                self.assertEqual(item["manifest"]["retainedDates"], [window["captured"]] if attempt in (1, 2) else [])
        self.assertEqual(len(list((self.work / REPORTS).glob("detail-hls-*.json"))), 2)

    def test_detail_hls_public_interval_can_use_saved_december_bracket(self):
        import regional_detail

        first, last = "2020-01-01", "2020-01-03"
        window = {"periodStart": first, "captured": "2020-01-02", "periodEnd": last}
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        row = self.observation()
        later = [(date(2020, 1, 4), {"raster": row["path"], "clearPixels": 5000})]
        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("regional_detail.selection", return_value=({"id": "ndvi-3day-hls"}, [window])), \
                patch("ndvi_monthly_sources._cached_hls", return_value={"2019-12-31": row}), \
                patch("ndvi_observations.prepare_observations", return_value=later) as read:
            item, = regional_detail.build(self.root, [CODE], "hls", first, last, self.progress)
            self.assertEqual(read.call_args.args[4], date(2020, 1, 1))
            self.assertIsNone(read.call_args.args[-1])
            frame, = item["manifest"]["layers"][0]["frames"]
            self.assertEqual(frame["ndviQuality"]["estimated"], 5000)

    def test_pixel_inspection_is_scoped_to_selected_town_date_and_view(self):
        import eco_pixels
        import regional_pixels
        from regional_runtime import selection_key

        interim(self.work, self.base, self.grid, month_bounds(*JAN), [self.observation()], PROFILE, self.progress)
        town = feature(self.land)
        write_record(self.root / "regional/municipalities.geojson", {"features": [town]})
        point = ogr.CreateGeometryFromJson(json.dumps(self.base["boundary"])).Centroid()
        body = {"asset": f"rg-{selection_key([CODE])}-evidence-2008-01-01",
                "lon": point.GetX(), "lat": point.GetY()}
        with patch.object(regional_pixels, "_single", eco_pixels._inspect):
            obs = regional_pixels.block(self.root, body)
            self.assertEqual(obs["values"], [1])
            self.assertEqual(obs["resolution"], 30)
            self.assertFalse(regional_pixels.block(self.root, {**body, "lon": -2.0})["available"])
            points = [{"lon": lon, "lat": body["lat"]} for lon in (-2.0, body["lon"])]
            with patch.object(eco_pixels, "_single", eco_pixels._inspect):
                batch = eco_pixels.block(self.root, {"asset": body["asset"], "points": points})
            self.assertFalse(batch["readings"][0]["available"])
            self.assertEqual(batch["readings"][1], obs)
            body["asset"] = body["asset"].replace("2008-01", "2008-02")
            self.assertFalse(regional_pixels.block(self.root, body)["available"])

    def test_detail_sentinel_only_renders_matching_days_and_reuses_asset(self):
        import regional_detail

        day = "2021-08-03"
        selected = ({"id": "ndvi"}, [{"captured": day}])
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        scene = {"id": "S2A_a", "collection": "sentinel-2-l2a", "properties": {"datetime": day + "T10:00:00Z"}}

        def mock_band(item, band, grid, receive):
            return np.full_like(grid["mask"], {"scl": 4., "red": .2, "nir": .6}[band], dtype=np.float32)

        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("regional_detail.selection", return_value=selected), \
                patch("regional.candidates", return_value={day: [scene], "2021-08-02": [scene]}), \
                patch("regional.read_asset", side_effect=mock_band) as read:
            release = dict(monthlyRelease=True, end=day, regionalKey=self.base["revision"],
                           fireRevision="fires", sensorProfile="profile")
            self.assertTrue(release_current(self.work, release, day, "fires", "profile"))
            for attempt in range(2):
                item, = regional_detail.build(self.root, [CODE], "sentinel-2", "2021-08-01", day, self.progress)
                self.assertEqual(release_current(self.work, release, day, "fires", "profile"), attempt == 1)
                self.assertIsNone(native_signature(self.work, "2021-07-31", self.base["revision"]))
                release["nativeSignature"] = native_signature(self.work, day, self.base["revision"])
            self.assertFalse(release_current(self.work, release, day, "new-fires", "profile"))
            self.assertFalse(release_current(self.work, release, day, "fires", "new-profile"))
            self.assertEqual(read.call_count, 4)
            self.assertEqual(item["source"], "sentinel-2")
            frame, = item["manifest"]["layers"][0]["frames"]
            self.assertEqual(frame["captured"], day)
            native = native_frames(self.root, self.work, self.base, date(2021, 8, 1), date(2021, 8, 31))
            self.assertEqual(native[day], (self.work, frame))
            self.assertEqual(frame["values"]["transform"][1], 10)
            with gdal.Open(str(self.work / frame["values"]["path"])) as data:
                band = data.ReadAsArray()
                self.assertTrue(np.allclose(band[band != NODATA], .5))

    def test_planner_checks_base_calibration_and_replacement_assets(self):
        import regional_detail
        import regional_ndvi
        main = self.root / archive_name("monthly")
        main.touch()
        monthly = self.work / archive_name("monthly")
        monthly.touch()
        detail = self.work / regional_detail.FILES["sentinel-2"]
        row = dict(captured="2021-08-03", asset="first", values=dict(path="values/first.tif"))
        fingerprint = signature(PROFILE["sourceTransforms"])
        regional = dict(monthlyRelease=True, end="2099-12-31", regionalKey="grid", sensorProfile=fingerprint)
        releases = {main: dict(revision="initial"), monthly: regional,
                    detail: dict(regionalKey="grid", layers=[dict(id="ndvi", frames=[row])])}
        write_record(self.work.parent / "blocks.json", {"blocks": {self.key: "grid"}})
        (self.root / REPORTS).mkdir(parents=True, exist_ok=True)
        write_record(self.root / REPORTS / report_name("monthly", "initial"), dict(sensorCalibration=PROFILE))
        with patch.object(regional_ndvi, "read_manifest", side_effect=releases.__getitem__):
            self.assertTrue(products(self.root, [CODE])[0]["complete"])
            regional["sensorProfile"] = "previous"
            self.assertFalse(products(self.root, [CODE])[0]["complete"])
            regional["sensorProfile"] = fingerprint
            detail.touch()
            self.assertFalse(products(self.root, [CODE])[0]["complete"])
            regional["nativeSignature"] = signature({"2021-08-03": "first"})
            self.assertTrue(products(self.root, [CODE])[0]["complete"])
            row["asset"] = "replacement"
            regional_ndvi._native_assets.cache_clear()
            self.assertFalse(products(self.root, [CODE])[0]["complete"])

    def test_detail_sentinel_missing_cloudy_or_partial_listing_keeps_saved_frame(self):
        import regional_detail

        day = "2021-08-03"
        study = [(CODE, self.work, self.base, self.grid, PROFILE)]
        scene = {"id": "full", "collection": "sentinel-2-l2a", "properties": {"datetime": day + "T10:00:00Z"}}
        listings = [{day: [dict(scene, id=name)]} if name else {}
                    for name in ("full", None, "cloudy", "partial", "new")]

        def band(item, name, grid, receive):
            data = np.full_like(grid["mask"], {"scl": 4., "red": .2, "nir": .6}[name], dtype=np.float32)
            if name == "scl" and item["id"] in ("cloudy", "partial"):
                data[:len(data) if item["id"] == "cloudy" else len(data)//2] = 9
            return data

        with patch("regional_ndvi_worker.study_blocks", return_value=study), \
                patch("regional_detail.selection", return_value=({"id": "ndvi"}, [{"captured": day}])), \
                patch("regional.candidates", side_effect=listings), patch("regional.read_asset", side_effect=band):
            for attempt in range(len(listings)):
                item, = regional_detail.build(self.root, [CODE], "sentinel-2", day, day, self.progress)
                frame, = item["manifest"]["layers"][0]["frames"]
                self.assertEqual(frame["sourceIds"], ["new" if attempt == 4 else "full"])
                self.assertEqual(item["manifest"]["retainedDates"], [day] if 0 < attempt < 4 else [])
        self.assertEqual(sum(call.kwargs.get("retainedFrames", 0) for call in self.progress.call_args_list), 3)
