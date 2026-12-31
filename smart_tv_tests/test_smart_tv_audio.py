import asyncio
import tempfile
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import threading
import time
import unittest
from unittest.mock import Mock, patch

from smart_tv_audio import SpeechOutput


class AudioTests(unittest.TestCase):
    def test_cancel_stops_only_owned_playback_and_clears_pending(self):
        output = SpeechOutput()
        process = Mock()
        process.poll.return_value = None
        output.process = process
        output.queue.put((0, 'old one'))
        output.queue.put((0, 'old two'))
        output.cancel()
        process.terminate.assert_called_once()
        self.assertEqual(output.queue.unfinished_tasks, 0)
        self.assertFalse(output.busy)

    def test_old_generation_cannot_launch_audio(self):
        output = SpeechOutput()
        output.cancel()
        with patch('subprocess.Popen') as popen:
            output._play_process(['fake-player'], 0)
        popen.assert_not_called()

    def test_cancel_during_synthesis_discards_old_response(self):
        entered, cancelled = threading.Event(), threading.Event()
        async def save(filename):
            entered.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise
        fake = Mock()
        fake.save = save
        output = SpeechOutput()
        with patch('smart_tv_audio.edge_tts.Communicate', return_value=fake), patch.object(output, '_play') as play, patch.object(output, '_local_fallback') as fallback:
            output.say('An old answer')
            self.assertTrue(entered.wait(timeout=2))
            self.assertTrue(output.busy)
            output.cancel()
            self.assertTrue(cancelled.wait(timeout=2))
            deadline = time.monotonic() + 2
            while output.busy and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(output.busy)
            play.assert_not_called()
            fallback.assert_not_called()

    def test_playback_timeout_kills_owned_player(self):
        import subprocess
        output = SpeechOutput()
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired('fake', 1), 0]
        with patch('subprocess.Popen', return_value=process):
            with self.assertRaises(subprocess.TimeoutExpired):
                output._play_process(['fake'], 0, timeout=1)
        process.kill.assert_called_once()
        self.assertIsNone(output.process)

    def test_windows_fallback_waits_for_audio_duration(self):
        output = SpeechOutput()
        with patch.object(Path, 'is_file', return_value=False), patch.object(output, '_play_process') as play:
            output._play('test.mp3', 0)
        args = play.call_args.args[0]
        self.assertIn('-STA', args)
        self.assertIn('NaturalDuration', args[-1])
        self.assertNotIn('Start-Sleep -Seconds 12', args[-1])

    def test_long_report_keeps_all_words_in_short_segments(self):
        text = ('Bản tin giá vàng cập nhật hôm nay. Mua vào 141 phẩy 3 triệu đồng một lượng; bán ra 144 phẩy 8 triệu đồng một lượng. ' * 8).strip()
        segments = SpeechOutput._segments(text)
        self.assertGreater(len(segments), 5)
        self.assertTrue(all(len(segment) <= 120 for segment in segments))
        self.assertEqual(' '.join(segments).split(), text.split())

    def test_no_audio_retries_then_plays_successfully(self):
        import edge_tts
        output = SpeechOutput()
        attempts = []
        class Communicate:
            def __init__(self, text, voice):
                pass
            async def save(self, filename):
                attempts.append(filename)
                if len(attempts) == 1:
                    raise edge_tts.exceptions.NoAudioReceived('test')
                Path(filename).write_bytes(b'\xff\xfb\x90\x00'+b'\0'*1024)
        with tempfile.TemporaryDirectory() as directory, patch('smart_tv_audio.edge_tts.Communicate', Communicate), patch.object(output, '_play') as play:
            remaining = ['test']
            asyncio.run(output._speak_segments('Bản tin kiểm tra.', directory, 0, remaining))
        self.assertEqual(len(attempts), 2)
        play.assert_called_once()
        self.assertEqual(remaining, [''])

    def test_synthesis_failure_is_bounded_to_two_attempts(self):
        import edge_tts
        output = SpeechOutput()
        attempts = []
        class Communicate:
            def __init__(self, text, voice):
                pass
            async def save(self, filename):
                attempts.append(filename)
                raise edge_tts.exceptions.NoAudioReceived('test')
        with tempfile.TemporaryDirectory() as directory, patch('smart_tv_audio.edge_tts.Communicate', Communicate), patch.object(output, '_play') as play:
            with self.assertRaises(edge_tts.exceptions.NoAudioReceived):
                asyncio.run(output._speak_segments('Bản tin kiểm tra.', directory, 0, ['test']))
        self.assertEqual(len(attempts), 2)
        play.assert_not_called()

    def test_vlc_failure_falls_back_using_same_audio_file(self):
        output = SpeechOutput()
        with patch.object(Path, 'is_file', return_value=True), patch.object(output, '_play_process', side_effect=[RuntimeError('player'), None]) as play:
            output._play('test.mp3', 0)
        self.assertEqual(play.call_count, 2)
        self.assertIn('NaturalDuration', play.call_args.args[0][-1])

    def test_segments_play_in_order_when_later_synthesis_finishes_first(self):
        output = SpeechOutput()
        text = 'Một ' * 50
        started, played = [], []
        async def synth(text, filename, generation):
            index = int(Path(filename).stem)
            started.append(index)
            await asyncio.sleep(.05 if index == 0 else 0)
            Path(filename).write_bytes(b'audio')
        with tempfile.TemporaryDirectory() as directory, patch.object(output, '_synthesize', side_effect=synth), patch.object(output, '_play', side_effect=lambda filename, generation: played.append(int(Path(filename).stem))):
            asyncio.run(output._speak_segments(text, directory, 0, [text]))
        self.assertEqual(played, list(range(len(SpeechOutput._segments(text)))))


if __name__ == '__main__':
    unittest.main()
