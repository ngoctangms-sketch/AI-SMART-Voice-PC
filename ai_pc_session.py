"""In-process desktop control; no cross-process keys, termination or IPC."""
import queue
import threading
import time


class DesktopCommands:
    ACTIONS=frozenset(('pause','resume','stop_reading','stop','meeting_on','meeting_off','retry_mic'))

    def __init__(self):
        self.commands=queue.Queue(maxsize=16)
        self.paused=threading.Event()
        self.meeting=threading.Event()
        self.quiet_start=False
        self.presence_absent=threading.Event()
        self.responses=queue.Queue(maxsize=8)
        self.heard=queue.Queue(maxsize=8)  # lệnh nói đã nhận, chỉ để hiện trên bảng (RAM)
        self.text_commands=queue.Queue(maxsize=4)
        self.last_submission=('',0.)

    def note_heard(self,text):
        """Cho bảng điều khiển biết lệnh nói vừa nhận. Đầy thì bỏ mục cũ nhất; không lưu file."""
        if not isinstance(text,str) or not text.strip():return
        for _ in range(2):
            try:self.heard.put_nowait(text.strip()[:300]);return
            except queue.Full:
                try:self.heard.get_nowait()
                except queue.Empty:pass

    def send_text(self,text,*,clock=time.monotonic):
        if not isinstance(text,str) or not text.strip() or len(text)>2000 or any(ord(c)<32 and c not in '\n\t' for c in text):return False
        if self.meeting.is_set():return False
        text=text.strip();now=clock()
        if self.last_submission[0]==text and now-self.last_submission[1]<1:return False
        try:self.text_commands.put_nowait((text,now));self.last_submission=(text,now);return True
        except queue.Full:return False

    def poll_text(self,*,clock=time.monotonic):
        try:
            text,at=self.text_commands.get_nowait()
            return text if not self.meeting.is_set() and clock()-at<10 else None
        except queue.Empty:return None

    def send(self,action):
        if action not in self.ACTIONS:raise ValueError('Unknown desktop action')
        try:self.commands.put_nowait(action);return True
        except queue.Full:return False

    def drain(self,app,stt,capture):
        changed=False
        for _ in range(16):
            try:action=self.commands.get_nowait()
            except queue.Empty:break
            if action=='stop':app._runtime_stop.set()
            if action=='pause':self.paused.set()
            elif action=='resume' and not self.meeting.is_set():self.paused.clear()
            elif action=='meeting_on':self.meeting.set();self.paused.set()
            elif action=='meeting_off':self.meeting.clear()  # explicit resume still required
            elif action=='retry_mic' and capture is not None and hasattr(capture,'retry'):capture.retry.set()
            if action in ('stop','pause','meeting_on'):
                while not self.text_commands.empty():
                    try:self.text_commands.get_nowait()
                    except queue.Empty:break
            # Cancel generations before another recognition result can dispatch.
            app.invalidate_pending_answer()
            if stt is not None:stt.cancel()
            if capture is not None:
                while capture.poll() is not None:pass
            app.CONVERSATION.clear()
            if app.KIDS.active:app.KIDS.pause('DESKTOP_PAUSED')
            changed=True
        return changed


class DesktopSession:
    """Owns only the app loaded by this panel. Existing assistants are untouched."""
    def __init__(self,launcher):
        self.launcher=launcher
        self.app=None
        self.thread=None
        self.events=queue.Queue()
        self.stopping=False
        self.quiet_start=False

    @property
    def running(self):return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.running:return False,'Phiên của cửa sổ này đang chạy.'
        if self.app is not None and getattr(self.app,'_cleanup_incomplete',False):
            return False,'Thiết bị chưa đóng xong. Thoát cửa sổ này trước khi khởi động lại.'
        if self.launcher.another_assistant_running():
            return False,'Một phiên meo meo khác đang chạy. Thoát phiên đó trước; chưa mở microphone.'
        if self.launcher.configuration_error():return False,'Cấu hình lỗi; xuất chẩn đoán để kiểm tra.'
        from smart_tv_parent import ParentGate
        if not ParentGate(self.launcher.ROOT).configured:
            return False,'Cần đặt mã phụ huynh: nhấn Thiết lập / mở khóa phụ huynh trên bảng điều khiển.'
        self.launcher.verify_runtime(self.launcher.ROOT)
        self.app=None;self.stopping=False
        self.thread=threading.Thread(target=self._run,name='ai-pc-owned-runtime',daemon=False)
        self.thread.start()
        return True,'Đang khởi động; microphone và loa chưa được xác minh.'

    def _run(self):
        try:
            self.app=self.launcher.load_application()
            if self.stopping:return
            self.app.DESKTOP_COMMANDS.quiet_start=self.quiet_start
            code=self.app.main()
            # A voice restart is offered as a fresh start button, never execv from a worker.
            self.events.put(('stopped','Phiên đã dừng. Nhấn Bắt đầu để chạy lại.' if code in (0,None) else 'Khởi động lỗi hoặc khóa đang bận; xem chẩn đoán.'))
        except Exception as exc:self.events.put(('error','Lỗi khởi động: '+type(exc).__name__))

    def command(self,action):
        if action not in DesktopCommands.ACTIONS:raise ValueError('Unknown desktop action')
        if not self.running:return False
        if action=='stop':self.stopping=True
        return self.app.DESKTOP_COMMANDS.send(action) if self.app is not None else action=='stop'

    @property
    def paused(self):return self.app is not None and self.app.DESKTOP_COMMANDS.paused.is_set()

    def submit_text(self,text):
        return bool(self.running and self.app is not None and self.app.DESKTOP_COMMANDS.send_text(text))

    def snapshot(self):
        if not self.running:return {'state':'STOPPED','rms':0.}
        if self.app is None:return {'state':'STARTING','rms':0.}
        commands=self.app.DESKTOP_COMMANDS
        if commands.meeting.is_set():return {'state':'MEETING','rms':0.}
        if commands.paused.is_set():return {'state':'PAUSED','rms':0.}
        capture=getattr(self.app,'CAPTURE_OWNER',None)
        data=capture.snapshot() if capture is not None else {'state':'STARTING','rms':0.}
        if self.app.SPEECH_OUTPUT.busy:data=dict(data,state='SPEAKING')
        elif self.app.DIAGNOSTICS.values.get('stt')=='REQUESTING':data=dict(data,state='PROCESSING')
        return data
