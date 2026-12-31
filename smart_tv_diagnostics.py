"""Small local status snapshot: fixed categories/timings, never transcript/audio."""
from ai_pc_product import PRODUCT_NAME
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import threading
import time


STATES={'NOT_VERIFIED','STOPPED','RUNNING','STARTING','ERROR','PASS','REQUESTING',
        'MATCHED','NO_MATCH','COMPLETED','CANCELLED','GENERATING','PLAYING',
        'LIMITED_OFFLINE','LOCAL_CONFIGURED_NOT_VERIFIED','EXTERNAL_CONFIGURED_NOT_VERIFIED'}
CATEGORIES={'NONE','STT_NETWORK','STT_INVALID','STT_TIMEOUT','MICROPHONE','TTS_NETWORK',
            'TTS_PLAYBACK','TTS_VI_UNAVAILABLE','PROVIDER','INFORMATION','BROWSER','CHAT_UI','QUEUE_FULL','STATUS_IO','RUNTIME'}
FIELDS={'runtime','wake_word','microphone','stt','tts_synthesis','player','real_audio_playback','provider'}
TIMINGS={'vad_tail_ms','stt_ms','dispatch_ms','information_ms','provider_ms','capture_queue_ms'}


def process_stamp(pid):
    """Read-only Windows PID + creation time; protects against PID reuse."""
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
    kernel.GetProcessTimes.restype=wintypes.BOOL
    kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype=wintypes.BOOL
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    kernel.CloseHandle.restype=wintypes.BOOL
    handle=kernel.OpenProcess(0x1000,False,int(pid))
    if not handle:return None
    try:
        times=[wintypes.FILETIME() for _ in range(4)]
        code=wintypes.DWORD()
        if not kernel.GetProcessTimes(handle,*(ctypes.byref(value) for value in times)):return None
        if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value!=259:return None
        return str((times[0].dwHighDateTime<<32)|times[0].dwLowDateTime)
    finally:kernel.CloseHandle(handle)


class VoiceStatusWriter:
    """Publish the latest voice state only on change. One owner, the runtime loop."""
    def __init__(self, path):
        self.path = Path(path)
        self.next_check = 0.
        self.saved = None

    def poll(self, now, snapshot):
        if now < self.next_check:
            return
        self.next_check = now + 1
        payload = json.dumps(snapshot(), ensure_ascii=False, indent=2)
        if payload == self.saved:
            return
        temporary = self.path.with_name(f'{self.path.name}.{os.getpid()}.tmp')
        try:
            temporary.write_text(payload, encoding='utf-8')
            os.replace(temporary, self.path)
        except OSError:
            self.next_check = now + 5
            temporary.unlink(missing_ok=True)
            raise
        self.saved = payload


class Diagnostics:
    def __init__(self,path=None,*,clock=time.monotonic,version='G4.7'):
        self.version=version
        self.path=Path(path) if path else None
        self.clock=clock;self.lock=threading.RLock();self._last_write=float('-inf')
        self.values={name:'NOT_VERIFIED' for name in FIELDS}
        self.values.update(runtime='STOPPED',provider='LIMITED_OFFLINE')
        self.timings={};self.last_error='NONE';self.stamp=None

    def update(self,**values):
        with self.lock:
            for name,value in values.items():
                if name=='last_error':
                    if value not in CATEGORIES:raise ValueError('Unapproved error category')
                    self.last_error=value
                elif name in FIELDS:
                    if value not in STATES:raise ValueError('Unapproved status')
                    # A successful player exit never proves audible speaker output.
                    if name=='real_audio_playback' and value not in {'NOT_VERIFIED','ERROR'}:raise ValueError('Physical verification required')
                    self.values[name]=value
                else:raise ValueError('No free text in diagnostics')

    def timing(self,name,value):
        if name not in TIMINGS or type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=600000:
            raise ValueError('Invalid timing')
        with self.lock:self.timings[name]=round(value,2)

    def snapshot(self):
        with self.lock:
            return {'version':self.version,'product':PRODUCT_NAME,'name':'meo meo','pid':os.getpid(),'process_creation':self.stamp,
                    'updated_at_utc':datetime.now(timezone.utc).isoformat(),**self.values,
                    'last_error_category':self.last_error,'timings_ms':dict(self.timings)}

    def start(self):
        self.stamp=process_stamp(os.getpid())
        self.update(runtime='STARTING')
        self.flush(force=True)

    def flush(self,force=False):
        if self.path is None:return
        with self.lock:
            if not force and self.clock()-self._last_write<1:return
            temporary=self.path.with_name(self.path.name+'.'+str(os.getpid())+'.tmp')
            try:
                temporary.write_text(json.dumps(self.snapshot(),ensure_ascii=False,indent=2),encoding='utf-8')
                os.replace(temporary,self.path)
                self._last_write=self.clock()
            except OSError:
                self._last_write=self.clock()
                self.last_error='STATUS_IO'
                try:temporary.unlink(missing_ok=True)
                except OSError:pass


def read_status(path,*,probe=process_stamp,expected_version='G4.7'):
    diagnostics=Diagnostics(version=expected_version)
    empty=diagnostics.snapshot()
    empty['pid']=None;empty['process_creation']=None
    try:
        raw=json.loads(Path(path).read_text(encoding='utf-8'))
        if raw.get('version')!=expected_version or type(raw.get('pid')) is not int:raise ValueError()
        for field in FIELDS:
            diagnostics.update(**{field:raw.get(field,'NOT_VERIFIED')})
        diagnostics.update(last_error=raw.get('last_error_category','NONE'))
        for field,value in raw.get('timings_ms',{}).items():diagnostics.timing(field,value)
        status=diagnostics.snapshot()
        status.update(pid=raw['pid'],process_creation=raw.get('process_creation'),updated_at_utc=raw.get('updated_at_utc'))
        creation=probe(raw['pid'])
        if not creation or creation!=raw.get('process_creation'):
            status.update(runtime='STOPPED',microphone='NOT_VERIFIED',stt='NOT_VERIFIED')
        return status
    except (OSError,ValueError,TypeError,AttributeError):return empty


def display_status(path):
    status=read_status(path)
    print(json.dumps(status,ensure_ascii=False,indent=2))
    return status
