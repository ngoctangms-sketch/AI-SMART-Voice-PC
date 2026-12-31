"""G4.9.6: Edge HoaiMy và Google tạo giọng song song. Offline; không mạng, không loa."""
import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import aiohttp

from smart_tv_natural_audio import NaturalSpeechOutput
from smart_tv_voice_profiles import VoiceSelectionManager

MP3_EDGE = b'ID3'+b'\x00'*64+b'EDGE'
MP3_GOOGLE = b'ID3'+b'\x00'*64+b'GOOG'


class VoiceRaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = VoiceSelectionManager(self.root/'voices.json', google_authorized=True)
        self.output = NaturalSpeechOutput(self.manager); self.addCleanup(self.output.close)
        self.output.EDGE_GRACE_SECONDS = .2
        self.calls = []

    def provider(self, name, delay, result):
        async def run(text, path, generation):
            self.calls.append(name)
            await asyncio.sleep(delay)
            if isinstance(result, BaseException):
                raise result
            Path(path).write_bytes(result)
        return run

    def synth(self, edge, google):
        path = self.root/'out.mp3'
        with patch.object(self.output, '_synthesize_edge', side_effect=edge), \
             patch.object(self.output, '_synthesize_google', side_effect=google), \
             patch('smart_tv_audio.valid_mp3', side_effect=lambda d: d.startswith(b'ID3')), \
             patch('smart_tv_natural_audio.valid_mp3', side_effect=lambda d: d.startswith(b'ID3')):
            started = time.monotonic()
            asyncio.run(self.output._synthesize('Xin chào anh.', str(path), self.output.generation))
            return path.read_bytes(), time.monotonic()-started

    def test_fast_hoaimy_wins_and_both_start_together(self):
        data, _ = self.synth(self.provider('edge', .05, MP3_EDGE), self.provider('google', .01, MP3_GOOGLE))
        self.assertEqual(data, MP3_EDGE)
        self.assertEqual(sorted(self.calls), ['edge', 'google'])
        self.assertEqual(self.output.last_synthesis['actual_profile'], 'edge-hoaimy')
        self.assertEqual(self.manager.health['edge'], 'AVAILABLE')
        self.assertEqual(self.output.synthesis_status, 'PASS')

    def test_slow_edge_does_not_delay_reply_beyond_grace(self):
        data, elapsed = self.synth(self.provider('edge', 3, MP3_EDGE), self.provider('google', .05, MP3_GOOGLE))
        self.assertEqual(data, MP3_GOOGLE)
        self.assertLess(elapsed, 1.0)  # thua thì Edge bị hủy, không chờ 3 giây
        self.assertEqual(self.output.last_synthesis['actual_profile'], 'google-vi')
        self.assertEqual(self.output.last_synthesis['actual_speed'], 'normal')

    def test_edge_ready_after_grace_but_before_google_still_wins(self):
        data, _ = self.synth(self.provider('edge', .3, MP3_EDGE), self.provider('google', .8, MP3_GOOGLE))
        self.assertEqual(data, MP3_EDGE)

    def test_edge_error_uses_google_and_records_health(self):
        blocked = aiohttp.WSServerHandshakeError(None, (), status=403, message='blocked')
        data, elapsed = self.synth(self.provider('edge', 0, blocked), self.provider('google', .05, MP3_GOOGLE))
        self.assertEqual(data, MP3_GOOGLE); self.assertLess(elapsed, .5)
        self.assertEqual(self.manager.health['edge'], 'BLOCKED')

    def test_google_error_waits_for_slower_edge(self):
        data, _ = self.synth(self.provider('edge', .4, MP3_EDGE), self.provider('google', 0, OSError('down')))
        self.assertEqual(data, MP3_EDGE)

    def test_invalid_mp3_never_wins(self):
        data, _ = self.synth(self.provider('edge', 0, b'<html>'), self.provider('google', .05, MP3_GOOGLE))
        self.assertEqual(data, MP3_GOOGLE)

    def test_both_fail_raises_google_error_and_status_error(self):
        with self.assertRaises(ValueError):
            self.synth(self.provider('edge', 0, OSError('edge')), self.provider('google', 0, ValueError('google')))
        self.assertEqual(self.output.synthesis_status, 'ERROR')
        self.assertEqual((self.manager.health['edge'], self.manager.health['google']), ('ERROR', 'ERROR'))

    def test_cancel_during_race_stops_both(self):
        output = self.output
        async def edge(text, path, generation):
            self.calls.append('edge')
            while generation == output.generation:
                await asyncio.sleep(.01)
            raise asyncio.CancelledError()
        async def google(text, path, generation):
            self.calls.append('google'); output.cancel()  # F8/lệnh mới trong lúc đang tạo giọng
            while generation == output.generation:
                await asyncio.sleep(.01)
            raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            self.synth(edge, google)
        self.assertEqual(output.synthesis_status, 'CANCELLED')

    def test_sequential_path_is_kept_when_race_does_not_apply(self):
        self.output.edge_unavailable_until = time.monotonic()+60   # Edge đang bị khóa sau 403
        data, _ = self.synth(self.provider('edge', 0, MP3_EDGE), self.provider('google', 0, MP3_GOOGLE))
        self.assertEqual((data, self.calls), (MP3_GOOGLE, ['google']))
        self.calls.clear(); self.output.edge_unavailable_until = 0
        self.output.google_fallback_enabled = False                # chưa cho phép Google
        data, _ = self.synth(self.provider('edge', 0, MP3_EDGE), self.provider('google', 0, MP3_GOOGLE))
        self.assertEqual((data, self.calls), (MP3_EDGE, ['edge']))


if __name__ == '__main__':
    unittest.main()
