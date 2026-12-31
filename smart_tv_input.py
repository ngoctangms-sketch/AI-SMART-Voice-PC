"""Owned, bounded capture and single-request STT workers. Audio only lives in RAM."""
from dataclasses import dataclass,field
import queue
import threading
import time


def put_latest(target,value):
    try:target.put_nowait(value)
    except queue.Full:
        try:target.get_nowait();target.task_done()
        except queue.Empty:pass
        target.put_nowait(value)


@dataclass(frozen=True)
class RecognitionResult:
    sequence:int
    payload:object=field(repr=False)
    context:object=field(repr=False)
    error:str=''
    milliseconds:float=0.
    deadline:float|None=None


class RecognitionWorker:
    """One engine request at a time; superseded queued utterances are dropped."""
    def __init__(self,recognize,*,error_category=None,timeout=5,clock=time.monotonic):
        self.recognize=recognize;self.error_category=error_category or (lambda exc:'STT_NETWORK')
        self.timeout=timeout;self.clock=clock
        self.pending=queue.Queue(maxsize=1);self.results=queue.Queue(maxsize=1)
        self.stop=threading.Event();self.lock=threading.Lock();self.sequence=0;self.thread=None

    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self._run,daemon=True,name='single-stt')
            self.thread.start()

    def submit(self,audio,context):
        with self.lock:
            if self.stop.is_set():return None
            self.sequence+=1
            put_latest(self.pending,(self.sequence,audio,context,self.clock()))
            return self.sequence

    def cancel(self):
        with self.lock:
            self.sequence+=1
            for target in (self.pending,self.results):
                while True:
                    try:target.get_nowait();target.task_done()
                    except queue.Empty:break

    def _run(self):
        while not self.stop.is_set():
            try:sequence,audio,context,queued=self.pending.get(timeout=.1)
            except queue.Empty:continue
            try:
                if self.clock()-queued>self.timeout:
                    with self.lock:
                        if not self.stop.is_set() and sequence==self.sequence:
                            put_latest(self.results,RecognitionResult(sequence,None,context,'STT_TIMEOUT'))
                    continue
                started=self.clock();payload=None;error=''
                try:payload=self.recognize(audio)
                except Exception as exc:error=self.error_category(exc)
                finished=self.clock()
                elapsed=finished-started
                if finished-queued>self.timeout:error='STT_TIMEOUT';payload=None
                with self.lock:
                    if not self.stop.is_set() and sequence==self.sequence:
                        put_latest(self.results,RecognitionResult(sequence,payload,context,error,elapsed*1000,queued+self.timeout))
            finally:self.pending.task_done()

    def poll(self):
        try:
            result=self.results.get_nowait();self.results.task_done()
            if result.sequence!=self.sequence:return None
            if not result.error and result.deadline is not None and self.clock()>result.deadline:
                return RecognitionResult(result.sequence,None,result.context,'STT_TIMEOUT',result.milliseconds)
            return result
        except queue.Empty:return None

    def close(self):
        self.stop.set();self.cancel()
        if self.thread is not None:self.thread.join(timeout=self.timeout+1)
        return self.thread is None or not self.thread.is_alive()


class CaptureWorker:
    """Cancellable listener with at most three consecutive device recovery attempts."""
    def __init__(self,listen,recover,on_error=None):
        self.listen=listen;self.recover=recover;self.on_error=on_error or (lambda category:None)
        self.results=queue.Queue(maxsize=1);self.stop=threading.Event();self.thread=None
        self.recovery_attempts=0

    def start(self):
        if self.thread is None:
            self.thread=threading.Thread(target=self._run,daemon=True,name='voice-capture')
            self.thread.start()

    def _run(self):
        while not self.stop.is_set():
            try:
                value=self.listen(self.stop)
                if value is not None:put_latest(self.results,value)
                if value is not None:self.recovery_attempts=0
            except (OSError,RuntimeError):
                self.on_error('MICROPHONE')
                recovered=False
                while self.recovery_attempts<3:
                    attempt=self.recovery_attempts
                    self.recovery_attempts+=1
                    if self.stop.wait(.5*(2**attempt)):return
                    try:self.recover();recovered=True;break
                    except (OSError,RuntimeError):pass
                if not recovered:return

    def poll(self):
        try:
            value=self.results.get_nowait();self.results.task_done();return value
        except queue.Empty:return None

    def close(self):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=3)
        return self.thread is None or not self.thread.is_alive()
