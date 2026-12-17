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
            with patch("regional_jobs.threading.Thread") as thread, patch("eco_api.worker"):
                jobs.start(self.root, body)
                thread.call_args.kwargs["target"]()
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

    def test_moisture_job_uses_the_original_ndmi_timeline_and_independent_budget(self):
        (self.root / "andarax.sqlite").touch()
        body = dict(ids=runtime.APPROVED, jobs=["ndmi"], first="2020-05-01", through="2020-05-31")
        frames = [{"captured": f"2020-05-{day:02d}"} for day in (1, 4, 8, 11)]
        with patch("regional_detail.selection", return_value=({}, frames)) as selection:
            request = jobs.plan(self.root, body)
            self.assertEqual(selection.call_args.args[1], "ndmi")
            self.assertIn("20 m", request["steps"][0])
            self.assertIn("4 dates", request["steps"][0])
            self.assertEqual(request["jobs"], ["ndmi"])
            self.assertIsNone(request["blocked"])
            with patch("regional_boundaries.prepare"), patch("regional_detail.build") as build:
                complete = jobs.execute(self.root, request)
            self.assertEqual(complete["job"], "ndmi")
            self.assertEqual(build.call_args.args[1:5], (sorted(runtime.APPROVED), "ndmi", body["first"], body["through"]))
            self.assertNotIn("providerAccess", complete)
            native = jobs.plan(self.root, dict(body, jobs=["sentinel-2"]))
            self.assertLess(request["transfer"], native["transfer"])
            self.assertLess(request["retained"], native["retained"])
        original = next(i for i in runtime.APPROVED if runtime.ITEMS[i]["area"] <= runtime.ITEMS[i]["overlap"])
        self.assertIn("already covered", jobs.plan(self.root, dict(body, ids=[original]))["blocked"])

    def test_moisture_runs_beside_monthly_without_replacing_its_progress_or_grid(self):
        body = dict(self.pilot, jobs=["ndmi"], first="2020-05-01", through="2020-05-31")
        with self.assertRaisesRegex(ValueError, "separately"):
            jobs.plan(self.root, dict(body, jobs=["ndmi", "monthly"]))
        primary = dict(job="monthly", state="running", ids=runtime.APPROVED, stage="Reading crops",
                       pendingCount=1, pending=[{"municipality": "Turrillas"}])
        write_record(self.root / jobs.STATUS, primary)
        with preparation_lock(self.root / jobs.LOCK):
            with self.assertRaisesRegex(PreparationBusy, "municipal grids"):
                jobs.plan(self.root, body)
            (self.root / "regional/municipalities.geojson").touch()
            for code in runtime.PILOT:
                (self.root / "regional/ndvi" / code).mkdir(parents=True)
                write_record(self.root / "regional/ndvi" / code / "blocks.json", {"blocks": {"mainland": "valid"}})
            request = jobs.plan(self.root, body)
            self.assertGreater(request["monthlyReserve"], 10 * jobs.GB)
            self.usage.return_value.free = jobs.RESERVE + request["retained"] + request["working"]
            self.assertIn("50 GB", jobs.plan(self.root, body)["blocked"])
            self.usage.return_value.free = 250 * jobs.GB
            def simulate(root, ids, job, first, through, report):
                report(stage="Preparing moisture", blockProgress=dict(ready=1, total=3, dates=2, withMaps=1))
                report(stage="Preparing moisture")
                live = jobs.activity(root)
                self.assertEqual(live.pop("moisture")["stage"], "Preparing moisture")
                self.assertEqual(live, primary)
                self.assertRaises(PreparationBusy, jobs.plan, root, body)
            with patch("regional_boundaries.prepare") as prepare, patch("regional_detail.build", side_effect=simulate):
                result = jobs.execute(self.root, request)
            prepare.assert_not_called()
            self.assertEqual(result["state"], "complete")
            self.assertEqual(jobs.status(self.root), primary)
            self.assertEqual(jobs.activity(self.root)["moisture"], result)
            self.assertEqual(result["blockProgress"], dict(ready=1, total=3, dates=2, withMaps=1))
            write_record(self.root / jobs.STATUS, dict(primary, job="hls"))
            self.assertRaises(PreparationBusy, jobs.plan, self.root, body)
        with preparation_lock(self.root / jobs.MOISTURE_LOCK):
            self.assertRaises(PreparationBusy, jobs.start, self.root, dict(self.pilot, confirmed=["monthly"]))
        self.assertEqual(jobs.status(self.root)["state"], "paused")
        self.assertEqual(jobs.status(self.root, moisture=True)["state"], "complete")

    def test_another_viewer_cannot_start_during_worker_launch(self):
        body = dict(self.pilot, jobs=["ndmi"], first="2020-05-01", through="2020-05-31", confirmed=["ndmi"])
        monthly = dict(self.pilot, confirmed=["monthly"])
        for request, channel in [(monthly, jobs.LAUNCH), (body, jobs.MOISTURE_LAUNCH)]:
            with patch("regional_jobs.threading.Thread") as thread, patch("eco_api.worker"):
                jobs.start(self.root, request)
                finish = thread.call_args.kwargs["target"]
                try:
                    self.assertTrue(jobs.preparation_active(self.root / channel))
                    with patch.object(jobs, "_running", set()), patch.object(jobs, "_moisture_running", set()):
                        for competing in (body, monthly):
                            self.assertRaises(PreparationBusy, jobs.start, self.root, competing)
                finally:
                    finish()
                self.assertFalse(jobs.preparation_active(self.root / channel))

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
        for job in ("comparison", "structure", "unknown", "hls", "sentinel-2", "ndmi"):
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

    def test_scans_scale_with_available_space_and_write_bursts(self):
        request = jobs.plan(self.root, self.pilot)
        clock = [10.]

        def simulate(root, ids, report):
            report(stage="Preparing")
            for second in range(1, 30):
                clock[0] += 1
                report(stage="Reading")
            self.assertEqual(scans.call_count, 2)  # admission and first progress
            clock[0] += 1
            report(stage="Reading")
            self.assertEqual(scans.call_count, 3)
            self.usage.return_value.free -= jobs.GB
            report(stage="Reading")
            self.assertEqual(scans.call_count, 4)
            report(stage="Validating regional NDVI")
            self.assertEqual(scans.call_count, 5)
            # Switch to short scans near the regional limit even with a large drive.
            self.usage.return_value.free -= jobs.GB
            scans.return_value = jobs.LIMIT - 2*jobs.GB
            report(stage="Saving")
            clock[0] += 3
            scans.return_value = jobs.LIMIT
            report(stage="Saving")

        with patch("regional_boundaries.prepare"), patch("regional_ndvi.build", side_effect=simulate), \
                patch.object(jobs.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(jobs, "usage", return_value=0) as scans:
            self.assertRaisesRegex(ValueError, "regional limit", jobs.execute, self.root, request)

    def test_legacy_monthly_worker_reports_exact_mainland_batches_without_editing_progress(self):
        from regional_ndvi import FOLDER
        code = runtime.PILOT[0]
        folder = self.root / FOLDER / code
        for key in ("mainland", "alboran"):
            (folder/key/"batches").mkdir(parents=True)
        write_record(folder/"blocks.json", {"blocks": {"mainland": "primary", "alboran": "offshore"}})
        def batch(first, last, key="mainland", revision="primary", complete=True):
            write_record(folder/key/"batches"/f"{first}-{last}.json",
                         dict(first=first, last=last, boundaryRevision=revision, complete=complete))
        batch("2008-01-01", "2008-01-31")
        batch("2008-01-01", "2008-01-31", "alboran", "offshore")
        batch("2008-02-01", "2008-12-31", revision="old")
        batch("2009-01-01", "2009-12-31", complete=False)
        batch("2013-04-11", "2013-04-30")  # smaller pilot outside the schedule
        batch("2026-01-01", "2026-11-30")
        # A long run crossed into January. Its original cutoff was still November.
        original = dict(job="monthly", state="running", ids=[code], seconds=17*86400,
                        updated="2027-01-02T03:00:00+01:00", batchProgress=dict(total=42, ready=3))
        path = self.root/jobs.STATUS
        write_record(path, original)
        before = path.read_bytes()
        with preparation_lock(self.root/jobs.LOCK):
            live = jobs.status(self.root)
            self.assertEqual(live["mainlandProgress"], dict(ready=2, total=21, blocks=1))
            self.assertEqual(live["batchProgress"], original["batchProgress"])
            self.assertEqual(path.read_bytes(), before)
            batch("2009-01-01", "2009-12-31")
            original["batchProgress"]["ready"] += 1
            write_record(path, original)
            self.assertEqual(jobs.status(self.root)["mainlandProgress"]["ready"], 3)
            for progress in (dict(total=21, ready=3), dict(total=42, ready=3, mainland=True)):
                write_record(path, dict(original, batchProgress=progress))
                self.assertNotIn("mainlandProgress", jobs.status(self.root))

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
        self.assertEqual(first["regionalCoverage"], dict(total=2, checked=1, withData=0, provisional=1, retained=0))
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

    def attach_ndvi(self, ids, days, monthly=(), details=()):
        write_record(self.root / "regional/display.json", {"items": [{"id": i} for i in ids]})
        write_record(self.root / STUDY_AREA, {"selection": ids})
        layers = {name: [{"captured": day, "asset": name + day} for day in days]
                  for name in (runtime.MONTHLY_LAYER, "ndvi-3day-hls", "ndvi", "rgb", "ndmi")}
        manifest = {"layers": [{"id": name, "frames": frames} for name, frames in layers.items()],
                    "revision": "base", "wildfires": {}}
        with patch.object(runtime, "products", return_value=list(monthly)), \
                patch("regional_detail.products", return_value=list(details)):
            runtime.attach(self.root, manifest)
        return manifest, layers

    def block(self, code, name, frames, *, count=1, complete=True, source="monthly", **metadata):
        return {"id": code, "key": name, "source": source, "blockCount": count, "complete": complete,
                "path": self.root / (name + ".sqlite"),
                "manifest": {"revision": name, "layers": [{"frames": frames}], **metadata}}

    def test_ndvi_coverage_includes_dates_without_maps_and_only_approved_extensions(self):
        days = ["2022-05-01", "2022-06-01"]
        manifest, layers = self.attach_ndvi(runtime.APPROVED, days)
        for name in (runtime.MONTHLY_LAYER, "ndvi-3day-hls", "ndvi", "ndmi"):
            for frame in layers[name]:
                self.assertEqual(frame["regionalCoverage"],
                                 dict(total=61, checked=0, withData=0, provisional=0, retained=0))
                self.assertNotIn("regionalTile", frame)
        self.assertNotIn("regionalCoverage", layers["rgb"][0])
        self.assertNotIn("ndviMonths", manifest["regional"])
        original = next(i for i in runtime.APPROVED if runtime.ITEMS[i]["area"] <= runtime.ITEMS[i]["overlap"])
        preview = next(i for i in runtime.ITEMS if i not in runtime.APPROVED)
        _, layers = self.attach_ndvi([original, preview], days)
        for frames in layers.values():
            self.assertNotIn("regionalCoverage", frames[0])
        _, layers = self.attach_ndvi([original, preview, *runtime.PILOT], days)
        self.assertEqual(layers["ndvi"][0]["regionalCoverage"]["total"], 2)

    def test_monthly_coverage_requires_every_block_and_materialized_month(self):
        first, second = runtime.PILOT
        days = [f"2022-{i:02}-15" for i in range(1, 7)]

        def frame(month, observed=0, estimated=0):
            return {"captured": f"2022-{month:02}-01", "asset": "month" + str(month),
                    "ndviQuality": {"observed": observed, "estimated": estimated}}

        full = [["2022-01-01", "2022-06-30"]]
        blocks = [
            self.block(first, "one", [frame(1, 3), frame(2, 0, 5), frame(4)], count=2, coverage=full),
            self.block(first, "two", [frame(1, 2), frame(4), frame(7, 1)], count=2,
                       complete=False, monthlyRelease=True, coverage=full),
            self.block(second, "three", [frame(1, 0, 2), frame(3)], count=2,
                       complete=False, monthlyRelease=False, coverage=full),
        ]
        manifest, layers = self.attach_ndvi(runtime.PILOT, days, monthly=blocks)
        self.assertEqual(manifest["regional"]["ndviMonths"], 5)
        self.assertEqual([m["regionalMonths"] for m in manifest["regional"]["municipalities"]], [2, 0])
        self.assertEqual([row["captured"] for row in layers[runtime.MONTHLY_LAYER]], days)
        audit = [row["regionalCoverage"] for row in layers[runtime.MONTHLY_LAYER]]
        self.assertEqual(audit[0], dict(total=2, checked=1, withData=2, provisional=2, retained=0))
        self.assertEqual(audit[1], dict(total=2, checked=0, withData=1, provisional=0, retained=0))
        self.assertEqual(audit[2], dict(total=2, checked=0, withData=0, provisional=1, retained=0))
        self.assertEqual(audit[3], dict(total=2, checked=1, withData=0, provisional=1, retained=0))
        self.assertEqual(audit[4], dict(total=2, checked=0, withData=0, provisional=0, retained=0))
        self.assertNotIn("regionalTile", layers[runtime.MONTHLY_LAYER][4])

    def test_ndmi_mosaic_matches_actual_clear_dates_and_does_not_change_ndvi(self):
        days = ["2025-06-06", "2025-06-10", "2025-06-11"]
        first, second = runtime.PILOT
        blocks = [
            self.block(first, "west", [{"captured": days[0], "asset": "wet", "coverage": 90}],
                       source="ndmi", coverage=[[days[0], days[0]], [days[2], days[2]]]),
            self.block(second, "east", [], source="ndmi", coverage=[[days[0], days[0]]]),
        ]
        manifest, layers = self.attach_ndvi(runtime.PILOT, days, details=blocks)
        clear, new, cloudy = layers["ndmi"]
        self.assertEqual(clear["regionalCoverage"], dict(total=2, checked=2, withData=1, provisional=0, retained=0))
        self.assertEqual(clear["regionalRevision"], manifest["revision"])
        self.assertIn("-ndmi-2025-06-06", clear["regionalTile"])
        self.assertEqual(runtime.mosaic_entries(self.root, manifest["revision"], clear["regionalTile"]),
                         [(self.root / "andarax.sqlite", clear["asset"]), (self.root / "west.sqlite", "wet")])
        self.assertEqual(new["regionalCoverage"]["checked"], 0)
        self.assertEqual(cloudy["regionalCoverage"]["checked"], 1)
        self.assertEqual(cloudy["regionalCoverage"]["withData"], 0)
        for frame in [new, cloudy, *layers["ndvi"]]:
            self.assertNotIn("regionalTile", frame)

    def test_detail_coverage_counts_blank_intervals_and_retained_dates_per_municipality(self):
        first, second = runtime.PILOT
        days = ["2021-08-01", "2021-08-04", "2021-08-07", "2021-08-10"]
        good = {"captured": days[0], "asset": "observed", "ndviQuality": {"observed": 3}}
        estimate = {"captured": days[2], "asset": "estimate", "ndviQuality": {"estimated": 1}}
        blank = {"captured": days[2], "asset": "empty", "ndviQuality": {"missing": 8}}
        blocks = [
            self.block(first, "h1", [good, estimate], count=2, source="hls",
                       coverage=[[days[0], days[2]]], retainedDates=days[:1]),
            self.block(first, "h2", [good], count=2, source="hls",
                       coverage=[[days[0], days[1]]], retainedDates=days[:1]),
            self.block(second, "h3", [blank], source="hls"),
            self.block(first, "s1", [{"captured": days[0], "asset": "s1", "coverage": 0.1}],
                       source="sentinel-2", retainedDates=days[:1]),
            self.block(second, "s2", [{"captured": days[0], "asset": "s2", "coverage": 0}],
                       source="sentinel-2", coverage=[[days[1], days[2]]]),
        ]
        blocks[3]["manifest"]["layers"][0]["coverage"] = [[days[0], days[1]]]
        manifest, layers = self.attach_ndvi(runtime.PILOT, days, details=blocks)
        hls = layers["ndvi-3day-hls"]
        native = layers["ndvi"]
        self.assertEqual(hls[0]["regionalCoverage"], dict(total=2, checked=1, withData=1, provisional=0, retained=1))
        self.assertEqual(hls[1]["regionalCoverage"], dict(total=2, checked=1, withData=0, provisional=0, retained=0))
        self.assertNotIn("regionalTile", hls[1])
        self.assertEqual(hls[2]["regionalCoverage"], dict(total=2, checked=1, withData=1, provisional=0, retained=0))
        self.assertEqual(native[0]["regionalCoverage"], dict(total=2, checked=2, withData=1, provisional=0, retained=1))
        self.assertEqual(native[1]["regionalCoverage"], dict(total=2, checked=2, withData=0, provisional=0, retained=0))
        self.assertNotIn("regionalTile", native[1])
        self.assertEqual(native[3]["regionalCoverage"], dict(total=2, checked=0, withData=0, provisional=0, retained=0))
        for frames in (hls, native):
            self.assertEqual(len(runtime.mosaic_entries(self.root, manifest["revision"], frames[0]["regionalTile"])), 3)
