"""Read-only analysis progress and cancellation, using synthetic data only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

VIEWER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(VIEWER))
import analysis_progress as progress
import eco_api
from server import MapServer


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server = self.enterContext(MapServer(0, self.root, self.root))
        thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, mode, body, accept="application/x-ndjson", authorized=True):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        headers = {"Origin": origin, "Content-Type": "application/json", "Accept": accept}
        if authorized:
            headers["X-Map-Import-Token"] = self.server.import_token
        # A rejected request is closed before the server reads its body.
        data = json.dumps(body).encode() if authorized else b""
        req = Request(origin + "/api/eco/" + mode, data=data, headers=headers)
        with urlopen(req, timeout=5) as response:
            if response.headers.get_content_type() == "application/x-ndjson":
                return [json.loads(line) for line in response]
            return json.load(response)

    def test_scoped_updates_and_plain_json_compatibility(self):
        def read(root, mode, body):
            progress.report("Reading maps", 0, 2, "maps")
            progress.report("Reading maps", 2, 2, "maps")
            return {"rows": [None, 42]}

        with patch.object(eco_api, "worker", read):
            updates = self.request("inspect", {"whole": True})
            plain = self.request("inspect", {"whole": True}, "application/json")
        self.assertEqual(plain, {"rows": [None, 42]})
        self.assertEqual(updates[-1], {"result": plain})
        self.assertEqual([u["progress"]["done"] for u in updates[1:-1]], [0, 2])

    def test_protected_and_restricted_to_reads(self):
        with patch.object(eco_api, "post", return_value={"state": "ok"}) as action:
            with self.assertRaises(HTTPError) as blocked:
                self.request("terrain-analysis", {}, authorized=False)
            self.assertEqual(blocked.exception.code, 403)
            action.assert_not_called()
            self.assertEqual(self.request("start", {}), {"state": "ok"})

    def test_error_after_start_is_a_terminal_event(self):
        with patch.object(eco_api, "post", side_effect=ValueError("Invalid group")):
            updates = self.request("terrain-analysis", {})
        self.assertIn("progress", updates[0])
        self.assertEqual(updates[-1], {"error": "Invalid group"})

    def test_reporting_context_does_not_leak_to_other_readers(self):
        messages = []
        with progress.reporting(messages.append):
            progress.report("First")
            thread = Thread(target=progress.report, args=("Unrelated",))
            thread.start()
            thread.join()
            progress.report("Second")
        progress.report("Finished")
        self.assertFalse(progress.active())
        self.assertEqual([m["progress"]["label"] for m in messages], ["First", "Second"])

    def test_new_totals_and_final_counts_are_never_throttled(self):
        messages = []
        with patch.object(progress.time, "monotonic", return_value=1), progress.reporting(messages.append):
            progress.report("Reading")
            for done in range(4):
                progress.report("Reading", done, 3, "maps")
        self.assertEqual([m["progress"]["done"] for m in messages], [None, 0, 3])


class WorkerTests(unittest.TestCase):
    def run_child(self, script, body, send):
        command = [sys.executable, "-B", "-c", script]
        with progress.reporting(send):
            return progress.run_worker(command, cwd=VIEWER, env=os.environ.copy(),
                                       input=json.dumps(body).encode(), timeout=10,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_child_sends_updates_then_result(self):
        messages = []
        body = {"area": "Almería", "measurements": [0, None]}
        output = self.run_child("""
import analysis_progress as p, json
body = p.worker_input()
with p.reporting(p.worker_message):
    p.report('Reading', 2, 2, 'maps')
print('ECO_RESULT ' + json.dumps(body), flush=True)
""", body, messages.append)
        self.assertEqual(json.loads(output.removeprefix(b"ECO_RESULT ")), body)
        self.assertEqual([m["progress"]["done"] for m in messages
                          if m.get("progress", {}).get("label") == "Reading"], [2])

    def test_disconnect_interrupts_own_worker(self):
        def disconnected(message):
            if message.get("progress", {}).get("label") == "Working":
                raise BrokenPipeError

        with tempfile.TemporaryDirectory() as folder:
            stopped = Path(folder) / "stopped"
            with self.assertRaises(BrokenPipeError):
                self.run_child("""
import analysis_progress as p, pathlib, time
body = p.worker_input()
try:
    with p.reporting(p.worker_message):
        p.report('Working')
        for _ in range(1200):
            time.sleep(.01)
except KeyboardInterrupt:
    pathlib.Path(body['marker']).write_text('stopped')
""", {"marker": str(stopped)}, disconnected)
            self.assertTrue(stopped.is_file())
