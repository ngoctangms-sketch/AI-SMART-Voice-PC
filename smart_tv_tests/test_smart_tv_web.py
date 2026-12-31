"""Kiểm thử mở web không mở trình duyệt, microphone hoặc shell thật."""
import logging
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import Mock, patch

import smart_tv_web as web
import test_smart_tv_controller as controller_fixtures
from smart_tv_apps import LaunchResult, OpenIntent


class WebParserTests(unittest.TestCase):
    def test_all_verified_sites_and_spoken_variants(self):
        cases = {
            'mở Báo Mới': 'https://baomoi.com', 'Vào Báo Mới': 'https://baomoi.com',
            'Truy cập Báo Mới': 'https://baomoi.com', 'Mở trang Báo Mới': 'https://baomoi.com',
            'Cho anh xem Báo Mới': 'https://baomoi.com', 'Tìm trang web Báo Mới': 'https://baomoi.com',
            'mo bao moi nhe': 'https://baomoi.com', 'mở báo 24h': 'https://www.24h.com.vn',
            'mở 24h.net': 'https://www.24h.com.vn', 'Bật báo 24 giờ': 'https://www.24h.com.vn',
            'mở 24h chấm com chấm vn': 'https://www.24h.com.vn',
            'vào trang web VnExpress': 'https://vnexpress.net', 'hãy mở VN Express nhé': 'https://vnexpress.net',
            'mở Tuổi Trẻ': 'https://tuoitre.vn', 'mở Dân Trí': 'https://dantri.com.vn',
            'mở Thanh Niên': 'https://thanhnien.vn', 'mở VietnamNet': 'https://vietnamnet.vn',
            'mở Google': 'https://www.google.com', 'mở YouTube': 'https://www.youtube.com',
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                result = web.parse_web_command(command)
                self.assertEqual(result.url, expected)
                self.assertTrue(result.explicit)

    def test_google_search_is_explicit_even_with_information_keywords(self):
        for command, expected in (
            ('tìm Google giá vàng hôm nay', 'giá vàng hôm nay'),
            ('tìm kiếm trên Google cách trồng rau', 'cách trồng rau'),
            ('tìm website báo công nghệ', 'báo công nghệ'),
            ('mở website không có trong danh sách', 'không có trong danh sách'),
            ('mở một trang báo điện tử', 'một trang báo điện tử'),
            ('tìm Google Netflix có phim gì hay', 'Netflix có phim gì hay'),
        ):
            with self.subTest(command=command):
                result = web.parse_web_command(command)
                self.assertEqual(result.mode, 'google')
                self.assertEqual(parse_qs(urlsplit(result.url).query)['q'], [expected])
                self.assertTrue(result.explicit)

    def test_unknown_plain_open_is_deferred_to_preserve_desktop_apps(self):
        result = web.parse_web_command('mở diễn đàn làm vườn')
        self.assertFalse(result.explicit)
        self.assertEqual(result.query, 'diễn đàn làm vườn')

    def test_ordinary_information_news_and_media_are_not_web_commands(self):
        for command in ('đọc tin tức hôm nay', 'đọc tin mới trên Báo Mới', 'giá vàng hôm nay',
                        'hôm nay bao nhiêu độ', 'Netflix có phim gì hay', 'nghe nhạc trịnh',
                        'tìm thông tin mới nhất về năng lượng', 'mở ứng dụng chưa biết'):
            with self.subTest(command=command):
                self.assertIsNone(web.parse_web_command(command))

    def test_https_domain_spoken_domain_and_path_case(self):
        for command, expected in (
            ('mở example.org', 'https://example.org'),
            ('mở example chấm org', 'https://example.org'),
            ('mở https://EXAMPLE.org/SomePage?ID=ABC#Intro', 'https://example.org/SomePage?ID=ABC#Intro'),
            ('mở münich.de', 'https://xn--mnich-kva.de'),
            ('mở http://example.org', 'https://example.org'),
        ):
            with self.subTest(command=command):
                self.assertEqual(web.parse_web_command(command).url, expected)

    def test_query_is_encoded_once_and_keeps_special_characters(self):
        query = 'cách trồng rau & phân bón + "tốt" #2026 / thử'
        intent = web.parse_web_command('tìm Google ' + query)
        self.assertEqual(parse_qs(urlsplit(intent.url).query), {'q': [query]})
        with patch.object(web.webbrowser, 'open', return_value=True) as browser:
            self.assertTrue(web.launch_web(intent))
        self.assertEqual(parse_qs(urlsplit(browser.call_args.args[0]).query), {'q': [query]})

    def test_24h_alias_does_not_rewrite_other_domains(self):
        self.assertEqual(web.parse_web_command('mở 24h.net.evil.example').url, 'https://24h.net.evil.example')

    def test_empty_search_is_consumed_without_launch(self):
        result = web.parse_web_command('tìm Google')
        self.assertEqual(result.mode, 'invalid')
        self.assertIsNone(result.url)

    def test_search_length_has_a_limit(self):
        intent = web.parse_web_command('tìm Google ' + 'a' * 2000)
        self.assertEqual(len(parse_qs(urlsplit(intent.url).query)['q'][0]), 500)

    def test_long_vietnamese_query_fits_valid_url_limit(self):
        intent = web.parse_web_command('tìm Google ' + 'Độ ẩm ' * 300)
        self.assertLessEqual(len(intent.url), 2048)
        self.assertEqual(web.safe_url(intent.url), intent.url)

    def test_specific_news_publisher_is_recognized(self):
        self.assertEqual(web.requested_news_site('đọc tin mới trên Báo Mới'), 'baomoi')
        self.assertEqual(web.requested_news_site('đọc tin tức từ VnExpress'), 'vnexpress')
        self.assertIsNone(web.requested_news_site('đọc tin tức hôm nay'))


class WebSafetyTests(unittest.TestCase):
    def test_only_valid_public_domain_syntax_and_https(self):
        for value in ('javascript:alert(1)', 'file:///C:/Windows/notepad.exe', 'data:text/html,test',
                      'ms-settings:display', 'shell:AppsFolder', 'ftp://example.org',
                      'https://user:password@example.org', '//example.org', 'localhost',
                      '127.0.0.1', 'https://[::1]', 'example..org', '-example.org',
                      'example.org:bad', 'https://example.org:8080', 'https://example.org\\evil',
                      'https://example.org\n', 'https://example.org/%66ile.exe',
                      'https://example.org/report.pdf', 'https://example.org/?download=1', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                web.safe_url(value)

    def test_unsafe_open_is_logged_not_spoken_or_executed(self):
        with patch.object(web.webbrowser, 'open') as browser, self.assertLogs(level=logging.WARNING):
            intent = web.parse_web_command('mở javascript:alert(1)')
            self.assertFalse(web.launch_web(intent))
        browser.assert_not_called()

    def test_browser_false_and_errors_are_reported_without_retry(self):
        for outcome in (False, OSError('offline'), web.webbrowser.Error('no browser')):
            kwargs = {'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome}
            with self.subTest(outcome=outcome), patch.object(web.webbrowser, 'open', **kwargs) as browser, self.assertLogs(level=logging.WARNING):
                self.assertFalse(web.launch_web(web.WebIntent('https://baomoi.com', 'website')))
                browser.assert_called_once()

    def test_even_constructed_intent_is_validated_before_launch(self):
        with patch.object(web.webbrowser, 'open') as browser, self.assertLogs(level=logging.WARNING):
            self.assertFalse(web.launch_web(web.WebIntent('shell:AppsFolder', 'website')))
        browser.assert_not_called()


class WebRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        controller_fixtures.ControllerTests.setUpClass.__func__(cls)

    setUp = controller_fixtures.ControllerTests.setUp

    def test_requested_voice_commands_open_exact_urls_without_tts_or_ai(self):
        for command, expected in (
            ('Meo meo mở Báo Mới', 'https://baomoi.com'),
            ('Meo meo mở 24h.net', 'https://www.24h.com.vn'),
            ('Meo meo mở VnExpress', 'https://vnexpress.net'),
            ('Meo meo vào trang web VnExpress', 'https://vnexpress.net'),
            ('Meo meo mở example.org', 'https://example.org'),
        ):
            self.browser.reset_mock()
            with self.subTest(command=command), patch.object(self.app.APP_LAUNCHER, 'launch') as apps, patch.object(self.app.INFO_ENGINE, 'answer') as answer, patch.object(self.app, 'search_and_speak_answer') as search:
                self.assertTrue(self.app.execute_smart_tv_command(self.app.extract_command(command)))
                self.browser.assert_called_once_with(expected)
                self.speak.assert_not_called()
                self.request_information.assert_not_called()
                self.play_first_youtube_video.assert_not_called()
                apps.assert_not_called()
                answer.assert_not_called()
                search.assert_not_called()

    def test_unknown_website_and_google_queries_never_reach_ai_or_media(self):
        for command, query in (
            ('mở website không có trong danh sách', 'không có trong danh sách'),
            ('mở một trang báo điện tử', 'một trang báo điện tử'),
            ('mở diễnđànphimhay', 'diễnđànphimhay'),
            ('tìm Google giá vàng hôm nay', 'giá vàng hôm nay'),
            ('tìm website báo công nghệ', 'báo công nghệ'),
        ):
            self.browser.reset_mock()
            with self.subTest(command=command), patch.object(self.app, 'search_and_speak_answer') as search:
                self.app.execute_smart_tv_command(command)
                self.browser.assert_called_once()
                self.assertEqual(parse_qs(urlsplit(self.browser.call_args.args[0]).query)['q'], [query])
                self.speak.assert_not_called()
                self.request_information.assert_not_called()
                self.play_first_youtube_video.assert_not_called()
                search.assert_not_called()

    def test_search_text_is_never_executed_as_a_windows_command(self):
        for query in ('shutdown /s /t 0', 'khởi động lại ai', 'mở cài đặt máy', 'sleep', 'dọn thùng rác'):
            with self.subTest(query=query), patch.object(self.app, 'handle_system_commands') as system, patch.object(self.app, 'restart_ai_process') as restart, patch.object(self.app.subprocess, 'run') as run:
                self.app.execute_smart_tv_command('tìm Google ' + query)
                system.assert_not_called()
                restart.assert_not_called()
                run.assert_not_called()
                self.speak.assert_not_called()

    def test_unknown_web_name_cannot_trigger_substring_system_or_learning_commands(self):
        for command in ('mở diễn đàn shutdown', 'mở diễn đàn khởi động lại ai',
                        'mở diễn đàn sleep', 'mở diễn đàn ghi nhớ abc là def',
                        'mở diễn đàn tạm dừng', 'mở diễn đàn code'):
            with self.subTest(command=command), patch.object(self.app, 'handle_system_commands') as system, patch.object(self.app, 'restart_ai_process') as restart, patch.object(self.app, 'save_memory') as save:
                self.app.execute_smart_tv_command(command)
                system.assert_not_called()
                restart.assert_not_called()
                save.assert_not_called()
                self.speak.assert_not_called()
                self.send_key.assert_not_called()

    def test_windows_settings_still_uses_the_existing_system_command(self):
        for command in ('mở cài đặt', 'mở cài đặt máy tính'):
            with patch.object(self.app.subprocess, 'run') as run:
                self.app.execute_smart_tv_command(command)
            run.assert_called_once_with('start ms-settings:', shell=True)
        self.browser.assert_not_called()

    def test_legacy_maps_opening_keeps_the_existing_map_handler(self):
        with patch.object(self.app, 'handle_google_maps', return_value=True) as maps:
            self.app.execute_smart_tv_command('mở bản đồ hà nội')
        maps.assert_called_once_with('mở bản đồ hà nội')
        self.browser.assert_not_called()

    def test_news_reads_without_opening_browser(self):
        for command in ('đọc tin tức hôm nay', 'đọc tin mới trên Báo Mới'):
            self.request_information.reset_mock()
            self.app.execute_smart_tv_command(command)
            self.request_information.assert_called_once_with(self.app.normalize(command), 'news')
            self.browser.assert_not_called()

    def test_netflix_still_uses_installed_app_launcher(self):
        with patch.object(self.app.APP_LAUNCHER, 'launch', return_value=LaunchResult(True, 'installed', 'Đã mở.')) as launch:
            self.app.execute_smart_tv_command('mở Netflix')
        launch.assert_called_once_with(OpenIntent('netflix'), allow_web=True)
        self.browser.assert_not_called()
        self.speak.assert_not_called()

    def test_desktop_application_and_media_commands_keep_old_routes(self):
        from smart_tv_app_discovery import Outcome
        from smart_tv_app_registry import AppRequest
        with patch.object(self.app.APPLICATION_ENGINE,'execute',return_value=Outcome('LAUNCH_REQUESTED','Đã gửi yêu cầu mở Chrome.')) as desktop:
            self.app.execute_smart_tv_command('mở chrome')
        desktop.assert_called_once_with(AppRequest('launch','chrome',alias='chrome'),None)
        self.browser.assert_not_called()
        self.app.execute_smart_tv_command('mở nhạc trịnh')
        self.play_first_youtube_video.assert_called_once_with('nhạc trịnh')

    def test_alias_to_website_uses_web_launcher(self):
        self.app.SMART_MEMORY['aliases']['trang tin của anh'] = 'mở VnExpress'
        self.app.execute_smart_tv_command('trang tin của anh')
        self.browser.assert_called_once_with('https://vnexpress.net')
        self.speak.assert_not_called()

    def test_known_site_is_not_hijacked_by_old_alias_or_custom_web(self):
        self.app.SMART_MEMORY['aliases']['báo mới'] = 'đọc tin tức hôm nay'
        self.app.SMART_MEMORY['custom_web']['báo mới'] = 'https://example.org'
        self.app.execute_smart_tv_command('mở Báo Mới')
        self.browser.assert_called_once_with('https://baomoi.com')
        self.request_information.assert_not_called()

    def test_custom_web_is_validated_and_does_not_speak(self):
        self.app.SMART_MEMORY['custom_web']['trang của anh'] = 'https://example.org'
        self.app.execute_smart_tv_command('mở trang của anh')
        self.browser.assert_called_once_with('https://example.org')
        self.speak.assert_not_called()

    def test_unsafe_custom_web_never_runs_and_has_no_tts(self):
        self.app.SMART_MEMORY['custom_web']['trang của anh'] = 'file:///C:/Windows/notepad.exe'
        with self.assertLogs(level=logging.WARNING):
            self.app.execute_smart_tv_command('mở trang của anh')
        self.browser.assert_not_called()
        self.speak.assert_not_called()

    def test_browser_failure_does_not_fall_through_to_ai_or_tts(self):
        self.browser.return_value = False
        with self.assertLogs(level=logging.WARNING):
            self.assertTrue(self.app.execute_smart_tv_command('mở Báo Mới'))
        self.browser.assert_called_once()
        self.speak.assert_not_called()
        self.request_information.assert_not_called()

    def test_pending_voice_is_cancelled_before_browser_launch(self):
        events = []
        self.invalidate_pending_answer.side_effect = lambda: events.append('cancel')
        self.browser.side_effect = lambda url: events.append('browser') or True
        self.app.execute_smart_tv_command('mở Báo Mới')
        self.assertEqual(events, ['cancel', 'browser'])

    def test_open_commands_require_wake_word_even_during_followup(self):
        for command in ('tìm Google giá vàng hôm nay', 'tìm website báo công nghệ', 'mở Báo Mới', 'mở Netflix'):
            with self.subTest(command=command):
                self.assertFalse(self.app.is_information_followup(command))
        with patch.object(self.app.INFO_ENGINE, 'classify', return_value='weather'):
            self.assertTrue(self.app.is_information_followup('còn ngày mai'))

    def test_original_url_path_case_is_not_lost_by_routing(self):
        self.app.execute_smart_tv_command('mở https://example.org/CaseSensitive?Token=ABC')
        self.browser.assert_called_once_with('https://example.org/CaseSensitive?Token=ABC')

    def test_unconfigured_news_publisher_is_reported_without_inventing_a_feed(self):
        app = self.app
        class StopWorker(Exception):
            pass
        queue = Mock()
        queue.get.side_effect = [(app._info_sequence, 'đọc tin mới trên Báo Mới', 'news'), StopWorker()]
        with patch.object(app, '_info_queue', queue), patch.object(app.INFO_ENGINE, 'answer') as answer:
            with self.assertRaises(StopWorker):
                app._information_worker()
        answer.assert_not_called()
        self.assertIn('Chưa cấu hình nguồn RSS hợp lệ từ Báo Mới', self.speak.call_args.args[0])
        self.browser.assert_not_called()

    def test_supported_specific_news_source_is_scoped_to_requested_feed(self):
        app = self.app
        class StopWorker(Exception):
            pass
        queue = Mock()
        queue.get.side_effect = [(app._info_sequence, 'đọc tin tức từ VnExpress', 'news'), StopWorker()]
        with patch.object(app, '_info_queue', queue), patch.object(app, 'InfoEngine') as engine:
            engine.return_value.answer.return_value = 'Tin từ VnExpress.'
            with self.assertRaises(StopWorker):
                app._information_worker()
        self.assertEqual(engine.call_args.args[0]['news_sources'], ['vnexpress'])
        engine.return_value.answer.assert_called_once_with('đọc tin tức từ VnExpress', 'news')
        self.speak.assert_called_once_with('Tin từ VnExpress.')
        self.browser.assert_not_called()


if __name__ == '__main__':
    unittest.main()
