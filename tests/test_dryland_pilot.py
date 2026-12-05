from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import DEFAULT, patch

from scripts import dryland_pilot as pilot


PACKET = f"# Review packet\n\nDOI {pilot.DOI}\n".encode()


def draft_pull():
    return {
        "number": 12,
        "state": "open",
        "draft": True,
        "head": {
            "label": f"pdlje82:{pilot.BRANCH}",
            "ref": pilot.BRANCH,
            "sha": "head-sha",
            "repo": {"full_name": pilot.REPOSITORY},
        },
        "base": {"ref": "main", "repo": {"full_name": pilot.REPOSITORY}},
    }


class TestPublish(TestCase):
    def setUp(self):
        patcher = patch.multiple(
            pilot,
            fetch_ref=DEFAULT,
            dryland_pulls=DEFAULT,
            read_branch=DEFAULT,
            verify_branch=DEFAULT,
            duplicate_location=DEFAULT,
            push_new_branch=DEFAULT,
            verify_pull=DEFAULT,
            api=DEFAULT,
        )
        self.addCleanup(patcher.stop)
        self.calls = patcher.start()
        self.calls["fetch_ref"].return_value = "main-sha"
        self.calls["dryland_pulls"].return_value = []
        self.calls["read_branch"].side_effect = [None, "head-sha"]
        self.calls["duplicate_location"].return_value = None
        self.calls["push_new_branch"].return_value = "head-sha"
        self.calls["verify_pull"].return_value = f"https://github.com/{pilot.REPOSITORY}/pull/12"
        self.calls["api"].return_value = draft_pull()

    def test_new_packet_pushes_once_and_opens_a_draft(self):
        self.assertIn("Opened draft", pilot.publish(PACKET))
        self.calls["push_new_branch"].assert_called_once_with("main-sha", PACKET)
        request = self.calls["api"].call_args.kwargs["payload"]
        self.assertEqual((request["base"], request["head"], request["draft"]), ("main", pilot.BRANCH, True))
        self.calls["verify_pull"].assert_called_once_with(draft_pull(), "main-sha", "head-sha", PACKET)

    def test_identical_replay_reuses_the_existing_draft(self):
        self.calls["dryland_pulls"].return_value = [draft_pull()]
        self.calls["read_branch"].side_effect = None
        self.calls["read_branch"].return_value = "head-sha"
        self.assertIn("Existing draft", pilot.publish(PACKET))
        self.calls["verify_pull"].assert_called_once_with(draft_pull(), "main-sha", "head-sha", PACKET)
        self.calls["push_new_branch"].assert_not_called()
        self.calls["api"].assert_not_called()

    def test_reuses_matching_orphan_branch(self):
        self.calls["read_branch"].side_effect = None
        self.calls["read_branch"].return_value = "head-sha"
        self.assertIn("Opened draft", pilot.publish(PACKET))
        self.calls["verify_branch"].assert_called_once_with("main-sha", "head-sha", PACKET)
        self.calls["push_new_branch"].assert_not_called()
        self.calls["api"].assert_called_once()

    def test_existing_doi_does_not_create_branch_or_pull(self):
        self.calls["duplicate_location"].return_value = "pull request #9"
        self.assertIn("already present in pull request #9", pilot.publish(PACKET))
        self.calls["push_new_branch"].assert_not_called()
        self.calls["api"].assert_not_called()

    def test_lookup_failure_is_not_treated_as_no_duplicate(self):
        self.calls["duplicate_location"].side_effect = pilot.PilotError("DOI lookup failed")
        with self.assertRaisesRegex(pilot.PilotError, "DOI lookup failed"):
            pilot.publish(PACKET)
        self.calls["push_new_branch"].assert_not_called()
        self.calls["api"].assert_not_called()


class TestVerification(TestCase):
    def test_replay_rejects_reviewed_draft(self):
        with patch.object(pilot, "api", return_value=[{"state": "APPROVED"}]) as api_call:
            with self.assertRaisesRegex(pilot.PilotError, "already received a review"):
                pilot.verify_pull(draft_pull(), "main-sha", "head-sha", PACKET)
        self.assertIn("/reviews", api_call.call_args.args[1])

    def test_replay_rejects_closed_draft(self):
        pull = {**draft_pull(), "state": "closed"}
        with self.assertRaisesRegex(pilot.PilotError, "closed or no longer a draft"):
            pilot.verify_pull(pull, "main-sha", "head-sha", PACKET)

    def test_expected_path_with_different_bytes_is_a_conflict(self):
        diff = f"A\0{pilot.PACKET_FILE}\0".encode()
        responses = [CompletedProcess([], 0, diff, b""), CompletedProcess([], 0, b"other\n", b"")]
        with patch.object(pilot, "command", side_effect=responses):
            with self.assertRaisesRegex(pilot.PilotError, "existing packet differs"):
                pilot.verify_branch("main-sha", "head-sha", PACKET)

    def test_changed_files_must_match_the_packet(self):
        with patch.object(pilot, "api", side_effect=[[], [{"filename": "README.md", "status": "modified"}]]):
            with self.assertRaisesRegex(pilot.PilotError, "expected only a new"):
                pilot.verify_pull(draft_pull(), "main-sha", "head-sha", PACKET)

    def test_publisher_does_not_receive_a_modified_fixture(self):
        origin = f"https://github.com/{pilot.REPOSITORY}.git\n".encode()
        responses = [CompletedProcess([], 0, value, b"") for value in (origin, origin, PACKET)]
        with TemporaryDirectory() as temp_dir:
            packet = Path(temp_dir, "packet.md")
            packet.write_bytes(PACKET + b"changed")
            argv = ["dryland_pilot.py", "--repository", pilot.REPOSITORY, "--packet", str(packet)]
            with (
                patch("sys.argv", argv),
                patch.dict("os.environ", {"GH_TOKEN": "test-value"}),
                patch.object(pilot, "command", side_effect=responses),
                patch.object(pilot, "publish") as publish,
                redirect_stderr(StringIO()) as errors,
            ):
                self.assertEqual(pilot.main(), 1)
                publish.assert_not_called()
                self.assertIn("byte-identical", errors.getvalue())
