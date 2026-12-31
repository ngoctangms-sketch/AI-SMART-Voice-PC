"""Short RAM-only authorized conversations; never dispatches Windows/app actions."""
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import re
import threading
import time
from smart_tv_math import calculate, fold, is_math_intent
from smart_tv_chat_provider import (LimitedOfflineProvider, ProviderCancelled, ProviderError,
                                    make_provider, topic_for)
from smart_tv_context import InformationContext


class ConversationState(str,Enum):
    IDLE='IDLE'
    LISTENING='LISTENING'
    MATH='MATH'
    TALK='TALK'
    RESPONDING='RESPONDING'


@dataclass(frozen=True)
class ConversationReply:
    text: str = field(default='',repr=False)
    handled: bool = True
    kind: str = 'offline'
    cancelled: bool = False
    calculator_result: str = field(default='',repr=False)
    calculator_expression: str = field(default='',repr=False)


CLEAR={'xoa ngu canh','xoa phien hoi thoai','xoa cuoc tro chuyen','quen cuoc tro chuyen',
       'bat dau lai cuoc tro chuyen','ket thuc hoi thoai','dung cuoc tro chuyen','dung tro chuyen'}
SILENCE={'dung doc','ngung doc','im lang'}
RECALL={'chung ta vua noi den chu de gi','chung ta dang noi ve gi','vua noi gi','nhac lai chu de vua roi'}
LABELS={'math':'phép tính vừa thực hiện','english':'học tiếng Anh','ai':'cách AI hoạt động',
        'story':'một câu chuyện ngắn','wellbeing':'cảm giác mệt và việc nghỉ ngơi','planning':'lập kế hoạch công việc','greeting':'lời chào',
        'weather':'thời tiết','gold':'giá vàng','news':'tin tức','search':'thông tin vừa tra cứu'}
FOLLOWUP_REFERENCE=re.compile(r'^(?:giai thich them|giai thich ky hon|noi them|tiep tuc|con cai do|noi ro hon|chi tiet hon|bat dau nhu the nao|con gi nua|buoc tiep theo|co|khong|vay|tai sao lai nhu vay)\b')


def _q(text):return re.sub(r'\s+',' ',fold(text)).strip().rstrip('.!?')


def ends_session(text):return isinstance(text,str) and _q(text) in CLEAR|SILENCE


def is_consequential(text):
    q=_q(text)
    if is_math_intent(text):return False  # Only the whitelisted math parser can consume it.
    from smart_tv_voice_profiles import parse_voice_setting
    if parse_voice_setting(text) is not None:return True
    from smart_tv_app_registry import parse_app_request
    if parse_app_request(text) is not None:return True
    from smart_tv_safety import protected_action
    if protected_action(text) or q.startswith('xac nhan'):return True
    from smart_tv_controls import parse_control_command
    from smart_tv_apps import parse_open_app
    from smart_tv_chat import parse_chat_command
    from smart_tv_web import parse_web_command
    if any(parser(text) is not None for parser in (parse_control_command,parse_open_app,parse_chat_command,parse_web_command)):
        return True
    q=re.sub(r'^(?:hay|lam on|cho anh|cho toi)\s+','',q)
    return bool(re.match(r'^(?:mo|bat|vao|truy cap|dong|tat|tang am|giam am|cuon|quay lai|trang tiep|'
        r'chuyen cua so|thu nho|hien desktop|phat|tam dung|tua|khoa|khoi dong|restart|shutdown|'
        r'gui|soan|nhan tin|chon lien he|hoc lenh|day lenh|ghi nho|huy tat may|don thung rac|'
        r'tim google|tim trang web|tim website|thoat tool)\b',q))


def is_conversation_intent(text):
    if not isinstance(text,str) or not text.strip():return False
    q=_q(text)
    return (q in CLEAR|SILENCE|RECALL or bool(topic_for(text))
            or bool(re.match(r'^(?:giai thich them|giai thich ky hon|noi them|tiep tuc|con cai do|noi ro hon|chi tiet hon|bat dau nhu the nao|con gi nua|'
                             r'anh dang|anh muon|chung ta|hay ke|giai thich cho (?:anh|toi)|giup (?:anh|toi) len ke hoach)\b',q)))


def _setting(config,name,default,minimum,maximum):
    value=config.get(name,default)
    if type(value) not in (int,float) or not minimum<=value<=maximum:return default
    return value


