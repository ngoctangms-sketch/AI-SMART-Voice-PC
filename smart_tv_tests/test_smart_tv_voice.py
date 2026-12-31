import io
import json
from pathlib import Path
import subprocess
import threading
import time
import unicodedata
import unittest
from unittest.mock import Mock, patch

from smart_tv_audio import SpeechOutput
from smart_tv_controls import (ControlDispatcher, ControlEvent, ControlExecutor, ControlIntent,
                               ControlResult, PersistentWindowsControlBackend, parse_control_command)
from smart_tv_voice import (Recognition, VoiceGate, capture_blocked, extract_wake_command,
                            google_recognition)
import test_smart_tv_controller as fixtures


class WakeTests(unittest.TestCase):
    def test_valid_wake_variants_and_unicode(self):
        for text in ('Meo meo mở YouTube','mèo mèo mở YouTube','Meomeo mở YouTube',
                     'này meo meo mở YouTube','  meo   meo, mở YouTube ',
                     unicodedata.normalize('NFD','mèo mèo mở YouTube')):
            self.assertEqual(extract_wake_command(text),'mở youtube')

    def test_invalid_or_embedded_wake_never_admits_a_control(self):
        for text in ('eo eo tạm dừng phim','meo mở tab mới','video nói meo meo tắt tiếng',
                     'tạm dừng phim','meo meow mở Netflix','meomeow mở YouTube','mèo kêu meo meo cuộn xuống'):
            self.assertIsNone(extract_wake_command(text))

    def test_wake_only_is_still_supported(self):
        self.assertEqual(extract_wake_command('Meo meo!'),'')

    def test_new_media_intents_do_not_open_or_search_youtube(self):
        for text,action in (('tạm dừng YouTube','video_pause'),('bật toàn màn hình video','video_fullscreen'),
                            ('video tiếp theo','video_next'),('thoát toàn màn hình video','video_exit_fullscreen')):
            self.assertEqual(parse_control_command(text),ControlIntent(action))
        for text in ('mở YouTube','YouTube có gì hay?','đọc tin tức','tìm Google video tiếp theo'):
            self.assertIsNone(parse_control_command(text))

    def test_unsupported_service_commands_are_consumed_without_using_youtube_keys(self):
        for text in ('tạm dừng Netflix','phát tiếp trên VieON','tua tới 10 giây trên HBO Max','hãy tạm dừng Netflix nhé'):
            intent=parse_control_command(text)
            self.assertEqual(intent,ControlIntent('unsupported_player'))
            backend=Mock()
            self.assertFalse(ControlExecutor(backend).execute(intent).performed)
            backend.foreground.assert_not_called();backend.perform.assert_not_called()
        self.assertEqual(parse_control_command('tạm dừng phim trên YouTube'),ControlIntent('video_pause'))


class RecognitionTests(unittest.TestCase):
    def test_missing_confidence_is_none_not_a_fabricated_default(self):
        self.assertIsNone(google_recognition({'alternative':[{'transcript':'meo meo cuộn xuống'}]}).confidence)

    def test_actual_confidence_is_kept(self):
        self.assertEqual(google_recognition({'alternative':[{'transcript':'MEo meo', 'confidence':.82}]}),Recognition('meo meo',.82))

    def test_first_hypothesis_is_not_replaced_by_an_alternative_with_a_wake_word(self):
        result={'alternative':[{'transcript':'phim đang chiếu'},{'transcript':'meo meo tắt tiếng','confidence':.99}]}
        self.assertEqual(google_recognition(result).text,'phim đang chiếu')

    def test_malformed_recognition_and_non_final_results_fail(self):
        for value in ('text',{},[],{'alternative':[]},{'alternative':[{}]},
                      {'alternative':[{'transcript':'x'}],'final':False}):
            with self.assertRaises(ValueError):google_recognition(value)

    def test_invalid_confidence_is_not_invented(self):
        for confidence in (True,'0.9',-1,2,float('nan'),float('inf')):
            self.assertIsNone(google_recognition({'alternative':[{'transcript':'x','confidence':confidence}]}).confidence)


