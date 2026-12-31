"""No live contacts/browser/microphone. Verify the entire transcript-to-router path."""
import contextlib
import io
import threading
import time
import unicodedata
import unittest
from unittest.mock import Mock, patch

import test_smart_tv_controller as fixtures
from smart_tv_chat import ChatOutcome
from smart_tv_voice import google_recognition, inspect_wake


class ChatRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp = fixtures.ControllerTests.setUp

    def test_wake_to_chat_keeps_accents_and_capitalization_and_exclusive_route(self):
        for wake in ('meo meo', 'mèo mèo', 'mèo meo', 'MEo mèo,'):
            with self.subTest(wake=wake), patch.object(self.app, 'request_chat_navigation') as request:
                text = wake + ' mở Zalo tìm Sang Nguyễn để chat'
                recognized = google_recognition({'alternative':[{'transcript':text,'confidence':.95}]})
                ticket = self.app.VOICE_GATE.begin_audio(text.encode(),self.app.SPEECH_OUTPUT.capture_epoch)
                command,reason = self.app.recognized_command(recognized,ticket,0)
                self.assertFalse(reason)
                self.assertIn('Sang Nguyễn',command)
                self.app.execute_smart_tv_command(command)
                self.assertEqual(request.call_args.args[0].contact,'Sang Nguyễn')
        self.browser.assert_not_called()
        self.request_information.assert_not_called()
        self.play_first_youtube_video.assert_not_called()
        self.speak.assert_not_called()

    def test_facebook_and_messenger_people_are_chat_intents_not_google(self):
        with patch.object(self.app,'request_chat_navigation') as request:
            for text in ('mở Facebook tìm Thi Nguyễn để chat','mở Messenger tìm Thi Nguyễn','vào Messenger chat với Thi Nguyễn'):
                self.app.execute_smart_tv_command(self.app.extract_command('meo meo '+text))
                self.assertEqual(request.call_args.args[0].platform,'messenger')
                self.assertEqual(request.call_args.args[0].contact,'Thi Nguyễn')
        self.browser.assert_not_called()
        self.request_information.assert_not_called()
        self.play_first_youtube_video.assert_not_called()

    def test_chat_contact_cannot_trigger_legacy_substring_system_handler(self):
        with patch.object(self.app,'request_chat_navigation') as request, patch.object(self.app,'handle_system_commands') as system:
            self.app.execute_smart_tv_command('mở Zalo tìm Shutdown')
            request.assert_called_once()
            system.assert_not_called()
        self.browser.assert_not_called()

    def test_negative_and_embedded_wake_never_reach_chat(self):
        for text in ('meo meo đừng mở Zalo','tôi nói meo meo mở Zalo','meo mở Messenger'):
            self.assertIsNone(self.app.extract_command(text))
        self.assertTrue(inspect_wake('meo meo đừng mở Zalo').matched)

    def test_low_confidence_and_information_followup_do_not_admit_chat(self):
        for text,confidence in [('meo meo mở Zalo tìm Sang Nguyễn',.01),('mở Zalo tìm Sang Nguyễn',.99)]:
            recognized = google_recognition({'alternative':[{'transcript':text,'confidence':confidence}]})
            ticket = self.app.VOICE_GATE.begin_audio(text.encode(),self.app.SPEECH_OUTPUT.capture_epoch)
            command,_ = self.app.recognized_command(recognized,ticket,time.monotonic()+10)
            self.assertIsNone(command)

    def test_raw_contact_transcript_is_private_in_repr_and_logs(self):
        text = unicodedata.normalize('NFD','Meo meo, mở Zalo tìm Sang Nguyễn')
        recognized = google_recognition({'alternative':[{'transcript':text}]})
        self.assertIn('Sang Nguyễn',recognized.raw_text)
        self.assertNotIn('Sang Nguyễn',repr(recognized))
        with patch.object(self.app,'request_chat_navigation'), contextlib.redirect_stdout(io.StringIO()) as capture:
            self.app.execute_smart_tv_command(self.app.extract_command(recognized.raw_text))
        self.assertNotIn('Sang Nguyễn',capture.getvalue())
        self.assertNotIn('sang nguyễn',capture.getvalue())

    def test_voice_index_without_a_numbered_visible_list_is_rejected(self):
        old=self.app._chat_choices
        self.app._chat_choices=Mock(visible=False)
        try:
            with patch.object(self.app,'request_chat_navigation') as request:
                self.app.execute_smart_tv_command('chọn liên hệ số một')
            request.assert_not_called()
            self.speak.assert_called_once()
        finally:
            self.app._chat_choices=old

    def test_voice_index_uses_only_a_displayed_numbered_list(self):
        old=self.app._chat_choices
        self.app._chat_choices=Mock(visible=True)
        try:
            with patch.object(self.app,'request_chat_navigation') as request:
                self.app.execute_smart_tv_command('chọn liên hệ số hai')
            self.assertEqual(request.call_args.args[0].selection,2)
            self.invalidate_pending_answer.assert_called_once_with(preserve_chat_choice=True)
        finally:
            self.app._chat_choices=old

    def test_stale_gui_click_cannot_replace_a_new_voice_request(self):
        with patch.object(self.app,'execute_smart_tv_command') as execute:
            self.app.select_owner_chat(1,self.app._chat_sequence-1)
        execute.assert_not_called()


class ChatWorkerLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.ControllerTests.setUpClass.__func__(cls)

    def test_cancelled_navigation_cannot_speak_late_and_owned_thread_can_close(self):
        app=self.app
        entered,release=threading.Event(),threading.Event()
        backend=Mock()
        def navigate(intent,*,cancel,timeout):
            entered.set()
            release.wait(2)
            return ChatOutcome('chat_opened',message='Đã mở cuộc trò chuyện.')
        backend.navigate.side_effect=navigate
        app._chat_navigator=backend
        try:
            with patch.object(app,'speak') as speak:
                app.request_chat_navigation(app.parse_chat_command('mở Zalo'))
                self.assertTrue(entered.wait(1))
                app.cancel_pending_chat()
                release.set()
                app.close_chat_navigation()
                self.assertFalse(app._chat_thread.is_alive())
                speak.assert_not_called()
        finally:
            release.set()
            app.close_chat_navigation()
            app._chat_navigator=None

    def test_non_chat_command_invalidates_pending_choice_without_contact_logging(self):
        app=self.app
        backend=Mock()
        app._chat_navigator=backend
        try:
            app.cancel_pending_chat()
            backend.invalidate_pending.assert_called_once()
        finally:
            app._chat_navigator=None
