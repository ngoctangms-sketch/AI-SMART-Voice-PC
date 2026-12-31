"""Kiểm thử nguồn miễn phí bằng dữ liệu giả; không gọi mạng hay phần cứng."""
import copy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from smart_tv_info import Http, InfoError, PNJ_URL, PHUQUY_URL, load_config, parse_pnj, parse_vang_today
import test_smart_tv_info as fixtures

NOW, GOLD, weather_data = fixtures.NOW, fixtures.GOLD, fixtures.weather_data

PNJ = '''<table><tr><th>Loại vàng</th><th>Giá mua (VNĐ/Chỉ)</th><th>Giá bán (VNĐ/Chỉ)</th><th>Cập nhật</th></tr>
<tr><td>Vàng miếng SJC</td><td>14.100.000</td><td>14.480.000</td><td>12/10/2026 14:15</td></tr>
<tr><td>Nhẫn Trơn PNJ 999.9</td><td>14.000.000</td><td>14.420.000</td><td>12/10/2026 14:15</td></tr></table>'''


def rss(items):
    rows = []
    for title, link, source in items:
        publisher = f'<source url="https://vnexpress.net">{source}</source>' if source else ''
        rows.append(f'<item><title>{title}</title><link>{link}</link><pubDate>Mon, 12 Oct 2026 07:00:00 GMT</pubDate>{publisher}</item>')
    return '<rss><channel>' + ''.join(rows) + '</channel></rss>'