class VoiceGateTests(unittest.TestCase):
    def setUp(self):
        self.now=100.
        self.gate=VoiceGate(clock=lambda:self.now)
        self.ticket=self.gate.begin_audio(b'audio-one',4)

    def test_same_audio_is_admitted_once(self):
        self.assertIsNone(self.gate.begin_audio(b'audio-one',4))

    def test_new_audio_of_the_same_spoken_command_is_allowed_immediately(self):
        other=self.gate.begin_audio(b'audio-two',4)
        self.assertNotEqual(other.identity,self.ticket.identity)

    def test_audio_cache_is_bounded_and_expires(self):
        for index in range(100):self.gate.begin_audio(str(index).encode(),4)
        self.assertLessEqual(len(self.gate.audio_seen),32)
        self.now+=31
        self.assertIsNotNone(self.gate.begin_audio(b'audio-one',4))

    def test_tts_overlap_or_speech_epoch_change_rejects(self):
        for epoch,busy in ((4,True),(5,False)):
            self.assertTrue(self.gate.rejection(Recognition('meo meo tạm dừng phim'),self.ticket,epoch,busy,0))

    def test_low_confidence_rejects_but_missing_confidence_is_allowed(self):
        self.assertTrue(self.gate.rejection(Recognition('meo meo tắt tiếng',.1),self.ticket,4,False,0))
        self.assertEqual(self.gate.rejection(Recognition('meo meo tắt tiếng'),self.ticket,4,False,0),'')

    def test_recent_tts_text_echo_is_rejected(self):
        self.gate.remember_tts('Anh có thể nói meo meo tạm dừng phim để thử.')
        self.assertTrue(self.gate.rejection(Recognition('meo meo tạm dừng phim'),self.ticket,4,False,99))

    def test_tts_text_does_not_block_later_deliberate_repetition(self):
        self.gate.remember_tts('meo meo tạm dừng phim')
        self.assertEqual(self.gate.rejection(Recognition('meo meo tạm dừng phim'),self.ticket,4,False,97),'')

    def test_capture_block_is_short_and_does_not_lock_mic_indefinitely(self):
        output=Mock(busy=False,last_finished=100)
        self.assertTrue(capture_blocked(output,100.1))
        self.assertFalse(capture_blocked(output,100.13))
        output.busy=True
        self.assertTrue(capture_blocked(output,102))

    def test_queueing_tts_and_cancel_advance_capture_epoch(self):
        output=SpeechOutput()
        with patch.object(output,'start'):
            output.say('Test')
        self.assertEqual(output.capture_epoch,1)
        output.cancel()
        self.assertEqual(output.capture_epoch,2)

    def test_silent_tts_synthesis_does_not_block_microphone(self):
        output=SpeechOutput()
        with patch.object(output,'start'):
            output.say('Đang chuẩn bị lời đọc')
        self.assertTrue(output.busy)
        self.assertFalse(capture_blocked(output,time.monotonic()))
        output.cancel()

    def test_actual_owned_playback_blocks_capture_and_has_a_short_tail(self):
        output=SpeechOutput()
        entered,release=threading.Event(),threading.Event()
        process=Mock();process.poll.return_value=0
        def wait(**kwargs):entered.set();release.wait(2);return 0
        process.wait.side_effect=wait
        with patch('smart_tv_audio.subprocess.Popen',return_value=process):
            thread=threading.Thread(target=output._play_process,args=(['mock-player'],0))
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                self.assertTrue(capture_blocked(output,time.monotonic()))
            finally:
                release.set();thread.join(2)
        self.assertTrue(capture_blocked(output,time.monotonic()))
        output.echo_until=0
        self.assertFalse(capture_blocked(output,time.monotonic()))

    def test_player_cleanup_error_cannot_leave_microphone_permanently_blocked(self):
        output=SpeechOutput()
        process=Mock();process.poll.return_value=None
        process.wait.side_effect=subprocess.TimeoutExpired('mock-player',1)
        with patch('smart_tv_audio.subprocess.Popen',return_value=process):
            with self.assertRaises(subprocess.TimeoutExpired):output._play_process(['mock-player'],0,timeout=1)
        self.assertFalse(output.playback_active.is_set());self.assertIsNone(output.process)


