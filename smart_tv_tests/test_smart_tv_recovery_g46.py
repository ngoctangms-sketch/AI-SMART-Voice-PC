import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock,patch
from smart_tv_audio import SpeechOutput,VietnameseVoiceUnavailable
from smart_tv_safety import ConfirmationGate,protected_action


class AudioRecoveryTests(unittest.TestCase):
    def test_worker_survives_network_and_missing_local_voice_then_recovers(self):
        output=SpeechOutput()
        async def broken(*args):raise OSError('private server response')
        async def good(*args):return None
        with patch.object(output,'_speak_segments',side_effect=broken) as synth,patch.object(output,'_local_fallback',side_effect=VietnameseVoiceUnavailable()):
            try:
                output.say('fixed first test')
                until=time.monotonic()+2
                while output.busy and time.monotonic()<until:time.sleep(.01)
                self.assertFalse(output.busy);self.assertEqual(output.last_error_category,'TTS_VI_UNAVAILABLE')
                self.assertTrue(output.thread.is_alive())
                synth.side_effect=good;output.say('fixed recovery test')
                until=time.monotonic()+2
                while output.busy and time.monotonic()<until:time.sleep(.01)
                self.assertFalse(output.busy);self.assertEqual(synth.call_count,2)
            finally:self.assertTrue(output.close())
        self.assertFalse(output.playback_active.is_set());self.assertEqual(output.queue.unfinished_tasks,0)

    def test_close_during_synthesis_cancels_without_playback_or_fallback(self):
        import threading
        entered=threading.Event()
        async def delayed(*args):entered.set();await asyncio.sleep(60)
        output=SpeechOutput()
        with patch.object(output,'_synthesize',side_effect=delayed),patch.object(output,'_play') as play,patch.object(output,'_local_fallback') as fallback:
            output.say('fixed test')
            self.assertTrue(entered.wait(2));self.assertTrue(output.close())
            play.assert_not_called();fallback.assert_not_called()
        self.assertFalse(output.busy);self.assertIsNone(output.loop);self.assertIsNone(output.task)
        with patch.object(output,'start') as start:output.say('after close')
        start.assert_not_called()

    def test_generation_success_is_separate_from_player_completion(self):
        output=SpeechOutput()
        async def synth(text,filename,generation):Path(filename).write_bytes(b'\xff\xfb\x90\0'+b'\0'*1024)
        with tempfile.TemporaryDirectory() as directory,patch.object(output,'_synthesize_edge',side_effect=synth):
            asyncio.run(output._synthesize('fixed Vietnamese test',str(Path(directory)/'voice.mp3'),0))
        self.assertEqual(output.synthesis_status,'PASS');self.assertEqual(output.player_status,'NOT_VERIFIED')

    def test_player_error_is_reported_and_never_sticks_microphone_gate(self):
        output=SpeechOutput();process=Mock();process.wait.return_value=2;process.poll.return_value=2
        with patch('smart_tv_audio.subprocess.Popen',return_value=process),self.assertRaises(RuntimeError):
            output._play_process(['fake-player'],0)
        self.assertEqual(output.player_status,'ERROR');self.assertEqual(output.last_error_category,'TTS_PLAYBACK')
        self.assertFalse(output.playback_active.is_set());self.assertIsNone(output.process)


class ConfirmationTests(unittest.TestCase):
    def test_shutdown_requires_no_confirmation(self):
        gate=ConfirmationGate()
        decision=gate.consider('tắt máy tính')
        self.assertEqual(decision.argv,('shutdown.exe','/s','/t','10'))
        self.assertIn('Đang tắt máy tính',decision.message)

    def test_sensitive_requests_require_exact_one_shot_confirmation(self):
        clock=[100.];gate=ConfirmationGate(clock=lambda:clock[0])
        decision=gate.consider('khởi động lại máy tính')
        self.assertFalse(decision.argv)
        self.assertTrue(gate.consider('xác nhận khởi động lại máy').argv)
        self.assertFalse(gate.consider('xác nhận khởi động lại máy').argv)

    def test_wrong_expired_or_embedded_requests_do_not_run(self):
        clock=[0.];gate=ConfirmationGate(clock=lambda:clock[0])
        gate.consider('dọn thùng rác');self.assertFalse(gate.consider('xác nhận tắt máy').argv)
        gate.consider('khóa máy');clock[0]=61
        self.assertFalse(gate.consider('xác nhận khóa máy').argv)
        self.assertFalse(protected_action('giải thích tại sao tắt máy tính'))
        self.assertFalse(protected_action('tắt máy tính & calc.exe'))

    def test_fixed_argv_contains_no_spoken_text(self):
        gate=ConfirmationGate()
        gate.consider('khởi động lại máy tính')
        self.assertEqual(gate.consider('xác nhận khởi động lại máy').argv,('shutdown.exe','/r','/t','10'))
