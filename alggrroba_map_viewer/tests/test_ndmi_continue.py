"""Queue tests use synthetic municipal manifests and never start a real worker."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive import PreparationBusy, preparation_lock
import ndmi_continue as queue


FIRST, LAST = date(2017, 1, 1), date(2019, 12, 31)
DAYS = ["2017-09-10", "2018-03-04", "2018-05-06", "2018-07-08", "2019-01-02"]
REQUEST = dict(jobs=["ndmi"], ids=["A", "B"], first=DAYS[1], through=DAYS[3])


def part(code, covered, count=1, source="ndmi"):
    # No usable scene on these checked dates. Missing frames are intentional.
    return dict(id=code, blockCount=count, path=Path(code), source=source,
                manifest=dict(coverage=covered, layers=[dict(frames=[])]))


class MoistureQueue(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / queue.jobs.FOLDER).mkdir()
        ids = ["A", "B", "original"]
        self.enterContext(patch.object(queue, "APPROVED", ids))
        self.enterContext(patch.object(queue, "ITEMS", {
            code: dict(area=1, overlap=int(code == "original")) for code in ids}))
        self.active = self.enterContext(patch.object(queue.jobs, "active", return_value=ids))
        self.status = self.enterContext(patch.object(queue.jobs, "status", return_value=dict(state="idle")))
        self.worker = self.enterContext(patch.object(queue.jobs, "_active", return_value=False))
        self.plan = self.enterContext(patch.object(queue.jobs, "plan", return_value=dict(
            blocked=None, jobs=["ndmi"])))
        self.start = self.enterContext(patch.object(queue.jobs, "start"))
        self.sleep = self.enterContext(patch.object(queue.time, "sleep", side_effect=AssertionError))
        self.enterContext(patch.object(queue, "read_manifest", return_value={"layers": [
            dict(id="ndvi", frames=[dict(captured="2017-10-10")]),
            dict(id="ndmi", frames=[dict(captured=d) for d in reversed(DAYS)])]}))
        self.products = self.enterContext(patch.object(queue.regional_detail, "products", return_value=[]))

    def test_calendar_years_and_moisture_dates_only(self):
        self.assertEqual(queue.pending(self.root, FIRST, LAST), [
            dict(REQUEST, first=DAYS[0], through=DAYS[0]), REQUEST,
            dict(REQUEST, first=DAYS[4], through=DAYS[4])])

    def test_checked_dates_skip_clouds_and_group_missing_towns_only(self):
        all_days = [[DAYS[0], DAYS[-1]]]
        self.products.return_value = [
            part("A", all_days), part("B", all_days, 2),
            part("B", [[day, day] for day in DAYS[::2]], 2),
            part("B", all_days, source="sentinel-2")]
        self.assertEqual(queue.pending(self.root, FIRST, LAST), [
            dict(REQUEST, ids=["B"], first=day, through=day) for day in DAYS[1::2]])

    def test_missing_block_requires_check_and_selection_change_stops(self):
        self.products.return_value = [part("A", [[DAYS[0], DAYS[-1]]], 2)]
        self.assertEqual(queue.pending(self.root, FIRST, LAST)[1], REQUEST)
        self.active.return_value = ["A"]
        with self.assertRaisesRegex(ValueError, "study area"):
            queue.run(self.root, FIRST, LAST)
        self.start.assert_not_called()

    def test_wait_for_existing_import_then_verify_each_release(self):
        self.sleep.side_effect = None
        self.worker.side_effect = [True, False, False]
        self.status.side_effect = [
            dict(job="ndmi", state="running"), dict(job="ndmi", state="complete"),
            dict(job="ndmi", state="complete"), dict(job="ndmi", state="complete", **REQUEST)]
        published = [part(code, [[DAYS[0], DAYS[-1]]]) for code in ["A", "B"]]
        self.products.side_effect = [
            [part(code, [[day, day] for day in [DAYS[0], DAYS[-1]]]) for code in ["A", "B"]],
            published, published]
        queue.run(self.root, FIRST, LAST)
        self.assertEqual(self.sleep.call_count, 2)
        self.start.assert_called_once_with(self.root, dict(REQUEST, confirmed=["ndmi"]))
        self.assertFalse((self.root / queue.jobs.ALLOWANCE).exists())

    def test_interrupted_or_cancelled_job_is_never_relaunched(self):
        for state in ("paused", "suspended", "cancelled", "partial", "failed"):
            with self.subTest(state=state):
                self.status.return_value = dict(job="ndmi", state=state)
                with self.assertRaisesRegex(ValueError, state):
                    queue.run(self.root, FIRST, LAST)
        self.start.assert_not_called()

    def test_live_but_stalled_job_exits_instead_of_waiting_forever(self):
        self.sleep.side_effect = None
        self.status.return_value = dict(job="ndmi", state="running")
        with patch.object(queue.time, "monotonic", side_effect=[0, 0, 1801]):
            with self.assertRaisesRegex(ValueError, "30 minutes"):
                queue.run(self.root, FIRST, LAST)
        self.start.assert_not_called()

    def test_storage_and_concurrency_guards(self):
        with preparation_lock(self.root / queue.QUEUE):
            with self.assertRaises(PreparationBusy):
                queue.run(self.root, FIRST, LAST)
        self.plan.return_value = dict(blocked="Storage allowance reached.")
        with self.assertRaisesRegex(ValueError, "allowance"):
            queue.run(self.root, FIRST, LAST)
        (self.root / queue.HOLD).touch()
        with self.assertRaisesRegex(ValueError, "Queue stopped"):
            queue.run(self.root, FIRST, LAST)
        self.start.assert_not_called()

    def test_no_retry_after_success_without_published_checks(self):
        self.status.side_effect = [dict(state="idle"), dict(
            job="ndmi", state="complete", **dict(REQUEST, first=DAYS[0], through=DAYS[0]))]
        with self.assertRaisesRegex(ValueError, "Incomplete moisture coverage"):
            queue.run(self.root, FIRST, LAST)
        self.assertEqual(self.start.call_count, 1)


if __name__ == "__main__":
    unittest.main()
