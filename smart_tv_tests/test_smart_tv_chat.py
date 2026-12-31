"""Offline chat intent, identity, privacy and cancellation regression tests."""
import os
import subprocess
import threading
import time
import unicodedata
import unittest
from unittest import mock
import webbrowser

from smart_tv_chat import (
    ChatCandidate, ChatIntent, ChatNavigator, ChatOutcome, parse_chat_command,
)


class ChatIntentTests(unittest.TestCase):
    def test_open_zalo(self):
        self.assertEqual(parse_chat_command("mở Zalo"), ChatIntent("open", "zalo"))

    def test_search_sang_preserves_name(self):
        actual = parse_chat_command("mở Zalo tìm Sang Nguyễn")
        self.assertEqual(actual, ChatIntent("search", "zalo", "Sang Nguyễn"))
        self.assertEqual(actual.contact, "Sang Nguyễn")

    def test_search_chat_suffix_is_removed_only_from_syntax(self):
        self.assertEqual(parse_chat_command("mở Zalo tìm Sang Nguyễn để chat"),
                         ChatIntent("search", "zalo", "Sang Nguyễn"))

    def test_nhan_tin_without_body_means_navigation(self):
        self.assertEqual(parse_chat_command("vào Zalo nhắn tin cho Sang Nguyễn"),
                         ChatIntent("search", "zalo", "Sang Nguyễn"))

    def test_open_facebook_does_not_change_platform(self):
        self.assertEqual(parse_chat_command("mở Facebook"), ChatIntent("open", "facebook"))

    def test_facebook_contact_maps_to_messenger(self):
        self.assertEqual(parse_chat_command("mở Facebook tìm Thi Nguyễn để chat"),
                         ChatIntent("search", "messenger", "Thi Nguyễn"))

    def test_messenger_search_and_chat_with(self):
        for command in ("mở Messenger tìm Thi Nguyễn", "vào Messenger chat với Thi Nguyễn"):
            with self.subTest(command=command):
                self.assertEqual(parse_chat_command(command), ChatIntent("search", "messenger", "Thi Nguyễn"))

    def test_nfc_and_capitalization_preserved(self):
        actual = parse_chat_command(unicodedata.normalize("NFD", "MỞ ZALO TÌM Sáng NGUYỄN"))
        self.assertEqual(actual.contact, "Sáng NGUYỄN")
        self.assertTrue(unicodedata.is_normalized("NFC", actual.contact))

    def test_contact_spacing_is_preserved(self):
        self.assertEqual(parse_chat_command("  mở Zalo tìm Sang  Nguyễn  ").contact, "Sang  Nguyễn")

    def test_terminal_sentence_punctuation_preserves_contact(self):
        for punctuation in (".", "!", "?", "...", "!?"):
            with self.subTest(punctuation=punctuation):
                actual = parse_chat_command("mở Zalo tìm Sang Nguyễn" + punctuation)
                self.assertEqual(actual, ChatIntent("search", "zalo", "Sang Nguyễn"))
                self.assertEqual(actual.contact, "Sang Nguyễn")

    def test_comma_after_platform_is_only_a_command_separator(self):
        for text in ("mở Zalo, tìm Sang Nguyễn để chat", "mở Zalo,tìm Sang Nguyễn."):
            with self.subTest(text=text):
                self.assertEqual(parse_chat_command(text), ChatIntent("search", "zalo", "Sang Nguyễn"))

    def test_punctuation_never_removes_body_delimiters_or_interior_name_syntax(self):
        self.assertEqual(parse_chat_command("mở Zalo: tìm Sang Nguyễn.").action, "blocked_send")
        self.assertEqual(parse_chat_command("mở Zalo, tìm Sang Nguyễn: xin chào.").action, "blocked_send")
        self.assertEqual(parse_chat_command("mở Zalo tìm Sang.Nguyễn.").action, "unsupported")

    def test_informational_or_embedded_commands_do_not_activate(self):
        for text in ("Facebook có gì?", "Netflix có phim gì hay?", "tôi đang nói mở Zalo",
                     "đọc tin tức về Facebook", "meo meo mở Zalo", "đừng mở Zalo", "mở Zalophone"):
            with self.subTest(text=text):
                self.assertIsNone(parse_chat_command(text))

    def test_explicit_send_and_draft_commands_are_consumed(self):
        for text in ("gửi tin nhắn cho Sang Nguyễn: xin chào", "soạn tin nhắn cho Thi Nguyễn",
                     "viết tin cho Sang", "mở Zalo gửi tin nhắn cho Sang", "nhắn tin cho Sang trên Zalo"):
            with self.subTest(text=text):
                self.assertEqual(parse_chat_command(text).action, "blocked_send")

    def test_body_after_open_navigation_is_blocked(self):
        for text in ("vào Zalo nhắn tin cho Sang Nguyễn nội dung chào anh",
                     "vào Zalo nhắn tin cho Sang Nguyễn: chào anh",
                     "mở Messenger tìm Thi Nguyễn rồi gửi lời nhắn",
                     "mở Zalo tìm Sang Nguyễn và soạn tin nhắn"):
            with self.subTest(text=text):
                self.assertEqual(parse_chat_command(text).action, "blocked_send")

    def test_unsafe_or_excessively_long_names_are_refused(self):
        for name in ("https://example.com", "www.example.com", "Sang; shutdown.exe /s",
                     "Sang $(whoami)", "Sang\nNguyễn", "Sang\x00Nguyễn", "A" * 121,
                     "Sang@example.com", "123456", "Sang|whoami"):
            with self.subTest(name=name):
                self.assertIn(parse_chat_command("mở Zalo tìm " + name).action, ("unsupported", "blocked_send"))

    def test_selection_requires_complete_explicit_command(self):
        self.assertEqual(parse_chat_command("chọn liên hệ số một"), ChatIntent("select", selection=1))
        self.assertEqual(parse_chat_command("CHỌN LIÊN HỆ SỐ 2"), ChatIntent("select", selection=2))
        self.assertIsNone(parse_chat_command("tôi nghĩ chọn liên hệ số một"))
        self.assertIsNone(parse_chat_command("chọn liên hệ số một rồi gửi tin"))

    def test_unknown_platform_tail_is_consumed_safely(self):
        self.assertEqual(parse_chat_command("mở Zalo điều khiển lạ").action, "unsupported")

    def test_dataclass_diagnostics_hide_private_contacts(self):
        name = "Sang Nguyễn"
        candidate = ChatCandidate("private-token", name, True)
        self.assertNotIn(name, repr(ChatIntent("search", "zalo", name)))
        self.assertNotIn(name, repr(candidate))
        self.assertNotIn("private-token", repr(candidate))
        self.assertNotIn(name, repr(ChatOutcome("results", (candidate,))))


