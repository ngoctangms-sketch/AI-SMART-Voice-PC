"""Synthetic STT -> real production admission/dispatcher -> calculator/TTS, no UI/network."""
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock,patch
import test_smart_tv_controller as fixtures
import smart_tv_conversation as conversation_module
from smart_tv_audio import SpeechOutput
from smart_tv_diagnostics import Diagnostics
from smart_tv_input import RecognitionResult
from smart_tv_math import normalize_math_command
from smart_tv_math_trace import MathRouteTrace
from smart_tv_voice import google_recognition


class ProductionMathDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ControllerTests.setUpClass.__func__(cls)
        cls.real_speak=staticmethod(cls.app.speak)

    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.app.CONVERSATION.clear();self.app.MATH_TRACE=MathRouteTrace()
        self.app._runtime_stop.clear();self.app._info_stop.clear()
        self.speak.return_value=True

    def route(self,raw):
        app=self.app
        recognition=google_recognition({'alternative':[{'transcript':raw,'confidence':.99}]})
        ticket=app.VOICE_GATE.begin_audio((raw+str(app.VOICE_GATE.sequence)).encode(),app.SPEECH_OUTPUT.capture_epoch)
        command,rejection=app.recognized_command(recognition,ticket,0)
        self.assertFalse(rejection);self.assertIsNotNone(command)
        app.execute_smart_tv_command(command,wake_authorized=app.inspect_wake(raw).matched)
        return command

    def test_all_eight_requested_transcripts_use_calculator_not_any_fallback(self):
        examples=[('meo meo 50 nhân 4 bằng bao nhiêu',200),('meo meo 50 x 4',200),
                  ('meo meo 50*4',200),('meo meo năm mươi nhân bốn',200),
                  ('meo meo 5 nhân 5 bằng bao nhiêu',25),('meo meo 125 cộng 375',500),
                  ('meo meo 100 chia 4',25),('meo meo 25 phần trăm của 800',200)]
        for raw,value in examples:
            with self.subTest(raw=raw):
                self.app.CONVERSATION.clear()
                with patch.object(conversation_module,'calculate',wraps=conversation_module.calculate) as calculator,patch.object(self.app,'request_conversation') as chat,patch.object(self.app,'handle_web_command') as web,patch.object(self.app,'search_and_speak_answer') as search:
                    command=self.route(raw)
                    calculator.assert_called_once_with(normalize_math_command(command),None)
                    self.assertEqual(self.app.CONVERSATION.last_result,Decimal(value))
                    self.assertIn(str(value),self.speak.call_args.args[0])
                    web.assert_not_called();search.assert_not_called();chat.assert_not_called()
        self.browser.assert_not_called();self.request_information.assert_not_called();self.control.assert_not_called()

    def test_punctuation_fillers_spoken_x_and_unicode_use_real_dispatcher(self):
        examples=[('Mèo mèo, 50 nhân 4 bằng bao nhiêu?',200),
                  ('meo meo năm mươi x bốn',200),('meo meo cho anh hỏi 50 nhân 4 bằng bao nhiêu',200),
                  ('meo meo giúp anh 50 nhân 4 nhé',200),('meo meo hãy tính giúp anh năm mươi dấu nhân bốn bằng bao nhiêu ạ',200),
                  ('meo meo ５０ × ４',200),('meo meo 50, nhân 4',200),('meo meo 1,25 nhân 4',5),
                  ('meo meo 5 cộng 3 nhân 2',11),('meo meo hai mươi lần ba',60)]
        for raw,value in examples:
            with self.subTest(raw=raw):
                self.route(raw);self.assertEqual(self.app.CONVERSATION.last_result,Decimal(value))
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_math_wins_over_shadowing_alias_without_deleting_the_alias(self):
        app=self.app;app.SMART_MEMORY['custom_web']['nhân']='https://www.google.com'
        self.route('meo meo 50 nhân 4 bằng bao nhiêu')
        self.assertEqual(app.CONVERSATION.last_result,Decimal(200));self.browser.assert_not_called()
        self.assertIn('nhân',app.SMART_MEMORY['custom_web'])
        app.execute_smart_tv_command('mở nhân')
        self.browser.assert_called_once()  # Explicit website alias still works.

    def test_multiturn_200_40_100_updates_only_successful_math(self):
        self.route('meo meo 50 nhân 4')
        self.route('chia tiếp cho 5');self.assertEqual(self.app.CONVERSATION.last_result,Decimal(40))
        self.route('meo meo 1 chia 0')
        self.assertEqual(self.app.CONVERSATION.last_result,Decimal(40))
        self.route('cộng thêm 60');self.assertEqual(self.app.CONVERSATION.last_result,Decimal(100))
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_invalid_ambiguous_unsupported_and_injected_math_stays_local(self):
        for raw in ('meo meo 1 chia 0','meo meo 50 nhân','meo meo tính hai ba','meo meo tính sin 30',
                    'meo meo giúp anh tính sin 30','meo meo 5 mod 2','meo meo 1.000 cộng 2',
                    'meo meo 5+__import__(os)','meo meo 5+5 rồi mở YouTube'):
            with self.subTest(raw=raw):
                before=self.speak.call_count;self.route(raw)
                self.assertEqual(self.speak.call_count,before+1)
        self.browser.assert_not_called();self.request_information.assert_not_called();self.control.assert_not_called()

    def test_calculator_exception_does_not_fall_back_to_search(self):
        with patch.object(conversation_module,'calculate',side_effect=RuntimeError('private details')):
            self.route('meo meo 50*4')
        self.assertIn('Bộ tính',self.speak.call_args.args[0])
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_real_speak_calls_real_queue_without_network_or_playback(self):
        output=SpeechOutput()
        with patch.object(output,'start'),patch.object(self.app,'SPEECH_OUTPUT',output),patch.object(self.app,'speak',self.real_speak):
            self.route('meo meo, 50 nhân 4 bằng bao nhiêu?')
            self.assertEqual(output.queue.qsize(),1)
            _,text=output.queue.get_nowait();output.queue.task_done()
            self.assertIn('200',text);self.assertIn('Dạ anh',text)
        self.assertTrue(output.close());self.browser.assert_not_called()

    def test_trace_records_real_enqueue_and_math_result_without_false_audio_claim(self):
        output=SpeechOutput()
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'trace.json';self.app.MATH_TRACE.arm(path)
            with patch.object(output,'start'),patch.object(self.app,'SPEECH_OUTPUT',output),patch.object(self.app,'speak',self.real_speak):
                self.route('meo meo, 50 nhân 4 bằng bao nhiêu?')
                record=json.loads(path.read_text(encoding='utf-8'))['records'][0]
                self.assertEqual(record['STT_TRANSCRIPT'],'meo meo, 50 nhân 4 bằng bao nhiêu?')
                self.assertEqual(record['NORMALIZED_COMMAND'],'50 nhân 4 bằng bao nhiêu')
                self.assertEqual(record['SELECTED_ROUTER'],'math');self.assertEqual(record['CALCULATOR_RESULT'],'200')
                self.assertTrue(record['TTS_ENQUEUED']);self.assertTrue(record['WAKE_WORD_MATCH'])
                self.assertNotIn('REAL_AUDIO_PLAYBACK',record)
                output.cancel()
        self.assertTrue(output.close())

    def test_closed_or_full_speech_queue_reports_not_enqueued_without_google(self):
        for mode in ('closed','full'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as directory:
                output=SpeechOutput();path=Path(directory)/'trace.json';self.app.MATH_TRACE.arm(path)
                if mode=='closed':output.close()
                else:
                    for _ in range(8):output.queue.put_nowait((0,'synthetic prior item'))
                with patch.object(output,'start'),patch.object(self.app,'invalidate_pending_answer'),patch.object(self.app,'SPEECH_OUTPUT',output),patch.object(self.app,'speak',self.real_speak):
                    self.route('meo meo 50*4')
                self.assertFalse(json.loads(path.read_text(encoding='utf-8'))['records'][0]['TTS_ENQUEUED'])
                self.assertTrue(output.close())
        self.browser.assert_not_called()

    def test_genuine_google_and_information_queries_do_not_invoke_calculator(self):
        for raw in ('meo meo tìm Google giá vàng hôm nay','meo meo tìm Google 50 nhân 4',
                    'meo meo tìm thông tin về trí tuệ nhân tạo','meo meo tình hình kinh tế hôm nay',
                    'meo meo một nhân vật nổi tiếng là ai'):
            with self.subTest(raw=raw),patch.object(conversation_module,'calculate',wraps=conversation_module.calculate) as calculator:
                before=self.browser.call_count+self.request_information.call_count
                self.route(raw);calculator.assert_not_called()
                self.assertGreater(self.browser.call_count+self.request_information.call_count,before)

    def test_no_wake_or_expired_session_cannot_calculate_or_run_windows(self):
        self.app.execute_smart_tv_command('50*4',wake_authorized=False)
        self.assertIsNone(self.app.CONVERSATION.last_result)
        self.route('meo meo 50*4');self.app.CONVERSATION.expires=time.monotonic()-1
        with patch.object(conversation_module,'calculate',wraps=conversation_module.calculate) as calculator:
            self.app.execute_smart_tv_command('chia tiếp cho 5',wake_authorized=False)
            self.app.execute_smart_tv_command('mở YouTube',wake_authorized=False)
            calculator.assert_not_called()
        self.browser.assert_not_called();self.control.assert_not_called()

    def test_real_main_consumes_simulated_stt_and_uses_production_dispatch_and_queue(self):
        app=self.app;output=SpeechOutput();captured=[]
        capture=Mock();capture.poll.return_value=None;capture.close.return_value=True
        stt=Mock();stt.close.return_value=True;polls=[0]
        def poll():
            polls[0]+=1
            if polls[0]>1:app._runtime_stop.set();return None
            ticket=Mock(identity='synthetic-mic-one',speech_epoch=output.capture_epoch)
            wav=Mock(foreground_hwnd=123,control_deadline=time.time()+2,vad_tail_ms=600)
            return RecognitionResult(1,{'alternative':[{'transcript':'meo meo, 50 nhân 4 bằng bao nhiêu?','confidence':.99}]},(ticket,wav),milliseconds=20)
        stt.poll.side_effect=poll
        real_say=output.say
        def say(text):
            accepted=real_say(text)
            if accepted:captured.append(text)
            return accepted
        with patch.object(app,'initialize_runtime',return_value=True),patch.object(app,'configure_microphone'),patch.object(app,'ResilientCapture',return_value=capture),patch.object(app,'RecognitionWorker',return_value=stt),patch.object(app,'play_startup_chime'),patch.object(app,'SPEECH_OUTPUT',output),patch.object(output,'start'),patch.object(output,'say',side_effect=say),patch.object(app,'speak',self.real_speak),patch.object(app,'close_chat_navigation'),patch.object(app,'close_conversation'),patch.object(app,'close_information',return_value=True),patch.object(app,'DIAGNOSTICS',Diagnostics()),patch.object(app,'_mutex',None),patch.object(app,'_hotkey_thread',None),patch.object(conversation_module,'calculate',wraps=conversation_module.calculate) as calculator:
            app.main()
            calculator.assert_called_once_with('50 nhân 4 bằng bao nhiêu',None)
        self.assertTrue(any('200' in text for text in captured))
        self.browser.assert_not_called();self.request_information.assert_not_called();self.control.assert_not_called()
        self.assertFalse(output.busy);capture.close.assert_called_once();stt.close.assert_called_once()
        app._runtime_stop.clear()
