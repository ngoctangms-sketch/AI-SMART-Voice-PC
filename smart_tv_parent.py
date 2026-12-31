"""Local-only parent PIN entry. No voice API, default PIN, network or shell.

This is an application privilege boundary, not Windows account isolation. A user
who can edit this source/configuration or run other programs has OS privileges.
"""
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time

ITERATIONS=310000

def atomic_json(path,data):
    path=Path(path)
    tmp=path.with_name(path.name+'.'+secrets.token_hex(6)+'.tmp')
    try:
        with tmp.open('x',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()

class ParentGate:
    def __init__(self,root,*,clock=time.monotonic):
        self.root=Path(root);self.path=self.root/'smart_tv_parent.json'
        self.latch=self.root/'G49_KIDS_LOCK.json';self.clock=clock
        self.lock=threading.RLock();self.failures=0;self.blocked_until=0.;self._grant_until=0.

    def _record(self):
        data=json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or set(data)!={'schema','salt','digest','iterations'} or data['schema']!=1 or data['iterations']!=ITERATIONS:
            raise ValueError('Invalid parent configuration')
        for field,length in (('salt',32),('digest',64)):
            if not isinstance(data[field],str) or len(data[field])!=length:raise ValueError('Invalid parent configuration')
            bytes.fromhex(data[field])
        return data

    @property
    def configured(self):
        try:self._record();return True
        except (OSError,ValueError,TypeError):return False

    def setup(self,pin,confirmation):
        if self.path.exists():raise ValueError('Parent PIN already exists; no automatic overwrite')
        if not isinstance(pin,str) or not pin.isascii() or not pin.isdigit() or not 6<=len(pin)<=12 or pin!=confirmation:
            raise ValueError('Use matching 6..12 digit local PIN entries')
        salt=secrets.token_bytes(16)
        digest=hashlib.pbkdf2_hmac('sha256',pin.encode('ascii'),salt,ITERATIONS).hex()
        atomic_json(self.path,{'schema':1,'salt':salt.hex(),'digest':digest,'iterations':ITERATIONS})

    def authenticate(self,pin):
        with self.lock:
            now=self.clock()
            if now<self.blocked_until:return False
            try:
                data=self._record()
                if not isinstance(pin,str) or not pin.isascii() or not pin.isdigit() or not 6<=len(pin)<=12:raise ValueError('Invalid PIN')
                trial=hashlib.pbkdf2_hmac('sha256',pin.encode('ascii'),bytes.fromhex(data['salt']),ITERATIONS).hex()
                valid=hmac.compare_digest(trial,data['digest'])
            except (OSError,ValueError,TypeError):valid=False
            if valid:
                self.failures=0;self._grant_until=now+15;return True
            self._grant_until=0.;self.failures+=1
            if self.failures>=3:self.blocked_until=now+60;self.failures=0
            return False

    def consume_unlock(self):
        with self.lock:
            valid=self._grant_until>self.clock();self._grant_until=0.
            return valid

    def locked(self):
        if not self.latch.exists():return False
        try:
            data=json.loads(self.latch.read_text(encoding='utf-8'))
            if set(data)!={'schema','kids_locked'} or data['schema']!=1 or type(data['kids_locked']) is not bool:return True
            return data['kids_locked']
        except (OSError,ValueError,TypeError):return True

    def store_lock(self,locked):
        if type(locked) is not bool:raise ValueError('Boolean latch required')
        atomic_json(self.latch,{'schema':1,'kids_locked':locked})

def setup_console(gate):
    """No stdin/command-line PIN arguments or echoing fallback to unsafe input()."""
    if sys.stdin is None or not sys.stdin.isatty():raise RuntimeError('Use an interactive parent console')
    print('Thiết lập mã phụ huynh tại máy: 6–12 chữ số. Không đọc mã vào microphone.')
    with __import__('warnings').catch_warnings():
        __import__('warnings').simplefilter('error',getpass.GetPassWarning)
        first=getpass.getpass('Mã phụ huynh (ẩn): ')
        second=getpass.getpass('Nhập lại (ẩn): ')
    gate.setup(first,second)
    del first,second
    print('Đã lưu mã băm có muối. Trong G4.9, nhấn F9 để nhập mã và rời Kids Mode.')

class ParentConsole:
    """F9 is checked separately from F8; main loop consumes the one-use grant."""
    def __init__(self,gate,key_down,stop,notify=lambda:None):
        self.gate=gate;self.key_down=key_down;self.stop=stop;self.notify=notify
        self.thread=None;self.authorized=threading.Event()
        self.prompting=threading.Event()

    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self._run,daemon=True,name='g49-parent-console');self.thread.start()

    def _run(self):
        was_down=False
        while not self.stop.is_set():
            down=self.key_down()
            if down and not was_down:
                self.prompting.set()
                self.notify()  # pause/cancel lesson output before local secret entry
                if sys.stdin is None or not sys.stdin.isatty():
                    print('[Phụ huynh]: Dùng nút Thiết lập / mở khóa phụ huynh trên AI PC; giữ khóa Kids Mode.')
                elif self.gate.clock()<self.gate.blocked_until:
                    print('[Phụ huynh]: Tạm khóa nhập mã; chờ 60 giây.')
                else:
                    try:
                        with __import__('warnings').catch_warnings():
                            __import__('warnings').simplefilter('error',getpass.GetPassWarning)
                            pin=getpass.getpass('Mã phụ huynh để rời Kids Mode (ẩn): ')
                        valid=self.gate.authenticate(pin);del pin
                        if valid:self.authorized.set()
                        else:print('[Phụ huynh]: Mã chưa hợp lệ; giữ khóa Kids Mode.')
                    except (EOFError,KeyboardInterrupt,OSError,Warning):
                        print('[Phụ huynh]: Chưa xác thực; giữ khóa Kids Mode.')
                self.prompting.clear()
            was_down=down;self.stop.wait(.1)

    def close(self):
        # Never force-kill an input thread; no child transcript/PIN is persisted.
        if self.thread is not None:self.thread.join(timeout=.3)
        return self.thread is None or not self.thread.is_alive()
