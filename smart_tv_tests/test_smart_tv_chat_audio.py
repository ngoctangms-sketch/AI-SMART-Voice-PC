"""Offline boundary regressions; no network, microphone or real audio playback."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from smart_tv_audio import SpeechOutput, valid_mp3


MP3 = b'\xff\xfb\x90\x00' + b'\0' * 1024


class ChatAudioBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.guards = ExitStack()
        self.addCleanup(self.guards.close)
        self.guards.enter_context(patch('smart_tv_audio.urllib.request.urlopen', side_effect=AssertionError('No network in boundary tests')))
        self.guards.enter_context(patch('smart_tv_audio.edge_tts.Communicate', side_effect=AssertionError('No Edge network in boundary tests')))
        self.guards.enter_context(patch('smart_tv_audio.subprocess.Popen', side_effect=AssertionError('No real player in boundary tests')))

    def test_whitespace_input_never_starts_worker_or_claims_completion(self):
        output = SpeechOutput()
        with patch.object(output, 'start') as start, patch('builtins.print') as logged:
            for text in (' ', '\t\r\n', '\u2003\u3000'):
                output.say(text)
        start.assert_not_called()
        logged.assert_not_called()
        self.assertIsNone(output.thread)
        self.assertEqual(output.queue.qsize(), 0)
        self.assertEqual(output.queue.unfinished_tasks, 0)
        self.assertEqual(output.capture_epoch, 0)
        self.assertEqual(output.generation, 0)
        self.assertFalse(output.busy)
        self.assertFalse(output.microphone_blocked)
        self.assertEqual(output.last_finished, 0)

    def test_201_character_token_reaches_google_fallback_in_valid_segments(self):
        output = SpeechOutput(google_fallback_enabled=True)
        output.edge_unavailable_until = time.monotonic() + 60
        text = '\u1ec7' * 201
        synthesized, played = [], []

        def google(segment, generation):
            # Reproduce the actual provider's documented 200-character check.
            if not segment or len(segment) > 200:
                raise ValueError('Google TTS segment must be 1-200 characters')
            synthesized.append(segment)
            return MP3

        def play(filename, generation):
            self.assertTrue(valid_mp3(Path(filename).read_bytes()))
            played.append(Path(filename).name)

        with tempfile.TemporaryDirectory() as directory, patch.object(output, '_google_audio', side_effect=google), patch.object(output, '_play', side_effect=play):
            remaining = [text]
            asyncio.run(output._speak_segments(text, directory, 0, remaining))
        self.assertEqual(''.join(synthesized), text)
        self.assertEqual(len(synthesized), 2)
        self.assertEqual(played, ['0.mp3', '1.mp3'])
        self.assertEqual(remaining, [''])
        self.assertIn('Google', output.last_synthesis['provider'])

    def test_500_character_vietnamese_token_keeps_every_character_under_limit(self):
        text = '\u1ec7' * 500
        segments = SpeechOutput._segments(text)
        self.assertTrue(all(0 < len(segment) <= 120 for segment in segments))
        self.assertEqual(''.join(segments), text)
        self.assertEqual(sum(map(len, segments)), 500)

    def test_oversized_token_between_sentences_preserves_all_content(self):
        text = 'Xin ch\u00e0o. ' + '\u1ec7' * 500 + ' Ch\u00fac anh ng\u1ee7 ngon.'
        segments = SpeechOutput._segments(text)
        self.assertTrue(all(0 < len(segment) <= 120 for segment in segments))
        self.assertEqual(''.join(''.join(segments).split()), ''.join(text.split()))

    def test_regular_vietnamese_words_are_not_split(self):
        text = 'Gi\u00e1 v\u00e0ng h\u00f4m nay. Th\u1eddi ti\u1ebft Th\u00e1i Nguy\u00ean m\u00e1t m\u1ebb. ' * 8
        segments = SpeechOutput._segments(text)
        self.assertEqual(' '.join(segments).split(), text.split())
        self.assertTrue(all(len(segment) <= 120 for segment in segments))

    def test_custom_positive_limit_is_respected_without_unicode_truncation(self):
        text = '\u1ec7' * 500
        segments = SpeechOutput._segments(text, maximum=200)
        self.assertTrue(all(0 < len(segment) <= 200 for segment in segments))
        self.assertEqual(''.join(segments), text)
        for maximum in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                SpeechOutput._segments(text, maximum=maximum)

    def test_cancellation_discards_newly_segmented_google_results_and_playback(self):
        output = SpeechOutput(google_fallback_enabled=True)
        output.edge_unavailable_until = time.monotonic() + 60
        entered, release = threading.Event(), threading.Event()

        def google(segment, generation):
            self.assertLessEqual(len(segment), 200)
            entered.set()
            release.wait(2)
            return MP3

        async def run(directory):
            task = asyncio.create_task(output._speak_segments('\u1ec7' * 500, directory, 0, ['pending']))
            try:
                deadline = time.monotonic() + 2
                while not entered.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(.01)
                self.assertTrue(entered.is_set())
                self.assertFalse(output.microphone_blocked)
                output.cancel()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task

        with tempfile.TemporaryDirectory() as directory, patch.object(output, '_google_audio', side_effect=google), patch.object(output, '_play') as play:
            asyncio.run(run(directory))
            self.assertEqual(list(Path(directory).glob('*.mp3')), [])
        play.assert_not_called()
        self.assertFalse(output.playback_active.is_set())
        self.assertFalse(output.microphone_blocked)

    def test_segment_fix_preserves_microphone_gate_during_owned_player(self):
        output = SpeechOutput()
        process = Mock()
        process.poll.return_value = 0

        def wait(timeout):
            self.assertTrue(output.playback_active.is_set())
            self.assertTrue(output.microphone_blocked)
            return 0

        process.wait.side_effect = wait
        with patch('smart_tv_audio.subprocess.Popen', return_value=process):
            output._play_process(['fake-player'], output.generation)
        self.assertFalse(output.playback_active.is_set())
        self.assertTrue(output.microphone_blocked)  # Existing short echo guard remains.
        self.assertEqual(output.last_player_exit_code, 0)
        self.assertIsNone(output.process)


if __name__ == '__main__':
    unittest.main()
