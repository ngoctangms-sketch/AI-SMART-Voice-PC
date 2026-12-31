"""G4.9.6 Nhóm C: log có giờ/xoay vòng và công cụ đo giọng nói. Offline; mic giả lập."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import ai_pc_voice_bench as bench
from run_ai_pc import TimestampedLog
from smart_tv_voice import google_recognition


class TimestampedLogTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'AI_PC_DESKTOP.log'

    def make(self,**kwargs):
        log=TimestampedLog(self.path,clock=lambda:'2026-12-20 10:00:00',**kwargs)
        self.addCleanup(lambda:log.stream and log.stream.close())
        return log

    def test_every_line_gets_one_timestamp_even_when_print_splits_writes(self):
        log=self.make()
        print('[STT]: một','hai',file=log)          # print ghi nhiều mảnh rồi mới '\n'
        log.write('dòng A\ndòng B\n');log.write('\n');log.flush()
        self.assertEqual(self.path.read_text(encoding='utf-8'),
            '[2026-12-20 10:00:00] [STT]: một hai\n[2026-12-20 10:00:00] dòng A\n'
            '[2026-12-20 10:00:00] dòng B\n\n')

    def test_rotates_at_line_boundary_and_keeps_three_backups(self):
        log=self.make(max_bytes=60,backups=3)
        for index in range(12):log.write(f'dòng số {index:02d} có nội dung\n')
        log.flush();log.stream.close();log.stream=None
        names=sorted(p.name for p in self.path.parent.iterdir())
        self.assertEqual(names,['AI_PC_DESKTOP.log','AI_PC_DESKTOP.log.1','AI_PC_DESKTOP.log.2','AI_PC_DESKTOP.log.3'])
        self.assertIn('dòng số 11',self.path.read_text(encoding='utf-8'))
        for path in self.path.parent.iterdir():
            for line in path.read_text(encoding='utf-8').splitlines():
                self.assertTrue(line.startswith('[2026-12-20 10:00:00] dòng số'),line)

    def test_large_existing_file_is_rotated_at_startup(self):
        self.path.write_text('x'*100,encoding='utf-8')
        log=self.make(max_bytes=50);log.write('mới\n');log.flush()
        self.assertEqual((self.path.parent/'AI_PC_DESKTOP.log.1').read_text(encoding='utf-8'),'x'*100)
        self.assertEqual(self.path.read_text(encoding='utf-8'),'[2026-12-20 10:00:00] mới\n')

    def test_locked_file_never_stops_logging(self):
        log=self.make(max_bytes=40)
        with patch('run_ai_pc.os.replace',side_effect=PermissionError('OneDrive giữ file')):
            for index in range(5):log.write(f'dòng {index} khi file bị khóa\n')
        log.flush()
        self.assertIn('dòng 4 khi file bị khóa',self.path.read_text(encoding='utf-8'))


class FakeStream:
    def __init__(self,chunks,callback):self.chunks,self.callback=chunks,callback
    def __enter__(self):
        for chunk in self.chunks:self.callback(chunk,len(chunk)//2,None,None)
        return self
    def __exit__(self,*args):return False


class FakeSounddevice:
    def __init__(self,chunks):self.chunks=chunks
    def RawInputStream(self,**kwargs):return FakeStream(self.chunks,kwargs['callback'])


def block(level,rate=16000):
    return (np.full(int(rate*.1),level,dtype=np.int16)).tobytes()


class VoiceBenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.router=bench.Router()
    @classmethod
    def tearDownClass(cls):cls.router.close()

    def rec(self,*transcripts,confidence=.9):
        rows=[{'transcript':t} for t in transcripts];rows[0]['confidence']=confidence
        return google_recognition({'alternative':rows})

    def test_default_phrase_file_is_valid_and_understood_as_text(self):
        phrases=bench.load_phrases()
        self.assertGreaterEqual(len(phrases),15)
        self.assertTrue(any(p['mong_doi']=='none' for p in phrases))
        with patch('builtins.print'):self.assertEqual(bench.text_mode(phrases),0)

    def test_invalid_phrase_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'p.json'
            for data in ({'schema':2,'phrases':[]},{'schema':1,'phrases':[]},{'schema':1,'phrases':[{'cau':'meo meo'}]}):
                path.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises(ValueError):bench.load_phrases(path)

    def test_evaluation_matches_g496_rules_and_reports_old_logic(self):
        r=self.router.evaluate(self.rec('bèo bèo mở OLM','meo meo mở OLM'))
        self.assertEqual((r['wake'],r['route']),(True,'app:olm'))
        self.assertFalse(self.router.old_wake_command('bèo bèo mở OLM'))
        self.assertTrue(self.router.old_wake_command('meo meo mở OLM'))
        r=self.router.evaluate(self.rec('meo meo mở nét lích','meo meo mở Netflix'))
        self.assertEqual(r['route'],'app:netflix');self.assertTrue(r['would_ask_confirmation'])
        r=self.router.evaluate(self.rec('meo meo mở Netflix',confidence=.5))
        self.assertTrue(r['would_ask_confirmation'])
        r=self.router.evaluate(self.rec('con mèo kêu meo meo'))
        self.assertEqual((r['wake'],r['route']),(False,'none'))
        self.assertTrue(bench.route_matches('control:*','control:volume_up'))
        self.assertFalse(bench.route_matches('control:*','app:youtube'))

    def test_microphone_mode_refuses_while_assistant_listens(self):
        with patch('run_ai_pc.another_assistant_running',return_value=True),patch('builtins.print') as out:
            self.assertEqual(bench.microphone_mode(bench.load_phrases(),1,False),2)
        self.assertIn('Tạm ngưng nghe',out.call_args.args[0])

    def test_recording_keeps_pre_roll_and_counts_voiced_time(self):
        chunks=[block(0)]*8+[block(3000)]*4+[block(0)]+[block(3000)]*2+[block(0)]*8
        captured=bench.record_utterance(FakeSounddevice(chunks),np,None,16000,1000,.6)
        self.assertEqual(captured['voiced_seconds'],.6)
        self.assertTrue(captured['sustained'])
        # 5 khối trước tiếng nói + 7 khối từ lúc nói + 6 khối lặng đến khi dừng (0,6 giây)
        self.assertEqual(captured['seconds'],1.8)

    def test_summary_and_markdown(self):
        rows=[{'nhom':'A','cau':'meo meo mở OLM','mong_doi':'app:olm','stt':'OK','stt_ms':400,'confidence':.9,
               'exact_text':True,'old_wake':False,'wake':True,'route':'app:olm','route_ok':True,'alternative_index':1},
              {'nhom':'B','cau':'hôm nay trời đẹp','mong_doi':'none','stt':'OK','stt_ms':600,'confidence':.8,
               'exact_text':True,'old_wake':False,'wake':False,'route':'none','route_ok':True},
              {'nhom':'C','cau':'meo meo cuộn xuống','mong_doi':'control:*','stt':'KHONG_RA_CHU','stt_ms':900,
               'route':'none','route_ok':False}]
        s=bench.summarize(rows)
        self.assertEqual((s['wake_dung_G495_pct'],s['wake_dung_G496_pct'],s['lenh_hieu_dung_pct']),(0.0,50.0,66.7))
        self.assertEqual((s['cuu_nho_phuong_an_khac'],s['wake_nham_cau_khong_goi'],s['stt_ms_p90']),(1,0,900))
        text=bench.markdown({'version':'G4.9.6','thoi_gian':'x','microphone':'Mic','vad':900.,'tong_hop':s,'ket_qua':rows})
        self.assertIn('| C | meo meo cuộn xuống | KHONG_RA_CHU | none | control:* |',text)


if __name__=='__main__':unittest.main()
