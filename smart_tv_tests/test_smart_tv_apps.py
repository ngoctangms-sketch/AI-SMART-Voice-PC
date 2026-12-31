"""AppID trong file này chỉ là fixture mock; không dùng để mở ứng dụng thật."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from smart_tv_apps import (AppLookupError, LaunchResult, OpenIntent, SERVICES,
                           WindowsAppLauncher, app_news_query, app_question_topic,
                           parse_open_app)
import test_smart_tv_controller as controller_fixtures


class AppParserTests(unittest.TestCase):
    def test_all_requested_app_names_and_polite_variants(self):
        for phrase, key in (
            ('mở netflix', 'netflix'), ('bật vieon', 'vieon'), ('mở hbo go', 'hbo'),
            ('mở hbo max', 'hbo'), ('mở max', 'hbo'), ('mở youtube', 'youtube'),
            ('mở vtv go', 'vtvgo'), ('mở fpt play', 'fptplay'), ('mở tv360', 'tv360'),
            ('mở galaxy play', 'galaxyplay'), ('hãy mở ứng dụng Netflix nhé', 'netflix'),
            ('mở giúp anh VieON', 'vieon'), ('khởi chạy app HBO Max', 'hbo'),
            ('mở youtube để xem phim', 'youtube'), ('mở v t v go', 'vtvgo'),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse_open_app(phrase), OpenIntent(key))

    def test_questions_never_become_open_intents(self):
        for phrase in ('Netflix có phim gì hay?', 'Giới thiệu phim trên VieON',
                       'Đọc tin tức về Netflix', 'HBO GO là gì?', 'Tại sao YouTube lỗi?',
                       'mở netflix có phim gì hay', 'không mở Netflix',
                       'xem youtube có gì mới', 'mức tối đa max là gì'):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse_open_app(phrase))

    def test_browser_pc_and_tv_targets_are_distinct(self):
        self.assertEqual(parse_open_app('mở Netflix trên web').target, 'browser')
        self.assertEqual(parse_open_app('mở trang web VieON').target, 'browser')
        self.assertEqual(parse_open_app('mở Netflix trên PC').target, 'pc')
        self.assertEqual(parse_open_app('mở Netflix trên TV').target, 'tv')

    def test_app_questions_have_correct_information_topics(self):
        self.assertEqual(app_question_topic('Netflix có phim gì hay?'), 'search')
        self.assertEqual(app_question_topic('Giới thiệu phim trên VieON'), 'search')
        self.assertEqual(app_question_topic('Đọc tin tức về Netflix'), 'news')
        self.assertIsNone(app_question_topic('nghe nhạc trên youtube'))
        self.assertIsNone(app_question_topic('mở netflix'))

    def test_word_boundaries_do_not_match_dashboard_or_maximum(self):
        self.assertIsNone(parse_open_app('mở quality dashboard'))
        self.assertIsNone(app_question_topic('dashboard là gì'))
        self.assertIsNone(parse_open_app('mở maximum'))

    def test_app_news_query_keeps_requested_subject(self):
        self.assertEqual(app_news_query('đọc tin tức về Netflix'), 'tìm thông tin mới nhất về netflix')
        self.assertEqual(app_news_query('đọc tin tức Netflix'), 'tìm thông tin mới nhất về netflix')


class WindowsLauncherTests(unittest.TestCase):
    def setUp(self):
        self.launcher = WindowsAppLauncher()

    def test_uses_only_appid_reported_by_windows_and_caches_inventory(self):
        output = [
            {'Name': 'Netflix', 'AppID': 'TEST_ONLY.Netflix!App'},
            {'Name': 'Quality Dashboard', 'AppID': 'TEST_ONLY.NotHBO'},
            {'Name': 'Maximum', 'AppID': 'TEST_ONLY.NotMax'},
            {'Name': 'HBO GO', 'AppID': 'TEST_ONLY.Legacy'},
            {'Name': 'HBO Max', 'AppID': 'TEST_ONLY.Current!App'},
        ]
        response = subprocess.CompletedProcess([], 0, json.dumps(output), '')
        with patch('smart_tv_apps.subprocess.run', return_value=response) as run:
            apps = self.launcher.installed_apps()
            self.assertEqual(apps, self.launcher.installed_apps())
        self.assertEqual([a[0] for a in apps], ['netflix', 'hbo'])
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs['timeout'], 5)
        self.assertNotIn('shell', run.call_args.kwargs)

    def test_native_app_takes_priority_over_web_and_shortcut(self):
        with patch.object(self.launcher, 'installed_apps', return_value=[('netflix', 'Netflix', 'TEST_ONLY.Netflix!App')]), patch.object(self.launcher, 'desktop_shortcuts') as shortcuts, patch('smart_tv_apps.os.startfile') as start, patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix'), allow_web=True)
        start.assert_called_once_with('shell:AppsFolder\\TEST_ONLY.Netflix!App')
        browser.assert_not_called()
        shortcuts.assert_not_called()
        self.assertTrue(result.requested)
        self.assertFalse(result.confirmed)
        self.assertEqual(result.mode, 'installed')

    def test_existing_shortcut_is_used_before_website(self):
        with patch.object(self.launcher, 'installed_apps', return_value=[]), patch.object(self.launcher, 'desktop_shortcuts', return_value=[Path('TEST_ONLY/Netflix.lnk')]), patch('smart_tv_apps.os.startfile') as start, patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix'), allow_web=True)
        start.assert_called_once()
        browser.assert_not_called()
        self.assertEqual(result.mode, 'shortcut')

    def test_missing_app_uses_official_site_only_with_consent(self):
        with patch.object(self.launcher, 'installed_apps', return_value=[]), patch.object(self.launcher, 'desktop_shortcuts', return_value=[]), patch('smart_tv_apps.webbrowser.open', return_value=True) as browser:
            denied = self.launcher.launch(OpenIntent('vieon'), allow_web=False)
            browser.assert_not_called()
            allowed = self.launcher.launch(OpenIntent('vieon'), allow_web=True)
        self.assertEqual(denied.mode, 'not_installed')
        self.assertFalse(denied.requested)
        self.assertEqual(allowed.mode, 'website')
        browser.assert_called_once_with('https://vieon.vn/')

    def test_explicit_browser_request_skips_inventory(self):
        with patch.object(self.launcher, 'installed_apps') as installed, patch('smart_tv_apps.webbrowser.open', return_value=True) as browser:
            result = self.launcher.launch(OpenIntent('youtube', 'browser'), allow_web=False)
        installed.assert_not_called()
        browser.assert_called_once_with('https://www.youtube.com')
        self.assertEqual(result.mode, 'website')

    def test_tv_request_does_not_silently_open_pc_or_browser(self):
        with patch.object(self.launcher, 'installed_apps') as installed, patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix', 'tv'), allow_web=True)
        installed.assert_not_called()
        browser.assert_not_called()
        self.assertEqual(result.mode, 'unsupported')

    def test_native_launch_failure_does_not_open_a_second_target(self):
        with patch.object(self.launcher, 'installed_apps', return_value=[('netflix', 'Netflix', 'TEST_ONLY.Netflix!App')]), patch('smart_tv_apps.os.startfile', side_effect=OSError), patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix'), allow_web=True)
        self.assertFalse(result.requested)
        self.assertEqual(result.mode, 'failed')
        browser.assert_not_called()

    def test_ambiguous_native_apps_are_not_launched(self):
        entries = [('netflix', 'Netflix', 'TEST_ONLY.A!App'), ('netflix', 'Netflix', 'TEST_ONLY.B!App')]
        with patch.object(self.launcher, 'installed_apps', return_value=entries), patch('smart_tv_apps.os.startfile') as start, patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix'), allow_web=True)
        self.assertEqual(result.mode, 'ambiguous')
        start.assert_not_called()
        browser.assert_not_called()

    def test_duplicate_appid_is_not_ambiguous(self):
        entries = [('netflix', 'Netflix', 'TEST_ONLY.A!App')] * 2
        with patch.object(self.launcher, 'installed_apps', return_value=entries), patch('smart_tv_apps.os.startfile') as start:
            self.assertTrue(self.launcher.launch(OpenIntent('netflix'), allow_web=True).requested)
        start.assert_called_once()

    def test_discovery_error_does_not_mean_not_installed(self):
        with patch.object(self.launcher, 'installed_apps', side_effect=AppLookupError('Lỗi danh sách Windows')), patch.object(self.launcher, 'desktop_shortcuts', return_value=[]), patch('smart_tv_apps.webbrowser.open') as browser:
            result = self.launcher.launch(OpenIntent('netflix'), allow_web=True)
        self.assertEqual(result.mode, 'unavailable')
        browser.assert_not_called()

    def test_discovery_timeout_or_bad_json_is_bounded_and_not_cached(self):
        for response in (subprocess.TimeoutExpired('powershell', 5), subprocess.CompletedProcess([], 0, 'not json', ''), subprocess.CompletedProcess([], 0, '{}', '')):
            with self.subTest(response=type(response).__name__), patch('smart_tv_apps.subprocess.run', side_effect=response if isinstance(response, Exception) else None, return_value=response):
                with self.assertRaises(AppLookupError):
                    self.launcher.installed_apps()
            self.assertIsNone(self.launcher.cached_apps)

    def test_bad_or_unrelated_appids_are_not_used(self):
        output = [{'Name': 'Netflix', 'AppID': 'bad\nidentifier'}, {'Name': 'Unknown App', 'AppID': 'TEST_ONLY.Unknown!App'}]
        with patch('smart_tv_apps.subprocess.run', return_value=subprocess.CompletedProcess([], 0, json.dumps(output), '')):
            self.assertEqual(self.launcher.installed_apps(), [])

    def test_browser_failure_is_reported_without_success_claim(self):
        with patch('smart_tv_apps.webbrowser.open', return_value=False):
            result = self.launcher.launch(OpenIntent('vtvgo', 'browser'))
        self.assertFalse(result.requested)
        self.assertFalse(result.confirmed)

    def test_desktop_discovery_requires_exact_app_name_and_ignores_url_files(self):
        with tempfile.TemporaryDirectory() as directory:
            desktop = Path(directory) / 'Desktop'
            desktop.mkdir()
            for name in ('Netflix.lnk', 'Netflix downloader.exe', 'Netflix.url', 'Quality Dashboard.lnk'):
                (desktop / name).write_text('', encoding='utf-8')
            with patch.dict(os.environ, {'USERPROFILE': directory, 'PUBLIC': directory}), patch('winreg.OpenKey', side_effect=OSError):
                matches = self.launcher.desktop_shortcuts('netflix')
        self.assertEqual([p.name for p in matches], ['Netflix.lnk'])


class AppRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        controller_fixtures.ControllerTests.setUpClass.__func__(cls)

    setUp = controller_fixtures.ControllerTests.setUp

    def test_wake_word_open_commands_only_launch_once_without_ai_or_tts(self):
        cases = [('Netflix', 'netflix'), ('VieON', 'vieon'), ('HBO Go', 'hbo'),
                 ('YouTube', 'youtube'), ('VTV Go', 'vtvgo'), ('FPT Play', 'fptplay'),
                 ('TV360', 'tv360'), ('Galaxy Play', 'galaxyplay')]
        for name, key in cases:
            with self.subTest(name=name), patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã gửi yêu cầu mở.')) as launch, patch.object(self.app.INFO_ENGINE, 'classify') as classify, patch.object(self.app, 'search_and_speak_answer') as search:
                cmd = self.app.extract_command('Meo meo mở ' + name)
                self.assertTrue(self.app.execute_smart_tv_command(cmd))
                launch.assert_called_once_with(OpenIntent(key), allow_web=True)
                classify.assert_not_called()
                search.assert_not_called()
                self.request_information.assert_not_called()
                self.play_first_youtube_video.assert_not_called()
                self.browser.assert_not_called()
                self.speak.assert_not_called()

    def test_questions_about_films_never_launch_or_play_youtube(self):
        for query, topic in (('Netflix có phim gì hay?', 'search'), ('Giới thiệu phim trên VieON', 'search'), ('Đọc tin tức về Netflix', 'news')):
            self.request_information.reset_mock()
            with self.subTest(query=query), patch.object(self.app.APP_LAUNCHER, 'launch') as launch:
                self.app.execute_smart_tv_command(query)
                self.request_information.assert_called_once_with(self.app.normalize(query), topic)
                launch.assert_not_called()
                self.play_first_youtube_video.assert_not_called()
                self.browser.assert_not_called()

    def test_web_fallback_open_also_has_no_tts_or_ai(self):
        self.app.execute_smart_tv_command('mở netflix')
        self.browser.assert_called_once_with(SERVICES['netflix'].url)
        self.speak.assert_not_called()
        self.request_information.assert_not_called()

    def test_pending_voice_is_cancelled_before_launch(self):
        events = []
        with patch.object(self.app, 'invalidate_pending_answer', side_effect=lambda: events.append('cancel')), patch.object(self.app.APP_LAUNCHER, 'launch', side_effect=lambda *a, **k: (events.append('launch') or LaunchResult(True, 'installed', 'Đã gửi yêu cầu mở.'))):
            self.app.execute_smart_tv_command('mở netflix')
        self.assertEqual(events, ['cancel', 'launch'])
        self.speak.assert_not_called()

    def test_lookup_failure_only_speaks_short_error_without_ai(self):
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(False, 'not_installed', 'Chưa cài Netflix.')):
            self.app.execute_smart_tv_command('mở Netflix')
        self.speak.assert_called_once_with('Chưa cài Netflix.')
        self.request_information.assert_not_called()
        self.browser.assert_not_called()

    def test_learned_alias_uses_same_launcher(self):
        self.app.SMART_MEMORY['aliases']['xem phim của anh'] = 'mở Netflix'
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã gửi yêu cầu mở.')) as launch:
            self.app.execute_smart_tv_command('xem phim của anh')
        launch.assert_called_once_with(OpenIntent('netflix'), allow_web=True)
        self.request_information.assert_not_called()

    def test_learned_alias_cannot_turn_information_question_into_open_command(self):
        self.app.SMART_MEMORY['aliases']['netflix'] = 'mở Netflix'
        self.app.SMART_MEMORY['custom_web']['netflix'] = 'https://example.org'
        with patch.object(self.app.APP_LAUNCHER, 'launch') as launch:
            self.app.execute_smart_tv_command('Netflix có phim gì hay?')
        launch.assert_not_called()
        self.request_information.assert_called_once_with('netflix có phim gì hay', 'search')
        self.browser.assert_not_called()

    def test_learned_information_alias_is_not_sent_to_youtube(self):
        self.app.SMART_MEMORY['aliases']['hỏi phim'] = 'Giới thiệu phim trên VieON'
        self.app.execute_smart_tv_command('hỏi phim')
        self.request_information.assert_called_once_with('giới thiệu phim trên vieon', 'search')
        self.play_first_youtube_video.assert_not_called()

    def test_explicit_open_command_has_priority_over_learned_alias(self):
        self.app.SMART_MEMORY['aliases']['netflix'] = 'đọc tin tức hôm nay'
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã gửi lệnh.')) as launch:
            self.app.execute_smart_tv_command('mở Netflix')
        launch.assert_called_once_with(OpenIntent('netflix'), allow_web=True)
        self.request_information.assert_not_called()
        self.speak.assert_not_called()

    def test_open_with_viewing_purpose_is_still_an_open_command(self):
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã gửi lệnh.')) as launch:
            self.app.execute_smart_tv_command('mở Netflix để xem phim gì hay')
        launch.assert_called_once_with(OpenIntent('netflix'), allow_web=True)
        self.request_information.assert_not_called()
        self.speak.assert_not_called()

    def test_custom_web_keeps_priority_for_unrelated_legacy_command(self):
        self.app.SMART_MEMORY['aliases']['trang của anh'] = 'mở Netflix'
        self.app.SMART_MEMORY['custom_web']['trang của anh'] = 'https://example.org/my-page'
        with patch.object(self.app.APP_LAUNCHER, 'launch') as launch:
            self.app.execute_smart_tv_command('mở trang của anh')
        self.browser.assert_called_once_with('https://example.org/my-page')
        launch.assert_not_called()

    def test_unknown_open_app_does_not_fall_through_to_search(self):
        with patch.object(self.app, 'search_and_speak_answer') as search:
            self.app.execute_smart_tv_command('mở ứng dụng chưa biết')
        search.assert_not_called()
        self.request_information.assert_not_called()
        self.browser.assert_not_called()

    def test_string_true_does_not_grant_web_consent(self):
        with patch.dict(self.app.CONFIG, {'app_web_fallback_enabled': 'true'}), patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(False, 'not_installed', 'Chưa cài.')) as launch:
            self.app.execute_smart_tv_command('mở netflix')
        launch.assert_called_once_with(OpenIntent('netflix'), allow_web=False)

    def test_app_news_worker_queries_the_subject_instead_of_general_headlines(self):
        app = self.app
        class StopWorker(Exception):
            pass
        queue = unittest.mock.Mock()
        queue.get.side_effect = [(app._info_sequence, 'đọc tin tức về netflix', 'news'), StopWorker()]
        with patch.object(app, '_info_queue', queue), patch.object(app.INFO_ENGINE, 'answer', return_value='Tin mới về Netflix.') as answer:
            with self.assertRaises(StopWorker):
                app._information_worker()
        answer.assert_called_once_with('tìm thông tin mới nhất về netflix', 'search')


if __name__ == '__main__':
    unittest.main()
