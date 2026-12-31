"""G4.9.1 production admission/dispatch tests; no live microphone or playback."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smart_tv_kids import parse_table_intent
from smart_tv_kids_content import table_entries, key
from smart_tv_routing_trace import CommandRouteTrace, approved_test
from smart_tv_routing_diagnostic import diagnose
import test_smart_tv_kids_g49 as fixtures

ROOT = Path(__file__).resolve().parent.parent


class LauncherDispatcherTests(unittest.TestCase):
    def run_text(self, *texts):
        result = diagnose(list(texts), launcher_path=ROOT/'run_ai_pc.py')
        self.assertEqual(result['unexpected_actions'], [])
        self.assertEqual(result['microphone_status'], 'NOT_VERIFIED')
        self.assertEqual(result['real_speaker_status'], 'NOT_VERIFIED')
        self.assertTrue(result['tts_worker_disabled'])
        self.assertFalse(result['assistant_started'])
        for record in result['records']:
            self.assertEqual(record['RUNNING_VERSION'], 'G4.9.6')
            self.assertEqual(record['INPUT_SOURCE'], 'SUPPLIED_TEXT_NOT_MICROPHONE')
            self.assertEqual(Path(record['ACTIVE_MODULE_PATH']), ROOT/'smart_voice_tv.py')
        return result

    def lesson(self, text, *, division=False, tables=(2,)):
        result = self.run_text(text)
        self.assertEqual(len(result['records']), 1)
        record = result['records'][0]
        self.assertEqual(record['ROUTER_SELECTED'], 'KIDS_LEARNING')
        self.assertEqual(record['INTENT'], 'DIVISION_TABLE' if division else 'MULTIPLICATION_TABLE')
        self.assertEqual(record['TABLES'], list(tables))
        self.assertTrue(record['KIDS_INTENT_DETECTED'])
        self.assertTrue(record['WAKE_WORD_DETECTED'])
        self.assertTrue(record['TTS_RESPONSE_QUEUED'])
        self.assertFalse(record['WEB_SEARCH_CALLED'])
        self.assertEqual(result['browser_stub_invocations'], [])
        self.assertEqual(result['utterances'][0]['queued_responses'], [table_entries(tables[0], division)[0]])

    def test_exact_reported_command(self): self.lesson('meo meo đọc bảng nhân 2')
    def test_spoken_number(self): self.lesson('meo meo đọc bảng nhân hai')
    def test_cuu_chuong(self): self.lesson('meo meo đọc bảng cửu chương 2')
    def test_day_con(self): self.lesson('meo meo dạy con bảng nhân hai')
    def test_range(self): self.lesson('meo meo đọc bảng nhân từ 2 đến 5', tables=(2,3,4,5))
    def test_repeat_direct(self): self.lesson('meo meo đọc lại bảng nhân hai')
    def test_division(self): self.lesson('meo meo đọc bảng chia 2', division=True)
    def test_stt_mo_variant_is_narrowly_learning(self): self.lesson('meo meo mở bảng nhân 2')
    def test_punctuation_accent_and_spelling(self): self.lesson('Mèo mèo, đọc bản nhân hai nhé!')
    def test_unaccented(self): self.lesson('meo meo doc bang nhan 2')

    def test_enable_grade_one(self):
        result = self.run_text('meo meo bật chế độ học sinh lớp một')
        record = result['records'][0]
        self.assertEqual(record['ROUTER_SELECTED'], 'KIDS_LEARNING')
        self.assertTrue(record['TTS_RESPONSE_QUEUED'])
        self.assertFalse(record['WEB_SEARCH_CALLED'])
        self.assertEqual(result['browser_stub_invocations'], [])
        self.assertEqual(result['synthetic_kids_state']['level'],'grade1')
        self.assertTrue(result['synthetic_kids_state']['active'])
        self.assertEqual(result['utterances'][0]['queued_responses'],
                         ['Mình chọn mức học này. Con muốn bắt đầu một câu toán không?'])

    def test_adult_math_sequence_uses_real_calculator_and_real_queue(self):
        result = self.run_text('meo meo 50 nhân 4 bằng bao nhiêu','chia tiếp cho 5','cộng thêm 60')
        self.assertEqual([r['CALCULATOR_RESULT'] for r in result['records']], ['200','40','100'])
        self.assertEqual([r['WAKE_WORD_DETECTED'] for r in result['records']], [True,False,False])
        for r in result['records']:
            self.assertEqual(r['ROUTER_SELECTED'],'MATH')
            self.assertTrue(r['MATH_INTENT_DETECTED']);self.assertTrue(r['TTS_RESPONSE_QUEUED'])
            self.assertFalse(r['WEB_SEARCH_CALLED'])
        self.assertEqual(result['browser_stub_invocations'], [])
        for response, number in zip(result['utterances'], ('200','40','100')):
            self.assertTrue(any(number in text for text in response['queued_responses']), response)

    def test_explicit_google_still_opens_encoded_query(self):
        from urllib.parse import urlsplit, parse_qs
        result = self.run_text('meo meo tìm Google thời tiết hôm nay')
        self.assertEqual(result['records'][0]['ROUTER_SELECTED'], 'GOOGLE_SEARCH')
        self.assertTrue(result['records'][0]['WEB_SEARCH_CALLED'])
        self.assertFalse(result['records'][0]['TTS_RESPONSE_QUEUED'])
        url = urlsplit(result['browser_stub_invocations'][0])
        self.assertEqual(url.netloc,'www.google.com')
        self.assertEqual(parse_qs(url.query)['q'], ['thời tiết hôm nay'])

    def test_fresh_no_wake_learning_and_math_are_rejected(self):
        for text in ('đọc bảng nhân 2','50 nhân 4 bằng bao nhiêu','chia tiếp cho 5'):
            result = self.run_text(text)
            self.assertEqual(result['records'][0]['ROUTER_SELECTED'],'REJECTED')
            self.assertFalse(result['records'][0]['TTS_RESPONSE_QUEUED'])
            self.assertEqual(result['browser_stub_invocations'], [])

    def test_diagnostic_rejects_private_text_without_echo(self):
        with self.assertRaises(ValueError) as caught:
            diagnose(['Tên con là Riêng Tư'],launcher_path=ROOT/'run_ai_pc.py')
        self.assertNotIn('Riêng Tư', str(caught.exception))


class ProductionRoutingSafetyTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ProductionKidsRouterTests.setUpClass.__func__)
    command = fixtures.ProductionKidsRouterTests.command
    complete = fixtures.ProductionKidsRouterTests.complete
    no_adult_calls = fixtures.ProductionKidsRouterTests.no_adult_calls

    def setUp(self):
        fixtures.ProductionKidsRouterTests.setUp(self)
        self.trace = CommandRouteTrace('G4.9.1',lambda:str(ROOT/'run_ai_pc.py'),ROOT/'smart_voice_tv.py')
        self.trace.arm(Path(self.tmp.name)/'trace.json')
        p = patch.object(self.app,'ROUTE_TRACE',self.trace);p.start();self.addCleanup(p.stop)

    def drain_lesson(self, command):
        self.command('meo meo '+command)
        for _ in range(100):
            self.complete();self.now+=3
            choice=self.kids.session.await_choice
            if choice=='table_quiz':break
            if choice in ('table_chunk','next_table'):
                # Same production dispatcher, fresh wake explicitly authorized.
                self.app.execute_smart_tv_command('tiếp tục',wake_authorized=True)
            else:self.app.poll_kids()
        else:self.fail('Lesson did not terminate within bounded steps')
        self.no_adult_calls()
        return [c.args[0] for c in self.speak.call_args_list if ' bằng ' in c.args[0]]

    def test_all_ten_multiplication_facts_from_production_tts(self):
        self.assertEqual(self.drain_lesson('đọc bảng nhân 2'),list(table_entries(2)))

    def test_all_ten_division_facts_from_production_tts(self):
        self.assertEqual(self.drain_lesson('đọc bảng chia 2'),list(table_entries(2,True)))

    def test_four_table_range_waits_for_permission_and_completes_exactly(self):
        self.assertEqual(self.drain_lesson('đọc bảng nhân từ 2 đến 5'),[x for n in range(2,6) for x in table_entries(n)])

    def test_does_not_auto_advance_past_three_facts(self):
        self.command('meo meo đọc bảng nhân hai')
        for _ in range(3):self.complete();self.now+=3;self.app.poll_kids()
        self.assertEqual(self.kids.session.await_choice,'table_chunk')
        count=self.speak.call_count
        for _ in range(10):self.complete();self.now+=2;self.app.poll_kids()
        self.assertEqual(self.speak.call_count,count)
        self.no_adult_calls()

    def test_cancel_precedes_kids_and_keeps_child_lock(self):
        self.command('meo meo đọc bảng nhân 2');self.complete();self.speak.reset_mock()
        self.command('meo meo dừng đọc')
        self.assertEqual(self.trace.records[-1]['ROUTER_SELECTED'],'GLOBAL_SESSION')
        self.assertTrue(self.kids.active);self.assertTrue(self.gate.locked())
        self.assertTrue(self.kids.session.paused);self.speak.assert_not_called()
        self.command('meo meo mở youtube');self.no_adult_calls()

    def test_repeat_table_after_cancel(self):
        self.command('meo meo đọc bảng nhân hai');self.complete()
        self.command('meo meo dừng đọc');self.command('meo meo đọc lại bảng nhân hai')
        self.assertEqual(self.speak.call_args.args[0],table_entries(2)[0]);self.no_adult_calls()

    def test_end_and_clear_commands_never_unlock_child(self):
        self.command('meo meo đọc bảng nhân 2');self.complete()
        for text in ('meo meo kết thúc giờ học','meo meo xóa ngữ cảnh'):
            self.command(text);self.complete()
            self.assertEqual(self.trace.records[-1]['ROUTER_SELECTED'],'GLOBAL_SESSION')
            self.assertTrue(self.kids.active);self.assertTrue(self.gate.locked())
        self.no_adult_calls()

    def test_child_fresh_wake_google_and_adult_apps_still_blocked(self):
        self.command('meo meo đọc bảng nhân 2');self.complete()
        for text in ('tìm Google thời tiết hôm nay','mở YouTube','mở OLM','mở NX','tăng âm lượng'):
            self.command('meo meo '+text);self.complete()
        self.no_adult_calls();self.assertTrue(self.kids.active)

    def test_child_followup_cannot_become_adult_action(self):
        self.command('meo meo đọc bảng nhân 2');self.complete()
        self.command('mở YouTube');self.no_adult_calls()
        self.assertTrue(self.kids.active)

    def test_low_confidence_command_is_not_dispatched(self):
        cmd,_=self.command('meo meo đọc bảng nhân 2',confidence=.2)
        self.assertIsNone(cmd);self.assertFalse(self.kids.active)
        self.speak.assert_not_called();self.no_adult_calls()
        self.assertEqual(self.trace.records[-1]['ROUTER_SELECTED'],'REJECTED')

    def test_missing_wake_cannot_start_table_direct_dispatch(self):
        self.app.execute_smart_tv_command('đọc bảng nhân 2',wake_authorized=False)
        self.assertFalse(self.kids.active);self.speak.assert_not_called();self.no_adult_calls()

    def test_missing_wake_cannot_cancel_without_an_authorized_session(self):
        self.app.execute_smart_tv_command('dừng đọc',wake_authorized=False)
        self.invalidate_pending_answer.assert_not_called();self.no_adult_calls()
        self.assertEqual(self.trace.records[-1]['ROUTER_SELECTED'],'REJECTED')

    def test_authorized_adult_cancel_clears_calculator_context(self):
        self.app.CONVERSATION.activate()
        self.command('meo meo dừng đọc')
        self.assertFalse(self.app.CONVERSATION.active)
        self.invalidate_pending_answer.assert_called_once();self.no_adult_calls()

    def test_invalid_table_stays_learning_and_asks_without_google(self):
        for text in ('đọc bảng nhân 0','đọc bảng nhân 11','đọc bảng nhân từ 5 đến 2'):
            self.command('meo meo '+text);self.complete()
            self.assertEqual(self.kids.session.sequence,())
            self.assertIn('một đến mười',self.speak.call_args.args[0])
        self.no_adult_calls()

    def test_queue_rejected_pauses_without_fallback(self):
        self.speak.return_value=False;self.command('meo meo đọc bảng nhân 2')
        self.assertTrue(self.kids.session.paused);self.no_adult_calls()


class RoutingTracePrivacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'trace.json';self.now=100.
        self.trace=CommandRouteTrace('G4.9.1',lambda:'launcher.py','module.py',clock=lambda:self.now)

    def record(self,text='meo meo đọc bảng nhân 2',command='đọc bảng nhân 2'):
        self.trace.begin(text,command,True,True,False)
        self.trace.mark('KIDS_LEARNING');self.trace.note_tts(True);self.trace.finish()

    def test_trace_off_by_default(self):
        self.record();self.assertFalse(self.path.exists());self.assertEqual(self.trace.records,[])

    def test_fixed_test_transcript_preserved_only_when_armed(self):
        self.trace.arm(self.path);self.record()
        data=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data['records'][0]['STT_TRANSCRIPT'],'meo meo đọc bảng nhân 2')
        self.assertFalse(data['raw_audio_saved']);self.assertFalse(data['arbitrary_transcripts_saved'])

    def test_private_text_and_child_identity_are_not_stored(self):
        self.trace.arm(self.path)
        for text in ('mật khẩu 123456','tên con là Nguyễn Riêng Tư','meo meo đọc bảng nhân 2 tên con là An'):
            self.record(text,text)
        self.assertFalse(self.path.exists());self.assertEqual(self.trace.records,[])

    def test_trace_expires_and_cannot_collect_unbounded_commands(self):
        self.trace.arm(self.path,seconds=2,maximum=2)
        self.record();self.record();self.record();self.assertEqual(len(self.trace.records),2)
        self.trace.arm(self.path,seconds=2);self.now+=3;self.record();self.assertEqual(self.trace.records,[])

    def test_trace_failure_is_not_a_command_failure(self):
        self.trace.arm(self.path)
        with patch('smart_tv_routing_trace.os.replace',side_effect=OSError('private failure')):self.record()
        self.assertEqual(len(self.trace.records),1)
        self.assertEqual(list(Path(self.tmp.name).glob('*.tmp')),[])

    def test_trace_caps_reject_unbounded_options(self):
        for kwargs in ({'seconds':181},{'maximum':13},{'seconds':True},{'maximum':0}):
            with self.assertRaises(ValueError):self.trace.arm(self.path,**kwargs)

    def test_explicit_google_is_not_a_table_intent(self):
        for text in ('tìm Google bảng nhân hai','mở website bảng nhân hai','đọc tin tức về bảng nhân hai'):
            self.assertIsNone(parse_table_intent(text))

    def test_shared_parser_handles_spoken_range_and_optional_words(self):
        for text in ('dạy con bảng nhân từ hai đến năm','Đọc lại bảng cửu chương 2!','cô đọc bảng nhân số hai nhé','đọc bản chia hai'):
            intent=parse_table_intent(text);self.assertIsNotNone(intent);self.assertEqual(intent.tables[0],2)

    def test_sensitive_suffix_disables_diagnostic_even_with_valid_prefix(self):
        self.assertFalse(approved_test('meo meo đọc bảng nhân 2 tài khoản riêng'))

    def test_queue_failure_not_overwritten_by_math_result(self):
        self.trace.arm(self.path)
        self.trace.begin('meo meo 50 nhân 4','50 nhân 4',True,False,True)
        self.trace.mark('MATH');self.trace.note_tts(False)
        self.trace.mark('MATH',result='200');self.trace.finish()
        self.assertEqual(self.trace.records[0]['FALLBACK_REASON'],'TTS_QUEUE_REJECTED')
        self.assertFalse(self.trace.records[0]['TTS_RESPONSE_QUEUED'])

    def test_stale_async_tts_cannot_mark_current_command(self):
        self.trace.arm(self.path)
        self.trace.begin('meo meo đọc bảng nhân 2','đọc bảng nhân 2',True,True,False)
        self.trace.owner=-1;self.trace.note_tts(True);self.trace.owner=None
        self.trace.finish();self.assertFalse(self.trace.records[0]['TTS_RESPONSE_QUEUED'])


if __name__=='__main__':unittest.main()
