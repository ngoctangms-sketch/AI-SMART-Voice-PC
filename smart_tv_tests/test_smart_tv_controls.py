import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from smart_tv_controls import (COMMANDS, ControlExecutor, ControlIntent, ControlResult,
                               WindowsControlBackend, parse_control_command)
import test_smart_tv_controller as controller_fixtures


class ControlParserTests(unittest.TestCase):
    def test_every_group_and_voice_variant_has_one_exact_action(self):
        for action, phrases in COMMANDS.items():
            for phrase in phrases:
                with self.subTest(action=action, phrase=phrase):
                    self.assertEqual(parse_control_command(phrase), ControlIntent(action))

    def test_vietnamese_commands(self):
        for command, action in (
            ('cuộn xuống', 'scroll_down'), ('cuộn lên', 'scroll_up'), ('quay lại', 'back'),
            ('trang tiếp theo', 'forward'), ('mở tab mới', 'new_tab'), ('đóng tab này', 'close_tab'),
            ('tải lại trang', 'reload'), ('toàn màn hình', 'fullscreen_on'), ('thoát toàn màn hình', 'fullscreen_off'),
            ('tăng âm lượng', 'volume_up'), ('giảm âm lượng', 'volume_down'), ('tắt tiếng', 'mute'),
            ('bật tiếng', 'unmute'), ('chuyển cửa sổ', 'switch_window'), ('thu nhỏ cửa sổ', 'minimize'),
            ('hiện màn hình Desktop', 'desktop'), ('tạm dừng phim', 'video_pause'), ('phát tiếp', 'video_resume'),
            ('tua tới 10 giây', 'seek_forward'), ('tua lại mười giây', 'seek_back'), ('toàn màn hình video', 'video_fullscreen'),
        ):
            with self.subTest(command=command):
                self.assertEqual(parse_control_command(command), ControlIntent(action))

    def test_find_preserves_vietnamese_without_command_injection(self):
        self.assertEqual(parse_control_command('tìm trên trang từ khóa Giá Vàng'), ControlIntent('find', 'Giá Vàng'))
        self.assertEqual(parse_control_command('tìm trên trang shutdown /s'), ControlIntent('find', 'shutdown /s'))

    def test_polite_variants(self):
        self.assertEqual(parse_control_command('hãy cuộn xuống nhé'), ControlIntent('scroll_down'))

    def test_empty_or_unsupported_seek_is_consumed_as_invalid(self):
        for command in ('tìm trên trang', 'tua tới 20 giây', 'tua lại abc', 'tìm trên trang ' + 'a' * 201):
            self.assertEqual(parse_control_command(command), ControlIntent('invalid'))

    def test_information_apps_and_web_queries_are_not_controls(self):
        for command in ('đọc tin tức hôm nay', 'mở Netflix', 'mở Báo Mới', 'giá vàng hôm nay',
                        'tìm Google cuộn xuống', 'tại sao âm lượng giảm', 'hôm nay bao nhiêu độ',
                        'Netflix có phim gì hay?', 'mở website toàn màn hình', 'giải thích tạm dừng phim'):
            self.assertIsNone(parse_control_command(command))


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.foreground.return_value = 123
        self.backend.perform.return_value = ControlResult(True, 'sent')
        self.now = 100.0
        self.engine = ControlExecutor(self.backend, clock=lambda: self.now)

    def test_calls_backend_once_with_captured_foreground(self):
        intent = ControlIntent('new_tab')
        self.assertTrue(self.engine.execute(intent).performed)
        self.backend.perform.assert_called_once_with(intent, 123)

    def test_duplicate_does_not_toggle_back_after_foreground_changes(self):
        intent = ControlIntent('switch_window')
        self.engine.execute(intent)
        self.backend.foreground.return_value = 456
        self.now += 1
        self.assertTrue(self.engine.execute(intent).duplicate)
        self.backend.perform.assert_called_once()

    def test_intentional_repeat_after_window_is_allowed(self):
        intent = ControlIntent('scroll_down')
        self.engine.execute(intent)
        self.now += 3
        self.assertTrue(self.engine.execute(intent).performed)
        self.assertEqual(self.backend.perform.call_count, 2)

    def test_different_controls_are_not_dropped(self):
        self.engine.execute(ControlIntent('mute'))
        self.engine.execute(ControlIntent('unmute'))
        self.assertEqual(self.backend.perform.call_count, 2)

    def test_failed_action_can_be_retried_without_being_marked_duplicate(self):
        self.backend.perform.return_value = ControlResult(False, 'unsafe')
        self.engine.execute(ControlIntent('new_tab'))
        self.assertFalse(self.engine.execute(ControlIntent('new_tab')).duplicate)
        self.assertEqual(self.backend.perform.call_count, 2)

    def test_unknown_foreground_sends_nothing(self):
        self.backend.foreground.return_value = 0
        self.assertFalse(self.engine.execute(ControlIntent('close_tab')).performed)
        self.backend.perform.assert_not_called()

    def test_invalid_action_never_accesses_the_desktop(self):
        self.assertFalse(self.engine.execute(ControlIntent('invalid')).performed)
        self.backend.foreground.assert_not_called()
        self.backend.perform.assert_not_called()


