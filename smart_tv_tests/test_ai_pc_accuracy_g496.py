"""G4.9.6: độ chính xác khi ra lệnh. Offline; không mở mic, loa, trình duyệt hay ứng dụng thật."""
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import test_smart_tv_controller as fixtures
from smart_tv_voice import extract_wake_command, google_recognition, inspect_wake


class WakeVariantTests(unittest.TestCase):
    def test_new_spoken_variants_and_address_words_are_accepted(self):
        for phrase in ('mêu mêu mở OLM','mều mều mở OLM','miêu miêu mở OLM','meo mêu mở OLM',
                       'ơi meo meo mở OLM','ê meo meo mở OLM','alo meo meo mở OLM','à, meo meo mở OLM',
                       'này meo meo mở OLM','Mèo mèo ơi, mở OLM'):
            with self.subTest(phrase=phrase):
                self.assertEqual(extract_wake_command(phrase),'mở olm')

    def test_previous_safety_boundaries_still_hold(self):
        for phrase in ('meo meow mở OLM','meomeow mở OLM','đừng meo meo mở OLM','video nói meo meo mở OLM',
                       'ơi ơi meo meo mở OLM','mều mở OLM','mèo và mèo mở OLM','eo eo mở OLM','alomeo meo mở OLM'):
            with self.subTest(phrase=phrase):
                self.assertIsNone(extract_wake_command(phrase))
        self.assertIsNone(inspect_wake('ê meo meo đừng mở YouTube').command)


class AlternativeHypothesisTests(unittest.TestCase):
    def rec(self,*transcripts,confidence=.8):
        rows=[{'transcript':t} for t in transcripts];rows[0]['confidence']=confidence
        return google_recognition({'alternative':rows})

    def test_misheard_wake_uses_alternative_with_identical_command(self):
        r=self.rec('bèo bèo mở OLM','meo meo mở OLM')
        self.assertEqual((r.text,r.confidence,r.alternative_index),('meo meo mở olm',.8,1))
        r=self.rec('mèo mở YouTube','meo meo mở YouTube')
        self.assertEqual(r.text,'meo meo mở youtube')
        r=self.rec('bèo bèo','meo meo')
        self.assertEqual(r.text,'meo meo')

    def test_alternative_never_changes_the_command_or_rescues_embedded_speech(self):
        for top,other in (('phim đang chiếu','meo meo tắt tiếng'),('bèo bèo mở YouTube','meo meo mở OLM'),
                          ('video nói mèo mở OLM','meo meo mở OLM'),('ok','meo meo'),
                          ('tivi tivi mở OLM','meo meo mở OLM'),('con mèo kêu','meo meo')):
            with self.subTest(top=top):
                r=self.rec(top,other)
                self.assertEqual((r.raw_text,r.alternative_index),(top,0))

    def test_first_hypothesis_with_wake_is_kept_and_alternatives_are_limited(self):
        r=self.rec('meo meo mở Netflix','meo meo mở OLM')
        self.assertEqual((r.text,r.alternative_index),('meo meo mở netflix',0))
        r=self.rec('a','b','c','d','meo meo')
        self.assertEqual(r.raw_text,'a');self.assertEqual(len(r.alternatives),4)


class RoutingAccuracyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)

    def setUp(self):
        fixtures.ControllerTests.setUp(self);self.app.CONVERSATION.clear()
        self.dispatcher=Mock()
        for name,value in (('APPLICATION_DISPATCHER',self.dispatcher),('_pending_app_confirmation',None),
                           ('_last_recognition_confidence',None),('_last_recognition_alternative',False)):
            patcher=patch.object(self.app,name,value);patcher.start();self.addCleanup(patcher.stop)

    def route(self,*transcripts,confidence=.95):
        rows=[{'transcript':t} for t in transcripts];rows[0]['confidence']=confidence
        recognition=google_recognition({'alternative':rows})
        ticket=self.app.VOICE_GATE.begin_audio((transcripts[0]+str(self.app.VOICE_GATE.sequence)).encode(),self.app.SPEECH_OUTPUT.capture_epoch)
        command,reason=self.app.recognized_command(recognition,ticket,time.monotonic()+20)
        if command is not None:
            self.app.execute_smart_tv_command(command,wake_authorized=inspect_wake(recognition.text).matched)
        return command,reason

    def spoken(self):
        return ' '.join(str(c.args[0]) for c in self.speak.call_args_list)

    def test_confident_request_launches_without_question(self):
        self.route('meo meo mở Netflix',confidence=.95)
        self.assertEqual(self.dispatcher.submit.call_args.args[0].target,'netflix')
        self.assertIsNone(self.app._pending_app_confirmation)

    def test_app_name_from_alternative_asks_then_launches_on_yes(self):
        command,_=self.route('meo meo mở nét lích','meo meo mở Netflix',confidence=.9)
        self.assertEqual(command,'mở netflix')
        self.dispatcher.submit.assert_not_called();self.browser.assert_not_called()
        self.assertIn('Em nghe là mở Netflix',self.spoken())
        self.route('meo meo đúng rồi')
        self.assertEqual(self.dispatcher.submit.call_args.args[0].target,'netflix')
        self.assertIsNone(self.app._pending_app_confirmation)

    def test_low_confidence_asks_and_no_cancels(self):
        self.route('meo meo mở Netflix',confidence=.5)
        self.dispatcher.submit.assert_not_called()
        self.route('meo meo không')
        self.dispatcher.submit.assert_not_called();self.browser.assert_not_called()
        self.assertIn('Em đã hủy',self.spoken())
        self.route('meo meo đúng rồi')  # câu hỏi đã hết
        self.dispatcher.submit.assert_not_called()

    def test_confirmation_needs_wake_word_and_expires(self):
        self.route('meo meo mở Netflix',confidence=.5)
        self.route('đúng rồi')
        self.dispatcher.submit.assert_not_called()
        self.app._pending_app_confirmation=('mở Netflix',time.monotonic()-1)
        self.route('meo meo đúng rồi')
        self.dispatcher.submit.assert_not_called()

    def test_new_command_replaces_pending_question(self):
        self.route('meo meo mở Netflix',confidence=.5)
        self.route('meo meo mở ChatGPT',confidence=.95)
        self.assertEqual(self.dispatcher.submit.call_args.args[0].target,'chatgpt')
        self.dispatcher.submit.reset_mock()
        self.route('meo meo đúng rồi')
        self.dispatcher.submit.assert_not_called()

    def test_unknown_alternative_or_non_open_command_is_untouched(self):
        command,_=self.route('meo meo mở nét lích','meo meo mở xê vê')
        self.assertEqual(command,'mở nét lích')
        command,_=self.route('meo meo tăng âm lượng','meo meo mở Netflix')
        self.assertEqual(command,'tăng âm lượng')
        self.dispatcher.submit.assert_not_called()


class CaptureFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)

    def test_short_noise_is_not_sent_but_speech_and_unknown_sources_are(self):
        app=self.app
        with patch.object(app,'_short_audio_last_log',time.monotonic()),patch.object(app,'_pending_app_confirmation',None):
            app.CONVERSATION.clear()
            self.assertTrue(app.too_little_speech(SimpleNamespace(voiced_seconds=.1),0.))
            self.assertTrue(app.too_little_speech(SimpleNamespace(voiced_seconds=.2),0.))
            self.assertFalse(app.too_little_speech(SimpleNamespace(voiced_seconds=.3),0.))
            self.assertFalse(app.too_little_speech(SimpleNamespace(),0.))
            # Câu trả lời ngắn khi đang trong phiên nối tiếp.
            self.assertFalse(app.too_little_speech(SimpleNamespace(voiced_seconds=.2),time.monotonic()+10))
            self.assertTrue(app.too_little_speech(SimpleNamespace(voiced_seconds=.1),time.monotonic()+10))

    def test_noise_threshold_follows_background_level_slowly(self):
        app=self.app
        with patch.object(app,'DYNAMIC_THRESHOLD',500.),patch.object(app,'_last_noise_recalibration',0.), \
             patch.object(app,'_NOISE_LEVELS',app.deque(maxlen=300)):
            app._NOISE_LEVELS.extend([2000.]*150)
            self.assertFalse(app.recalibrate_noise_level(1000.))  # chưa đủ mẫu
            app._NOISE_LEVELS.extend([2000.]*150)
            self.assertTrue(app.recalibrate_noise_level(1000.))
            self.assertEqual(app.DYNAMIC_THRESHOLD,1425.)
            self.assertFalse(app.recalibrate_noise_level(1010.))  # chưa đến 30 giây
            app._NOISE_LEVELS.clear();app._NOISE_LEVELS.extend([0.]*300)
            self.assertTrue(app.recalibrate_noise_level(1031.))
            self.assertGreaterEqual(app.DYNAMIC_THRESHOLD,450.)


if __name__=='__main__':unittest.main()
