"""Observed-only regional comparison batches use isolated event archives."""
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive import PreparationBusy, preparation_lock, read_record, write_record
from eco_api import preview, selection, DATA
from eco_worker import prepare
import regional_fire_batch as batch
from regional_fire_data import EVENTS, REGIONAL_FIRES, event_key
from wildfire_data import COMPARISONS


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

    def test_storage_and_catalogue_lock_stop_before_reading_sources(self):
        with patch("regional_fire_comparison.build") as build:
            with preparation_lock(self.root / REGIONAL_FIRES):
                self.assertRaises(PreparationBusy, batch.run, self.root, lambda **k: None)
            self.capacity.return_value["blocked"] = "Leave 50 GB free"
            self.assertIn("50 GB", preview(self.root, self.body)["blocked"])
            self.assertRaisesRegex(ValueError, "50 GB", batch.run, self.root, lambda **k: None)
            build.assert_not_called()

    def test_do_not_publish_provider_secrets(self):
        with patch("regional_fire_comparison.build", side_effect=RuntimeError("HTTP 429 https://invalid?token=secret")):
            result = prepare(self.root, self.body)
        self.assertEqual(result["state"], "partial")
        self.assertNotIn("secret", json.dumps(result))
        self.assertIn("429", result["fireIssues"][0]["detail"])
