import copy
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from smart_tv_conversation import ConversationSession
from smart_tv_context import location_in
from smart_tv_info import DEFAULTS,InfoEngine,InfoError
from test_smart_tv_info import FakeHttp,NOW


class ContinuousContextTests(unittest.TestCase):
    def setUp(self):
        self.now=[100.]
        self.session=ConversationSession(clock=lambda:self.now[0])

    def test_weather_asks_location_then_keeps_entity_for_tomorrow(self):
        session=self.session
        first=session.information_turn('hôm nay thời tiết thế nào','weather',wake_authorized=True)
        self.assertTrue(first.prompt);self.assertFalse(first.query)
        self.assertTrue(session.allows_followup('Ở Hải Phòng.'))
        second=session.information_turn('Ở Hải Phòng.')
        self.assertEqual(second.query,'thời tiết ở Hải Phòng hôm nay')
        third=session.information_turn('Thế còn ngày mai?')
        self.assertEqual(third.query,'thời tiết ở Hải Phòng ngày mai')
        self.assertEqual(third.topic,'weather')

    def test_configured_location_does_not_require_new_permission_or_gps(self):
        result=self.session.information_turn('thời tiết hôm nay','weather',wake_authorized=True,default_location=DEFAULTS['weather_location'])
        self.assertIn('Thái Nguyên',result.query);self.assertFalse(result.prompt)

    def test_expiry_and_clear_remove_entities_and_followup_authority(self):
        self.session.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        self.now[0]+=26
        self.assertIsNone(self.session.information_turn('ngày mai'))
        self.assertEqual(self.session.entities,{})
        self.assertFalse(self.session.active)

    def test_new_math_topic_clears_weather(self):
        self.session.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        self.session.reply('50*4')
        self.assertEqual(self.session.last_result,Decimal(200))
        self.assertFalse(self.session.entities)
        self.assertFalse(self.session.information_followup('ngày mai'))

    def test_information_topic_clears_math_result(self):
        self.session.reply('50*4',wake_authorized=True)
        self.session.information_turn('thời tiết ở Hải Phòng','weather')
        self.assertIsNone(self.session.last_result)

    def test_privileged_followups_cannot_be_used_as_location(self):
        self.session.information_turn('thời tiết','weather',wake_authorized=True)
        for text in ('mở YouTube','tắt máy tính','mở Zalo tìm Sang Nguyễn','gửi tin cho An','xóa thùng rác'):
            with self.subTest(text=text):
                self.assertFalse(self.session.allows_followup(text))
                self.assertIsNone(self.session.information_turn(text))

    def test_continue_is_conversation_only_inside_a_known_topic(self):
        self.assertFalse(self.session.allows_followup('tiếp tục'))
        self.session.reply('giải thích cho anh AI hoạt động như thế nào',wake_authorized=True)
        self.assertTrue(self.session.allows_followup('tiếp tục'))
        self.assertTrue(self.session.reply('giải thích thêm').handled)
        self.assertEqual(self.session.topic,'ai')
        self.assertTrue(self.session.reply('tiếp tục').handled)
        self.assertFalse(self.session.allows_followup('phát tiếp video'))

    def test_network_answer_not_required_to_create_bounded_weather_context(self):
        self.session.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        result=self.session.information_turn('còn cái đó')
        self.assertIn('Hải Phòng',result.query)
        self.session.reply('chào buổi sáng')
        self.assertFalse(self.session.information_topic)

    def test_topic_recall_uses_the_information_subject_without_inventing_facts(self):
        self.session.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        self.session.information_completed(self.session.information_query,'synthetic verified weather response')
        recall=self.session.reply('chúng ta vừa nói đến chủ đề gì')
        self.assertIn('thời tiết',recall.text)
        self.assertNotIn('độ',recall.text)

    def test_no_default_location_explicit_city_still_uses_live_source_adapter(self):
        config=copy.deepcopy(DEFAULTS);config['weather_location']=None
        http=FakeHttp()
        with tempfile.TemporaryDirectory() as directory:
            engine=InfoEngine(config,Path(directory)/'gold.json',http,lambda:NOW)
            result=engine.answer('thời tiết ở Hà Nội ngày mai','weather')
        self.assertIn('Hà Nội',result);self.assertIn('ngày mai',result)
        self.assertTrue(any('geocoding-api' in url for url in http.calls))

    def test_failed_location_does_not_fabricate_weather(self):
        config=copy.deepcopy(DEFAULTS);config['weather_location']=None
        http=FakeHttp();http.error=InfoError('Nguồn không phản hồi; chưa có dữ liệu.')
        with tempfile.TemporaryDirectory() as directory:
            engine=InfoEngine(config,Path(directory)/'gold.json',http,lambda:NOW)
            result=engine.answer('thời tiết ở Hải Phòng','weather')
        self.assertNotIn('độ C',result);self.assertIn('chưa có dữ liệu',result)

    def test_location_parser_rejects_url_and_shell_fragments(self):
        self.assertEqual(location_in('Ở Hải Phòng.'),'Hải Phòng')
        for text in ('ở https://example.com','ở $(shutdown)','ở Hà Nội; calc.exe','ở 127.0.0.1'):
            self.assertFalse(location_in(text))