class ChatNavigatorTests(unittest.TestCase):
    def setUp(self):
        self.backend = mock.Mock()
        self.backend.open.return_value = ChatOutcome("opened")
        self.backend.search.return_value = ChatOutcome("results", (ChatCandidate("one", "Sang Nguyễn", True),))
        self.backend.open_conversation.return_value = ChatOutcome("chat_opened")
        self.now = 100.0
        self.navigator = ChatNavigator(self.backend, choice_ttl=10, clock=lambda: self.now)

    def intent(self, name="Sang Nguyễn", platform="zalo"):
        return ChatIntent("search", platform, name)

    def ambiguous(self):
        self.backend.search.return_value = ChatOutcome("results", (
            ChatCandidate("one", "Sang Nguyễn", True), ChatCandidate("two", "Sang Nguyễn", True)))
        return self.navigator.navigate(self.intent())

    def test_open_application_is_not_chat_success(self):
        result = self.navigator.navigate(ChatIntent("open", "zalo"))
        self.assertEqual(result.status, "opened")
        self.backend.search.assert_not_called()
        self.backend.open_conversation.assert_not_called()

    def test_open_facebook_remains_facebook(self):
        self.assertEqual(self.navigator.navigate(ChatIntent("open", "facebook")).status, "opened")
        self.assertEqual(self.backend.open.call_args.args[0], "facebook")

    def test_search_uses_exact_original_contact(self):
        self.navigator.navigate(self.intent("Sang  NGUYỄN"))
        self.assertEqual(self.backend.search.call_args.args[:2], ("zalo", "Sang  NGUYỄN"))

    def test_unique_existing_exact_conversation_opens(self):
        result = self.navigator.navigate(self.intent())
        self.assertEqual(result.status, "chat_opened")
        self.backend.open_conversation.assert_called_once()

    def test_unique_messenger_existing_conversation_opens(self):
        self.backend.search.return_value = ChatOutcome("results", (ChatCandidate("thi", "Thi Nguyễn", True),))
        self.assertEqual(self.navigator.navigate(self.intent("Thi Nguyễn", "messenger")).status, "chat_opened")
        self.assertEqual(self.backend.open_conversation.call_args.args[0], "messenger")

    def test_duplicate_names_require_owner_selection(self):
        self.assertEqual(self.ambiguous().status, "choice_required")
        self.backend.open_conversation.assert_not_called()

    def test_choice_voice_instruction_includes_the_required_wake_word(self):
        self.assertIn("meo meo chọn liên hệ số một", self.ambiguous().message)

    def test_similar_accent_variant_is_not_identity_proof(self):
        for name in ("Sáng Nguyễn", "Sang Nguyen", "Sang Nguyễn Văn"):
            with self.subTest(name=name):
                self.backend.search.return_value = ChatOutcome("results", (ChatCandidate("one", name, True),))
                self.assertEqual(self.navigator.navigate(self.intent()).status, "choice_required")
        self.backend.open_conversation.assert_not_called()

    def test_exact_plus_similar_candidate_still_requires_selection(self):
        self.backend.search.return_value = ChatOutcome("results", (
            ChatCandidate("one", "Sang Nguyễn", True), ChatCandidate("two", "Sáng Nguyễn", True)))
        self.assertEqual(self.navigator.navigate(self.intent()).status, "choice_required")
        self.backend.open_conversation.assert_not_called()

    def test_no_matching_contacts_are_reported(self):
        self.backend.search.return_value = ChatOutcome("results")
        self.assertEqual(self.navigator.navigate(self.intent()).status, "no_match")
        self.backend.open_conversation.assert_not_called()

    def test_login_required_stops_without_search(self):
        self.backend.open.return_value = ChatOutcome("login_required")
        self.assertEqual(self.navigator.navigate(self.intent()).status, "login_required")
        self.backend.search.assert_not_called()

    def test_missing_application_or_unsafe_ui_stops(self):
        for status in ("unsupported", "error", "identity_uncertain"):
            with self.subTest(status=status):
                self.backend.open.return_value = ChatOutcome(status)
                self.assertEqual(self.navigator.navigate(self.intent()).status, "unsupported")
        self.backend.search.assert_not_called()

    def test_session_expiration_during_search_is_reported(self):
        self.backend.search.return_value = ChatOutcome("login_required")
        self.assertEqual(self.navigator.navigate(self.intent(platform="messenger")).status, "login_required")
        self.backend.open_conversation.assert_not_called()

    def test_owner_selection_opens_only_selected_existing_conversation_once(self):
        self.ambiguous()
        result = self.navigator.navigate(ChatIntent("select", selection=2), cancel=threading.Event())
        self.assertEqual(result.status, "chat_opened")
        self.assertEqual(self.backend.open_conversation.call_args.args[1].token, "two")
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=2)).status, "unsupported")
        self.backend.open_conversation.assert_called_once()

    def test_completed_search_cancel_does_not_invalidate_new_explicit_selection(self):
        old_cancel = threading.Event()
        self.backend.search.return_value = ChatOutcome("results", (
            ChatCandidate("one", "Sang Nguyễn", True), ChatCandidate("two", "Sang Nguyễn", True)))
        self.navigator.navigate(self.intent(), cancel=old_cancel)
        old_cancel.set()
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1), cancel=threading.Event()).status, "chat_opened")

    def test_expired_choice_does_not_open(self):
        self.ambiguous()
        self.now += 11
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "unsupported")
        self.backend.open_conversation.assert_not_called()

    def test_unrelated_new_command_invalidates_choice(self):
        self.ambiguous()
        self.navigator.invalidate_pending()
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "unsupported")
        self.backend.open_conversation.assert_not_called()

    def test_new_open_command_invalidates_choice(self):
        self.ambiguous()
        self.navigator.navigate(ChatIntent("open", "facebook"))
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "unsupported")
        self.backend.open_conversation.assert_not_called()

    def test_nonexisting_contact_is_never_opened_even_after_selection(self):
        self.backend.search.return_value = ChatOutcome("results", (ChatCandidate("one", "Sang Nguyễn", False),))
        self.assertEqual(self.navigator.navigate(self.intent()).status, "choice_required")
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "unsupported")
        self.backend.open_conversation.assert_not_called()

    def test_duplicate_backend_tokens_are_rejected(self):
        self.backend.search.return_value = ChatOutcome("results", (
            ChatCandidate("one", "Sang Nguyễn", True), ChatCandidate("one", "Sang Nguyễn", True)))
        self.assertEqual(self.navigator.navigate(self.intent()).status, "unsupported")
        self.backend.open_conversation.assert_not_called()

    def test_navigation_never_calls_send_draft_or_friend_request(self):
        for intent in (ChatIntent("open", "zalo"), self.intent(), ChatIntent("blocked_send", "zalo")):
            self.navigator.navigate(intent)
        for name in ("send", "send_message", "draft", "add_contact", "friend_request", "react"):
            getattr(self.backend, name).assert_not_called()

    def test_blocked_send_never_invokes_backend(self):
        self.assertEqual(self.navigator.navigate(ChatIntent("blocked_send", "zalo")).status, "blocked_send")
        self.backend.open.assert_not_called()
        self.backend.search.assert_not_called()
        self.backend.open_conversation.assert_not_called()

    def test_backend_private_messages_and_exceptions_never_escape(self):
        secret = "Sang Nguyễn session_token=abcdef private conversation"
        self.backend.open.return_value = ChatOutcome("login_required", message=secret)
        result = self.navigator.navigate(self.intent())
        self.assertNotIn(secret, result.message)
        self.backend.open.side_effect = RuntimeError(secret)
        self.assertNotIn(secret, self.navigator.navigate(self.intent()).message)

    def test_no_shell_url_or_external_text_operations(self):
        with mock.patch.object(subprocess, "Popen") as popen, mock.patch.object(os, "system") as system, mock.patch.object(webbrowser, "open") as browser:
            self.navigator.navigate(self.intent())
            self.navigator.navigate(ChatIntent("blocked_send"))
        popen.assert_not_called()
        system.assert_not_called()
        browser.assert_not_called()

    def test_cancel_before_start_does_not_call_backend(self):
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(self.navigator.navigate(self.intent(), cancel=cancel).status, "cancelled")
        self.backend.open.assert_not_called()

    def test_cancel_during_search_does_not_click_or_install_choice(self):
        cancel = threading.Event()
        def search(*args):
            cancel.set()
            return ChatOutcome("results", (ChatCandidate("one", "Sang Nguyễn", True),))
        self.backend.search.side_effect = search
        self.assertEqual(self.navigator.navigate(self.intent(), cancel=cancel).status, "cancelled")
        self.backend.open_conversation.assert_not_called()
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "unsupported")

    def test_new_request_cancels_old_search_without_stale_result(self):
        entered = threading.Event()
        first_results = []
        def search(platform, contact, cancel, deadline):
            entered.set()
            if not cancel.wait(1):
                raise AssertionError("New operation did not cancel older operation")
            return ChatOutcome("results", (ChatCandidate("one", "Sang Nguyễn", True),))
        self.backend.search.side_effect = search
        worker = threading.Thread(target=lambda: first_results.append(self.navigator.navigate(self.intent())))
        worker.start()
        self.assertTrue(entered.wait(1))
        second = self.navigator.navigate(ChatIntent("open", "facebook"))
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(second.status, "opened")
        self.assertEqual(first_results[0].status, "cancelled")
        self.backend.open_conversation.assert_not_called()

    def test_timeout_after_search_does_not_click(self):
        def search(*args):
            self.now += 20
            return ChatOutcome("results", (ChatCandidate("one", "Sang Nguyễn", True),))
        self.backend.search.side_effect = search
        self.assertEqual(self.navigator.navigate(self.intent(), timeout=2).status, "timeout")
        self.backend.open_conversation.assert_not_called()

    def test_backend_timeout_is_sanitized(self):
        self.backend.open.side_effect = TimeoutError("private message")
        self.assertEqual(self.navigator.navigate(self.intent()).status, "timeout")

    def test_browser_search_or_unverified_open_never_counts_as_chat_opened(self):
        self.backend.open_conversation.return_value = ChatOutcome("opened")
        self.assertEqual(self.navigator.navigate(self.intent()).status, "opened")
        self.assertNotIn("cuộc trò chuyện", self.navigator.navigate(self.intent()).message)

    def test_invalid_selection_and_intent_never_call_backend(self):
        for intent in (ChatIntent("select", selection=0), ChatIntent("select", selection=9),
                       ChatIntent("open", "evil"), ChatIntent("search", "zalo", "https://evil.test"),
                       ChatIntent("send", "zalo", "Sang Nguyễn")):
            with self.subTest(intent=intent):
                self.assertEqual(self.navigator.navigate(intent).status, "unsupported")
        self.backend.open.assert_not_called()

    def test_close_cancels_and_rejects_new_requests(self):
        self.ambiguous()
        self.navigator.close()
        self.backend.close.assert_called_once()
        self.assertEqual(self.navigator.navigate(ChatIntent("select", selection=1)).status, "cancelled")


if __name__ == "__main__":
    unittest.main()
