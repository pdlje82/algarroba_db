"""Verify the boundary preview in isolated map folders."""

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from andarax_boundary import boundary_key
from archive import ArchiveWriter, STUDY_AREA, preparation_lock, read_record, relocate_archive
from ndvi_series import MONTHLY_LAYER, archive_name
from server import MapServer, STUDY_AREA_ENDPOINT
from study_area import read_preview, store_preview


class StudyAreaTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.folder / "archive"
        self.root.mkdir()

    def test_preview_session_and_same_origin_saves(self):
        server = self.enterContext(MapServer(0, self.root, self.root))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_port}"
        endpoint = origin + STUDY_AREA_ENDPOINT
        with urlopen(endpoint, timeout=3) as response:
            initial = json.load(response)
        token = initial.pop("token")
        self.assertEqual(initial, dict(selection=None, saved=[], hasMonthly=False, boundaryKey=None))
        self.assertFalse((self.root / STUDY_AREA).exists())
        selection = dict(selection=[], saved=[dict(name="  Almería  ", ids=["04013", "04088"])])

        def post(body, host=origin, session=token):
            headers = {"Content-Type": "application/json", "Origin": host, "X-Map-Import-Token": session}
            data = json.dumps(body).encode() if body is not None else b""
            with urlopen(Request(endpoint, data, headers), timeout=3) as result:
                return json.load(result)

        for args in ({"host": "https://example.org"}, {"session": ""}):
            with self.assertRaises(HTTPError) as forbidden:
                post(None, **args)
            self.assertEqual(forbidden.exception.code, 403)
        with preparation_lock(self.root / STUDY_AREA), self.assertRaises(HTTPError) as busy:
            post(selection)
        self.assertEqual(busy.exception.code, 409)
        self.assertFalse((self.root / STUDY_AREA).exists())
        saved = post(selection)
        self.assertEqual(saved, dict(selection=[], saved=[dict(name="Almería", ids=["04013", "04088"])]))
        with urlopen(endpoint, timeout=3) as response:
            self.assertEqual(json.load(response), dict(initial, **saved, token=token))
        with self.assertRaises(HTTPError) as invalid:
            post(dict(saved, selection=["bad/id"]))
        self.assertEqual(invalid.exception.code, 400)
        self.assertEqual(read_record(self.root / STUDY_AREA), saved)

    def test_invalid_changes_leave_last_choices_intact(self):
        initial = store_preview(self.root, {"selection": ["ES.041_1-2"], "saved": []})
        for change in (
            {"selection": None}, {"selection": ["X", "X"]}, {"selection": [3]},
            {"selection": [str(i) for i in range(257)]}, {"saved": None}, {"extra": True},
            {"saved": [{"name": "  ", "ids": []}]}, {"saved": [{"name": "a" * 61, "ids": []}]},
            {"saved": [{"name": "A", "ids": []}, {"name": " a ", "ids": []}]},
            {"saved": [{"name": "A", "ids": [None]}]},
            {"saved": [{"name": str(i), "ids": []} for i in range(101)]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                store_preview(self.root, dict(initial, **change))
        self.assertEqual(read_record(self.root / STUDY_AREA), initial)

    def test_only_matching_monthly_release_counts_and_preferences_move_with_archive(self):
        boundary = {"type": "Polygon", "coordinates": [[[-3, 36], [-3, 37], [-2, 37], [-3, 36]]]}
        base = dict(title="Test", start="2020-01-01", end="2020-01-31", coverage=[], revision="r1",
                    bounds=[-3, 36, -2, 37], boundary=boundary, base="topo", layers=[dict(id="topo", frames=[])])
        with ArchiveWriter(self.root / "andarax.sqlite") as writer:
            writer.publish(base)
        self.assertEqual(read_preview(self.root)["boundaryKey"], boundary_key(boundary))
        self.assertFalse(read_preview(self.root)["hasMonthly"])

        def publish(frames=True, **changes):
            layer = dict(id=MONTHLY_LAYER, frames=[{"asset": "sample"}] if frames else [])
            monthly = dict(base, base=MONTHLY_LAYER, monthlyRelease=True, layers=[layer])
            with ArchiveWriter(self.root / archive_name("monthly")) as writer:
                with writer.write_asset("sample", {}, allow_empty=True):
                    pass
                writer.publish(dict(monthly, **changes))

        for variant in ({"monthlyRelease": False}, {"frames": False}, {"bounds": [-4, 36, -2, 37]},
                        {"boundary": dict(boundary, coordinates=[])}):
            publish(**variant)
            self.assertFalse(read_preview(self.root)["hasMonthly"])
        publish()
        self.assertTrue(read_preview(self.root)["hasMonthly"])
        choices = store_preview(self.root, {"selection": ["04013"], "saved": [{"name": "City", "ids": ["04013"]}]})
        with patch("archive.location_setting", return_value=self.folder / "location.txt"):
            moved = relocate_archive(self.root, self.folder / "copy")
        self.assertEqual(read_preview(moved), dict(choices, boundaryKey=boundary_key(boundary), hasMonthly=True))
