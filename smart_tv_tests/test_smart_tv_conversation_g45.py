from decimal import Decimal
import threading
import unittest
from unittest.mock import Mock
from smart_tv_conversation import ConversationSession,ConversationState,is_consequential
from smart_tv_chat_provider import LimitedOfflineProvider,ProviderError


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.session=ConversationSession(clock=lambda:self.now)

    def test_math_followups_25_35_70(self):
        for text,wake,value in [('5 nhân 5 bằng bao nhiêu',True,25),('cộng thêm 10',False,35),('nhân đôi kết quả đó',False,70)]:
            reply=self.session.reply(text,wake_authorized=wake)
            self.assertTrue(reply.handled);self.assertIn(str(value),reply.text)
            self.assertEqual(self.session.last_result,Decimal(value))
        self.assertEqual(self.session.state,ConversationState.MATH)

    def test_without_activation_no_followup_is_authorized(self):
        self.assertFalse(self.session.reply('5*5').handled)
        self.assertFalse(self.session.allows_followup('chào anh'))

    def test_timeout_clears_math_history_and_topic(self):
        self.session.reply('5*5',wake_authorized=True)
        self.now+=26
        self.assertFalse(self.session.allows_followup('cộng thêm 10'))
        self.assertIsNone(self.session.last_result)
        self.assertFalse(self.session.history)
        self.assertEqual(self.session.state,ConversationState.IDLE)

    def test_explicit_clear_cancels_session_without_persistence(self):
        self.session.reply('5*5',wake_authorized=True)
        answer=self.session.reply('xóa ngữ cảnh')
        self.assertIn('Đã xóa',answer.text)
        self.assertFalse(self.session.active)
        self.assertIsNone(self.session.last_result)

    def test_silence_cancellation_does_not_speak_more(self):
        self.session.reply('5*5',wake_authorized=True)
        self.assertEqual(self.session.reply('im lặng').text,'')
        self.assertFalse(self.session.active)

    def test_topic_change_clears_calculation(self):
        self.session.reply('5*5',wake_authorized=True)
        self.session.reply('hôm nay anh muốn học tiếng Anh')
        self.assertEqual(self.session.topic,'english')
        self.assertIsNone(self.session.last_result)
        answer=self.session.reply('cộng thêm 10')
        self.assertIn('Chưa có kết quả',answer.text)

    def test_current_topic_recall_is_truthful_and_does_not_replace_topic(self):
        self.session.reply('hôm nay anh muốn học tiếng Anh',wake_authorized=True)
        answer=self.session.reply('chúng ta vừa nói đến chủ đề gì')
        self.assertIn('tiếng Anh',answer.text)
        self.assertEqual(self.session.topic,'english')
        fresh=ConversationSession()
        self.assertIn('chưa có chủ đề',fresh.reply('chúng ta vừa nói đến chủ đề gì',wake_authorized=True).text)

    def test_unknown_new_topic_does_not_claim_the_old_topic(self):
        self.session.reply('học tiếng Anh',wake_authorized=True)
        self.session.reply('tại sao bầu trời có màu xanh')
        self.assertNotEqual(self.session.topic,'english')
        self.assertIn('chưa xác định',self.session.reply('chúng ta vừa nói đến chủ đề gì').text)

    def test_rolling_history_and_total_duration_are_bounded(self):
        self.session.activate()
        for _ in range(30):self.session.reply('chào buổi sáng')
        self.assertLessEqual(len(self.session.history),16)
        for _ in range(16):
            self.now+=20
            self.session.reply('chào buổi sáng')
        self.assertFalse(self.session.active)

    def test_reply_diagnostics_hide_private_text(self):
        answer=self.session.reply('anh tên là thông tin riêng',wake_authorized=True)
        self.assertNotIn('anh tên',repr(answer))
        self.assertNotIn('Hiện meo meo',repr(answer))

    def test_all_required_offline_examples_have_honest_limited_answers(self):
        for text in ('chào buổi sáng','hôm nay anh muốn học tiếng Anh','giải thích cho anh AI hoạt động như thế nào',
                     'kể một câu chuyện ngắn','anh đang hơi mệt','giúp anh lên kế hoạch công việc'):
            answer=self.session.reply(text,wake_authorized=True)
            self.assertTrue(answer.handled);self.assertTrue(answer.text)
        self.assertEqual(self.session.provider.kind,'LIMITED_OFFLINE')
        self.assertFalse(self.session.provider.general_available)

    def test_no_wake_cannot_authorize_apps_system_chat_or_browser_controls(self):
        self.session.activate()
        for text in ('mở YouTube','mở OLM','mở Zalo tìm Sang Nguyễn','mở Facebook tìm Thi Nguyễn để chat',
                     'tắt máy tính','khởi động lại máy tính','tăng âm lượng','tìm trên trang giá vàng','mở tab mới',
                     'chọn liên hệ số một','tìm Google cách trồng rau','học lệnh abc là mở Zalo'):
            with self.subTest(text=text):
                self.assertTrue(is_consequential(text))
                self.assertFalse(self.session.allows_followup(text))
                self.assertFalse(self.session.reply(text).handled)

    def test_parentheses_math_does_not_gain_app_privileges(self):
        self.session.activate()
        answer=self.session.reply('mở ngoặc 5 cộng 3 đóng ngoặc nhân 2')
        self.assertEqual(answer.kind,'math');self.assertEqual(self.session.last_result,Decimal(16))
        invalid=self.session.reply('mở ngoặc 5 cộng 3 đóng ngoặc rồi tắt máy tính')
        self.assertEqual(invalid.kind,'math_error')

    def test_provider_failure_is_sanitized_and_falls_back(self):
        provider=Mock(kind='LOCAL')
        provider.generate.side_effect=ProviderError('secret-token private-user-history')
        session=ConversationSession(provider=provider)
        answer=session.reply('chào buổi sáng',wake_authorized=True)
        self.assertEqual(answer.kind,'provider_fallback')
        self.assertNotIn('secret-token',answer.text)
        self.assertIn('Dịch vụ AI chưa phản hồi',answer.text)

    def test_new_wake_cancels_old_inference_without_locking_session(self):
        entered,release=threading.Event(),threading.Event()
        provider=Mock(kind='LOCAL')
        def respond(*args,**kwargs):entered.set();release.wait(2);return 'old private response'
        provider.generate.side_effect=respond
        session=ConversationSession(provider=provider)
        answers=[]
        worker=threading.Thread(target=lambda:answers.append(session.reply('chào buổi sáng',wake_authorized=True)))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            fresh=session.reply('5*5',wake_authorized=True)
            self.assertEqual(fresh.kind,'math')
            release.set();worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertTrue(answers[0].cancelled)
            self.assertNotIn(('assistant','old private response'),session.history)
        finally:release.set();worker.join(2)

    def test_observing_completed_tts_extends_window_once_and_not_forever(self):
        self.session.reply('5*5',wake_authorized=True)
        self.now+=20
        self.session.observe_tts_finished(self.now)
        expiry=self.session.expires
        self.now+=10
        self.session.observe_tts_finished(self.now)
        self.assertEqual(self.session.expires,expiry)

    def test_cleared_session_cannot_reopen_from_old_tts(self):
        self.session.reply('5*5',wake_authorized=True)
        self.session.clear();self.now+=1
        self.session.observe_tts_finished(self.now)
        self.assertFalse(self.session.active)

    def test_math_never_calls_any_conversation_provider(self):
        provider=Mock(kind='EXTERNAL')
        session=ConversationSession(provider=provider)
        session.reply('25 phần trăm của 800',wake_authorized=True)
        session.reply('cộng thêm 10')
        provider.generate.assert_not_called()

    def test_invalid_settings_fall_back_to_bounded_defaults(self):
        session=ConversationSession({'conversation_window_seconds':True,'conversation_history_turns':100000,'conversation_max_duration_seconds':-1})
        self.assertEqual(session.window,25);self.assertEqual(session.max_turns,8);self.assertEqual(session.maximum_duration,300)
