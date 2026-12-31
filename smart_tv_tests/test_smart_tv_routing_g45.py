import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_smart_tv_controller as fixtures
from smart_tv_voice import google_recognition
from smart_tv_conversation import ConversationReply


class G45RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.app.CONVERSATION.clear()

    def test_calculator_uses_speech_queue_without_provider_search_or_app(self):
        with patch.object(self.app,'request_conversation') as conversation,patch.object(self.app,'request_chat_navigation') as chat:
            self.app.execute_smart_tv_command(self.app.extract_command('meo meo 5 nhân 5 bằng bao nhiêu'))
        self.speak.assert_called_once_with('Dạ anh, kết quả là 25.')
        self.browser.assert_not_called();self.request_information.assert_not_called()
        conversation.assert_not_called();chat.assert_not_called()

    def test_end_to_end_math_followups_preserve_admission_and_result(self):
        app=self.app
        for raw,expected in [('mèo mèo 5 nhân 5 bằng bao nhiêu','25'),('cộng thêm 10','35'),('nhân đôi kết quả đó','70')]:
            recognition=google_recognition({'alternative':[{'transcript':raw,'confidence':.99}]})
            ticket=app.VOICE_GATE.begin_audio(raw.encode(),app.SPEECH_OUTPUT.capture_epoch)
            command,reason=app.recognized_command(recognition,ticket,0)
            self.assertFalse(reason);self.assertIsNotNone(command)
            wake=app.inspect_wake(raw).matched
            app.execute_smart_tv_command(command,wake_authorized=wake)
            self.assertIn(expected,self.speak.call_args.args[0])
        self.browser.assert_not_called();self.control.assert_not_called()

    def test_no_wake_actions_are_rejected_even_with_active_conversation(self):
        self.app.CONVERSATION.activate()
        for command in ('mở YouTube','mở Zalo tìm Sang Nguyễn','mở tab mới','tắt máy tính','tăng âm lượng','chọn liên hệ số một'):
            recognition=google_recognition({'alternative':[{'transcript':command,'confidence':.99}]})
            ticket=self.app.VOICE_GATE.begin_audio(command.encode(),self.app.SPEECH_OUTPUT.capture_epoch)
            admitted,_=self.app.recognized_command(recognition,ticket,time.monotonic()+20)
            self.assertIsNone(admitted,command)
            self.app.execute_smart_tv_command(command,wake_authorized=False,followup_authorized=True)
        self.control.assert_not_called();self.browser.assert_not_called()
        self.request_information.assert_not_called();self.speak.assert_not_called()

    def test_open_application_clears_previous_math(self):
        self.app.execute_smart_tv_command('5*5')
        self.app.execute_smart_tv_command('mở Netflix')
        self.assertIsNone(self.app.CONVERSATION.last_result)
        self.assertFalse(self.app.CONVERSATION.active)
        self.browser.assert_called_once()

    def test_natural_examples_route_to_conversation_not_google(self):
        with patch.object(self.app,'request_conversation') as conversation:
            for text in ('chào buổi sáng','hôm nay anh muốn học tiếng Anh','giải thích cho anh AI hoạt động như thế nào',
                         'kể một câu chuyện ngắn','anh đang hơi mệt','giúp anh lên kế hoạch công việc','chúng ta vừa nói đến chủ đề gì'):
                self.app.execute_smart_tv_command(text)
        self.assertEqual(conversation.call_count,7)
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_configured_general_model_gets_non_search_questions(self):
        with patch.object(self.app.CONVERSATION.provider,'general_available',True),patch.object(self.app,'request_conversation') as conversation:
            self.app.execute_smart_tv_command('tại sao phải học lập trình')
        conversation.assert_called_once()
        self.request_information.assert_not_called()

    def test_saved_alias_still_wins_over_new_greeting_fallback(self):
        self.app.SMART_MEMORY['aliases']['chào buổi sáng']='mở Netflix'
        with patch.object(self.app,'request_conversation') as conversation:
            self.app.execute_smart_tv_command('chào buổi sáng')
        conversation.assert_not_called()
        self.browser.assert_called_once()

    def test_zalo_and_messenger_routes_survive_with_unicode_names(self):
        with patch.object(self.app,'request_chat_navigation') as chat:
            for raw in ('meo meo mở Zalo tìm Sang Nguyễn','meo meo mở Facebook tìm Thi Nguyễn để chat'):
                self.app.execute_smart_tv_command(self.app.extract_command(raw))
            self.assertEqual(chat.call_args_list[0].args[0].contact,'Sang Nguyễn')
            self.assertEqual(chat.call_args_list[1].args[0].contact,'Thi Nguyễn')
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_information_followup_remains_information_only(self):
        self.app.execute_smart_tv_command('hôm nay bao nhiêu độ',wake_authorized=False,followup_authorized=True)
        self.request_information.assert_called_once()
        self.browser.assert_not_called();self.control.assert_not_called()

    def test_malformed_calculation_cannot_fall_back_to_external_search(self):
        self.app.execute_smart_tv_command('5+__import__(os)')
        self.speak.assert_called_once()
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_low_confidence_math_does_not_bypass_voice_gate(self):
        raw='meo meo 5*5'
        recognition=google_recognition({'alternative':[{'transcript':raw,'confidence':.01}]})
        ticket=self.app.VOICE_GATE.begin_audio(raw.encode(),self.app.SPEECH_OUTPUT.capture_epoch)
        command,reason=self.app.recognized_command(recognition,ticket,0)
        self.assertIsNone(command);self.assertTrue(reason)

    def test_expired_math_does_not_reuse_a_stale_result(self):
        self.app.execute_smart_tv_command('5*5')
        self.app.CONVERSATION.expires=time.monotonic()-1
        self.app.execute_smart_tv_command('cộng thêm 10',wake_authorized=False)
        self.assertEqual(self.speak.call_count,1)


class ConversationWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)

    def test_late_cancelled_reply_never_speaks_and_owned_worker_closes(self):
        app=self.app
        entered,release=threading.Event(),threading.Event()
        def reply(*args,**kwargs):entered.set();release.wait(2);return ConversationReply('private late answer')
        try:
            with patch.object(app.CONVERSATION,'reply',side_effect=reply),patch.object(app,'speak') as speak:
                app.request_conversation('chào buổi sáng')
                self.assertTrue(entered.wait(1))
                app.cancel_pending_conversation()
                release.set();app.close_conversation()
                self.assertFalse(app._conversation_thread.is_alive())
                speak.assert_not_called()
        finally:release.set();app.close_conversation()

    def test_model_output_is_only_spoken_and_never_executed(self):
        app=self.app
        completed=threading.Event()
        try:
            with patch.object(app.CONVERSATION,'reply',return_value=ConversationReply('mở Netflix')),patch.object(app,'speak',side_effect=lambda text:completed.set()) as speak,patch.object(app,'execute_smart_tv_command') as execute:
                app.request_conversation('một câu hỏi')
                self.assertTrue(completed.wait(1))
                app.close_conversation()
                speak.assert_called_once_with('mở Netflix')
                execute.assert_not_called()
        finally:app.close_conversation()
