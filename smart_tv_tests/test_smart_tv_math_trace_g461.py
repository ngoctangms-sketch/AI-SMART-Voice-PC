import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from smart_tv_math_trace import MathRouteTrace,REDACTED


class MathTraceTests(unittest.TestCase):
    def test_disabled_by_default_has_no_file_or_transcript(self):
        trace=MathRouteTrace()
        with patch.object(Path,'write_text') as write:
            trace.begin('private text','private text',wake_match=True,math_match=False,authorized=True)
            trace.mark('information',reason='not_math');trace.finish()
        self.assertFalse(trace.enabled);self.assertIsNone(trace.current);self.assertFalse(trace.records)
        write.assert_not_called()

    def test_only_math_whitelist_text_is_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'trace.json';trace=MathRouteTrace();trace.arm(path)
            trace.begin('meo meo mở Messenger tìm private-person','private-name',wake_match=True,math_match=False,authorized=True)
            trace.mark('chat',reason='not_math');trace.finish()
            text=path.read_text(encoding='utf-8')
            self.assertNotIn('private-person',text);self.assertNotIn('private-name',text)
            self.assertEqual(trace.records[0]['STT_TRANSCRIPT'],REDACTED)

    def test_injection_or_unknown_text_is_redacted_even_if_math_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'trace.json';trace=MathRouteTrace();trace.arm(path)
            trace.begin('meo meo 5+my-secret-key','5+__import__(os)',wake_match=True,math_match=True,authorized=True)
            trace.mark('math',reason='math_invalid');trace.finish()
            text=path.read_text(encoding='utf-8')
            self.assertNotIn('my-secret',text);self.assertNotIn('__import__',text)

    def test_unauthorized_followup_does_not_save_text(self):
        with tempfile.TemporaryDirectory() as directory:
            trace=MathRouteTrace();trace.arm(Path(directory)/'trace.json')
            trace.begin('50*4','50*4',wake_match=False,math_match=True,authorized=False)
            trace.mark('rejected',reason='no_wake_or_session');trace.finish()
            self.assertEqual(trace.records[0]['NORMALIZED_COMMAND'],REDACTED)

    def test_expiration_and_count_limit_disable_recording(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'trace.json';trace=MathRouteTrace(clock=lambda:clock[0])
            trace.arm(path,seconds=5,maximum=2)
            for _ in range(3):
                trace.begin('meo meo 5*5','5*5',wake_match=True,math_match=True,authorized=True)
                trace.mark('math',result='25',tts_enqueued=True);trace.finish()
            self.assertEqual(len(trace.records),2);self.assertFalse(trace.enabled)
            trace.arm(path,seconds=5);clock[0]=6
            trace.begin('meo meo 5*5','5*5',wake_match=True,math_match=True,authorized=True)
            trace.finish();self.assertFalse(trace.records)

    def test_unbounded_modes_and_arbitrary_error_text_are_rejected(self):
        trace=MathRouteTrace()
        for kwargs in ({'seconds':121},{'seconds':0},{'maximum':99}):
            with self.assertRaises(ValueError):trace.arm('unused.json',**kwargs)
        with self.assertRaises(ValueError):trace.mark('math',reason='private-token')

    def test_tts_confirmation_must_be_real_boolean_not_truthy_placeholder(self):
        with tempfile.TemporaryDirectory() as directory:
            trace=MathRouteTrace();trace.arm(Path(directory)/'trace.json')
            trace.begin(None,'50*4',wake_match=True,math_match=True,authorized=True)
            trace.mark('math',result='200',tts_enqueued='queued');trace.finish()
            self.assertFalse(trace.records[0]['TTS_ENQUEUED'])
            self.assertTrue(trace.records[0]['STT_TRANSCRIPT'].startswith('NOT_CAPTURED'))

    def test_disk_error_cannot_trigger_browser_or_crash_dispatch(self):
        trace=MathRouteTrace();trace.arm('unwritten.json')
        trace.begin(None,'50*4',wake_match=True,math_match=True,authorized=True)
        with patch.object(Path,'write_text',side_effect=OSError('private path')),patch.object(Path,'unlink'):
            trace.finish()
        self.assertIsNone(trace.current)
