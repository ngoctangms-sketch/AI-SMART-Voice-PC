import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from smart_tv_info import (DEFAULTS, GoldHistory, GoldQuote, Http, InfoEngine, InfoError,
                           PHUQUY_URL, PNJ_URL, VN, WORLD_URL, load_config, parse_phuquy, parse_world)

NOW = datetime(2026, 10, 12, 14, 30, tzinfo=VN)
GOLD = '''<div>Giá vàng cập nhật lần cuối lúc 14:15 12/10/2026</div>
<table><tr><th>Loại vàng</th><th>Mua vào (VNĐ/Chỉ)</th><th>Bán ra (VNĐ/Chỉ)</th></tr>
<tr><td>Vàng miếng SJC</td><td>14,100,000</td><td>14,480,000</td></tr>
<tr><td>Nhẫn tròn Phú Quý 999.9</td><td>14,000,000</td><td>14,420,000</td></tr></table>'''


def weather_data():
    return {
        'utc_offset_seconds': 25200,
        'current_units': {'temperature_2m': '°C', 'apparent_temperature': '°C'},
        'hourly_units': {'precipitation_probability': '%'},
        'daily_units': {'temperature_2m_max': '°C'},
        'current': {'time': '2026-10-12T14:30', 'temperature_2m': 29.5, 'apparent_temperature': 33.2, 'weather_code': 3},
        'hourly': {'time': [f'2026-10-{day}T{hour:02d}:00' for day in (12, 13) for hour in range(24)],
                   'precipitation_probability': [20] * 12 + [80] * 7 + [10] * 5 + [50] * 24},
        'daily': {'time': ['2026-10-12', '2026-10-13'], 'temperature_2m_min': [24, 25], 'temperature_2m_max': [32, 34]},
    }


class FakeHttp:
    def __init__(self):
        self.calls = []
        self.gold = GOLD
        self.world = {'symbol': 'XAU', 'currency': 'USD', 'price': 4200.25, 'updatedAt': NOW.isoformat()}
        self.weather = weather_data()
        self.error = None

    def get(self, url, *args):
        self.calls.append(url)
        if self.error:
            raise self.error
        if url == PHUQUY_URL:
            return self.gold
        if url == PNJ_URL:
            raise InfoError('PNJ chưa có dữ liệu tĩnh.')
        if 'news.google.com' in url:
            return '<rss><channel/></rss>'
        if '/rss/' in url:
            return '''<rss><channel><item><title>Doanh nghiệp tăng đầu tư</title><link>https://vnexpress.net/example.html</link><pubDate>Mon, 12 Oct 2026 07:00:00 GMT</pubDate></item></channel></rss>'''
        raise AssertionError(url)

    def json(self, url, *args):
        self.calls.append(url)
        if self.error:
            raise self.error
        if url == WORLD_URL:
            return copy.deepcopy(self.world)
        if 'vang.today' in url:
            raise InfoError('Nguồn tổng hợp chưa có dữ liệu thử nghiệm.')
        if 'geocoding-api' in url:
            return {'results': [{'name': 'Hà Nội', 'latitude': 21.03, 'longitude': 105.85}]}
        if 'api.open-meteo.com' in url:
            return copy.deepcopy(self.weather)
        raise AssertionError(url)


class InfoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.http = FakeHttp()
        self.engine = InfoEngine(copy.deepcopy(DEFAULTS), Path(self.temp.name) / 'history.json', self.http, lambda: NOW)

    def test_all_gold_examples(self):
        for q in ('Giá vàng hôm nay bao nhiêu?', 'Tổng hợp giá vàng hôm nay.', 'Đọc báo cáo giá vàng Google.',
                  'Giá vàng tăng hay giảm?', 'So sánh giá vàng hôm nay với hôm qua.'):
            self.assertEqual(self.engine.classify(q), 'gold')

    def test_gold_units_and_precision(self):
        quotes = parse_phuquy(GOLD)
        self.assertEqual(quotes[0].buy, 141_000_000)
        self.assertEqual(quotes[1].sell, 144_200_000)
        answer = self.engine.answer('giá vàng hôm nay')
        self.assertIn('mua vào 141, bán ra 144 phẩy 8 triệu đồng một lượng', answer)
        self.assertIn('4200 phẩy 25', answer)
        self.assertIn('14 giờ 15', answer)

    def test_gold_old_data_never_reported_as_current(self):
        self.http.gold = GOLD.replace('12/10/2026', '11/10/2026')
        answer = self.engine.answer('giá vàng hôm nay')
        self.assertIn('dữ liệu cũ', answer)
        self.assertNotIn('mua vào 141', answer)

    def test_gold_future_data_rejected(self):
        self.http.world['updatedAt'] = (NOW + timedelta(hours=1)).isoformat()
        self.assertIn('trong tương lai', self.engine.answer('giá vàng'))

    def test_gold_invalid_unit_rejected(self):
        with self.assertRaises(InfoError):
            parse_phuquy(GOLD.replace('VNĐ/Chỉ', '???'))

    def test_gold_invalid_buy_sell_rejected(self):
        with self.assertRaises(InfoError):
            parse_phuquy(GOLD.replace('14,100,000', '99,100,000'))

    def test_gold_missing_timestamp_rejected(self):
        with self.assertRaises(InfoError):
            parse_phuquy(GOLD.replace('cập nhật lần cuối lúc', 'thời gian'))

    def test_gold_column_changes_rejected(self):
        with self.assertRaises(InfoError):
            parse_phuquy(GOLD.replace('<td>Vàng miếng SJC', '<td>extra</td><td>Vàng miếng SJC'))

    def test_world_wrong_currency_or_nan(self):
        for field, value in (('currency', 'VND'), ('symbol', 'XAG'), ('price', float('nan')), ('price', True), ('price', None), ('updatedAt', '2026-10-12T14:30:00')):
            data = dict(self.http.world)
            data[field] = value
            with self.assertRaises(InfoError):
                parse_world(data)

    def test_gold_compare_yesterday_same_source(self):
        yesterday = GoldQuote('SJC', 'Phú Quý, Hà Nội', PHUQUY_URL, NOW - timedelta(days=1), 140e6, 143e6)
        self.engine.history.compare_and_store([yesterday], NOW - timedelta(days=1))
        answer = self.engine.answer('so sánh giá vàng hôm nay với hôm qua')
        self.assertIn('Giá bán tăng 1 phẩy 8 triệu', answer)
        self.assertIn('mẫu cùng nguồn', answer)

    def test_gold_other_provider_not_compared(self):
        yesterday = GoldQuote('SJC', 'Khác', PHUQUY_URL, NOW - timedelta(days=1), 1e6, 2e6)
        self.engine.history.compare_and_store([yesterday], NOW - timedelta(days=1))
        self.assertIn('Chưa có mẫu cùng nguồn', self.engine.answer('giá vàng tăng hay giảm'))

    def test_gold_missing_domestic_still_reads_world(self):
        self.http.gold = '<html>changed</html>'
        answer = self.engine.answer('giá vàng')
        self.assertIn('4200 phẩy 25', answer)
        self.assertIn('Chưa lấy được giá SJC', answer)

    def test_gold_no_google_impersonation(self):
        self.assertIn('không phải nội dung Google AI Overview', self.engine.answer('đọc báo cáo giá vàng google'))

    def test_all_weather_examples_and_followups(self):
        for q in ('Hôm nay bao nhiêu độ?', 'Thời tiết hôm nay thế nào?', 'Chiều nay có mưa không?', 'Ngày mai trời nóng không?'):
            self.assertEqual(self.engine.classify(q), 'weather')
        self.engine.answer('thời tiết hôm nay')
        self.assertEqual(self.engine.classify('còn ngày mai'), 'weather')
        answer = self.engine.answer('còn ngày mai')
        self.assertIn('Thái Nguyên', answer)
        self.assertIn('từ 25 đến 34 độ C', answer)
        self.assertIn('50 phần trăm', answer)

    def test_weather_afternoon_uses_correct_hours(self):
        answer = self.engine.answer('chiều nay có mưa không')
        self.assertIn('80 phần trăm', answer)
        self.assertIn('29 phẩy 5 độ C', answer)
        self.assertIn('33 phẩy 2', answer)

    def test_weather_cache(self):
        self.engine.answer('thời tiết hôm nay')
        self.engine.answer('ngày mai trời nóng không')
        self.assertEqual(len(self.http.calls), 1)

    def test_weather_no_location_permission(self):
        self.engine.config['weather_location'] = None
        self.assertIn('cấu hình địa điểm', self.engine.answer('thời tiết'))
        self.assertFalse(self.http.calls)

    def test_weather_followup_location(self):
        self.assertIn('Hà Nội', self.engine.answer('thời tiết ở Hà Nội'))
        self.assertIn('Hà Nội', self.engine.answer('còn ngày mai'))

    def test_expired_weather_context_resets_location(self):
        self.engine.answer('thời tiết ở Hà Nội')
        self.engine.context_at -= 1000
        self.assertIn('Thái Nguyên', self.engine.answer('thời tiết hôm nay'))

    def test_history_keeps_latest_quote_each_day(self):
        old = NOW - timedelta(days=1)
        for i in range(410):
            quote = GoldQuote('SJC', 'Phú Quý, Hà Nội', PHUQUY_URL, old + timedelta(seconds=i), 140e6, 143e6)
            self.engine.history.compare_and_store([quote], old + timedelta(seconds=i))
        self.assertEqual(len(json.loads(self.engine.history.path.read_text(encoding='utf-8'))), 1)
        self.assertIn('Giá bán tăng 1 phẩy 8', self.engine.answer('giá vàng'))

    def test_world_delayed_quote_not_current(self):
        self.http.world['updatedAt'] = (NOW - timedelta(hours=2)).isoformat()
        self.assertNotIn('4200 phẩy 25', self.engine.answer('giá vàng'))

    def test_weather_stale_future_and_bad_values(self):
        for key, value in (('time', '2026-10-11T14:30'), ('time', '2026-10-13T14:30'),
                           ('temperature_2m', None), ('temperature_2m', float('inf')), ('apparent_temperature', True)):
            self.engine.cache.clear()
            self.http.weather = weather_data()
            self.http.weather['current'][key] = value
            answer = self.engine.answer('thời tiết')
            self.assertNotIn('hiện 29', answer)

    def test_weather_units_and_missing_data(self):
        for change in ('unit', 'column', 'missing'):
            self.engine.cache.clear()
            self.http.weather = weather_data()
            if change == 'unit':
                self.http.weather['current_units']['temperature_2m'] = '°F'
            elif change == 'column':
                self.http.weather['hourly']['precipitation_probability'] = [1]
            else:
                del self.http.weather['daily']
            self.assertNotIn('hiện 29', self.engine.answer('thời tiết'))

    def test_offline_and_timeouts(self):
        self.http.error = InfoError('Không kết nối được nguồn dữ liệu hoặc đã hết thời gian chờ. Hãy kiểm tra Internet.')
        for q in ('thời tiết', 'giá vàng', 'đọc tin tức nổi bật hôm nay'):
            self.assertIn('Internet', self.engine.answer(q))

    def test_http_status_handling(self):
        for status in (401, 403, 429, 500, 503):
            with patch('urllib.request.urlopen', side_effect=urllib.error.HTTPError('https://example.org', status, 'error', {}, None)):
                with self.assertRaises(InfoError):
                    Http().json('https://example.org')

    def test_http_timeout(self):
        with patch('urllib.request.urlopen', side_effect=TimeoutError):
            with self.assertRaises(InfoError):
                Http().get('https://example.org')

    def test_http_invalid_json_and_schema(self):
        for body in ('not json', '[]', 'null', '{'):
            with patch.object(Http, 'get', return_value=body):
                with self.assertRaises(InfoError):
                    Http().json('https://example.org')

    def test_no_untrusted_http(self):
        with self.assertRaises(InfoError):
            Http().get('http://example.org')

    def test_news_rss_no_key(self):
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': ''}):
            answer = self.engine.answer('đọc tin tức nổi bật hôm nay')
        self.assertIn('Doanh nghiệp tăng đầu tư', answer)
        self.assertIn('một nguồn', answer)

    def test_news_stale_and_xml_entities(self):
        for body in ('<rss><channel/></rss>', '<!DOCTYPE rss [<!ENTITY x SYSTEM "file:///secret">]><rss/>'):
            with patch.object(self.http, 'get', return_value=body):
                self.assertNotIn('Doanh nghiệp', self.engine.answer('đọc tin tức nổi bật hôm nay'))

    def test_search_missing_key(self):
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': ''}):
            with patch.object(self.engine, 'knowledge', return_value='Theo Wikipedia: mưa là nước ngưng tụ.'):
                self.assertIn('Theo Wikipedia', self.engine.answer('giải thích tại sao trời mưa'))

    def test_ai_with_sources(self):
        self.engine.config['paid_search_enabled'] = True
        response = {'choices': [{'message': {'content': 'Theo [Nguồn](https://example.org/news), dữ liệu cho thấy điều này.'}}]}
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': 'test-only'}), patch.object(self.http, 'json', return_value=response):
            answer = self.engine.answer('giải thích tại sao')
        self.assertIn('Theo tổng hợp AI có nguồn', answer)
        self.assertNotIn('https://', answer)

    def test_ai_without_citations_falls_back_to_search(self):
        self.engine.config['paid_search_enabled'] = True
        ai = {'choices': [{'message': {'content': 'Unverified answer'}}]}
        snippets = {'web': {'results': [{'url': 'https://example.org/news', 'description': 'Thông tin mới.', 'page_age': NOW.isoformat()}]}}
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': 'test-only'}), patch.object(self.http, 'json', side_effect=[ai, snippets]):
            answer = self.engine.answer('tìm thông tin mới nhất về kinh tế')
        self.assertIn('chưa đối chiếu toàn văn', answer)
        self.assertNotIn('Unverified answer', answer)

    def test_ai_timeout_falls_back_to_search(self):
        self.engine.config['paid_search_enabled'] = True
        snippets = {'web': {'results': [{'url': 'https://example.org/news', 'description': 'Thông tin mới.', 'page_age': NOW.isoformat()}]}}
        with patch.dict('os.environ', {'BRAVE_SEARCH_API_KEY': 'test-only'}), patch.object(self.http, 'json', side_effect=[InfoError('timeout'), snippets]):
            self.assertIn('Thông tin mới', self.engine.answer('tìm thông tin mới nhất về kinh tế'))

    def test_explanation_does_not_only_read_price(self):
        self.assertEqual(self.engine.classify('tại sao giá vàng tăng'), 'search')

    def test_news_uses_both_sources_when_available(self):
        original = self.http.get
        def rss(url, *args):
            result = original(url, *args)
            if 'tuoitre.vn' in url:
                return result.replace('vnexpress.net', 'tuoitre.vn').replace('Doanh nghiệp tăng đầu tư', 'Nhiều doanh nghiệp mở rộng sản xuất')
            return result
        with patch.object(self.http, 'get', side_effect=rss):
            answer = self.engine.answer('đọc tin tức nổi bật hôm nay')
        self.assertIn('Theo VnExpress', answer)
        self.assertIn('Theo Tuổi Trẻ', answer)
        self.assertIn('hai báo', answer)

    def test_news_one_failed_source_still_returns_other(self):
        original = self.http.get
        def rss(url, *args):
            if 'tuoitre.vn' in url:
                raise InfoError('timeout')
            return original(url, *args)
        with patch.object(self.http, 'get', side_effect=rss):
            self.assertIn('Doanh nghiệp tăng đầu tư', self.engine.answer('đọc tin tức nổi bật hôm nay'))

    def test_control_commands_stay_out_of_ai(self):
        for q in ('mở youtube', 'mở tin tức', 'tắt youtube', 'nghe nhạc vàng', 'tăng âm lượng', 'giảm âm lượng', 'mở vtv1', 'tắt tiếng', 'tạm dừng'):
            self.assertIsNone(self.engine.classify(q), q)

    def test_news_and_explanations_classified(self):
        for q in ('Đọc tin tức nổi bật hôm nay.', 'Tóm tắt tình hình kinh tế.'):
            self.assertEqual(self.engine.classify(q), 'news')
        for q in ('Tìm thông tin mới nhất về năng lượng', 'Giải thích cho tôi tại sao trái đất quay'):
            self.assertEqual(self.engine.classify(q), 'search')

    def test_config_validation(self):
        path = Path(self.temp.name) / 'config.json'
        for custom in ({'request_timeout_seconds': -1}, {'weather_location': {'name': 'Test', 'latitude': 500, 'longitude': 0}}, []):
            path.write_text(json.dumps(custom), encoding='utf-8')
            with self.assertRaises(InfoError):
                load_config(path)

    def test_corrupt_history_does_not_break_report(self):
        self.engine.history.path.write_text('invalid', encoding='utf-8')
        self.assertIn('mua vào 141', self.engine.answer('giá vàng'))


if __name__ == '__main__':
    unittest.main()
