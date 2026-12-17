"""Observed-only regional comparison batches use isolated event archives."""
import json
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive import PreparationBusy, preparation_lock, read_record, write_record
from download_failure import DownloadFailed
from eco_api import preview, selection, DATA
from eco_worker import prepare
import regional_fire_batch as batch
from regional_fire_data import EVENTS, REGIONAL_FIRES, event_key, regional_wildfires, satellite_gap
from wildfire_data import CATALOG, COMPARISONS, DIRECTORY


class FireBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.body = {"jobs": [batch.JOB]}
        (self.root / EVENTS).mkdir(parents=True)
        self.capacity = self.enterContext(patch("regional_jobs.space",
            return_value=dict(used=1000, limit=100_000_000_000, blocked=None)))
        self.events = [{"id": name, "geometry": {"type": "Polygon"},
                        "properties": dict(start="2014-04-04", name=name, eventRevision="full")}
                       for name in ["original", "clipped", "regional", "later", "no-date", "point"]]
        self.events[-1]["geometry"]["type"] = "Point"
        self.events[-2]["properties"]["start"] = None
        write_record(self.root / REGIONAL_FIRES, {"features": self.events})
        self.enterContext(patch("regional_fire_batch.read_manifest", side_effect=read_record))
        write_record(self.root / COMPARISONS, {"comparisons": {
            name: dict(eventRevision=revision, complete=True, options=[1])
            for name, revision in (("original", "full"), ("clipped", "smaller"))
        }})
        self.publish("regional")
        self.publish("later", date.today().year - 1)

    def publish(self, event, year=None):
        path = self.root / EVENTS / event_key(event) / "pair.sqlite"
        path.parent.mkdir(exist_ok=True)
        write_record(path, {"comparisons": {event: dict(eventRevision="full", options=[1],
                     checkedYear=year or date.today().year, complete=True)}})

    def test_only_exact_matches_and_dated_perimeters_count(self):
        counts, todo = batch.inventory(self.root)
        self.assertEqual(counts, {"total": 4, "ready": 2, "remaining": 2, "reused": 1})
        self.assertEqual([item.id for item in todo], ["clipped", "later"])
        self.assertEqual(preview(self.root, self.body)["fireBatch"], counts)
        for extra in [{"area": {}}, {"jobs": ["trees", batch.JOB]}, {"weights": {}}]:
            self.assertRaises(ValueError, selection, self.root, self.body | extra)

    def test_resume_only_missing_pairs_and_leave_other_jobs_alone(self):
        def simulate(root, key, report):
            report(stage="Checking scene", detail=key)
            if key == "clipped":
                raise ValueError("No matching clear observations within 45 days of this fire.")
            self.publish(key)
        with patch("regional_fire_comparison.build", side_effect=simulate), \
                preparation_lock(self.root / "regional/job"):
            first = prepare(self.root, self.body)
        self.assertEqual(first["state"], "partial")
        self.assertEqual(first["fireIssues"][0]["id"], "clipped")
        self.assertIn("45 days", first["fireIssues"][0]["detail"])
        self.assertEqual(first, read_record(self.root / DATA / "status.json"))
        with patch("regional_fire_comparison.build", side_effect=lambda r, key, cb: self.publish(key)) as rebuild:
            result = prepare(self.root, self.body)
        self.assertEqual([c.args[1] for c in rebuild.call_args_list], ["clipped"])
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["done"], 4)
        self.assertIn("already", preview(self.root, self.body)["blocked"])

    def test_incompatible_missions_are_distinct_from_download_failures(self):
        event = self.events[1]
        folder = self.root / EVENTS / event_key(event["id"]) / DIRECTORY / "landsat"
        folder.mkdir(parents=True)
        path = folder / "catalog-2014-01-01-2014-12-31.json"
        items = [dict(date="2014-03-26", platform="landsat-7"),
                 dict(date="2014-04-04", platform="landsat-7"),  # day of fire
                 dict(date="2014-04-16", platform="landsat-8"),
                 dict(date="2014-06-02", platform="landsat-7")]  # too late
        saved = dict(boundary=event["geometry"], items=items)
        write_record(path, saved)
        plan = preview(self.root, self.body)
        counts = plan["fireBatch"]
        self.assertEqual((counts["ready"], counts["remaining"], counts["total"]), (2, 1, 4))
        gap, = counts["sourceGaps"]
        self.assertEqual(gap["id"], "clipped")
        self.assertIn("Landsat 7 before the fire and Landsat 8 after", gap["detail"])
        with patch("regional_fire_data.read_manifest", side_effect=read_record), \
                patch("wildfire_data.read_manifest", side_effect=read_record):
            self.assertEqual(regional_wildfires(self.root, {})["analysis"]["clipped"]["comparisonGap"], gap["detail"])
        with patch("regional_fire_comparison.build", side_effect=lambda r, key, cb: self.publish(key)) as rebuild:
            result = prepare(self.root, self.body)
        self.assertEqual([c.args[1] for c in rebuild.call_args_list], ["later"])
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["fireIssues"], [])
        plan = preview(self.root, self.body)
        self.assertEqual(plan["downloadBytes"], 0)
        self.assertIn("matching satellite", plan["blocked"])
        # A newly available same-sensor scene must make the fire eligible again.
        items.append(dict(date="2014-04-17", platform="landsat-7"))
        write_record(path, saved)
        self.assertEqual([e.id for e in batch.inventory(self.root)[1]], ["clipped"])
        self.assertNotIn("sourceGaps", batch.inventory(self.root)[0])

    def test_no_inference_from_stale_partial_or_unreadable_catalogues(self):
        event = self.events[1]
        folder = self.root / EVENTS / event_key(event["id"]) / DIRECTORY / "landsat"
        folder.mkdir(parents=True)
        path = folder / "catalog-2014-01-01-2014-12-31.json"
        path.write_text("{")
        self.assertIsNone(satellite_gap(self.root, event))
        items = [dict(date="2014-03-30", platform="landsat-7"),
                 dict(date="2014-04-15", platform="landsat-8")]
        for boundary, scenes in (({}, items), (event["geometry"], items[:1]), (event["geometry"], items + [{}])):
            write_record(path, dict(boundary=boundary, items=scenes))
            self.assertIsNone(satellite_gap(self.root, event))
        write_record(path, dict(boundary=event["geometry"], items=items))
        (self.root / CATALOG).parent.mkdir(parents=True)
        write_record(self.root / CATALOG, dict(features=[event]))
        self.assertIsNone(satellite_gap(self.root, event))

    def test_year_boundaries_and_post_2016_sentinel_alternative(self):
        event = self.events[1]
        folder = self.root / EVENTS / event_key(event["id"]) / DIRECTORY / "landsat"
        folder.mkdir(parents=True)
        for year in (2014, 2017):
            event["properties"]["start"] = f"{year}-01-09"
            for y, day, platform in [(year, "01-20", "landsat-8"), (year-1, "12-20", "landsat-7")]:
                self.assertIsNone(satellite_gap(self.root, event))
                write_record(folder / f"catalog-{y}-01-01-{y}-12-31.json",
                             dict(boundary=event["geometry"], items=[dict(date=f"{y}-{day}", platform=platform)]))
            self.assertEqual(bool(satellite_gap(self.root, event)), year < 2017)

    def test_storage_and_catalogue_lock_stop_before_reading_sources(self):
        with patch("regional_fire_comparison.build") as build:
            with preparation_lock(self.root / REGIONAL_FIRES):
                self.assertRaises(PreparationBusy, batch.run, self.root, lambda **k: None)
            self.capacity.return_value["blocked"] = "Leave 50 GB free"
            self.assertIn("50 GB", preview(self.root, self.body)["blocked"])
            self.assertRaisesRegex(ValueError, "50 GB", batch.run, self.root, lambda **k: None)
            build.assert_not_called()

    def test_provider_pause_retries_current_event_before_next(self):
        visited, updates = [], []
        def simulate(root, key, report):
            visited.append(key)
            if len(visited) == 1:
                raise DownloadFailed("Could not read the red band.")
            self.publish(key)
        with patch("regional_fire_comparison.build", side_effect=simulate), \
                patch("provider_status.snapshot", return_value=[dict(id="microsoft", cooldown=dict(image=121))]), \
                patch.object(batch, "sleep") as wait:
            result = batch.run(self.root, lambda **k: updates.append(k))
        self.assertEqual(visited, ["clipped", "clipped", "later"])
        self.assertEqual(sum(call.args[0] for call in wait.call_args_list), 121)
        self.assertTrue(any("121 s" in update["detail"] and update["done"] == 2 for update in updates))
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["fireIssues"], [])

    def test_new_comparison_can_have_same_size_and_timestamp(self):
        path = self.root / EVENTS / event_key("later") / "pair.sqlite"
        before = path.stat()

        def simulate(root, key, report):
            self.publish(key)
            if key == "later":
                self.assertEqual(path.stat().st_size, before.st_size)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        with patch("regional_fire_comparison.build", side_effect=simulate):
            result = prepare(self.root, self.body)
        self.assertEqual(result["state"], "complete")
        self.assertEqual(batch.inventory(self.root)[0]["ready"], 4)

    def test_persistent_or_excessive_cooldown_does_not_skip_other_fires(self):
        for delay, tries in [(60, 3), (900, 1)]:
            with self.subTest(delay=delay), \
                    patch("regional_fire_comparison.build", side_effect=DownloadFailed("Wait")) as build, \
                    patch("provider_status.snapshot", return_value=[dict(id="microsoft", cooldown=dict(image=delay))]), \
                    patch.object(batch, "sleep") as wait:
                result = prepare(self.root, self.body)
                self.assertEqual([c.args[1] for c in build.call_args_list], ["clipped"] * tries)
                self.assertEqual(sum(c.args[0] for c in wait.call_args_list), delay * (tries - 1))
                self.assertEqual(result["state"], "partial")
                self.assertEqual(result["done"], 2)
                self.assertIn("2 fires still to check", result["detail"])
                self.assertEqual(result["fireIssues"], [])

    def test_no_cooldown_retries_transient_failure_once_and_skips_missing_file(self):
        outcomes = [DownloadFailed("Interrupted"), DownloadFailed("Interrupted"), DownloadFailed("HTTP 404")]
        with patch("regional_fire_comparison.build", side_effect=outcomes) as build, \
                patch.object(batch, "sleep") as wait:
            result = prepare(self.root, self.body)
        self.assertEqual([c.args[1] for c in build.call_args_list], ["clipped", "clipped", "later"])
        wait.assert_called_once_with(5)
        self.assertEqual(len(result["fireIssues"]), 2)

    def test_do_not_publish_provider_secrets(self):
        with patch("regional_fire_comparison.build", side_effect=RuntimeError("HTTP 429 https://invalid?token=secret")):
            result = prepare(self.root, self.body)
        self.assertEqual(result["state"], "partial")
        self.assertNotIn("secret", json.dumps(result))
        self.assertIn("429", result["fireIssues"][0]["detail"])
