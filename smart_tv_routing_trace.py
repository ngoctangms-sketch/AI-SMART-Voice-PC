"""Explicitly enabled finite-test trace, never a general transcript recorder."""
from datetime import datetime,timezone
import json,os,threading,time
from pathlib import Path
from smart_tv_kids_content import key,number
from smart_tv_kids import parse_table_intent
from smart_tv_voice import inspect_wake

STOP={'dung doc','ngung doc','im lang','dung lai','huy lenh','dung khan cap'}
END={'ket thuc gio hoc','ket thuc bai hoc','nghi hoc','dung buoi hoc'}
CLEAR={'xoa ngu canh','xoa phien hoi thoai','xoa cuoc tro chuyen','quen cuoc tro chuyen',
       'bat dau lai cuoc tro chuyen','ket thuc hoi thoai','dung cuoc tro chuyen','dung tro chuyen'}
def global_session_intent(text):
    q=key(text)
    return 'STOP' if q in STOP else 'END_LESSON' if q in END else 'CLEAR' if q in CLEAR else None

ALLOWED=set(STOP|END|CLEAR)|{'50 nhan 4 bang bao nhieu','50 nhan 4','chia tiep cho 5','cong them 60',
    'bat che do hoc sinh lop mot','bat che do hoc sinh lop 1','day con hoc toan',
    'tim google thoi tiet hom nay','tim google bang nhan hai','doc bang cuu chuong',
    'doc bang nhan','doc bang chia','doc lai','tiep tuc','co','lam cau do'}
for verb in ('doc','doc lai','day con','day con hoc','hoc','mo','con muon hoc'):
    for topic in ('nhan','chia','cuu chuong'):
        for n in range(0,12):
            for spelling in (str(n),key(number(n))):
                ALLOWED.add(f'{verb} bang {topic} {spelling}')
        for first in range(1,11):
            for last in range(first,11):
                ALLOWED.add(f'{verb} bang {topic} tu {first} den {last}')
                ALLOWED.add(f'{verb} bang {topic} tu {key(number(first))} den {key(number(last))}')

def approved_test(text):
    if not isinstance(text,str) or not 0<len(text)<=240:return False
    wake=inspect_wake(text)
    q=key(wake.command if wake.matched and wake.command is not None else text)
    # The finite test lexicon allows ordinary polite/STT spelling variations.
    for prefix in ('hay ','lam on ','co giao ','co '):
        if q.startswith(prefix):q=q[len(prefix):];break
    for suffix in (' nhe',' di',' a'):
        if q.endswith(suffix):q=q[:-len(suffix)];break
    q=q.replace('ban nhan','bang nhan').replace('ban chia','bang chia')
    q=q.replace('bang nhan so ','bang nhan ').replace('bang chia so ','bang chia ')
    return q in ALLOWED

ROUTES={'UNCLASSIFIED','REJECTED','GLOBAL_SESSION','KIDS_LEARNING','MATH','GOOGLE_SEARCH','WEB','INFORMATION','CONVERSATION'}
REASONS={'NONE','NO_WAKE_OR_SESSION','ADMISSION_REJECTED','MATH_INVALID','MATH_HANDLER_UNAVAILABLE',
         'EXPLICIT_OR_GENERIC_WEB','INFORMATION_REQUEST','CONVERSATION_REQUEST','TTS_QUEUE_REJECTED'}

