"""Offline G4.7 tests for spoken variants, context, and fail-closed routing."""
import unittest
from unittest.mock import patch

import test_smart_tv_controller as fixtures
from smart_tv_apps import OpenIntent, parse_open_app
from smart_tv_context import location_in
from smart_tv_controls import ControlIntent, parse_control_command
from smart_tv_conversation import ConversationSession
from smart_tv_voice import inspect_wake
from smart_tv_web import parse_web_command


class NaturalVietnameseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ControllerTests.setUpClass.__func__(cls)

    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.app.CONVERSATION.clear()
        self.app.CONFIRMATIONS.clear()

    def test_addressing_wake_word_keeps_exact_command_boundary(self):
        self.assertEqual(inspect_wake('Mèo mèo ơi, mở YouTube!').command, 'mở youtube')
        self.assertEqual(inspect_wake('này meo meo ơi').command, '')
        for phrase in ('video nói meo meo ơi mở YouTube', 'meo meow ơi mở YouTube'):
            self.assertFalse(inspect_wake(phrase).matched)

    def test_negated_spoken_actions_do_not_open_apps_or_run_controls(self):
        for phrase in ('meo meo đừng có mở YouTube', 'meo meo không cần tắt tiếng',
                       'meo meo chưa cần đóng tab này'):
            with self.subTest(phrase=phrase):
                decision=inspect_wake(phrase)
                self.assertTrue(decision.matched)
                self.assertIsNone(decision.command)
        self.app.execute_smart_tv_command('không cần mở YouTube')
        self.browser.assert_not_called()
        self.control.assert_not_called()

    def test_natural_control_phrases_stay_on_existing_control_backend(self):
        cases={'giúp anh vặn âm lượng lên một chút':'volume_up',
               'cho anh giảm âm lượng nhé':'volume_down',
               'quay về trang trước giúp anh':'back',
               'mở thêm một tab mới':'new_tab',
               'đóng cái tab này':'close_tab',
               'tạm dừng video này':'video_pause'}
        for phrase,action in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_control_command(phrase),ControlIntent(action))
                self.app.execute_smart_tv_command(phrase)
                self.control.assert_called_with(ControlIntent(action))
                self.control.reset_mock()
        self.browser.assert_not_called()

    def test_bulk_tab_request_is_consumed_without_window_action(self):
        self.assertEqual(parse_control_command('đóng tất cả tab'),ControlIntent('invalid'))
        self.app.execute_smart_tv_command('đóng tất cả tab')
        self.assertEqual(self.control.call_count,1)
        self.browser.assert_not_called()
        self.send_key.assert_not_called()

    def test_service_and_browser_phrases_use_existing_safe_parsers(self):
        self.assertEqual(parse_open_app('giúp anh mở VTV Go cho anh xem'),OpenIntent('vtvgo'))
        self.assertEqual(parse_open_app('cho anh mở YouTube nhé'),OpenIntent('youtube'))
        search=parse_web_command('giúp anh tìm trên Google về thời tiết Hải Phòng')
        self.assertEqual(search.mode,'google')
        self.assertIn('th%E1%BB%9Di+ti%E1%BA%BFt',search.url)
        self.app.execute_smart_tv_command('giúp anh mở VTV Go cho anh xem')
        self.browser.assert_called_once_with('https://vtvgo.vn')

    def test_wake_free_natural_control_cannot_use_conversation_authority(self):
        self.app.CONVERSATION.reply('kể câu chuyện ngắn',wake_authorized=True)
        self.app.execute_smart_tv_command('giúp anh mở VTV Go',wake_authorized=False)
        self.app.execute_smart_tv_command('mở thêm một tab mới',wake_authorized=False)
        self.browser.assert_not_called()
        self.control.assert_not_called()

    def test_addressed_wake_then_math_followup_stays_on_calculator(self):
        command=self.app.extract_command('meo meo ơi, 200 chia 5')
        self.assertEqual(command,'200 chia 5')
        self.app.execute_smart_tv_command(command)
        self.assertIn('40',self.speak.call_args.args[0])
        self.app.execute_smart_tv_command('chia tiếp cho 2',wake_authorized=False)
        self.assertIn('20',self.speak.call_args.args[0])
        self.browser.assert_not_called()
        self.request_information.assert_not_called()

    def test_weather_city_followup_uses_weather_route_without_new_wake(self):
        self.app.CONVERSATION.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        self.app.execute_smart_tv_command('thế còn ở Đà Nẵng thì sao',wake_authorized=False)
        self.request_information.assert_called_once_with('thế còn ở Đà Nẵng thì sao','weather')
        self.browser.assert_not_called()
        self.control.assert_not_called()


class NaturalContextTests(unittest.TestCase):
    def setUp(self):
        self.now=[100.]
        self.session=ConversationSession(clock=lambda:self.now[0])

    def test_weather_location_switch_drops_question_suffix(self):
        self.assertEqual(location_in('thế còn ở Đà Nẵng thì sao?'),'Đà Nẵng')
        self.session.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        changed=self.session.information_turn('thế còn ở Đà Nẵng thì sao?')
        self.assertEqual(changed.query,'thời tiết ở Đà Nẵng hôm nay')
        tomorrow=self.session.information_turn('còn ngày mai?')
        self.assertEqual(tomorrow.query,'thời tiết ở Đà Nẵng ngày mai')

    def test_followup_stays_in_topic_and_expires(self):
        self.session.reply('giải thích cho anh AI hoạt động như thế nào',wake_authorized=True)
        self.assertTrue(self.session.allows_followup('giải thích kỹ hơn'))
        self.assertTrue(self.session.allows_followup('nói thêm'))
        self.assertEqual(self.session.reply('nói thêm').kind,'LIMITED_OFFLINE')
        self.now[0]+=26
        self.assertFalse(self.session.allows_followup('nói thêm'))

    def test_weather_followup_never_turns_location_into_code_or_url(self):
        for phrase in ('ở https://example.com thì sao','ở $(shutdown) thì sao',
                       'ở Hà Nội; calc.exe thì sao'):
            self.assertEqual(location_in(phrase),'')


if __name__=='__main__':unittest.main()