class FreeTests(unittest.TestCase):
    setUp = fixtures.InfoTests.setUp

    def test_key_alone_never_uses_paid_endpoints(self):
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': 'test-only'}), patch.object(self.engine, '_brave_search') as paid, patch.object(self.engine, 'knowledge', return_value='Kiến thức miễn phí'):
            self.assertEqual(self.engine.answer('mưa là gì'), 'Kiến thức miễn phí')
            self.assertIn('Doanh nghiệp', self.engine.answer('đọc tin tức nổi bật hôm nay'))
        paid.assert_not_called()

    def test_paid_opt_in_failure_falls_back_free(self):
        self.engine.config['paid_search_enabled'] = True
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': 'test-only'}), patch.object(self.engine, '_brave_search', side_effect=InfoError('timeout')), patch.object(self.engine, 'knowledge', return_value='Nguồn miễn phí'):
            self.assertEqual(self.engine.answer('mưa là gì'), 'Nguồn miễn phí')

    def test_no_key_no_registration_prompt(self):
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': ''}), patch.object(self.engine, 'knowledge', side_effect=InfoError('Không kết nối Internet')):
            answer = self.engine.answer('giải thích một chủ đề chưa rõ')
        self.assertIn('chưa có tìm kiếm tổng quát', answer)
        self.assertNotIn('BRAVE_SEARCH_API_KEY', answer)

    def test_weather_retries_and_fallback_on_timeout(self):
        calls = []
        def fetch(url, *args):
            calls.append(url)
            if '/forecast?' in url:
                raise InfoError('timeout')
            return weather_data()
        with patch.object(self.http, 'json', side_effect=fetch):
            self.assertIn('29 phẩy 5', self.engine.answer('chiều nay có mưa không'))
        self.assertEqual(len(calls), 2)
        self.assertIn('/gfs?', calls[1])

    def test_weather_invalid_primary_uses_valid_fallback(self):
        invalid = weather_data()
        invalid['current']['time'] = '2026-10-11T14:30'
        with patch.object(self.http, 'json', side_effect=[invalid, weather_data()]) as fetch:
            answer = self.engine.answer('hôm nay bao nhiêu độ')
        self.assertIn('29 phẩy 5', answer)
        self.assertEqual(fetch.call_count, 2)

    def test_weather_all_invalid_is_not_cached(self):
        invalid = weather_data()
        invalid['current']['temperature_2m'] = None
        with patch.object(self.http, 'json', return_value=invalid):
            self.assertNotIn('hiện 29', self.engine.answer('thời tiết'))
        self.assertFalse(self.engine.cache)

    def test_configured_weather_source_order(self):
        self.engine.config['weather_sources'] = ['gfs']
        self.engine.answer('thời tiết')
        self.assertEqual(len(self.http.calls), 1)
        self.assertIn('/gfs?', self.http.calls[0])

    def test_http_transient_retry_is_bounded(self):
        with patch('urllib.request.urlopen', side_effect=TimeoutError) as fetch, patch('time.sleep'):
            with self.assertRaises(InfoError):
                Http(retries=1).get('https://example.org')
        self.assertEqual(fetch.call_count, 2)

    def test_http_no_retry_for_blocked_or_rate_limited(self):
        for status in (401, 403, 429):
            with self.subTest(status=status), patch('urllib.request.urlopen', side_effect=urllib.error.HTTPError('https://example.org', status, 'error', {}, None)) as fetch:
                with self.assertRaises(InfoError):
                    Http(retries=1).get('https://example.org')
            self.assertEqual(fetch.call_count, 1)

    def test_http_post_is_never_retried(self):
        with patch('urllib.request.urlopen', side_effect=TimeoutError) as fetch:
            with self.assertRaises(InfoError):
                Http().get('https://example.org', payload={'query': 'test'})
        self.assertEqual(fetch.call_count, 1)

    def test_http_recovery_after_one_timeout(self):
        response = unittest.mock.MagicMock()
        response.__enter__.return_value = response
        response.url = 'https://example.org'
        response.read.side_effect = [b'{"ok":true}', b'']
        with patch('urllib.request.urlopen', side_effect=[TimeoutError(), response]), patch('time.sleep'):
            self.assertTrue(Http().json('https://example.org')['ok'])

    def test_pnj_units_and_timestamp(self):
        quotes = parse_pnj(PNJ)
        self.assertEqual(quotes[0].buy, 141_000_000)
        self.assertEqual(quotes[1].sell, 144_200_000)
        self.assertEqual(quotes[0].updated.day, 12)
        self.assertEqual(quotes[0].unit, 'VND/lượng')

    def test_free_aggregator_is_labeled_and_unit_is_not_multiplied(self):
        data = {'success': True, 'type': 'SJL1L10', 'timestamp': NOW.timestamp(), 'date': '2026-10-12', 'time': '14:30', 'buy': 141000000, 'sell': 144000000}
        quote = parse_vang_today(data, 'SJL1L10')
        self.assertEqual(quote.buy, 141000000)
        self.assertIn('nguồn tổng hợp', quote.source)
        self.assertEqual(quote.updated, NOW)

    def test_free_aggregator_rejects_wrong_units_dates_or_type(self):
        valid = {'success': True, 'type': 'SJL1L10', 'timestamp': NOW.timestamp(), 'date': '2026-10-12', 'time': '14:30', 'buy': 141000000, 'sell': 144000000}
        for changes in ({'currency': 'USD'}, {'unit': 'VND/chỉ'}, {'timestamp': None}, {'type': 'SJ9999'}, {'date': '2026-10-11'}, {'buy': 200000000}, {'sell': float('nan')}, {'success': False}):
            with self.subTest(changes=changes), self.assertRaises(InfoError):
                parse_vang_today(dict(valid, **changes), 'SJL1L10')

    def test_domestic_aggregator_is_used_only_after_official_failures(self):
        self.http.gold = '<html/>'
        original = self.http.json
        def fetch(url, *args):
            if 'vang.today' not in url:
                return original(url, *args)
            code = 'SJL1L10' if 'SJL1L10' in url else 'SJ9999'
            return {'success': True, 'type': code, 'timestamp': NOW.timestamp(), 'date': '2026-10-12', 'time': '14:30', 'buy': 141000000, 'sell': 144000000}
        with patch.object(self.http, 'json', side_effect=fetch):
            answer = self.engine.answer('giá vàng')
        self.assertIn('nguồn tổng hợp', answer)
        self.assertIn('mua vào 141', answer)
        self.assertIn('chưa đối chiếu trực tiếp', answer)

    def test_stale_aggregator_quote_is_not_read_as_current(self):
        old = NOW - timedelta(days=1)
        data = {'success': True, 'type': 'SJL1L10', 'timestamp': old.timestamp(), 'date': '2026-10-11', 'time': '14:30', 'buy': 141000000, 'sell': 144000000}
        self.assertFalse(parse_vang_today(data, 'SJL1L10').fresh(NOW))

    def test_pnj_rejects_bad_schema_amounts_or_timestamp(self):
        for body in (PNJ.replace('VNĐ/Chỉ', '???'), PNJ.replace('14.100.000', '99.100.000'), PNJ.replace('12/10/2026 14:15', '14:15'), PNJ.replace('14.100.000', 'NaN'), '<table><tr><td>Đang tải dữ liệu...</td></tr></table>'):
            with self.subTest(body=body[:30]), self.assertRaises(InfoError):
                parse_pnj(body)

    def test_pnj_jewelry_is_not_misreported_as_sjc_bars(self):
        quotes = parse_pnj(PNJ.replace('Vàng miếng SJC', 'Vàng trang sức SJC'))
        self.assertEqual([q.product for q in quotes], ['Nhẫn 9999'])

    def test_gold_failed_primary_uses_official_backup(self):
        original = self.http.get
        def fetch(url, *args):
            if url == PHUQUY_URL:
                raise InfoError('timeout')
            if url == PNJ_URL:
                return PNJ
            return original(url, *args)
        with patch.object(self.http, 'get', side_effect=fetch):
            answer = self.engine.answer('giá vàng hôm nay')
        self.assertIn('PNJ/PJP', answer)
        self.assertIn('mua vào 141', answer)
        self.assertIn('Nhẫn 9999', answer)

    def test_gold_stale_primary_is_replaced_by_fresh_backup(self):
        self.http.gold = GOLD.replace('12/10/2026', '11/10/2026')
        original = self.http.get
        with patch.object(self.http, 'get', side_effect=lambda url, *args: PNJ if url == PNJ_URL else original(url, *args)):
            answer = self.engine.answer('giá vàng')
        self.assertIn('PNJ/PJP', answer)
        self.assertNotIn('theo Phú Quý', answer)

    def test_gold_stale_backup_is_never_today(self):
        self.http.gold = '<html/>'
        original = self.http.get
        with patch.object(self.http, 'get', side_effect=lambda url, *args: PNJ.replace('12/10/2026', '11/10/2026') if url == PNJ_URL else original(url, *args)):
            answer = self.engine.answer('giá vàng')
        self.assertIn('dữ liệu cũ', answer)
        self.assertNotIn('mua vào 141', answer)

    def test_gold_does_not_request_backup_when_primary_is_fresh(self):
        self.engine.answer('giá vàng')
        self.assertNotIn(PNJ_URL, self.http.calls)

    def test_google_news_survives_both_direct_feeds_failing(self):
        def fetch(url, *args):
            if 'news.google.com' not in url:
                raise InfoError('timeout')
            return rss([('Kinh tế Việt Nam phát triển - VnExpress', 'https://news.google.com/rss/articles/test', 'VnExpress')])
        with patch.object(self.http, 'get', side_effect=fetch):
            answer = self.engine.answer('đọc tin tức nổi bật hôm nay')
        self.assertIn('Theo VnExpress', answer)
        self.assertIn('Kinh tế Việt Nam phát triển.', answer)
        self.assertIn('một nguồn', answer)

    def test_news_duplicate_titles_and_tracking_links_are_removed(self):
        self.engine.config['news_sources'] = ['vnexpress']
        body = rss([('Tin kinh tế mới!', 'https://vnexpress.net/a?utm=x', None), ('Tin kinh tế mới', 'https://vnexpress.net/b', None), ('Tiêu đề khác', 'https://vnexpress.net/a?utm=y', None)])
        with patch.object(self.http, 'get', return_value=body):
            answer = self.engine.news('đọc tin tức hôm nay')
        self.assertEqual(answer.count('Theo VnExpress'), 1)

    def test_read_five_news_and_cache(self):
        self.engine.config['news_sources'] = ['vnexpress']
        body = rss([(f'Tin số {i}', f'https://vnexpress.net/{i}', None) for i in range(8)])
        with patch.object(self.http, 'get', return_value=body) as fetch:
            answer = self.engine.news('đọc 5 tin nổi bật')
            self.engine.news('đọc 3 tin nổi bật')
        self.assertEqual(answer.count('Theo VnExpress'), 5)
        self.assertEqual(fetch.call_count, 1)

    def test_google_news_unknown_publishers_and_http_links_rejected(self):
        body = rss([('Tin giả', 'https://news.google.com/rss/articles/x', 'Nguồn')]).replace('https://vnexpress.net', 'https://unknown.example')
        self.engine.config['news_sources'] = ['google_news']
        for invalid in (body, body.replace('https://news.google.com', 'http://news.google.com')):
            self.engine.cache.clear()
            with patch.object(self.http, 'get', return_value=invalid):
                self.assertNotIn('Tin giả', self.engine.answer('đọc tin tức hôm nay'))

    def test_topic_rss_search_is_labeled_and_url_encoded(self):
        body = rss([('Năng lượng tái tạo - VnExpress', 'https://news.google.com/rss/articles/x', 'VnExpress')])
        self.engine.config['news_sources'] = ['google_news']
        with patch.object(self.http, 'get', return_value=body) as fetch:
            answer = self.engine.answer('tìm thông tin mới nhất về năng lượng tái tạo')
        self.assertIn('không phải tìm kiếm toàn bộ Internet', answer)
        self.assertIn('/rss/search?', fetch.call_args.args[0])
        self.assertIn('when%3A1d', fetch.call_args.args[0])

    def test_topic_search_falls_back_to_relevant_direct_rss(self):
        def fetch(url, *args):
            if 'news.google.com' in url:
                raise InfoError('timeout')
            return rss([('Năng lượng tái tạo tăng trưởng', 'https://vnexpress.net/a', None), ('Bóng đá trong nước', 'https://vnexpress.net/b', None)])
        with patch.object(self.http, 'get', side_effect=fetch):
            answer = self.engine.answer('tìm thông tin mới nhất về năng lượng tái tạo')
        self.assertIn('Năng lượng tái tạo', answer)
        self.assertNotIn('Bóng đá', answer)

    def test_topic_google_feed_does_not_read_unrelated_headlines(self):
        self.engine.config['news_sources'] = ['google_news']
        body = rss([('Năng lượng tái tạo tăng trưởng - VnExpress', 'https://news.google.com/rss/articles/a', 'VnExpress'), ('Bóng đá thế giới - VnExpress', 'https://news.google.com/rss/articles/b', 'VnExpress')])
        with patch.object(self.http, 'get', return_value=body):
            answer = self.engine.answer('tìm thông tin mới nhất về năng lượng tái tạo')
        self.assertIn('Năng lượng tái tạo', answer)
        self.assertNotIn('Bóng đá', answer)

    def test_topic_search_respects_disabled_google_news(self):
        self.engine.config['news_sources'] = ['vnexpress']
        body = rss([('Năng lượng tái tạo tăng trưởng', 'https://vnexpress.net/a', None)])
        with patch.object(self.http, 'get', return_value=body) as fetch:
            answer = self.engine.answer('tìm thông tin mới nhất về năng lượng tái tạo')
        self.assertNotIn('Google News', answer)
        self.assertIn('Năng lượng tái tạo', answer)
        self.assertEqual(fetch.call_count, 1)

    def test_wikipedia_summary_attribution_timestamp_and_cache(self):
        search = {'pages': [{'key': 'Mưa'}]}
        summary = {'type': 'standard', 'lang': 'vi', 'title': 'Mưa', 'extract': 'Mưa là nước ngưng tụ trong khí quyển.', 'timestamp': '2026-10-10T00:00:00Z', 'content_urls': {'desktop': {'page': 'https://vi.wikipedia.org/wiki/M%C6%B0a'}}}
        with patch.object(self.http, 'json', side_effect=[search, summary]) as fetch:
            answer = self.engine.answer('mưa là gì')
            self.engine.answer('mưa là gì')
        self.assertIn('Wikipedia tiếng Việt', answer)
        self.assertIn('ngày 10 tháng 10', answer)
        self.assertIn('chưa trả lời đầy đủ', answer)
        self.assertEqual(fetch.call_count, 2)

    def test_wikipedia_rejects_disambiguation_or_wrong_domain(self):
        for kind, url in (('disambiguation', 'https://vi.wikipedia.org/wiki/Test'), ('standard', 'https://unknown.example/test')):
            summary = {'type': kind, 'lang': 'vi', 'extract': 'Không được đọc', 'content_urls': {'desktop': {'page': url}}}
            with patch.object(self.http, 'json', side_effect=[{'pages': [{'key': 'Test'}]}, summary]):
                with self.assertRaises(InfoError):
                    self.engine.knowledge('test là gì')

    def test_wikipedia_failure_can_fall_back_to_rss(self):
        with patch.object(self.engine, 'knowledge', side_effect=InfoError('timeout')), patch.object(self.engine, 'news', return_value='Tin RSS miễn phí'):
            self.assertEqual(self.engine.answer('năng lượng tái tạo là gì'), 'Tin RSS miễn phí')

    def test_local_clock_and_math_need_no_network(self):
        with patch.object(self.http, 'get') as get, patch.object(self.http, 'json') as fetch:
            self.assertIn('14 giờ 30', self.engine.answer('bây giờ mấy giờ'))
            self.assertIn('thứ hai', self.engine.answer('hôm nay thứ mấy'))
            self.assertEqual(self.engine.answer('tính 2 cộng 3 nhân 4'), 'Kết quả là 14.')
            self.assertIn('chưa tính được', self.engine.answer('tính 1 chia 0'))
        get.assert_not_called()
        fetch.assert_not_called()

    def test_calculator_never_executes_python(self):
        for expression in ('__import__("os")', '2**100000000', '9//2'):
            self.assertIsNone(self.engine._local_answer(expression))

    def test_cache_is_bounded(self):
        for i in range(90):
            self.engine.cached(('knowledge', i), 3600, lambda: 'test')
        self.assertLessEqual(len(self.engine.cache), 64)

    def test_new_config_keys_are_validated(self):
        path = Path(self.temp.name) / 'config.json'
        for values in ({'paid_search_enabled': 'yes'}, {'request_retries': 10}, {'request_retries': True}, {'news_count': 8}, {'weather_sources': ['unknown']}, {'gold_sources': []}, {'news_sources': ['vnexpress', 'vnexpress']}, {'knowledge_sources': ['openai']}):
            path.write_text(json.dumps(values), encoding='utf-8')
            with self.assertRaises(InfoError):
                load_config(path)