class CommandRouteTrace:
    def __init__(self,version,launcher,module_path,*,clock=time.monotonic):
        self.version=version;self.launcher=launcher;self.module_path=str(module_path);self.clock=clock
        self.path=None;self.expires=0.;self.maximum=12;self.records=[];self.current=None;self.owner=None
        self.lock=threading.RLock();self.input_source='LIVE_STT_TEST_COMMAND'

    def arm(self,path,*,seconds=180,maximum=12,input_source='LIVE_STT_TEST_COMMAND'):
        if type(seconds) is not int or not 1<=seconds<=180 or type(maximum) is not int or not 1<=maximum<=12:raise ValueError('Bounded trace required')
        if input_source not in {'LIVE_STT_TEST_COMMAND','SUPPLIED_TEXT_NOT_MICROPHONE'}:raise ValueError('Invalid input kind')
        with self.lock:
            self.path=Path(path);self.expires=self.clock()+seconds;self.maximum=maximum;self.records=[];self.current=None
            self.input_source=input_source

    @property
    def enabled(self):return self.path is not None and self.clock()<self.expires and len(self.records)<self.maximum

    def begin(self,transcript,command,wake,kids,math_intent):
        with self.lock:
            self.current=None
            if not self.enabled or not approved_test(transcript if transcript is not None else command):return
            if not approved_test(command):return
            table=parse_table_intent(command)
            intent=('DIVISION_TABLE' if table.division else 'MULTIPLICATION_TABLE') if table else 'KIDS_CONTROL' if kids else 'MATH' if math_intent else 'OTHER'
            self.owner=threading.get_ident()
            self.current={'AT_UTC':datetime.now(timezone.utc).isoformat(),'INPUT_SOURCE':self.input_source,
                'RUNNING_VERSION':self.version,'ACTIVE_LAUNCHER':self.launcher(),'ACTIVE_MODULE_PATH':self.module_path,
                'STT_TRANSCRIPT':transcript if transcript is not None else 'NOT_CAPTURED_DIRECT_DISPATCH',
                'NORMALIZED_COMMAND':key(command),'WAKE_WORD_DETECTED':bool(wake),
                'KIDS_INTENT_DETECTED':bool(kids),'MATH_INTENT_DETECTED':bool(math_intent),
                'INTENT':intent,'TABLE':table.tables[0] if table and table.tables else None,
                'TABLES':list(table.tables) if table else [],'ROUTER_SELECTED':'UNCLASSIFIED',
                'FALLBACK_REASON':'NONE','TTS_RESPONSE_QUEUED':False,'WEB_SEARCH_CALLED':False,'CALCULATOR_RESULT':None}

    def begin_if_missing(self,command,wake,kids,math_intent):
        if self.current is None:self.begin(None,command,wake,kids,math_intent)

    def mark(self,route,*,reason='NONE',result=None,web=False):
        if route not in ROUTES or reason not in REASONS:raise ValueError('Unapproved trace category')
        with self.lock:
            if not self.enabled or self.current is None or self.owner!=threading.get_ident():return
            queue_failed=self.current['FALLBACK_REASON']=='TTS_QUEUE_REJECTED'
            self.current.update(ROUTER_SELECTED=route,FALLBACK_REASON='TTS_QUEUE_REJECTED' if queue_failed and reason=='NONE' else reason)
            if web:self.current['WEB_SEARCH_CALLED']=route=='GOOGLE_SEARCH'
            if result is not None:
                import re
                if isinstance(result,str) and re.fullmatch(r'[0-9Ee+.-]{1,64}',result):self.current['CALCULATOR_RESULT']=result

    def note_tts(self,accepted):
        with self.lock:
            if self.enabled and self.current is not None and self.owner==threading.get_ident():
                self.current['TTS_RESPONSE_QUEUED']=accepted is True
                if accepted is not True:self.current['FALLBACK_REASON']='TTS_QUEUE_REJECTED'

    def finish(self):
        with self.lock:
            if not self.enabled or self.current is None:
                self.current=None;return
            self.records.append(self.current);self.current=None
            data={'version':self.version,'explicit_test_commands_only':True,'maximum_commands':self.maximum,
                  'raw_audio_saved':False,'arbitrary_transcripts_saved':False,'records':self.records}
            temp=self.path.with_name(self.path.name+'.'+str(os.getpid())+'.tmp')
            try:
                temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,self.path)
            except OSError:
                print('[Routing trace]: Không lưu được hồ sơ thử; không ghi nội dung lỗi riêng tư.')
                try:temp.unlink(missing_ok=True)
                except OSError:pass
