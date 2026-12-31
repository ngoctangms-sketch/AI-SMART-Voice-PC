"""Opt-in bounded command trace. Only whitelisted arithmetic text may be saved."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import re
import threading
import time
from smart_tv_math import NUMBER_WORDS,fold


REDACTED='[REDACTED: non-math or unapproved tokens]'
WORDS=NUMBER_WORDS|set(('meo meomeo nay hay lam on cho anh toi em hoi biet tinh toan giup '
    'nhan chia cong tru voi bang bao nhieu la may ket qua gi duoc phan tram cua can bac '
    'hai ngoac mo dong dau phay am x lan mu luy thua sqrt of them tiep doi so vua roi do nhe nha a di khong').split())
PUNCT=set('.,;:!?()+-*/×÷%^√=')
ROUTERS={'math','search','information','web','conversation','windows','chat','app','rejected','other'}
REASONS={'none','not_math','no_wake_or_session','math_invalid','math_handler_unavailable','admission_rejected','tts_queue_rejected'}


def safe_math_text(value,math_match):
    if not math_match or not isinstance(value,str) or not 0<len(value)<=384:return REDACTED
    tokens=re.findall(r'\d+|[^\W\d_]+|[^\s]',fold(value),flags=re.UNICODE)
    if not tokens or any(not ((t.isdigit() and len(t)<=24) or t in WORDS or t in PUNCT) for t in tokens):return REDACTED
    return value


class MathRouteTrace:
    def __init__(self,*,clock=time.monotonic):
        self.clock=clock;self.lock=threading.RLock();self.path=None;self.expires=0.
        self.maximum=6;self.seconds=120;self.records=[];self.current=None

    def arm(self,path,*,seconds=120,maximum=6):
        if type(seconds) is not int or not 1<=seconds<=120 or type(maximum) is not int or not 1<=maximum<=8:
            raise ValueError('Trace must be bounded')
        with self.lock:
            self.path=Path(path);self.seconds=seconds;self.maximum=maximum
            self.expires=self.clock()+seconds;self.records=[];self.current=None

    @property
    def enabled(self):return self.path is not None and self.clock()<self.expires and len(self.records)<self.maximum

    def begin(self,transcript,command,*,wake_match,math_match,authorized):
        with self.lock:
            if not self.enabled:return
            allowed=bool(math_match and authorized)
            self.current={'AT_UTC':datetime.now(timezone.utc).isoformat(),
                'STT_TRANSCRIPT':safe_math_text(transcript,allowed) if transcript is not None else 'NOT_CAPTURED (direct dispatcher call)',
                'NORMALIZED_COMMAND':safe_math_text(command,allowed),
                'WAKE_WORD_MATCH':bool(wake_match),'AUTHORIZED_CONTEXT':bool(authorized),
                'MATH_INTENT_MATCH':bool(math_match),'SELECTED_ROUTER':'other',
                'FALLBACK_REASON':'none','CALCULATOR_RESULT':None,'TTS_ENQUEUED':False}

    def mark(self,router,*,reason='none',result=None,tts_enqueued=None):
        if router not in ROUTERS or reason not in REASONS:raise ValueError('Unapproved trace category')
        with self.lock:
            if not self.enabled or self.current is None:return
            self.current['SELECTED_ROUTER']=router;self.current['FALLBACK_REASON']=reason
            if result is not None and isinstance(result,str) and re.fullmatch(r'[0-9Ee+.-]{1,64}',result):
                self.current['CALCULATOR_RESULT']=result
            if tts_enqueued is not None:self.current['TTS_ENQUEUED']=tts_enqueued is True

    def finish(self):
        with self.lock:
            if not self.enabled or self.current is None:
                self.current=None
                return
            self.records.append(self.current);self.current=None
            content={'build':'G4.6.1','maximum_commands':self.maximum,'maximum_seconds':self.seconds,
                     'raw_audio_saved':False,'non_math_text_redacted':True,'records':self.records}
            temporary=self.path.with_name(self.path.name+'.'+str(os.getpid())+'.tmp')
            try:
                temporary.write_text(json.dumps(content,ensure_ascii=False,indent=2),encoding='utf-8')
                os.replace(temporary,self.path)
            except OSError:
                print('[Trace]: Không lưu được trace; không ghi nội dung lỗi riêng tư.')
                try:temporary.unlink(missing_ok=True)
                except OSError:pass
