"""Recover this process's capture stream without restarting the assistant.

PortAudio 0.5.6 keeps a device inventory from initialization. Its refresh adapter
is called ONLY by the capture owner after its stream has closed, or by an idle
panel with no capture jobs. It never touches Windows devices or other processes.
"""
from contextlib import contextmanager
import queue
import threading
import time
from smart_tv_input import put_latest

_audio_lock=threading.RLock()

@contextmanager
def audio_owner():
    with _audio_lock:yield

def refresh_devices(sd):
    with _audio_lock:
        # Explicit compatibility boundary for private PortAudio lifecycle hooks.
        if sd.__version__!='0.5.6':
            raise OSError('DEVICE_REFRESH_UNSUPPORTED')
        if sd._initialized:
            sd._terminate()
        sd._initialize()

class MissingMicrophone(OSError):pass

class ResilientCapture:
    """Retry 0.5, 1, 2, 5, 10 seconds, then at most once every 10 seconds.

    A single owner thread configures and listens. Waiting/pause/stop are
    interruptible. Captured audio never survives a disconnect or pause.
    """
    DELAYS=(.5,1.,2.,5.,10.)

    def __init__(self,listen,recover,on_error=None,*,paused=None,on_state=None,clock=time.monotonic):
        self.listen=listen;self.recover=recover
        self.on_error=on_error or (lambda category:None)
        self.paused=paused or (lambda:False);self.on_state=on_state or (lambda state:None)
        self.clock=clock;self.stop=threading.Event();self.retry=threading.Event()
        self.results=queue.Queue(maxsize=1);self.thread=None
        self.lock=threading.Lock();self.state='STARTING';self.level=0.;self.level_at=0.
        self.recovery_attempts=0;self.last_error='NONE'

    def set_state(self,state):
        with self.lock:
            changed=self.state!=state;self.state=state
            if state!='READY':self.level=0.
        if changed:self.on_state(state)

    def update_level(self,rms):
        if self.stop.is_set() or self.paused():return
        self.set_state('READY')  # Only actual input callbacks establish readiness.
        with self.lock:
            self.level=max(0.,min(32768.,float(rms)));self.level_at=self.clock()
            self.recovery_attempts=0;self.last_error='NONE'

    def snapshot(self):
        with self.lock:
            return {'state':self.state,'rms':self.level if self.clock()-self.level_at<1 else 0.,
                    'attempts':self.recovery_attempts,'error':self.last_error}

    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self._run,daemon=True,name='ai-pc-device-owner');self.thread.start()

    def discard(self):
        while self.poll() is not None:pass

    def _wait(self,seconds):
        deadline=self.clock()+seconds
        while not self.stop.is_set() and self.clock()<deadline:
            if self.retry.is_set():self.retry.clear();return
            if self.paused():return
            self.stop.wait(min(.1,max(0,deadline-self.clock())))

    def _run(self):
        ready=False
        try:
            while not self.stop.is_set():
                if self.paused():
                    ready=False;self.discard();self.set_state('PAUSED');self.stop.wait(.1);continue
                try:
                    if not ready:
                        self.set_state('CONNECTING');self.recover()
                        if self.stop.is_set() or self.paused():continue
                        ready=True
                    value=self.listen(self.stop)
                    if value is not None and not self.stop.is_set() and not self.paused():
                        self.set_state('READY')
                        put_latest(self.results,value);self.recovery_attempts=0;self.last_error='NONE'
                except (OSError,RuntimeError,ValueError) as exc:
                    ready=False;self.discard()
                    category='NOT_CONNECTED' if isinstance(exc,MissingMicrophone) else 'OPEN_ERROR'
                    changed=self.last_error!=category
                    self.last_error=category;self.set_state('WAITING_DEVICE' if category=='NOT_CONNECTED' else 'DEVICE_ERROR')
                    if changed:self.on_error('MICROPHONE')
                    delay=self.DELAYS[min(self.recovery_attempts,len(self.DELAYS)-1)]
                    self.recovery_attempts=min(self.recovery_attempts+1,1000000)
                    self._wait(delay)
        finally:self.discard();self.set_state('STOPPED')

    def poll(self):
        try:value=self.results.get_nowait();self.results.task_done();return value
        except queue.Empty:return None

    def close(self):
        self.stop.set();self.retry.set()
        if self.thread is not None:self.thread.join(timeout=3)
        return self.thread is None or not self.thread.is_alive()
