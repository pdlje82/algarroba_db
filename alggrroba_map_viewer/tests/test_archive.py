import contextlib
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from archive import ArchiveWriter, PreparationBusy, WILDFIRE_LABELS, preparation_lock, read_manifest, read_record, relocate_archive, write_record
from andarax_boundary import MARKED_GAPS, boundary_key, compatible_boundary, local_bookmarks, publish_boundary
from ndvi_extras import ARCHIVE as EXTRA_ARCHIVE, LANDSAT_FILES, REPORT_DIR
from ndvi_fill import ARCHIVE as NDVI_ARCHIVE, LAYER as NDVI_FILLED, PREVIEW_ARCHIVE, PREVIEW_PREFIX
from ndvi_series import MONTHLY_LAYER, REPORTS, archive_name, report_name
from satellite_import import (
    AL20_HOLD, import_status, run_import, series_status, shared_hls_access, start_import, start_series, window_counts,
)
from server import MapServer, TRANSPARENT, add_andarax_products, attach_series_provenance, open_server
from wildfire_labels import read_labels, store_label


class ArchiveTests(unittest.TestCase):
    def test_progress_read_during_replacement(self):
        path = Path("progress.json")
        with patch.object(Path, "read_text", side_effect=[PermissionError(), '{"step": 3}']), patch("archive.time.sleep") as wait:
            self.assertEqual(read_record(path), {"step": 3})
            wait.assert_called_once_with(.04)
        with patch.object(Path, "read_text", side_effect=PermissionError()) as read, patch("archive.time.sleep"):
            with self.assertRaises(PermissionError):
                read_record(path)
            self.assertEqual(read.call_count, 3)
        with patch.object(Path, "read_text", side_effect=FileNotFoundError()) as read:
            self.assertEqual(read_record(path), {})
            read.assert_called_once()

    def manifest(self, frame):
        return {
            "title": "Test region", "start": "2017-01-01", "end": "2017-01-02", "bounds": [-3, 36, -2, 37],
            "boundary": {"type": "Polygon", "coordinates": []}, "base": "map", "coverage": [],
            "revision": "test-1",
            "layers": [{"id": "map", "frames": [{"asset": frame, "values": {"path": "values/test.tif"}}]}],
        }

    def test_corrected_andarax_boundary_fills_only_the_marked_holes(self):
        def rectangle(x, y, d):
            return [[x-d, y-d], [x+d, y-d], [x+d, y+d], [x-d, y+d], [x-d, y-d]]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "andarax.sqlite"
            original = self.manifest("topo")
            old_path = root / "boundary.geojson"
            outside = rectangle(-2.66, 36.92, .3)
            untouched = rectangle(-2.83, 37.03, .002)
            geometry = {"type": "Polygon", "coordinates": [outside, untouched, *[rectangle(x, y, .002) for x, y in MARKED_GAPS]]}
            old_path.write_text(json.dumps({"type": "Feature", "geometry": geometry, "properties": {}}), encoding="utf-8")
            original.update(boundary=geometry, boundaryValues={"path": old_path.name, "crs": "4326"})
            with ArchiveWriter(path) as writer:
                with writer.write_asset("topo", {"asset": "topo"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(original)
            publish_boundary(root, path)
            updated = read_manifest(path)
            self.assertEqual(updated["boundary"]["coordinates"], [outside, untouched])
            self.assertEqual(updated["bounds"], original["bounds"])
            self.assertEqual(updated["layers"], original["layers"])
            self.assertTrue(compatible_boundary(updated, original))
            self.assertEqual(json.loads(old_path.read_text())["geometry"], geometry)
            self.assertEqual(json.loads((root / updated["boundaryValues"]["path"]).read_text())["geometry"], updated["boundary"])

    def test_expanded_outline_accepts_earlier_products_and_preserves_bookmarks(self):
        old = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
        current = {"boundary": {"type": "Polygon", "coordinates": []}, "previousBoundaryKeys": [boundary_key(old)]}
        different = {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [2, 1], [0, 0]]]}
        self.assertTrue(compatible_boundary(current, {"boundary": old}))
        self.assertFalse(compatible_boundary(current, {"boundary": different}))
        existing = [{"label": "Alhama", "position": [-2.57, 36.956], "zoom": 13}]
        bookmarks = local_bookmarks(existing)
        self.assertEqual([item["label"] for item in bookmarks], ["Alhama", "Serbalillo", "Terque"])
        self.assertEqual(local_bookmarks(bookmarks), bookmarks)

    def test_monthly_release_hides_pilots_and_never_uses_retired_fallbacks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = self.manifest("base")
            legacy = root / NDVI_ARCHIVE
            old = self.manifest("old")
            old["base"] = old["layers"][0]["id"] = NDVI_FILLED
            with ArchiveWriter(legacy) as writer:
                with writer.write_asset("old", {"asset": "old"}, allow_empty=True):
                    pass
                writer.publish(old)

            path = root / archive_name("monthly")
            monthly = self.manifest(MONTHLY_LAYER + "-sample")
            monthly.update(start="2008-01-01", monthlyRelease=False)
            monthly["base"] = monthly["layers"][0]["id"] = MONTHLY_LAYER
            with ArchiveWriter(path) as writer:
                for asset in monthly["layers"][0]["frames"]:
                    with writer.write_asset(asset["asset"], asset, allow_empty=True):
                        pass
                writer.publish(monthly)

            current = add_andarax_products(root, self.manifest("base"))
            self.assertNotIn(NDVI_FILLED, {item["id"] for item in current["layers"] + current["layerCatalog"]})
            self.assertNotIn(MONTHLY_LAYER, {item["id"] for item in current["layers"]})

            with ArchiveWriter(path, append=True) as writer:
                writer.publish({**monthly, "monthlyRelease": True})

            current = add_andarax_products(root, self.manifest("base"))
            self.assertEqual(current["defaultLayer"], MONTHLY_LAYER)
            self.assertNotIn(NDVI_FILLED, {item["id"] for item in current["layers"] + current["layerCatalog"]})
            self.assertTrue(legacy.is_file())

    @patch("satellite_import.earthdata_token", return_value="")
    def test_monthly_provenance_keeps_the_local_pilot_separate_from_published_maps(self, _token):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = self.manifest("base")
            draft = self.manifest("monthly-data")
            draft.update(start="2025-06-01", end="2025-06-30", base=MONTHLY_LAYER, monthlyRelease=False)
            draft["layers"][0]["id"] = MONTHLY_LAYER
            filename = archive_name("monthly")
            pilot = root / filename.replace(".sqlite", ".pilot.sqlite")
            with ArchiveWriter(pilot) as writer:
                with writer.write_asset("monthly-data", {"asset": "monthly-data"}, allow_empty=True):
                    pass
                writer.publish(draft)
            write_record(root / "andarax-ndvi-series-monthly-satellite-job.json",
                         {"processStarted": 1_767_225_600_000_000_000})
            status = series_status(root, "monthly", base)
            self.assertEqual(status["pilot"], {"start": "2025-06-01", "through": "2025-06-30", "frames": 1})
            self.assertIsNone(status["readyThrough"])
            self.assertEqual(status["lastAttemptAt"], "2026-01-01T00:00:00+00:00")

            draft.update(monthlyRelease=True, revision="published-1", preparedAt="2026-12-13T16:00:00+00:00")
            with ArchiveWriter(root / filename) as writer:
                with writer.write_asset("monthly-data", {"asset": "monthly-data"}, allow_empty=True):
                    pass
                writer.publish(draft)
            reports = root / REPORTS
            reports.mkdir(parents=True)
            write_record(reports / report_name("monthly", draft["revision"]), {
                "sources": {"sourceCounts": {"hls": 3, "unknown": 18}, "sourceRanges": {"hls": ["2025-06-02", "2025-06-27"]}},
            })
            current = add_andarax_products(root, base)
            layer = next(item for item in current["layers"] if item["id"] == MONTHLY_LAYER)
            self.assertEqual(layer["archiveStatus"], {
                "start": "2025-06-01", "through": "2025-06-30", "preparedAt": draft["preparedAt"],
                "inputCounts": {"hls": 3}, "inputRanges": {"hls": ["2025-06-02", "2025-06-27"]},
            })
            status = series_status(root, "monthly", base)
            self.assertNotIn("pilot", status)
            self.assertEqual(status["readyFrom"], "2025-06-01")
            self.assertEqual(status["readyThrough"], "2025-06-30")

    def test_hls_provenance_counts_only_verified_local_crop_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = self.manifest("hls-data")
            report_dir = root / REPORTS
            report_dir.mkdir(parents=True)
            saved = report_dir / "saved.tif"
            saved.touch()
            write_record(report_dir / report_name("hls", base["revision"]), {
                "sourceArchive": "public-mirror",
                "sourceDates": [
                    {"raster": saved.relative_to(root).as_posix()},
                    {"raster": (report_dir / "missing.tif").relative_to(root).as_posix()},
                    {"raster": "outside.tif"},
                    {"raster": None},
                ],
            })
            layer = attach_series_provenance(root, base, "hls")
            self.assertEqual(layer["archiveStatus"]["inputCache"], {"saved": 1, "recorded": 2})
            self.assertEqual(layer["ndviSeries"]["sourceArchive"], "public-mirror")

    @patch("satellite_import.job_is_running", return_value=True)
    def test_series_progress_reports_current_band_and_limits_log_to_public_events(self, _running):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_record(root / "andarax-ndvi-series-monthly-satellite-job.json",
                         {"log": "monthly.log", "transfer": "monthly.transfer.json"})
            (root / REPORTS).mkdir(parents=True)
            write_record(root / REPORTS / "monthly-progress.json",
                         {"done": 0, "total": 1037, "activity": {"date": "2017-02-15", "label": "Reading the red band"}})
            (root / "monthly.log").write_text(
                "[20:30:00] Error with URL https://example.invalid/signed?private=value\n"
                "[20:31:54] Range transfer failed for S2A_30SWG_20170215_0_L2A red. Retrying from a verified local copy.\n",
                encoding="utf-8")
            sample = {"updatedAt": time.time(), "from": "2017-02-15", "bytesReceived": 1234}
            write_record(root / "monthly.transfer.json", sample)
            state = series_status(root, "monthly", {})
            self.assertEqual(state["transfer"]["bytesReceived"], 1234)
            self.assertEqual(state["done"], 0)
            self.assertTrue(state["updatedAt"])
            self.assertEqual(state["recentLog"], [{"time": "20:31:54", "issue": True,
                "text": "2017-02-15 · 30SWG · Partial read failed. Downloading the full red band."}])
            write_record(root / "monthly.transfer.json", {**sample, "from": "2017-02-14"})
            self.assertIsNone(series_status(root, "monthly", {})["transfer"])

    @patch("satellite_import.earthdata_token", return_value="")
    def test_monthly_pause_preserves_published_release_and_does_not_hide_failed_restart(self, _token):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reports = root / REPORTS
            reports.mkdir(parents=True)
            started = 1_767_225_600_000_000_000
            job = root / "andarax-ndvi-series-monthly-satellite-job.json"
            write_record(job, {"processStarted": started, "result": "stopped.result.json"})
            write_record(root / "stopped.result.json", {"exitCode": 4294967295})
            write_record(reports / "monthly-progress.json", {
                "state": "paused", "stage": "Monthly preparation paused", "detail": "Saved observations retained.",
                "pausedProcessStarted": started, "done": 40, "total": 1037,
                "activity": {"label": "Reading a band"}, "workflowStep": "coverage", "plan": {"months": 12},
            })
            with patch("satellite_import.ready_series", return_value=self.manifest("old")):
                status = series_status(root, "monthly", self.manifest("base"))
                self.assertEqual(status["state"], "paused")
                self.assertEqual((status["revision"], status["frames"]), ("test-1", 1))
                self.assertEqual((status["done"], status["total"]), (40, 1037))
                self.assertEqual((status["workflowStep"], status["plan"]), ("coverage", {"months": 12}))
                self.assertIsNone(status["activity"])

                write_record(job, {"processStarted": started + 1_000_000_000, "result": "retry.result.json"})
                with patch("satellite_import.job_is_running", return_value=True):
                    restarting = series_status(root, "monthly", self.manifest("base"))
                self.assertEqual(restarting["state"], "running")
                self.assertNotIn("pausedProcessStarted", restarting)
                self.assertNotIn("plan", restarting)
                write_record(root / "retry.result.json", {"exitCode": 1})
                failed = series_status(root, "monthly", self.manifest("base"))
                self.assertEqual(failed["state"], "failed")
                self.assertIn("stopped", failed["detail"])
                self.assertEqual(failed["revision"], "test-1")

    @patch("satellite_import.earthdata_token", return_value="")
    def test_hls_and_monthly_cannot_start_together_even_before_the_pid_is_saved(self, _token):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "andarax.sqlite").touch()
            base = self.manifest("base")
            base["layers"][0].update(id="ndvi")
            base["layers"][0]["frames"][0]["captured"] = "2017-01-02"
            with patch("satellite_import.read_manifest", return_value=base), patch("satellite_import.launch_worker") as launch:
                for first, second in (("monthly", "hls"), ("hls", "monthly")):
                    with self.subTest(first=first):
                        with shared_hls_access(root, first, launching=True):
                            with self.assertRaisesRegex(PreparationBusy, "HLS"):
                                start_series(root, second)
                            # Launching a process cannot block that same worker's cache access.
                            with shared_hls_access(root, first):
                                with self.assertRaisesRegex(PreparationBusy, "HLS"):
                                    with shared_hls_access(root, second):
                                        self.fail("Both workers acquired the daily cache")
                        # Long-running downloads may predate the new shared cache lock.
                        with preparation_lock(root / archive_name(first)):
                            with self.assertRaisesRegex(PreparationBusy, "already running"):
                                start_series(root, second)
                            self.assertEqual(start_series(root, first)["state"], "running")
                        launch.assert_not_called()
                with self.assertRaisesRegex(ValueError, "HLS or monthly"):
                    start_series(root, "saved")
                launch.assert_not_called()
                start_series(root, "monthly")
                self.assertEqual(launch.call_args.kwargs["series_source"], "monthly")

    def test_import_status_reports_each_saved_layer_without_using_the_selected_job_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = self.manifest("greenness")
            base["base"] = "elevation"
            base["layers"] = [
                {"id": "ndvi", "frames": [{"asset": "greenness", "captured": "2017-01-02"}]},
                {"id": "pti-rain", "frames": [{"asset": "rain", "periodStart": "2017-01-03", "periodEnd": "2017-01-05"}]},
                {"id": "elevation", "frames": [{"asset": "terrain", "captured": ""}]},
            ]
            with ArchiveWriter(root / "al20.sqlite") as writer:
                for asset in ("greenness", "rain", "terrain"):
                    with writer.write_asset(asset, {"asset": asset}, allow_empty=True):
                        pass
                writer.publish(base)
            self.assertEqual(import_status(root, through=date(2017, 1, 6))["layerOutputs"], {
                "ndvi": {"frames": 1, "start": "2017-01-02", "through": "2017-01-02"},
                "pti-rain": {"frames": 1, "start": "2017-01-03", "through": "2017-01-05"},
                "elevation": {"frames": 1},
            })

    def test_weather_freshness_is_per_package_and_independent_of_saved_observation_dates(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.run"), \
                patch("satellite_import.launch_worker") as launch:
            root = Path(directory).resolve()
            today, tomorrow = date(2017, 1, 2), date(2017, 1, 3)
            base = self.manifest("map")
            for provider in ("pti", "era5-land"):
                for field in ("rain", "tmin", "tmax"):
                    base["layers"].append({"id": f"{provider}-{field}", "frames": [
                        {"asset": "map", "captured": "2017-01-01"}]})
            base["layers"].append({"id": "ndvi", "coverage": [["2017-01-01", "2017-01-03"]],
                                   "frames": [{"asset": "map", "captured": "2017-01-02"}]})
            with ArchiveWriter(root / "al20.sqlite") as writer:
                with writer.write_asset("map", {}, allow_empty=True):
                    pass
                writer.publish(base)

            # A pre-existing archive with all three outputs can still need a check.
            start_import(root, ["pti-weather"], through=today)
            launch.assert_called_once()
            launch.reset_mock()
            self.assertEqual(run_import(root, "first", today, ["pti-weather"]), 0)
            mixed = ["ndvi", "pti-weather"]
            status = start_import(root, mixed, through=today)
            launch.assert_not_called()
            self.assertEqual(status["state"], "complete")
            self.assertEqual(status["weatherChecks"], {"pti-weather": "2017-01-02"})
            self.assertEqual(status["layerOutputs"]["pti-rain"]["through"], "2017-01-01")
            self.assertNotEqual(import_status(root, ["era5-land-weather"], through=today)["state"], "complete")
            self.assertEqual(run_import(root, "second", today, ["era5-land-weather"]), 0)
            checks = import_status(root, mixed, through=today)["weatherChecks"]
            self.assertEqual(checks, {"pti-weather": "2017-01-02", "era5-land-weather": "2017-01-02"})
            # Even with all satellite windows covered, a new day permits a provider refresh.
            start_import(root, mixed, through=tomorrow)
            launch.assert_called_once_with(root, root / "al20-satellite-job.json", str(tomorrow), tuple(mixed), "al20")

    def test_failed_weather_refresh_preserves_the_previous_check_and_allows_retry(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.run") as command:
            root = Path(directory)
            weather = ["pti-weather"]
            through = date(2017, 1, 3)
            base = self.manifest("map")
            base["layers"].extend({"id": "pti-" + field, "frames": [{"asset": "map", "captured": "2017-01-01"}]}
                                  for field in ("rain", "tmin", "tmax"))
            with ArchiveWriter(root / "al20.sqlite") as writer:
                with writer.write_asset("map", {}, allow_empty=True):
                    pass
                writer.publish(base)
            self.assertEqual(run_import(root, "ok", date(2017, 1, 2), weather), 0)
            write_record(root / "al20-satellite-job.json", {
                "through": str(through), "products": weather, "result": "al20-satellite-failed.result.json",
            })
            command.side_effect = subprocess.CalledProcessError(1, ["prepare"])
            self.assertEqual(run_import(root, "failed", through, weather), 1)
            status = import_status(root, through=through)
            self.assertEqual(status["weatherChecks"], {"pti-weather": "2017-01-02"})
            self.assertEqual(status["state"], "failed")
            with patch("satellite_import.launch_worker") as launch:
                start_import(root, weather, through=through)
                launch.assert_called_once()

    def test_interrupted_frame_keeps_published_archive_and_resumes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("existing", {"asset": "existing"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("existing"))
            with ArchiveWriter(path) as stage:
                with self.assertRaises(RuntimeError):
                    with stage.write_asset("interrupted", {"asset": "interrupted"}):
                        raise RuntimeError("interruption")
            self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "existing")
            with ArchiveWriter(path, resume=True) as stage:
                self.assertIsNone(stage.asset("interrupted"))
                with stage.write_asset("new", {"asset": "new"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                stage.publish(self.manifest("new"))
            self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "new")

    def test_append_keeps_old_manifest_until_new_assets_are_published(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("existing", {"asset": "existing"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("existing"))
            with ArchiveWriter(path, append=True) as writer:
                with writer.write_asset("new", {"asset": "new"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "existing")
                self.assertFalse(path.with_suffix(".partial").exists())
                writer.publish(self.manifest("new"), verify=False)
                self.assertEqual(read_manifest(path)["layers"][0]["frames"][0]["asset"], "new")

    def test_wildfire_label_positions_persist_per_fire_and_view(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        server = self.enterContext(MapServer(0, root, root))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        endpoint = origin + "/api/archives/andarax/wildfire-labels"
        with urlopen(endpoint, timeout=3) as response:
            initial = json.load(response)
        self.assertEqual(initial["positions"], [])
        headers = {"Content-Type": "application/json", "Origin": origin}

        def post(action, **position):
            payload = json.dumps(dict(action=action, **position)).encode()
            with urlopen(Request(endpoint, payload, headers), timeout=3) as response:
                result = json.load(response)
            self.assertEqual(result["token"], initial["token"])
            return result["positions"]

        flat = dict(id="terque-2019-07-13", mode="2d", dx=-12.5, dy=97)
        terrain = dict(flat, mode="3d", dx=50)
        other = dict(flat, id="alhama-2014-03-25")
        moved = dict(flat, dy=126)
        with self.assertRaises(HTTPError) as forbidden:
            urlopen(Request(endpoint, headers=headers, method="POST"), timeout=3)
        self.assertEqual(forbidden.exception.code, 403)
        headers["X-Map-Import-Token"] = initial["token"]
        self.assertEqual(post("move", **flat), [flat])
        self.assertEqual(post("move", **terrain), [flat, terrain])
        self.assertEqual(post("move", **other), [flat, terrain, other])
        self.assertEqual(post("move", **moved), [terrain, other, moved])
        for bad in [dict(dx=True), dict(dx=float("nan")), dict(dy=float("inf")), dict(mode="4d"),
                    dict(id="../bad"), dict(extra=0)]:
            with self.subTest(bad=bad), self.assertRaises(HTTPError) as invalid:
                post("move", **dict(flat, **bad))
            self.assertEqual(invalid.exception.code, 400)
        with self.assertRaises(HTTPError) as invalid:
            post("reset", id=flat["id"])
        self.assertEqual(invalid.exception.code, 400)
        with preparation_lock(root / WILDFIRE_LABELS):
            with self.assertRaises(HTTPError) as busy:
                post("reset")
            self.assertEqual(busy.exception.code, 409)
        with urlopen(endpoint, timeout=3) as response:
            self.assertEqual(json.load(response)["positions"], [terrain, other, moved])
        self.assertEqual(post("reset", id=flat["id"], mode="2d"), [terrain, other])
        self.assertEqual(post("reset"), [])
        self.assertEqual(read_labels(root), [])

    def test_archive_relocation_includes_wildfire_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "original"
            root.mkdir()
            with ArchiveWriter(root / "andarax.sqlite") as writer:
                with writer.write_asset("topo", {"asset": "topo"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("topo"))
            entry = dict(id="terque-2019-07-13", mode="3d", dx=-40, dy=15)
            store_label(root, dict(action="move", **entry))
            with patch("archive.location_setting", return_value=Path(folder) / "location.txt"):
                moved = relocate_archive(root, Path(folder) / "maps")
            self.assertEqual(read_labels(moved), [entry])
            self.assertEqual(read_labels(root), [entry])

    def test_browser_launch_owns_a_server_when_the_preferred_port_is_in_use(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with MapServer(0, root, root) as existing:
                preferred_port = existing.server_port
                thread = threading.Thread(target=existing.serve_forever)
                thread.start()
                try:
                    with patch("server.VIEWER_PORT", preferred_port):
                        with open_server(preferred_port, root, root, open_browser=True) as owned:
                            self.assertGreater(owned.server_port, preferred_port)
                    endpoint = f"http://127.0.0.1:{preferred_port}/api/archives"
                    with urlopen(endpoint, timeout=3) as response:
                        self.assertEqual(json.load(response), {"archives": []})
                finally:
                    existing.shutdown()
                    thread.join()

    def test_local_tile_and_authorized_value_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "area.sqlite"
            with ArchiveWriter(path) as writer:
                with writer.write_asset("data", {"asset": "data"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.publish(self.manifest("data"))
            (root / "values").mkdir()
            (root / "values" / "test.tif").write_bytes(b"lossless archive fixture")
            with MapServer(0, root, root) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                endpoint = f"http://127.0.0.1:{server.server_port}/api/archives/"
                try:
                    with contextlib.closing(urlopen(endpoint.rstrip("/"), timeout=3)) as result:
                        self.assertEqual(json.load(result)["archives"][0]["title"], "Test region")
                    with contextlib.closing(urlopen(endpoint + "area/tiles/test-1/data/7/62/49", timeout=3)) as result:
                        self.assertEqual(result.read(), TRANSPARENT)
                    with contextlib.closing(urlopen(endpoint + "area/values/map/data", timeout=3)) as result:
                        self.assertEqual(result.read(), b"lossless archive fixture")
                    with self.assertRaises(HTTPError) as failure:
                        urlopen(endpoint + "area/values/map/other", timeout=3)
                    self.assertEqual(failure.exception.code, 404)
                finally:
                    server.shutdown()
                    thread.join()

    def test_import_counts_cloudy_windows_and_keeps_captures_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "al20.sqlite"
            manifest = self.manifest("data")
            manifest["layers"].extend({"id": key, "coverage": [["2017-01-01", "2017-01-02"]],
                                       "frames": [{"asset": "data", "captured": "2017-01-02"}]}
                                      for key in ("rgb", "ndvi", "ndmi"))
            manifest["sourceIssues"] = [{"from": "2017-01-06", "through": "2017-01-09"}]
            with ArchiveWriter(path) as writer:
                with writer.write_asset("data", {"asset": "data"}) as add:
                    add([(7, 62, 49, "image/png", TRANSPARENT)])
                writer.checkpoint("sentinel-2", "2017-01-03/2017-01-05/ndmi-ndvi-rgb", {"frames": {}})
                writer.checkpoint("sentinel-2", "2017-01-06/2017-01-09/ndvi", {"frames": {}})
                writer.publish(manifest)
            self.assertEqual(window_counts(path, read_manifest(path), date(2017, 1, 9)), {
                "totalWindows": 3, "checkedWindows": 2, "publishedWindows": 1,
                "failedWindows": 1, "captures": 1, "latestCapture": "2017-01-02",
            })
            self.assertEqual(window_counts(path, read_manifest(path), date(2017, 1, 9), ("ndvi",))["checkedWindows"], 3)

    @patch("satellite_import.earthdata_token", return_value="")
    def test_retired_products_stay_offline_and_historical_validation_still_works(self, _token):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            retired = [(NDVI_ARCHIVE, NDVI_FILLED, "ndvi-filled-test"),
                       (PREVIEW_ARCHIVE, NDVI_FILLED, PREVIEW_PREFIX + "test"),
                       ("andarax.ndvi-3day-saved.sqlite", "ndvi-3day-saved", "ndvi-3day-saved-test")]
            overlap = {"pairs": [{"landsat": "2017-03-01", "sentinel": "2017-03-02"}]}
            for filename, layer, asset in [*retired, ("andarax.sqlite", "map", "original"),
                                           ("andarax.ndvi-history.sqlite", "ndvi-history", "ndvi-history-test"),
                                           (archive_name("hls"), "ndvi-3day-hls", "ndvi-3day-hls-test")]:
                manifest = self.manifest(asset)
                manifest["base"] = manifest["layers"][0]["id"] = layer
                if layer == "ndvi-history":
                    manifest["overlap"] = overlap
                with ArchiveWriter(root / filename) as writer:
                    with writer.write_asset(asset, {"asset": asset}) as add:
                        add([(7, 62, 49, "image/png", TRANSPARENT)])
                    writer.publish(manifest)
            (root / "values").mkdir(exist_ok=True)
            (root / "values/test.tif").write_bytes(b"observations")
            with MapServer(0, root, root) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                origin = f"http://127.0.0.1:{server.server_port}"
                endpoint = origin + "/api/archives/andarax"
                imports = origin + "/api/import/andarax"
                try:
                    with urlopen(endpoint, timeout=3) as response:
                        opened = json.load(response)
                    self.assertNotIn("gapFillRevision", opened)
                    self.assertEqual(opened["defaultLayer"], "ndvi-3day-hls")
                    self.assertEqual(opened["wildfires"]["historyOverlap"], overlap)
                    self.assertEqual([layer["id"] for layer in opened["layers"]], ["map", "ndvi-3day-hls"])
                    self.assertFalse({NDVI_FILLED, "ndvi-3day-saved"} & {layer["id"] for layer in opened["layerCatalog"]})
                    with urlopen(imports, timeout=3) as response:
                        status = json.load(response)
                    self.assertNotIn("gapFill", status)
                    self.assertEqual(set(status["ndviSeries"]), {"hls", "monthly"})
                    self.assertEqual(status["wildfires"]["months"], 1)
                    with urlopen(endpoint + "/validation/ndvi-history", timeout=3) as response:
                        self.assertEqual(json.load(response), overlap)
                    for layer in ("ndvi-history", "ndvi-3day-hls"):
                        with urlopen(f"{endpoint}/values/{layer}/{layer}-test", timeout=3) as response:
                            self.assertEqual(response.read(), b"observations")
                        with urlopen(f"{endpoint}/tiles/test-1/{layer}-test/7/62/49", timeout=3) as response:
                            self.assertEqual(response.read(), TRANSPARENT)
                    for _, layer, asset in retired:
                        for route in (f"/tiles/test-1/{asset}/7/62/49", f"/values/{layer}/{asset}", f"/validation/{layer}"):
                            with self.assertRaises(HTTPError) as missing:
                                urlopen(endpoint + route, timeout=3)
                            self.assertEqual(missing.exception.code, 404)
                    headers = {"Origin": origin, "X-Map-Import-Token": server.import_token}
                    for route in ("/gap-fill", "/ndvi-series/saved"):
                        with self.assertRaises(HTTPError) as missing:
                            urlopen(Request(imports + route, method="POST", headers=headers), timeout=3)
                        self.assertEqual(missing.exception.code, 404)
                finally:
                    server.shutdown()
                    thread.join()

    def test_supplemental_ndvi_dates_and_landsat_report_are_served_with_andarax(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = self.manifest("ndvi-original")
            original["base"] = "ndvi"
            original["layers"][0].update(id="ndvi", kind="satellite")
            original["layers"][0]["frames"][0]["captured"] = "2017-01-02"
            extra = self.manifest("ndvi-extra-test")
            extra.update(base="ndvi", revision="extra-1")
            extra["layers"][0].update(id="ndvi", kind="satellite")
            extra["layers"][0]["frames"][0].update(captured="2017-01-01", supplemental=True, pixelsAdded=40)
            extra["layers"][0]["frames"].append({"asset": "ndvi-extra-duplicate", "captured": "2017-01-02"})
            for name, manifest in (("andarax.sqlite", original), (EXTRA_ARCHIVE, extra)):
                with ArchiveWriter(root / name) as writer:
                    for frame in manifest["layers"][0]["frames"]:
                        with writer.write_asset(frame["asset"], frame) as add:
                            add([(7, 62, 49, "image/png", TRANSPARENT)])
                    writer.publish(manifest)
            (root / "values").mkdir()
            (root / "values/test.tif").write_bytes(b"Supplemental NDVI values")
            (root / REPORT_DIR).mkdir(parents=True)
            (root / REPORT_DIR / LANDSAT_FILES[0]).write_bytes(b"date,clear_pixels\n2017-01-01,40\n")
            with MapServer(0, root, root) as server, patch("server.start_extra_ndvi", return_value={"state": "running"}) as start:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                origin = f"http://127.0.0.1:{server.server_port}"
                endpoint = origin + "/api/archives/andarax"
                try:
                    with urlopen(endpoint, timeout=3) as response:
                        viewed = json.load(response)
                    self.assertEqual(viewed["revision"], "test-1-extra-1")
                    ndvi = viewed["layers"][0]
                    self.assertTrue(ndvi["hasSupplementalCaptures"])
                    self.assertEqual([frame["asset"] for frame in ndvi["frames"]], ["ndvi-extra-test", "ndvi-original"])
                    with urlopen(endpoint + "/tiles/test-1-extra-1/ndvi-extra-test/7/62/49", timeout=3) as response:
                        self.assertEqual(response.read(), TRANSPARENT)
                    with urlopen(endpoint + "/values/ndvi/ndvi-extra-test", timeout=3) as response:
                        self.assertEqual(response.read(), b"Supplemental NDVI values")
                    with urlopen(endpoint + "/" + LANDSAT_FILES[0], timeout=3) as response:
                        self.assertIn(b"2017-01-01,40", response.read())
                    headers = {"Origin": origin, "X-Map-Import-Token": server.import_token}
                    request = Request(origin + "/api/import/andarax/extra-ndvi", method="POST", headers=headers)
                    with urlopen(request, timeout=3) as response:
                        self.assertEqual(json.load(response)["extraNdvi"]["state"], "running")
                    start.assert_called_once_with(root)
                finally:
                    server.shutdown()
                    thread.join()
            self.assertEqual(read_manifest(root / "andarax.sqlite")["layers"], original["layers"])

    def test_import_requires_the_local_viewer_and_calls_the_fixed_start_action(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with MapServer(0, root, root) as server, patch("server.start_import", return_value={"state": "starting"}) as start:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                origin = f"http://127.0.0.1:{server.server_port}"
                endpoint = origin + "/api/import/al20"
                try:
                    with urlopen(endpoint, timeout=3) as response:
                        payload = json.load(response)
                    self.assertEqual(payload["state"], "idle")
                    payload_groups = payload["productGroups"]
                    for headers in ({"Origin": origin},
                                    {"Origin": "https://example.test", "X-Map-Import-Token": payload["token"]}):
                        with self.assertRaises(HTTPError) as forbidden:
                            urlopen(Request(endpoint, method="POST", headers=headers), timeout=3)
                        self.assertEqual(forbidden.exception.code, 403)
                    start.assert_not_called()
                    headers = {"Origin": origin, "X-Map-Import-Token": payload["token"]}
                    with urlopen(Request(endpoint, method="POST", headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["state"], "starting")
                    start.assert_called_once_with(root, None, area="al20")
                    start.reset_mock()
                    selection = {"products": ["ndvi", "al20-ams-series-b"]}
                    headers["Content-Type"] = "application/json"
                    payload = json.dumps(selection).encode()
                    with urlopen(Request(endpoint + "/selection", data=payload, headers=headers), timeout=3) as response:
                        self.assertEqual(set(json.load(response)["preferredProducts"]), set(selection["products"]))
                    start.assert_not_called()
                    with urlopen(Request(endpoint, data=payload, headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["state"], "starting")
                    start.assert_called_once_with(root, ("al20-ams-series-b", "ndvi"), area="al20")
                    with self.assertRaises(HTTPError) as rejected:
                        urlopen(Request(endpoint, data=b'{"products":["invalid"]}', headers=headers), timeout=3)
                    self.assertEqual(rejected.exception.code, 400)
                    start.reset_mock()
                    endpoint = origin + "/api/import/andarax"
                    with urlopen(endpoint, timeout=3) as response:
                        approved = json.load(response)
                    self.assertEqual(approved["products"], ["ndvi"])
                    self.assertEqual(approved["preferredProducts"], ["ndvi"])
                    self.assertEqual(approved["productGroups"], payload_groups)
                    selection = b'{"products":["rgb","elevation"]}'
                    with urlopen(Request(endpoint + "/selection", data=selection, headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["preferredProducts"], ["elevation", "rgb"])
                    start.assert_not_called()
                    with urlopen(Request(endpoint, data=selection, headers=headers), timeout=3) as response:
                        self.assertEqual(json.load(response)["state"], "starting")
                    start.assert_called_once_with(root, ("elevation", "rgb"), area="andarax")
                finally:
                    server.shutdown()
                    thread.join()

    def test_import_reports_recent_log_and_falls_back_when_transfer_sample_is_stale(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.job_is_running", return_value=True):
            root = Path(directory)
            (root / "al20-satellite-job.json").write_text(json.dumps({
                "through": "2017-01-05", "log": "import.log", "transfer": "import.transfer.json",
            }), encoding="utf-8")
            (root / "import.log").write_text("[10:20:30] 2017-01-03 to 2017-01-05: 2017-01-04 · 75% clear\n"
                                             "[10:20:31] Range transfer failed. Retrying.\n", encoding="utf-8")
            transfer = root / "import.transfer.json"
            sample = {"label": "Reading 10 m satellite bands", "bandsRead": 2, "bandsTotal": 12,
                      "bytesReceived": 4096, "bytesPerSecond": 1024, "updatedAt": time.time()}
            transfer.write_text(json.dumps(sample), encoding="utf-8")
            status = import_status(root)
            self.assertEqual(status["activity"]["label"], sample["label"])
            self.assertEqual(status["transfer"]["bytesPerSecond"], 1024)
            self.assertEqual(status["recentLog"][-1], {"time": "10:20:31", "text": "Range transfer failed. Retrying.", "issue": True})
            transfer.write_text(json.dumps({**sample, "updatedAt": 0}), encoding="utf-8")
            status = import_status(root)
            self.assertIsNone(status["transfer"])
            self.assertEqual(status["activity"]["capture"], "2017-01-04")

    def test_boundary_review_keeps_the_al20_import_paused(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.Popen") as launch:
            root = Path(directory)
            (root / AL20_HOLD).touch()
            self.assertEqual(import_status(root)["state"], "review")
            self.assertEqual(start_import(root)["state"], "review")
            launch.assert_not_called()

    def test_worker_requests_only_selected_products(self):
        with tempfile.TemporaryDirectory() as directory, patch("satellite_import.subprocess.run") as command:
            root = Path(directory)
            (root / "al20.sqlite").touch()
            self.assertEqual(run_import(root, "test", date(2017, 1, 5), ("ndvi", "al20-ams-series-b")), 0)
            command.assert_called_once()
            args = command.call_args.args[0]
            self.assertEqual(args[args.index("--satellite-layer") + 1], "ndvi")
            self.assertEqual(args[args.index("--aerial-layer") + 1], "al20-ams-series-b")
            self.assertEqual(args.count("--satellite-layer"), 1)
            self.assertNotIn("--aerial", args)
            self.assertNotIn("--terrain", args)
            command.reset_mock()
            self.assertEqual(run_import(root, "test", date(2017, 1, 5), ("elevation",), area="andarax"), 0)
            command.assert_called_once()
            args = command.call_args.args[0]
            self.assertTrue((Path(__file__).resolve().parents[1] / "OpenMapViewer.cmd").is_file())
            self.assertEqual(args[args.index("OpenMapViewer.cmd") + 1], "andarax")
            self.assertEqual(args[args.index("--terrain-layer") + 1], "elevation")
            self.assertIn("--basemap-only", args)
            self.assertNotIn("--satellite-layer", args)
            command.reset_mock()
            self.assertEqual(run_import(root, "test", date(2017, 1, 5), ("rgb",), area="andarax"), 0)
            command.assert_called_once()
            args = command.call_args.args[0]
            self.assertEqual(args[args.index("--satellite-layer") + 1], "rgb")
            self.assertNotIn("--basemap-only", args)


if __name__ == "__main__":
    unittest.main()
