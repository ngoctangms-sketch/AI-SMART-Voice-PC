"""Optional local face-presence hint; never identity, authentication or recording.

Off on every launch. The UI must explicitly enable it. A separate owned process
contains camera-driver hangs. Only PRESENT/ABSENT/UNKNOWN cross the pipe.
"""
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

class PresenceFilter:
    def __init__(self,clock=time.monotonic):self.clock=clock;self.last_seen=clock()
    def update(self,has_face):
        if has_face:self.last_seen=self.clock();return 'PRESENT'
        return 'ABSENT' if self.clock()-self.last_seen>=30 else 'UNKNOWN'

def capability():
    try:
        import cv2
        factory=getattr(cv2,'CascadeClassifier',None) or getattr(getattr(cv2,'xobjdetect',None),'CascadeClassifier',None)
        model=Path(cv2.data.haarcascades)/'haarcascade_frontalface_default.xml'
        return bool(factory and model.is_file())
    except (ImportError,AttributeError,OSError):return False

def worker(camera):
    import cv2
    stop=threading.Event()
    threading.Thread(target=lambda:(sys.stdin.readline(),stop.set()),daemon=True).start()
    capture=None
    try:
        if not capability():raise RuntimeError('UNSUPPORTED')
        factory=getattr(cv2,'CascadeClassifier',None) or cv2.xobjdetect.CascadeClassifier
        detector=factory(str(Path(cv2.data.haarcascades)/'haarcascade_frontalface_default.xml'))
        if detector.empty():raise RuntimeError('UNSUPPORTED')
        capture=cv2.VideoCapture(camera,cv2.CAP_DSHOW)
        if not capture.isOpened():raise OSError('CAMERA_UNAVAILABLE')
        capture.set(cv2.CAP_PROP_FRAME_WIDTH,640);capture.set(cv2.CAP_PROP_FRAME_HEIGHT,480)
        filter=PresenceFilter()
        while not stop.is_set():
            ok,frame=capture.read()
            if not ok:raise OSError('CAMERA_READ')
            gray=cv2.cvtColor(cv2.resize(frame,(320,240)),cv2.COLOR_BGR2GRAY)
            faces=detector.detectMultiScale(gray,scaleFactor=1.15,minNeighbors=5,minSize=(35,35))
            state=filter.update(len(faces)>0)
            del frame,gray,faces
            print(json.dumps({'state':state}),flush=True)
            stop.wait(1.)
    except Exception:print('{"state":"ERROR"}',flush=True)
    finally:
        if capture is not None:capture.release()

class PresenceMonitor:
    def __init__(self):
        self.process=None;self.reader=None;self.events=queue.Queue(maxsize=2)
        self.state='OFF';self.last_update=0.

    def start(self,camera,*,consent=False):
        if not consent or type(camera) is not int or not 0<=camera<=9:raise ValueError('CAMERA_CONSENT_REQUIRED')
        if self.process is not None:raise RuntimeError('CAMERA_ALREADY_OPEN')
        python=Path(sys.executable).with_name('python.exe')
        self.process=subprocess.Popen([str(python),'-B','-u','-X','utf8',str(Path(__file__).resolve()),'--worker',str(camera)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8',
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),shell=False)
        self.state='STARTING';self.last_update=time.monotonic()
        process=self.process
        def read():
            for line in process.stdout:
                try:
                    value=json.loads(line)['state']
                    if value not in {'PRESENT','ABSENT','UNKNOWN','ERROR'}:continue
                except (ValueError,KeyError,TypeError):continue
                try:self.events.put_nowait(value)
                except queue.Full:
                    try:self.events.get_nowait()
                    except queue.Empty:pass
                    try:self.events.put_nowait(value)
                    except queue.Full:pass
        self.reader=threading.Thread(target=read,daemon=True,name='ai-pc-presence-status');self.reader.start()

    def poll(self):
        while True:
            try:self.state=self.events.get_nowait();self.last_update=time.monotonic()
            except queue.Empty:break
        if self.process is not None and (self.process.poll() is not None or time.monotonic()-self.last_update>12):
            self.stop();self.state='ERROR'
        return self.state

    def stop(self):
        process=self.process
        if process is not None:
            try:
                if process.poll() is None:process.stdin.write('STOP\n');process.stdin.flush()
                process.wait(timeout=2)
            except (OSError,subprocess.TimeoutExpired):
                if process.poll() is None:process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
            finally:
                if self.reader:self.reader.join(timeout=1)
                for stream in (process.stdin,process.stdout):
                    if stream:stream.close()
                self.process=None
        while not self.events.empty():
            try:self.events.get_nowait()
            except queue.Empty:break
        self.state='OFF'

if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--worker' or not sys.argv[2].isdigit() or not 0<=int(sys.argv[2])<=9:raise SystemExit(2)
    worker(int(sys.argv[2]))