class ConversationSession(InformationContext):
    def __init__(self,config=None,*,provider=None,clock=time.monotonic):
        config=config or {}
        self.clock=clock
        self.window=_setting(config,'conversation_window_seconds',25,5,60)
        self.maximum_duration=_setting(config,'conversation_max_duration_seconds',300,10,600)
        self.max_turns=int(_setting(config,'conversation_history_turns',8,1,12))
        self.provider_timeout=_setting(config,'conversation_provider_timeout_seconds',8,1,20)
        self.provider=provider or make_provider(config)
        self.history=deque(maxlen=self.max_turns*2)
        self.state=ConversationState.IDLE
        self.topic=''
        self.last_result=None
        self.started=0.;self.expires=0.;self.total_expires=0.
        self._epoch=0;self._active_cancel=None;self._lock=threading.RLock()
        self._tts_pending_since=None
        self.reset_information()

    def _expire(self):
        if self.state!=ConversationState.IDLE and (self.clock()>=self.expires or self.clock()>=self.total_expires):self._clear()

    def _clear(self):
        if self._active_cancel is not None:self._active_cancel.set()
        self._epoch+=1
        self.history.clear();self.last_result=None;self.topic=''
        self.state=ConversationState.IDLE;self.expires=0.;self.total_expires=0.
        self._tts_pending_since=None
        self.reset_information()

    def clear(self):
        with self._lock:self._clear()

    def cancel_request(self):
        with self._lock:
            self._epoch+=1
            if self._active_cancel is not None:self._active_cancel.set()
            if self.state==ConversationState.RESPONDING:
                self.state=ConversationState.MATH if self.last_result is not None else ConversationState.LISTENING

    def leave_math(self):
        with self._lock:
            self.last_result=None
            if self.topic=='math':
                self.history.clear();self.topic=''
                if self.state!=ConversationState.IDLE:self.state=ConversationState.LISTENING

    def activate(self):
        with self._lock:
            self._expire()
            now=self.clock()
            self.started=now;self.total_expires=now+self.maximum_duration;self.expires=now+self.window
            if self.state==ConversationState.IDLE:self.state=ConversationState.LISTENING

    @property
    def active(self):
        with self._lock:
            self._expire()
            return self.state!=ConversationState.IDLE

    def allows_followup(self,text):
        with self._lock:
            self._expire()
            if self.state==ConversationState.IDLE or not isinstance(text,str) or not text.strip() or len(text)>1200:return False
            return not is_consequential(text) or self.continuation(text)

    def observe_tts_finished(self,stamp):
        with self._lock:
            # Only extend a pending answer once, never from unrelated old audio.
            if (self.state!=ConversationState.IDLE and self._tts_pending_since is not None
                    and stamp>=self._tts_pending_since and self.clock()<self.total_expires):
                self.expires=min(self.clock()+self.window,self.total_expires)
                self._tts_pending_since=None

    def _record(self,text,answer):
        self.history.append(('user',text[:1200]))
        self.history.append(('assistant',answer[:1200]))
        self.expires=min(self.clock()+self.window,self.total_expires)
        self._tts_pending_since=self.clock()

    def reply(self,text,*,wake_authorized=False,cancel=None):
        if not isinstance(text,str) or not text.strip() or len(text)>1200:return ConversationReply(handled=False)
        with self._lock:
            self._expire()
            if wake_authorized:self.activate()
            elif not self.allows_followup(text):return ConversationReply(handled=False,kind='not_authorized')
            q=_q(text)
            if q in CLEAR|SILENCE:
                self._clear()
                return ConversationReply('' if q in SILENCE else 'Đã xóa ngữ cảnh cuộc trò chuyện.',kind='cleared')
            if is_consequential(text) and not self.continuation(text):
                self._clear()
                return ConversationReply(handled=False,kind='action_requires_router')
            self.cancel_request()
            epoch=self._epoch
            owned_cancel=threading.Event()
            self._active_cancel=owned_cancel
            if cancel is not None and cancel.is_set():return ConversationReply(cancelled=True,kind='cancelled')
            answer=calculate(text,self.last_result)
            if answer is not None:
                if answer.error:
                    # An invalid request must not overwrite the last valid result.
                    self._record(text,answer.spoken)
                    return ConversationReply(answer.spoken,kind='math_error')
                self.reset_information()
                if self.topic!='math':self.history.clear()
                self.topic='math';self.state=ConversationState.MATH
                self.last_result=answer.value
                self._record(text,answer.spoken)
                return ConversationReply(answer.spoken,kind='math',calculator_result=str(answer.value),calculator_expression=answer.expression)
            if q in RECALL:
                spoken=('Mình vừa nói về '+LABELS[self.topic]+'.'
                        if self.topic in LABELS else ('Đã có trao đổi trong phiên, nhưng meo meo chưa xác định được nhãn chủ đề.' if self.history
                                            else 'Trong phiên này chưa có chủ đề trước đó để nhắc lại.'))
                self._record(text,spoken)
                return ConversationReply(spoken,kind='recall')
            new_topic=topic_for(text)
            if not new_topic and not FOLLOWUP_REFERENCE.match(q):new_topic='general'
            if new_topic and new_topic!=self.topic:
                self.history.clear();self.last_result=None;self.topic=new_topic;self.reset_information()
            elif self.topic=='math':
                self.history.clear();self.last_result=None;self.topic=''
            history=tuple(self.history)
            topic=self.topic
            self.state=ConversationState.RESPONDING
        # Network inference is outside the state lock: a new wake can cancel it.
        class LinkedCancellation:
            def is_set(inner):return owned_cancel.is_set() or bool(cancel and cancel.is_set())
        linked=LinkedCancellation()
        failure=False
        try:
            spoken=self.provider.generate(text,history,cancel=linked,deadline=time.monotonic()+self.provider_timeout,topic=topic)
            if not isinstance(spoken,str) or not spoken.strip():raise ProviderError('Phản hồi trống.')
        except ProviderCancelled:return ConversationReply(cancelled=True,kind='cancelled')
        except Exception:
            if linked.is_set():return ConversationReply(cancelled=True,kind='cancelled')
            failure=True
            try:spoken=LimitedOfflineProvider().generate(text,history,cancel=linked,deadline=time.monotonic()+2,topic=topic)
            except ProviderCancelled:return ConversationReply(cancelled=True,kind='cancelled')
            spoken='Dịch vụ AI chưa phản hồi được. '+spoken
        with self._lock:
            if linked.is_set() or epoch!=self._epoch or self.clock()>=self.total_expires:
                return ConversationReply(cancelled=True,kind='cancelled')
            self.state=ConversationState.TALK
            self._record(text,spoken)
            return ConversationReply(spoken,kind='provider_fallback' if failure else self.provider.kind)
