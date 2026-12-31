"""Kiểm tra import/cú pháp và hành vi điều phối; không gửi phím, chạy TV hoặc mở mic thật."""
import ast
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
if not (ROOT / 'smart_voice_tv.py').is_file():
    ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('smart_voice_tv_upgrade', ROOT / 'smart_voice_tv.py')
        cls.app = importlib.util.module_from_spec(spec)
        with patch('threading.Thread.start') as start:
            spec.loader.exec_module(cls.app)
            if start.called:
                raise AssertionError('Import started a worker')

    def setUp(self):
        app = self.app
        from smart_tv_controls import ControlResult
        patcher = patch.object(app.CONTROL_EXECUTOR, 'execute', return_value=ControlResult(True, 'Mocked safe control.'))
        self.control = patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('speak', 'send_key', 'hotkey', 'request_information', 'play_first_youtube_video',
                     'close_youtube_tab_safely', 'invalidate_pending_answer'):
            patcher = patch.object(app, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        patcher = patch.object(app.webbrowser, 'open')
        self.browser = patcher.start()
        self.addCleanup(patcher.stop)
        # New discovery backend is a Windows boundary just like the old app launcher.
        app.APPLICATION_ENGINE.invalidate();app.APPLICATION_ENGINE.recent.clear();app.APPLICATION_ENGINE.events.clear()
        app.APPLICATION_ENGINE.pending_launches.clear()
        patcher=patch.object(app.APPLICATION_ENGINE.backend,'discover',return_value={'complete':True,'candidates':[],'approved_roots':[]})
        patcher.start();self.addCleanup(patcher.stop)
        # Dữ liệu cài đặt được mock; kiểm thử không chạy PowerShell hoặc mở app thật.
        for name in ('installed_apps', 'desktop_shortcuts'):
            patcher = patch.object(app.APP_LAUNCHER, name, return_value=[])
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(app, 'open_app_on_desktop', return_value=(False, ''))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(app, 'SMART_MEMORY', {'custom_web': {}, 'aliases': {}, 'custom_apps': {}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_update_commands_are_disabled_without_restart_or_actions(self):
        for phrase in ('meo meo update code', 'mèo mèo cập nhật code',
                       'meo meo cập nhật ai', 'meo meo load lại code',
                       'meo meo hãy cập nhật code mới', 'meo meo update code nhé'):
            with self.subTest(phrase=phrase), patch.object(self.app, 'restart_ai_process') as restart, patch.object(self.app.subprocess, 'Popen') as popen, patch.object(self.app.os, '_exit') as exit_process:
                self.assertTrue(self.app.execute_smart_tv_command(self.app.extract_command(phrase)))
                self.speak.assert_called_with("Lệnh cập nhật mã bằng giọng nói đã được tắt. Anh hãy quản lý mã trong VS Code.")
                restart.assert_not_called()
                popen.assert_not_called()
                exit_process.assert_not_called()
                self.browser.assert_not_called()
                self.request_information.assert_not_called()
                self.send_key.assert_not_called()

    def test_explicit_restart_commands_are_preserved(self):
        for phrase in ('khởi động lại ai', 'khởi động lại trợ lý', 'khởi động lại meo meo', 'restart ai', 'reset ai'):
            with self.subTest(phrase=phrase), patch.object(self.app, 'restart_ai_process') as restart:
                self.assertFalse(self.app.execute_smart_tv_command(phrase))
                restart.assert_called_once()

    def test_volume_media(self):
        from smart_tv_controls import ControlIntent
        for q, action in (('tăng âm lượng', 'volume_up'), ('giảm âm lượng', 'volume_down'),
                          ('tạm dừng', 'video_pause'), ('tắt tiếng', 'mute')):
            self.app.execute_smart_tv_command(q)
            self.control.assert_called_with(ControlIntent(action))
        self.send_key.assert_not_called()
        self.speak.assert_not_called()

    def test_youtube_and_vtv_preserved(self):
        self.app.execute_smart_tv_command('mở youtube')
        self.browser.assert_called_with('https://www.youtube.com')
        self.app.execute_smart_tv_command('nghe nhạc trịnh')
        self.play_first_youtube_video.assert_called_with('nhạc trịnh')
        self.app.execute_smart_tv_command('mở vtv1')
        self.browser.assert_called_with(self.app.CHANNELS_AND_SITES['vtv1'])

    def test_news_does_not_open_browser(self):
        self.app.execute_smart_tv_command('đọc tin tức nổi bật hôm nay')
        self.request_information.assert_called_with('đọc tin tức nổi bật hôm nay', 'news')
        self.browser.assert_not_called()

    def test_vtv_go_opens_without_search_api(self):
        phrases = ('mở vtv go', 'bật vtvgo', 'xem vtv gô', 'vtv go',
                   'mở ứng dụng vtv go', 'hãy mở v t v go nhé',
                   'mở vê tê vê gô', 'mở vtv go trên chrome')
        with patch.object(self.app, 'search_and_speak_answer') as search:
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.browser.reset_mock()
                    self.assertTrue(self.app.execute_smart_tv_command(phrase))
                    self.browser.assert_called_once_with('https://vtvgo.vn')
                    self.speak.assert_not_called()
            search.assert_not_called()
        self.request_information.assert_not_called()

    def test_vtv_channels_use_existing_links_or_homepage(self):
        with patch.object(self.app, 'search_and_speak_answer') as search:
            for phrase, expected in (
                ('mở vtv1', self.app.CHANNELS_AND_SITES['vtv1']),
                ('mở kênh vtv 3', self.app.CHANNELS_AND_SITES['vtv3']),
                ('xem vtv go kênh 1', self.app.CHANNELS_AND_SITES['vtv1']),
                ('mở vtv6', 'https://vtvgo.vn'),
            ):
                with self.subTest(phrase=phrase):
                    self.browser.reset_mock()
                    self.assertTrue(self.app.execute_smart_tv_command(phrase))
                    self.browser.assert_called_once_with(expected)
            search.assert_not_called()
        self.request_information.assert_not_called()

    def test_vtv_information_query_still_goes_to_ai(self):
        phrase = 'tìm thông tin mới nhất về vtv go'
        self.app.execute_smart_tv_command(phrase)
        self.request_information.assert_called_once_with(phrase, 'search')
        self.browser.assert_not_called()

    def test_vtv_custom_mappings_and_desktop_app_keep_priority(self):
        self.app.SMART_MEMORY['custom_web']['vtv go'] = 'https://example.org/my-tv'
        self.app.execute_smart_tv_command('mở vtv go')
        # Lệnh dịch vụ đã biết dùng bộ mở riêng, không bị alias URL chiếm lệnh.
        self.browser.assert_called_with('https://vtvgo.vn')
        self.assertEqual(self.app.SMART_MEMORY['custom_web']['vtv go'], 'https://example.org/my-tv')
        self.app.SMART_MEMORY['custom_web'].clear()
        self.app.SMART_MEMORY['aliases']['truyền hình'] = 'mở vtv go'
        self.app.execute_smart_tv_command('mở truyền hình')
        self.browser.assert_called_with('https://vtvgo.vn')
        self.browser.reset_mock()
        from smart_tv_apps import LaunchResult
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã gửi yêu cầu mở VTV Go.')):
            self.app.execute_smart_tv_command('mở vtv go')
        self.browser.assert_not_called()

    def test_weather_and_gold(self):
        for q, topic in (('giá vàng hôm nay bao nhiêu', 'gold'), ('hôm nay bao nhiêu độ', 'weather')):
            self.app.execute_smart_tv_command(q)
            self.request_information.assert_called_with(q, topic)
            self.browser.assert_not_called()

    def test_explicit_open_news_unchanged(self):
        self.app.execute_smart_tv_command('mở tin tức')
        self.browser.assert_called_with('https://vnexpress.net')

    def test_custom_web_and_alias_preserved(self):
        self.app.SMART_MEMORY['custom_web']['trang của anh'] = 'https://example.org'
        self.app.execute_smart_tv_command('mở trang của anh')
        self.browser.assert_called_with('https://example.org')
        self.app.SMART_MEMORY['aliases']['vặn lên'] = 'tăng âm lượng'
        self.app.execute_smart_tv_command('vặn lên')
        from smart_tv_controls import ControlIntent
        self.control.assert_called_with(ControlIntent('volume_up'))
        self.send_key.assert_not_called()

    def test_wake_word_variants_and_boundary(self):
        for q in ('này meo meo mở youtube', 'mèo mèo mở youtube', 'meomeo mở youtube'):
            self.assertEqual(self.app.extract_command(q), 'mở youtube')
        self.assertIsNone(self.app.extract_command('abcmeomeoxyz mở youtube'))

    def test_no_process_kill_in_single_instance_init(self):
        source = (ROOT / 'smart_voice_tv.py').read_text(encoding='utf-8')
        self.assertNotIn('Stop-Process -Force', source)
        self.assertNotIn('Start-Sleep -Seconds 12', source)

    def test_legacy_control_functions_retained(self):
        if not (ROOT / 'smart_voice_tv.original.py').is_file():
            self.skipTest('Baseline AST comparison ran before installation; baseline is in backup folder.')
        old = ast.parse((ROOT / 'smart_voice_tv.original.py').read_text(encoding='utf-8'))
        new = ast.parse((ROOT / 'smart_voice_tv.py').read_text(encoding='utf-8'))
        functions = lambda tree: {n.name: ast.dump(n, include_attributes=False) for n in tree.body if isinstance(n, ast.FunctionDef)}
        before, after = functions(old), functions(new)
        for name in ('send_key', 'hotkey', 'focus_window_by_keyword', 'kill_process_by_name',
                     'open_app_on_desktop', 'handle_google_maps', 'play_first_youtube_video',
                     'close_youtube_tab_safely', 'find_hikvision_mic'):
            self.assertEqual(before[name], after[name], name)

    def test_followup_cannot_activate_system_commands_without_wake_word(self):
        self.assertIsNone(self.app.INFO_ENGINE.classify('tắt máy tính'))
        self.assertIsNone(self.app.extract_command('tắt máy tính'))

    def test_cancel_shutdown_does_not_schedule_shutdown(self):
        with patch.object(self.app.subprocess, 'run') as run:
            self.app.execute_smart_tv_command('hủy tắt máy tính')
        run.assert_called_once_with(['shutdown.exe','/a'],shell=False,check=False,timeout=5)

    def test_audio_capture_has_pre_roll_and_stops_at_silence(self):
        import wave
        import numpy as np
        app = self.app
        app.DYNAMIC_THRESHOLD = 500
        silent, voiced = np.zeros(1600, dtype=np.int16), np.full(1600, 1000, dtype=np.int16)
        class Stream:
            def __init__(self, **kwargs):
                self.callback = kwargs['callback']
            def __enter__(self):
                for chunk in [silent, silent, voiced] + [silent] * 8:
                    self.callback(chunk, 1600, None, None)
                return self
            def __exit__(self, *args):
                pass
        clock = iter(i * .2 for i in range(100))
        with patch.object(app.sd, 'RawInputStream', Stream), patch.object(app.time, 'monotonic', side_effect=lambda: next(clock)):
            captured = app.listen_dynamically(0)
        with wave.open(captured) as wav:
            audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
            self.assertTrue(np.all(audio[:3200] == 0))
            self.assertIn(1000, audio)
            self.assertLess(len(audio), 20 * 1600)

    def test_outdated_information_request_is_discarded(self):
        app = self.app
        class StopWorker(Exception):
            pass
        fake_queue = unittest.mock.Mock()
        fake_queue.get.side_effect = [(app._info_sequence - 1, 'giá vàng', 'gold'), StopWorker()]
        with patch.object(app, '_info_queue', fake_queue), patch.object(app.INFO_ENGINE, 'answer') as answer:
            with self.assertRaises(StopWorker):
                app._information_worker()
        answer.assert_not_called()
        fake_queue.task_done.assert_called_once()


if __name__ == '__main__':
    for filename in ('smart_voice_tv.py', 'smart_tv_info.py', 'smart_tv_audio.py'):
        compile((ROOT / filename).read_text(encoding='utf-8'), filename, 'exec')
    unittest.main()