class EventTests(unittest.TestCase):
    def setUp(self):
        self.backend=Mock()
        self.backend.perform.return_value=ControlResult(True,'mock')
        self.executor=ControlExecutor(self.backend)
        self.intent=ControlIntent('volume_up')
        self.deadline=time.time()+10

    def test_same_event_never_executes_twice_even_if_text_changes(self):
        event=ControlEvent('audio-1',123,self.deadline)
        self.executor.execute(self.intent,event)
        self.assertTrue(self.executor.execute(ControlIntent('volume_down'),event).duplicate)
        self.backend.perform.assert_called_once()

    def test_new_audio_events_allow_rapid_intentional_repeat(self):
        for index in range(3):
            self.assertTrue(self.executor.execute(self.intent,ControlEvent(str(index),123,self.deadline)).performed)
        self.assertEqual(self.backend.perform.call_count,3)

    def test_expired_event_cannot_send_keys(self):
        self.assertFalse(self.executor.execute(self.intent,ControlEvent('old',123,time.time()-1)).performed)
        self.backend.perform.assert_not_called()

    def test_capture_foreground_is_used_without_retargeting(self):
        self.executor.execute(self.intent,ControlEvent('one',123,self.deadline))
        self.backend.foreground.assert_not_called()
        self.backend.perform.assert_called_once_with(self.intent,123,deadline=self.deadline)

    def test_failed_event_is_not_replayed_because_outcome_may_be_uncertain(self):
        self.backend.perform.return_value=ControlResult(False,'timeout')
        event=ControlEvent('one',123,self.deadline)
        self.executor.execute(self.intent,event);self.executor.execute(self.intent,event)
        self.backend.perform.assert_called_once()

    def test_submit_does_not_wait_for_a_slow_native_action(self):
        entered,release=threading.Event(),threading.Event()
        def slow(*args,**kwargs):
            entered.set();release.wait(2);return ControlResult(True,'mock')
        self.backend.perform.side_effect=slow
        dispatcher=ControlDispatcher(self.executor)
        try:
            dispatcher.submit(self.intent,ControlEvent('one',123,self.deadline))
            self.assertTrue(entered.wait(1))
            dispatcher.submit(ControlIntent('scroll_down'),ControlEvent('two',123,self.deadline))
            self.assertEqual(dispatcher.queue.qsize(),1)
        finally:
            release.set();dispatcher.queue.join();dispatcher.close()

    def test_queue_full_drops_without_running_on_the_microphone_thread(self):
        dispatcher=ControlDispatcher(self.executor)
        with patch.object(dispatcher,'start'):
            for index in range(4):dispatcher.submit(self.intent,ControlEvent(str(index),123,self.deadline))
            result=dispatcher.submit(self.intent,ControlEvent('overflow',123,self.deadline))
        self.assertFalse(result.performed)
        self.backend.perform.assert_not_called()


class HostTests(unittest.TestCase):
    def test_persistent_protocol_reuses_one_process_and_no_shell(self):
        process=Mock()
        process.poll.return_value=None
        process.stdout=io.StringIO('{"ready":true}\n{"performed":true,"reason":"one"}\n{"performed":true,"reason":"two"}\n')
        process.stdin=io.StringIO()
        backend=PersistentWindowsControlBackend()
        with patch('smart_tv_controls.subprocess.Popen',return_value=process) as popen:
            self.assertTrue(backend.perform(ControlIntent('new_tab'),123).performed)
            self.assertTrue(backend.perform(ControlIntent('scroll_down'),123).performed)
            self.assertEqual(popen.call_count,1)
            args,kwargs=popen.call_args
            self.assertIn('-Persistent',args[0]);self.assertNotIn('shell',kwargs)
            self.assertEqual(len(process.stdin.getvalue().splitlines()),2)
            backend.close()

    def test_bad_host_response_is_not_success_and_is_never_retried(self):
        backend=PersistentWindowsControlBackend()
        backend.process=Mock()
        backend.process.stdin=io.StringIO()
        with patch.object(backend,'_start'),patch.object(backend,'_receive',side_effect=TimeoutError()),patch.object(backend,'close') as close:
            self.assertFalse(backend.perform(ControlIntent('close_tab'),123).performed)
        self.assertEqual(len(backend.process.stdin.getvalue().splitlines()),1)
        close.assert_called_once()

    def test_actual_media_policy_and_dispatch_are_tested_without_windows_actions(self):
        root=Path(__file__).resolve().parent.parent
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
                               '-File',str(Path(__file__).with_name('media_policy_checks.ps1')),
                               '-Helper',str(root/'smart_tv_control_host.ps1')],
                              capture_output=True,encoding='utf-8-sig',timeout=10,creationflags=0x08000000)
        self.assertEqual(result.returncode,0,result.stderr)
        report=json.loads(result.stdout)
        self.assertGreaterEqual(report['passed'],20)
        self.assertFalse(report['hardware_actions']);self.assertFalse(report['video_played'])


class VoiceRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp=fixtures.ControllerTests.setUp

    def test_low_confidence_and_tts_overlap_never_reach_dispatch(self):
        app=self.app
        gate=VoiceGate()
        ticket=gate.begin_audio(b'fake',0)
        with patch.object(app,'VOICE_GATE',gate),patch.object(app.SPEECH_OUTPUT,'capture_epoch',0):
            command,reason=app.recognized_command(Recognition('meo meo tăng âm lượng',.1),ticket,0)
        self.assertIsNone(command);self.assertTrue(reason);self.control.assert_not_called()

    def test_followup_without_wake_cannot_control_but_weather_still_can_answer(self):
        app=self.app
        ticket=app.VOICE_GATE.begin_audio(b'unique-followup-'+str(time.time_ns()).encode(),app.SPEECH_OUTPUT.capture_epoch)
        self.assertIsNone(app.recognized_command(Recognition('tạm dừng YouTube'),ticket,time.monotonic()+10)[0])
        self.assertEqual(app.recognized_command(Recognition('hôm nay bao nhiêu độ'),ticket,time.monotonic()+10)[0],'hôm nay bao nhiêu độ')

    def test_new_controls_never_call_search_tts_or_open_a_browser(self):
        for command in ('tạm dừng YouTube','video tiếp theo','bật toàn màn hình video','thoát toàn màn hình video'):
            self.app.execute_smart_tv_command(self.app.extract_command('Meo meo '+command))
        self.assertEqual(self.control.call_count,4)
        self.speak.assert_not_called();self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_unsupported_player_request_does_not_fall_through_to_search(self):
        self.app.execute_smart_tv_command('tạm dừng Netflix')
        self.control.assert_called_once_with(ControlIntent('unsupported_player'))
        self.speak.assert_not_called();self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_voice_control_is_queued_and_does_not_run_native_on_capture_thread(self):
        dispatcher=Mock();dispatcher.submit.return_value=ControlResult(False,'queued')
        event=ControlEvent('one',123,time.time()+10)
        with patch.object(self.app,'CONTROL_DISPATCHER',dispatcher):
            self.app.execute_smart_tv_command('tạm dừng phim',control_event=event)
        dispatcher.submit.assert_called_once_with(ControlIntent('video_pause'),event)
        self.control.assert_not_called();self.speak.assert_not_called()

    def test_capture_discards_chunks_from_before_a_tts_epoch_change(self):
        import numpy as np
        import wave
        app=self.app
        output=Mock(capture_epoch=0,busy=False,last_finished=0)
        old=np.full(1600,15000,dtype=np.int16).tobytes()
        fresh=np.full(1600,1000,dtype=np.int16).tobytes()
        silence=np.zeros(1600,dtype=np.int16).tobytes()
        chunks=iter([(old,0,100.,15000.)]+[(fresh,1,100.2,1000.)]+[(silence,1,100.4+i*.2,0.) for i in range(8)])
        class AudioQueue:
            def __init__(self,**kwargs):pass
            def empty(self):return True
            def get(self,**kwargs):
                value=next(chunks)
                if value[1]==0:output.capture_epoch=1
                return value
        stream=Mock();stream.__enter__=Mock(return_value=stream);stream.__exit__=Mock(return_value=False)
        with patch.object(app,'SPEECH_OUTPUT',output),patch.object(app.queue,'Queue',AudioQueue),\
             patch.object(app.sd,'RawInputStream',return_value=stream),\
             patch.object(app.time,'monotonic',return_value=100.),\
             patch.object(app.CONTROL_EXECUTOR.backend,'foreground',return_value=123):
            captured=app.listen_dynamically(0)
        with wave.open(captured) as wav:pcm=np.frombuffer(wav.readframes(wav.getnframes()),dtype=np.int16)
        self.assertNotIn(15000,pcm);self.assertIn(1000,pcm)
        self.assertEqual(captured.capture_epoch,1);self.assertEqual(captured.foreground_hwnd,123)

    def test_muted_callbacks_keep_microphone_watchdog_alive(self):
        import queue
        import threading
        app = self.app
        clock = [100.]
        stop = threading.Event()
        output = Mock(capture_epoch=0, busy=True, last_finished=0.)
        stream = Mock()
        stream.__exit__ = Mock(return_value=False)
        def open_stream(**kwargs):
            def enter():
                clock[0] += 4.
                kwargs['callback'](bytes(3200), 1600, None, None)
                output.busy = False
                return stream
            stream.__enter__ = Mock(side_effect=enter)
            return stream
        def empty(**kwargs):
            stop.set()
            raise queue.Empty
        chunks = Mock()
        chunks.empty.return_value = True
        chunks.get.side_effect = empty
        with patch.object(app, 'SPEECH_OUTPUT', output), patch.object(app.queue, 'Queue', return_value=chunks), \
             patch.object(app.sd, 'RawInputStream', side_effect=open_stream), \
             patch.object(app.time, 'monotonic', side_effect=lambda: clock[0]):
            self.assertIsNone(app.listen_dynamically(0, stop_event=stop))
        chunks.put_nowait.assert_not_called()


if __name__=='__main__':unittest.main()
