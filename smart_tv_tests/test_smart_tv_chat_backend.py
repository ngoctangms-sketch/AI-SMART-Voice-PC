import io
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from smart_tv_chat import ChatCandidate
from smart_tv_chat_backend import WindowsChatBackend, _name


class FakeProcess:
    def __init__(self, result=None, cancel=None):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.returncode = None
        self.killed = False
        self.input = None
        self.result = result or {"status": "opened"}
        self.cancel = cancel

    def communicate(self, input=None, timeout=None):
        if input is not None:
            self.input = input
        if self.cancel is not None and not self.killed:
            self.cancel.set()
            raise subprocess.TimeoutExpired(["private-helper"], timeout)
        self.returncode = -1 if self.killed else 0
        return json.dumps(self.result, ensure_ascii=False), ""

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -1

    def wait(self, timeout=None):
        return self.returncode


class ChatBackendTests(unittest.TestCase):
    def setUp(self):
        self.backend = WindowsChatBackend()
        self.cancel = threading.Event()

    def tearDown(self):
        self.backend.close()

    def deadline(self):
        return time.monotonic() + 5

    def candidates(self, name="Nguyễn An", existing=True):
        return {"status": "results", "candidates": [{"name": name,
            "existing_conversation": existing, "identity": {"runtime": [1, 2], "hwnd": 3}}]}

    def test_unknown_platform_never_spawns_or_dispatches(self):
        with patch.object(self.backend, "_run") as run:
            self.assertEqual(self.backend.open("unknown", self.cancel, self.deadline()).status, "unsupported")
            run.assert_not_called()

    def test_url_launch_never_means_open_conversation(self):
        with patch.object(self.backend, "_run", return_value={"status": "opened"}):
            self.assertEqual(self.backend.open("zalo", self.cancel, self.deadline()).status, "opened")
        with patch.object(self.backend, "_run", return_value={"status": "chat_opened"}):
            self.assertEqual(self.backend.open("zalo", self.cancel, self.deadline()).status, "error")

    def test_unicode_names_normalize_but_controls_are_rejected(self):
        self.assertEqual(_name(" Nguyễn  An "), "Nguyễn An")
        for bad in ("An\nSecret", "An\x00", "\u200bAn", "", "a" * 101):
            self.assertIsNone(_name(bad))

    def test_search_issues_opaque_single_use_ram_token(self):
        with patch.object(self.backend, "_run", return_value=self.candidates()):
            result = self.backend.search("zalo", "Nguyễn An", self.cancel, self.deadline())
        candidate = result.candidates[0]
        self.assertNotIn("Nguyễn An", candidate.token)
        self.assertTrue(candidate.existing_conversation)
        with patch.object(self.backend, "_run", return_value={"status": "chat_opened"}) as run:
            self.assertEqual(self.backend.open_conversation("zalo", candidate, self.cancel, self.deadline()).status, "chat_opened")
            self.assertEqual(self.backend.open_conversation("zalo", candidate, self.cancel, self.deadline()).status, "identity_uncertain")
            self.assertEqual(run.call_count, 1)

    def test_forged_or_cross_platform_candidate_is_refused(self):
        with patch.object(self.backend, "_run", return_value=self.candidates()):
            candidate = self.backend.search("zalo", "An", self.cancel, self.deadline()).candidates[0]
        forged = ChatCandidate(token=candidate.token, name="Someone else", existing_conversation=True)
        with patch.object(self.backend, "_run") as run:
            self.assertEqual(self.backend.open_conversation("zalo", forged, self.cancel, self.deadline()).status, "identity_uncertain")
            run.assert_not_called()

    def test_unconfirmed_or_oversized_results_cannot_be_selected(self):
        for result in (self.candidates(existing=False), {"status": "results", "candidates": [self.candidates()["candidates"][0]] * 21}):
            with patch.object(self.backend, "_run", return_value=result):
                self.assertEqual(self.backend.search("zalo", "An", self.cancel, self.deadline()).status, "identity_uncertain")

    def test_search_alone_cannot_report_open_conversation(self):
        with patch.object(self.backend, "_run", return_value={"status": "chat_opened"}):
            self.assertEqual(self.backend.search("zalo", "An", self.cancel, self.deadline()).status, "identity_uncertain")

    def test_expired_token_is_not_invoked(self):
        with patch.object(self.backend, "_run", return_value=self.candidates()):
            candidate = self.backend.search("zalo", "An", self.cancel, self.deadline()).candidates[0]
        self.backend._tokens[candidate.token]["created"] -= 121
        with patch.object(self.backend, "_run") as run:
            self.assertEqual(self.backend.open_conversation("zalo", candidate, self.cancel, self.deadline()).status, "identity_uncertain")
            run.assert_not_called()

    def test_cancelled_request_never_starts_helper(self):
        self.cancel.set()
        with patch("smart_tv_chat_backend.subprocess.Popen") as spawn:
            self.assertEqual(self.backend.open("zalo", self.cancel, self.deadline()).status, "cancelled")
            spawn.assert_not_called()

    def test_expired_request_never_starts_helper(self):
        with patch("smart_tv_chat_backend.subprocess.Popen") as spawn:
            self.assertEqual(self.backend.open("zalo", self.cancel, time.monotonic() - 1).status, "timeout")
            spawn.assert_not_called()

    def test_private_payload_only_on_stdin_no_shell_no_keys(self):
        process = FakeProcess({"status": "unsupported"})
        with patch("smart_tv_chat_backend.subprocess.Popen", return_value=process) as spawn:
            self.backend.search("zalo", "Nguyễn An", self.cancel, self.deadline())
        args, kwargs = spawn.call_args
        self.assertNotIn("Nguyễn An", str(args))
        self.assertIs(kwargs["shell"], False)
        self.assertIn("-NonInteractive", args[0])
        self.assertEqual(json.loads(process.input)["contact"], "Nguyễn An")
        self.assertNotIn("contact", kwargs)
        self.assertFalse(self.backend._processes)

    def test_cancellation_kills_only_owned_helper(self):
        process = FakeProcess(cancel=self.cancel)
        with patch("smart_tv_chat_backend.subprocess.Popen", return_value=process) as spawn:
            outcome = self.backend.open("zalo", self.cancel, self.deadline())
        self.assertEqual(outcome.status, "cancelled")
        self.assertTrue(process.killed)
        self.assertEqual(spawn.call_count, 1)
        self.assertFalse(self.backend._processes)

    def test_launch_limit_prevents_reopening_unknown_windows(self):
        first = FakeProcess({"status": "opened", "launch_kinds": ["web"]})
        second = FakeProcess({"status": "unsupported"})
        with patch("smart_tv_chat_backend.subprocess.Popen", side_effect=[first, second]):
            self.backend.open("zalo", self.cancel, self.deadline())
            self.backend.open("zalo", self.cancel, self.deadline())
        self.assertTrue(json.loads(first.input)["allow_web_launch"])
        self.assertFalse(json.loads(second.input)["allow_web_launch"])

    def test_close_invalidates_tokens_and_refuses_further_helpers(self):
        with patch.object(self.backend, "_run", return_value=self.candidates()):
            self.backend.search("zalo", "An", self.cancel, self.deadline())
        self.backend.close()
        self.assertFalse(self.backend._tokens)
        with patch("smart_tv_chat_backend.subprocess.Popen") as spawn:
            self.assertEqual(self.backend.open("zalo", self.cancel, self.deadline()).status, "cancelled")
            spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