class BackendTests(unittest.TestCase):
    def test_json_uses_stdin_and_a_fixed_helper_with_no_shell(self):
        backend = WindowsControlBackend()
        result = subprocess.CompletedProcess([], 0, json.dumps({'performed': True, 'reason': 'sent'}), '')
        with patch('smart_tv_controls.subprocess.run', return_value=result) as run:
            self.assertTrue(backend.perform(ControlIntent('find', '"; shutdown /s'), 123).performed)
        args, kwargs = run.call_args
        self.assertIsInstance(args[0], list)
        self.assertNotIn('shell', kwargs)
        self.assertEqual(json.loads(kwargs['input'])['text'], '"; shutdown /s')
        self.assertEqual(kwargs['timeout'], 8)
        self.assertNotIn('shutdown', ' '.join(args[0]))

    def test_timeout_is_not_retried_or_reported_as_success(self):
        with patch('smart_tv_controls.subprocess.run', side_effect=subprocess.TimeoutExpired([], 8)) as run:
            self.assertFalse(WindowsControlBackend().perform(ControlIntent('close_tab'), 123).performed)
        run.assert_called_once()

    def test_bad_response_and_errors_fail_closed(self):
        for output in ('{}', 'not json', '[]', '{"performed":"true","reason":"x"}'):
            with patch('smart_tv_controls.subprocess.run', return_value=subprocess.CompletedProcess([], 0, output, '')):
                self.assertFalse(WindowsControlBackend().perform(ControlIntent('new_tab'), 123).performed)

    def test_unsupported_action_never_starts_a_helper(self):
        with patch('smart_tv_controls.subprocess.run') as run:
            self.assertFalse(WindowsControlBackend().perform(ControlIntent('shutdown'), 123).performed)
        run.assert_not_called()

    def test_actual_native_policy_functions_cover_guards_without_sending_input(self):
        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
                                 '-File',str(Path(__file__).with_name('control_policy_checks.ps1')),
                                 '-Helper',str(root / 'smart_tv_control_host.ps1')],
                                capture_output=True, encoding='utf-8-sig', timeout=10,
                                creationflags=0x08000000, check=True)
        report = json.loads(result.stdout)
        self.assertGreaterEqual(report['passed'], 25)
        self.assertFalse(report['hardware_actions'])


class ControlRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        controller_fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp = controller_fixtures.ControllerTests.setUp

    def test_all_new_commands_are_consumed_once_without_ai_tts_or_legacy_keys(self):
        commands = ('cuộn xuống','cuộn lên','quay lại','trang tiếp theo','mở tab mới','đóng tab này',
                    'tải lại trang','toàn màn hình','thoát toàn màn hình','tìm trên trang từ khóa giá vàng',
                    'tăng âm lượng','giảm âm lượng','tắt tiếng','bật tiếng','chuyển cửa sổ',
                    'thu nhỏ cửa sổ','hiện màn hình Desktop','tạm dừng phim','phát tiếp',
                    'tua tới 10 giây','tua lại 10 giây','toàn màn hình video')
        for command in commands:
            self.control.reset_mock()
            with self.subTest(command=command), patch.object(self.app.INFO_ENGINE,'classify') as classify, patch.object(self.app,'handle_web_command') as web, patch.object(self.app,'kill_process_by_name') as kill:
                self.assertTrue(self.app.execute_smart_tv_command(self.app.extract_command('Meo meo ' + command)))
                self.control.assert_called_once_with(parse_control_command(command))
                classify.assert_not_called(); web.assert_not_called(); kill.assert_not_called()
                self.speak.assert_not_called(); self.browser.assert_not_called(); self.send_key.assert_not_called()
                self.request_information.assert_not_called()

    def test_unsafe_or_unknown_window_does_not_fall_back_to_ai_or_close(self):
        self.control.return_value = ControlResult(False, 'Select a browser.')
        with patch.object(self.app,'kill_process_by_name') as kill:
            self.app.execute_smart_tv_command('đóng tab này')
        kill.assert_not_called(); self.hotkey.assert_not_called(); self.speak.assert_not_called()
        self.request_information.assert_not_called()

    def test_news_gold_weather_app_and_web_queries_do_not_enter_control_module(self):
        for command in ('đọc tin tức hôm nay','giá vàng hôm nay','hôm nay bao nhiêu độ','mở Netflix','mở Báo Mới','tìm Google toàn màn hình'):
            self.app.execute_smart_tv_command(command)
        self.control.assert_not_called()

    def test_controls_still_require_wake_word_during_information_followup(self):
        for command in ('cuộn xuống','mở tab mới','tạm dừng phim','chuyển cửa sổ','tắt tiếng'):
            self.assertFalse(self.app.is_information_followup(command))

    def test_find_text_cannot_execute_a_system_command(self):
        with patch.object(self.app.subprocess,'run') as run, patch.object(self.app,'handle_system_commands') as system:
            self.app.execute_smart_tv_command('tìm trên trang từ khóa shutdown /s')
        self.control.assert_called_once_with(ControlIntent('find','shutdown /s'))
        system.assert_not_called(); run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
