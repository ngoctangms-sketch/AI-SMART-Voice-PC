import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from smart_tv_diagnostics import Diagnostics,read_status


class DiagnosticsTests(unittest.TestCase):
    def test_voice_status_coalesces_unchanged_state_and_recovers_from_busy_file(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import Mock, patch
        from smart_tv_diagnostics import VoiceStatusWriter
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'voice.json'
            writer = VoiceStatusWriter(path)
            snapshot = Mock(return_value={'player':'idle'})
            writer.poll(0, snapshot)
            with patch('smart_tv_diagnostics.os.replace', side_effect=PermissionError) as replace:
                for i in range(1, 101):
                    writer.poll(i/100, snapshot)
                replace.assert_not_called()
                self.assertEqual(snapshot.call_count, 2)
                snapshot.return_value={'player':'playing'}
                with self.assertRaises(PermissionError):
                    writer.poll(2, snapshot)
                writer.poll(6.9, snapshot)
                replace.assert_called_once()
            self.assertIn('idle',path.read_text())
            writer.poll(7,snapshot)
            self.assertIn('playing',path.read_text())
            self.assertFalse(list(path.parent.glob('*.tmp')))
    def test_import_construction_does_not_claim_devices_ready(self):
        status=Diagnostics().snapshot()
        self.assertEqual(status['runtime'],'STOPPED')
        for field in ('microphone','wake_word','tts_synthesis','real_audio_playback'):
            self.assertEqual(status[field],'NOT_VERIFIED')

    def test_snapshot_rejects_transcripts_keys_free_text_and_false_audio_proof(self):
        status=Diagnostics()
        for fields in ({'transcript':'private words'},{'last_error':'secret server text'},
                       {'microphone':'ready because Python started'},{'real_audio_playback':'PASS'}):
            with self.subTest(fields=fields),self.assertRaises(ValueError):status.update(**fields)
        self.assertNotIn('private',json.dumps(status.snapshot()))

    def test_timings_only_accept_bounded_finite_whitelisted_numbers(self):
        status=Diagnostics();status.timing('stt_ms',12.345)
        self.assertEqual(status.snapshot()['timings_ms']['stt_ms'],12.35)
        for name,value in [('content',1),('stt_ms',float('nan')),('stt_ms',-1),('stt_ms',True)]:
            with self.assertRaises(ValueError):status.timing(name,value)

    def test_atomic_local_snapshot_and_pid_reuse_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'status.json'
            status=Diagnostics(path)
            with patch('smart_tv_diagnostics.process_stamp',return_value='123'):status.start()
            status.update(runtime='RUNNING',microphone='PASS');status.flush(force=True)
            same=read_status(path,probe=lambda pid:'123')
            self.assertEqual(same['runtime'],'RUNNING')
            reused=read_status(path,probe=lambda pid:'different')
            self.assertEqual(reused['runtime'],'STOPPED');self.assertEqual(reused['microphone'],'NOT_VERIFIED')
            self.assertEqual(list(Path(directory).glob('*.tmp')),[])

    def test_missing_or_invalid_file_reports_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'status.json'
            self.assertEqual(read_status(path)['runtime'],'STOPPED')
            path.write_text('{broken',encoding='utf-8')
            self.assertEqual(read_status(path)['real_audio_playback'],'NOT_VERIFIED')

    def test_status_disk_failure_does_not_crash_command_loop(self):
        status=Diagnostics(Path('unused.json'))
        with patch.object(Path,'write_text',side_effect=OSError()),patch.object(Path,'unlink'):
            status.flush(force=True)
        self.assertEqual(status.last_error,'STATUS_IO')
