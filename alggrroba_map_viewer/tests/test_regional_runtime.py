"""Selection, safety and mosaic contracts. No live downloads."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from archive import STUDY_AREA, write_record, preparation_lock, PreparationBusy
import regional_jobs as jobs
import regional_runtime as runtime


class RegionTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "regional").mkdir()
        drive = patch("regional_jobs.shutil.disk_usage", return_value=SimpleNamespace(free=250_000_000_000))
        self.usage = drive.start()
        self.addCleanup(drive.stop)
        self.pilot = dict(ids=runtime.PILOT, jobs=["monthly"])

    def test_exact_selection_and_neighbours(self):
        self.assertEqual(len(runtime.APPROVED), 72)
        self.assertEqual(len(runtime.ITEMS), 119)
        for group in [runtime.PILOT, runtime.APPROVED, list(runtime.ITEMS)]:
            key = runtime.selection_key(group)
            self.assertEqual(set(runtime.decode(key)), set(group))
            self.assertEqual(key, runtime.selection_key(list(reversed(group))))
        self.assertRaises(ValueError, runtime.decode, "0")
        self.assertRaises(ValueError, runtime.decode, "f"*32)
        self.assertRaises(ValueError, runtime.checked, ["unknown"])
        self.assertRaises(ValueError, runtime.checked, runtime.PILOT * 2)
        write_record(self.root / STUDY_AREA, {"selection": []})
        self.assertEqual(runtime.active(self.root), [])
        self.assertRaises(ValueError, jobs.plan, self.root, self.pilot)
        neighbour = next(i for i in runtime.ITEMS if i not in runtime.APPROVED)
        write_record(self.root / STUDY_AREA, {"selection": [neighbour]})
        with self.assertRaisesRegex(ValueError, "approved territory"):
            jobs.plan(self.root, {"ids": [neighbour], "jobs": ["monthly"]})

    def test_costs_include_scratch_and_reserve(self):
        pilot = jobs.plan(self.root, self.pilot)
        self.assertIsNone(pilot["blocked"])
        self.assertGreater(pilot["transfer"], 19_000_000_000)
        self.assertGreaterEqual(pilot["working"], 8_000_000_000)
        self.assertLess(pilot["retained"], 8_000_000_000)
        self.usage.return_value.free = jobs.RESERVE + pilot["retained"] + pilot["working"] - 1
        self.assertIn("50 GB", jobs.plan(self.root, self.pilot)["blocked"])
        with patch.object(jobs, "usage", return_value=jobs.LIMIT - pilot["working"]):
            self.assertIn("100 GB", jobs.plan(self.root, self.pilot)["blocked"])

    def test_larger_allowance_needs_confirmation_and_keeps_drive_reserve(self):
        body = dict(self.pilot, limitGB=200, confirmed=["monthly"])
        with patch.object(jobs, "usage", return_value=jobs.LIMIT):
            self.assertIsNone(jobs.plan(self.root, body)["blocked"])
            self.assertFalse((self.root / jobs.ALLOWANCE).exists())
            with self.assertRaisesRegex(ValueError, "confirm"):
                jobs.start(self.root, body)
            body["confirmLimitGB"] = 200
            with preparation_lock(self.root / jobs.LOCK):
                self.assertRaises(PreparationBusy, jobs.start, self.root, body)
            self.assertFalse((self.root / jobs.ALLOWANCE).exists())
            with patch("regional_jobs.threading.Thread"):
                self.addCleanup(jobs._running.discard, self.root)
                jobs.start(self.root, body)
            self.assertEqual(jobs.space(self.root)["limit"], 200 * jobs.GB)
            self.usage.return_value.free = jobs.RESERVE
            self.assertIn("50 GB", jobs.plan(self.root, body)["blocked"])
            for invalid in [True, 0, "200", 9999999]:
                self.assertRaises(ValueError, jobs.plan, self.root, dict(body, limitGB=invalid))

    def test_detail_scope_includes_requested_dates_for_resuming(self):
        body = dict(self.pilot, jobs=["hls"], first="2020-05-01", through="2020-05-31")
        self.assertEqual(jobs._scope(jobs.plan(self.root, body)), {
            "ids": sorted(runtime.PILOT), "job": "hls", "first": body["first"], "through": body["through"]})

    def test_detail_preflight_uses_actual_dates_and_only_credits_complete_coverage(self):
        (self.root / "andarax.sqlite").touch()
        body = dict(self.pilot, jobs=["sentinel-2"], first="2020-05-01", through="2020-05-31")
        frames = [{"captured": f"2020-05-{day:02d}"} for day in range(1, 11)]
        block = {"source": "sentinel-2", "id": runtime.PILOT[0], "blockCount": 2,
                 "manifest": {"layers": [{"frames": frames}]}}
        with patch("regional_detail.selection", return_value=({}, frames)), patch("regional_detail.products") as saved:
            saved.return_value = []
            initial = jobs.plan(self.root, body)
            self.assertIn("10 dates", initial["steps"][0])
            self.assertLess(initial["retained"], initial["transfer"])
            saved.return_value = [block]
            self.assertEqual(jobs.plan(self.root, body)["retained"], initial["retained"])
            saved.return_value = [block, block]
            refresh = jobs.plan(self.root, body)
            self.assertLess(refresh["retained"], initial["retained"])
            self.assertEqual(refresh["working"], initial["working"])
            self.assertGreater(refresh["retained"], 0)

    def test_details_track_providers_and_report_retained_observations(self):
        body = dict(self.pilot, jobs=["sentinel-2"], first="2020-05-01", through="2020-05-31")
        def simulate(root, ids, job, first, through, report):
            import provider_status
            self.assertTrue(provider_status.enabled())
            report(stage="Keeping prior observations", retainedFrames=2)
            report(stage="Keeping prior observations", retainedFrames=1)
            report(stage="Rendering")
        with patch("regional_boundaries.prepare"), patch("regional_detail.build", side_effect=simulate):
            result = jobs.execute(self.root, jobs.plan(self.root, body))
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["retainedFrames"], 3)
        self.assertEqual(result["through"], body["through"])
        self.assertEqual(result["job"], "sentinel-2")

    def test_preflight_guards_and_interruption(self):
        self.assertRaises(ValueError, jobs.start, self.root, self.pilot)
        with preparation_lock(self.root / jobs.LOCK):
            self.assertRaises(PreparationBusy, jobs.start, self.root, dict(self.pilot, confirmed=["monthly"]))
        write_record(self.root / jobs.STATUS, {"state": "running"})
        self.assertEqual(jobs.status(self.root)["state"], "paused")
        for job in ("comparison", "structure", "unknown", "hls", "sentinel-2"):
            with self.subTest(job=job):
                self.assertRaises(ValueError, jobs.plan, self.root,
                                  dict(self.pilot, jobs=[job], first="2018-01-01", through="2019-12-31"))
        self.assertIsNone(jobs.plan(self.root, dict(self.pilot, jobs=["hls"],
                                                   first="2020-01-01", through="2020-12-31"))["blocked"])

    def test_terrain_shares_regional_osm_and_only_explicitly_refreshes_it(self):
        body = dict(self.pilot, jobs=["terrain"])
        initial = jobs.plan(self.root, body)
        self.assertEqual(initial["jobs"], ["terrain", "osm"])
        self.assertFalse(initial["refreshOsm"])
        with patch("regional_osm.current", return_value=self.root), patch("terrain.published", return_value={"municipal": True}):
            self.assertEqual(jobs.plan(self.root, body)["jobs"], ["terrain"])
            refresh = jobs.plan(self.root, dict(body, jobs=["osm"]))
        self.assertTrue(refresh["refreshOsm"])
        self.assertEqual(refresh["jobs"], ["osm"])
        self.assertGreater(refresh["working"], 0)
        with patch("regional_boundaries.prepare"), patch("regional_osm.build") as build:
            jobs.execute(self.root, refresh)
        self.assertTrue(build.call_args.kwargs["refresh"])

    def test_shared_worker_validates_storage_before_scratch(self):
        request = jobs.plan(self.root, self.pilot)
        def simulate(root, ids, progress):
            progress(stage="Processing")
            self.usage.return_value.free = jobs.RESERVE + 2_000_000_000
            progress(stage="Validating regional NDVI")
        with patch("regional_boundaries.prepare"), patch("regional_ndvi.build", side_effect=simulate):
            self.assertRaisesRegex(ValueError, "50 GB", jobs.execute, self.root, request)

    def test_usage_counts_nested_files_and_tolerates_missing_folders(self):
        area = self.root / jobs.FOLDER
        self.assertEqual(jobs._folder_bytes(area / "missing"), 0)
        (area / "one/two").mkdir(parents=True)
        (area / "one/two/a").write_bytes(b"one")
        (area / "one/two/b").write_bytes(b"two")
        (area / "top").write_bytes(b"three")
        self.assertEqual(jobs.usage(self.root), 11)

    def test_slow_scan_does_not_repeat_and_free_space_is_checked_between_scans(self):
        request = jobs.plan(self.root, self.pilot)
        clock = [10.]
        original = jobs.space

        def slow_scan(*args, **kwargs):
            clock[0] += 5
            return original(*args, **kwargs)

        def simulate(root, ids, report):
            report(stage="Processing")
            report(stage="Rendering")
            self.usage.return_value.free = jobs.RESERVE
            report(stage="Saving maps")

        with patch("regional_boundaries.prepare"), patch("regional_ndvi.build", side_effect=simulate), \
                patch.object(jobs.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(jobs, "space", side_effect=slow_scan) as check:
            self.assertRaisesRegex(ValueError, "50 GB", jobs.execute, self.root, request)
        self.assertEqual(check.call_count, 2)  # initial estimate and first event

    def test_retries_preserve_scope_and_pending_state_until_a_successful_retry(self):
        request = jobs.plan(self.root, self.pilot)
        def simulate(root, ids, progress):
            import provider_status
            with provider_status.attempt("nasa", "image", fallback=True):
                provider_status.received("nasa", 512)
            progress(stage="Image pending", pendingCount=1, pending=[{"municipality": "Tabernas"}])
            progress(stage="Preparing other dates")
            live = jobs.status(root)
            self.assertEqual(live["pendingCount"], 1)
            self.assertEqual(live["job"], "monthly")
            self.assertEqual(next(p for p in live["providers"] if p["id"] == "nasa")["bytesReceived"], 512)
            self.assertEqual(live["ids"], sorted(runtime.PILOT))
            if recover:
                progress(stage="Recovered", pendingCount=0, pending=[], recoveredCount=1)

        with patch("regional_boundaries.prepare"), patch("regional_ndvi.build", side_effect=simulate):
            for recover in (False, True):
                result = jobs.execute(self.root, request)
                self.assertEqual(result["state"], "complete" if recover else "partial")
                self.assertEqual(len(result["pending"]), 0 if recover else 1)
                self.assertEqual(jobs.status(self.root), result)
                self.assertEqual(next(p for p in result["providers"] if p["id"] == "nasa")["fallbacks"], 1)

    def test_temporary_progress_file_lock_is_retried(self):
        with patch.object(jobs, "read_record", side_effect=[PermissionError(), {"state": "partial"}]), \
                patch.object(jobs.time, "sleep") as pause:
            self.assertEqual(jobs.status(self.root)["state"], "partial")
            pause.assert_called_once()

    def test_resuming_credits_saved_crops_but_preserves_disk_reserve(self):
        before = jobs.plan(self.root, self.pilot)
        folder = self.root / "regional/ndvi" / runtime.PILOT[0]
        cache = folder / "mainland/sources/andarax/wildfires/landsat"
        cache.mkdir(parents=True)
        (folder / "mainland/batches").mkdir()
        write_record(folder / "blocks.json", {"blocks": {"mainland": "key"}})
        (cache / "sample.npz").write_bytes(b"x" * 1000)
        after = jobs.plan(self.root, self.pilot)
        self.assertEqual(after["retained"], before["retained"] - 1000)
        self.assertEqual(after["working"], before["working"])
        self.usage.return_value.free = jobs.RESERVE + after["retained"] + after["working"] - 1
        self.assertIn("50 GB", jobs.plan(self.root, self.pilot)["blocked"])

    def test_selected_mosaics_keep_original_and_skip_missing_dates(self):
        from PIL import Image
        def tile(path, source, x):
            image = Image.new("RGBA", (2,1))
            image.putpixel((x,0), (12,34,56,255))
            buffer = BytesIO()
            image.save(buffer, "PNG")
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE tiles(asset TEXT, z INT, x INT, y INT, data BLOB)")
                db.execute("INSERT INTO tiles VALUES (?,7,0,0,?)", (source, buffer.getvalue()))
                db.commit()

        tile(self.root / runtime.archive_name("monthly"), "base", 0)
        tile(self.root / "extra.sqlite", "town", 1)
        write_record(self.root / "regional/display.json", {"items":[{"id":i} for i in runtime.PILOT]})
        write_record(self.root / STUDY_AREA, {"selection":runtime.PILOT})
        first = {"asset":"base","captured":"2020-01-01"}
        later = {"asset":"other","captured":"2020-02-01"}
        manifest = {"layers":[{"id":runtime.MONTHLY_LAYER,"frames":[first,later]}],"revision":"0","wildfires":{}}
        extra = {"id":runtime.PILOT[0], "blockCount":1, "complete":False, "path":self.root / "extra.sqlite", "manifest":{"revision":"1",
                 "layers":[{"frames":[{"asset":"town","captured":"2020-01-01"}]}]}}
        with patch.object(runtime, "products", return_value=[extra]):
            runtime.attach(self.root, manifest)
        self.assertEqual([m["regionalMonths"] for m in manifest["regional"]["municipalities"]], [1, 0])
        self.assertNotIn("regionalTile", later)
        result = runtime.tile(self.root, manifest["revision"], first["regionalTile"], 7, 0, 0)
        self.assertEqual(Image.open(BytesIO(result)).getchannel("A").getextrema(), (255,255))
        self.assertRaises(ValueError, runtime.tile, self.root, "old", first["regionalTile"], 7, 0, 0)

        # A zoomed tile can exclude distant municipalities. A numerical
        # query without tile coordinates still sees the same complete list.
        extra["manifest"].update(bounds=[-3.0, 36.0, -2.0, 37.0], revision="2")
        with patch.object(runtime, "products", return_value=[extra]):
            runtime.attach(self.root, manifest)
        args = self.root, manifest["revision"], first["regionalTile"]
        self.assertEqual(len(runtime.mosaic_entries(*args)), 2)
        self.assertEqual(len(runtime.mosaic_entries(*args, (7, 0, 0))), 1)
        self.assertEqual(len(runtime.mosaic_entries(*args, (7, 63, 50))), 2)
