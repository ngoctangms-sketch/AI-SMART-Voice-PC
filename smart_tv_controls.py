"""Điều khiển có kiểm tra foreground; không khởi động/mở lại ứng dụng khác."""
import ctypes
from dataclasses import dataclass
import json
import queue
from pathlib import Path
import re
import subprocess
import threading
import time

from smart_tv_web import folded


@dataclass(frozen=True)
class ControlIntent:
    action: str
    text: str = ''


COMMANDS = {
    'volume_up': ('tang am luong', 'tang am', 'to len', 'van to', 'van am luong len', 'cho am luong to len'),
    'volume_down': ('giam am luong', 'giam am', 'nho lai', 'van nho', 'van am luong xuong', 'cho am luong nho xuong'),
    'mute': ('tat tieng', 'tat am luong', 'mute'),
    'unmute': ('bat tieng', 'mo tieng', 'bo tat tieng'),
    'switch_window': ('chuyen cua so',),
    'minimize': ('thu nho cua so', 'thu nho cua so hien tai'),
    'maximize': ('phong to cua so', 'phong to cua so hien tai'),
    'next_tab': ('chuyen tab tiep theo', 'tab tiep theo'),
    'previous_tab': ('quay ve tab truoc', 'chuyen tab truoc'),
    'desktop': ('hien man hinh desktop', 'hien desktop', 'hien thi desktop', 'man hinh chinh', 'desktop', 'mo desktop'),
    'scroll_down': ('cuon xuong', 'cuon trang xuong'),
    'scroll_up': ('cuon len', 'cuon trang len'),
    'back': ('quay lai', 'trang truoc', 'quay lai trang truoc', 'quay ve trang truoc'),
    'forward': ('trang tiep theo', 'trang ke tiep'),
    'new_tab': ('mo tab moi', 'mo them tab moi', 'mo them mot tab moi'),
    'close_tab': ('dong tab nay', 'dong tab hien tai', 'dong tab', 'tat tab nay', 'dong trang web', 'dong cai tab nay', 'dong tab dang xem'),
    'close_youtube': ('tat youtube', 'dong youtube', 'tat tab youtube', 'dong tab youtube', 'tat yt', 'dong yt'),
    'reload': ('tai lai trang', 'tai lai trang web', 'refresh trang'),
    'fullscreen_on': ('toan man hinh', 'phong to', 'bat toan man hinh'),
    'fullscreen_off': ('thoat toan man hinh', 'tat toan man hinh', 'thu nho'),
    'video_pause': ('tam dung phim', 'tam dung video', 'tam dung video nay', 'tam dung', 'tam dung youtube', 'tam dung you tube', 'tat nhac', 'dung nhac', 'ngung nhac', 'dung phat', 'ngung phat'),
    'video_resume': ('phat tiep', 'phat tiep video', 'tiep tuc', 'tiep tuc phat', 'tiep tuc phim', 'phat tiep youtube'),
    'seek_forward': ('tua toi 10 giay', 'tua toi muoi giay', 'tua di 10 giay', 'tua di', 'tua nhanh'),
    'seek_back': ('tua lai 10 giay', 'tua lai muoi giay', 'tua lui 10 giay', 'tua lai', 'lui lai'),
    'video_fullscreen': ('toan man hinh video', 'toan man hinh phim', 'bat toan man hinh video', 'bat toan man hinh phim'),
    'video_exit_fullscreen': ('thoat toan man hinh video', 'thoat toan man hinh phim'),
    'video_next': ('video tiep theo', 'video ke tiep', 'chuyen video tiep theo'),
}
ALIASES = {phrase: action for action, phrases in COMMANDS.items() for phrase in phrases}


def parse_control_command(command):
    if not isinstance(command, str):
        return None
    original = re.sub(r'\s+', ' ', command).strip().rstrip('?.!')
    q = folded(original)
    prefix = re.match(r'^(?:hay|lam on|giup (?:anh|toi)|cho (?:anh|toi))\s+', q)
    if prefix:
        original, q = original[prefix.end():], q[prefix.end():]
    find = re.match(r'^tim tren trang(?:\s+tu khoa)?(?:\s+|$)', q)
    if find:
        term = original[find.end():].strip(' "“”')
        if not term or len(term) > 200 or any(ord(c) < 32 for c in term):
            return ControlIntent('invalid')
        return ControlIntent('find', term)
    if q in ALIASES:
        return ControlIntent(ALIASES[q])
    # A broad tab request must not fall through to legacy process/window closing.
    if re.match(r'^(?:dong|tat)\s+(?:tat ca|toan bo|het)\s+(?:cac\s+)?tab\b',q):
        return ControlIntent('invalid')
    suffix = re.search(r'\s+(?:di|nhe|giup anh|giup toi|cho anh|cho toi|mot chut)$', q)
    if suffix:
        q = q[:suffix.start()]
    if q in ALIASES:
        return ControlIntent(ALIASES[q])
    service = re.fullmatch(r'(.+?)(?:\s+tren)?\s+(youtube|you tube|netflix|vieon|vie on|hbo go|hbo max|max|vtv go|fpt play|tv360|galaxy play)', q)
    if service and ALIASES.get(service[1]) in {'video_pause','video_resume','video_fullscreen','video_exit_fullscreen','video_next','seek_forward','seek_back'}:
        return ControlIntent(ALIASES[service[1]] if service[2] in {'youtube','you tube'} else 'unsupported_player')
    # Không biến yêu cầu tua không hỗ trợ thành phát phim/tìm kiếm hoặc phím mũi tên.
    if re.match(r'^tua (?:toi|lai|lui|di)\b', q):
        return ControlIntent('invalid')
    return None


@dataclass(frozen=True)
class ControlResult:
    performed: bool
    reason: str
    duplicate: bool = False


class WindowsControlBackend:
    def __init__(self, helper=None):
        self.helper = Path(helper) if helper else Path(__file__).with_name('smart_tv_control_host.ps1')
        self.fullscreen_owned = {}

    def foreground(self):
        api = ctypes.windll.user32.GetForegroundWindow
        api.argtypes, api.restype = [], ctypes.c_void_p
        return api() or 0

    def _exchange(self, payload):
        result = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
             '-File', str(self.helper)], input=json.dumps(payload, ensure_ascii=True),
            capture_output=True, encoding='utf-8', errors='strict', timeout=8,
            creationflags=0x08000000, check=True)
        return json.loads(result.stdout)

    def warmup(self):
        pass

    def close(self):
        pass

    def perform(self, intent, expected_hwnd, deadline=None):
        if intent.action not in set(COMMANDS) | {'find'}:
            return ControlResult(False, 'Lệnh điều khiển hoặc khoảng tua chưa được hỗ trợ.')
        payload = {'action': intent.action, 'text': intent.text, 'expected_hwnd': str(expected_hwnd)}
        payload['browser_fullscreen_root'] = self.fullscreen_owned.get(expected_hwnd, '')
        if deadline is not None:
            payload['deadline_ms'] = int(deadline * 1000)
        try:
            data = self._exchange(payload)
            if not isinstance(data, dict) or type(data.get('performed')) is not bool or not isinstance(data.get('reason'), str):
                self.close()
                raise ValueError('invalid response')
            reason = data['reason']
            if data.get('browser_fullscreen_owned') is True and isinstance(data.get('browser_fullscreen_root'), str):
                self.fullscreen_owned[expected_hwnd] = data['browser_fullscreen_root']
            elif data.get('browser_fullscreen_owned') is False:
                self.fullscreen_owned.pop(expected_hwnd, None)
            if data['performed']:
                reason = 'Đã gửi thao tác hoặc đã ở trạng thái yêu cầu.'
            else:
                for prefix, message in (
                    ('Foreground changed', 'Cửa sổ đang chọn đã thay đổi; bỏ qua.'),
                    ('Focus changed', 'Vị trí nhập liệu đã thay đổi; bỏ qua.'),
                    ('Unknown foreground', 'Chưa xác minh được cửa sổ hoặc focus; bỏ qua.'),
                    ('Dialog or password', 'Đang ở hộp thoại hoặc ô mật khẩu; bỏ qua.'),
                    ('Select a normal', 'Hãy chọn cửa sổ Chrome hoặc Edge trước.'),
                    ('An editable field', 'Đang chọn ô nhập liệu; bỏ qua thao tác trang.'),
                    ('Last tab', 'Chỉ còn một tab hoặc chưa rõ số tab; giữ trình duyệt mở.'),
                    ('Only an identified', 'Chỉ hỗ trợ video YouTube đã nhận diện; bỏ qua trình phát khác.'),
                    ('No unique', 'Chưa xác định duy nhất nút điều khiển hoặc tab; bỏ qua.'),
                    ('Cannot identify', 'Chưa xác định đúng tab hoặc trình phát; bỏ qua.'),
                    ('Control request expired', 'Lệnh điều khiển đã quá hạn; bỏ qua.'),
                    ('Fullscreen mode unknown', 'Chưa xác định chế độ toàn màn hình; anh có thể nhấn F11 để thoát trình duyệt.'),
                ):
                    if reason.startswith(prefix):
                        reason=message
                        break
            return ControlResult(data['performed'], reason[:240])
        except (OSError, subprocess.SubprocessError, UnicodeError, ValueError):
            return ControlResult(False, 'Không xác minh được cửa sổ hoặc thao tác quá hạn; đã bỏ qua.')


class PersistentWindowsControlBackend(WindowsControlBackend):
    """One owned hidden process; compile native classes once. Never retry a timed-out action."""
    def __init__(self, helper=None):
        super().__init__(helper)
        self.process = None
        self.responses = None
        self.lock = threading.RLock()

    @staticmethod
    def _read(process, responses):
        try:
            for line in process.stdout:
                responses.put(line)
        except (OSError, ValueError, UnicodeError):
            pass
        finally:
            responses.put(None)

    def _receive(self, timeout=8):
        try:
            line = self.responses.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError('Native host response timed out') from exc
        if line is None:
            raise OSError('Native host exited')
        return json.loads(line)

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        self.close()
        self.responses = queue.Queue()
        self.process = subprocess.Popen(
            ['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass',
             '-File',str(self.helper),'-Persistent'], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
            errors='strict', bufsize=1, creationflags=0x08000000)
        threading.Thread(target=self._read, args=(self.process,self.responses), daemon=True,
                         name='native-control-output').start()
        ready = self._receive()
        if not isinstance(ready, dict) or ready.get('ready') is not True:
            raise ValueError('Native host did not become ready')

    def warmup(self):
        with self.lock:
            try:
                self._start()
            except (OSError, ValueError):
                self.close()
                print('[Điều khiển]: Chưa khởi tạo được bộ Windows; sẽ kiểm tra lại khi có lệnh mới.')

    def _exchange(self, payload):
        with self.lock:
            try:
                self._start()
                self.process.stdin.write(json.dumps(payload, ensure_ascii=True) + '\n')
                self.process.stdin.flush()
                return self._receive()
            except (OSError, ValueError):
                self.close()
                raise

    def close(self):
        with self.lock:
            process, self.process = self.process, None
            if process is not None:
                try:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    if process.poll() is None:
                        process.kill()
                finally:
                    for stream in (process.stdin,process.stdout):
                        if stream is not None:
                            stream.close()


class ControlExecutor:
    def __init__(self, backend=None, clock=time.monotonic, duplicate_seconds=2.5):
        self.backend = backend or PersistentWindowsControlBackend()
        self.clock, self.duplicate_seconds = clock, duplicate_seconds
        self.recent = {}
        self.lock = threading.Lock()
        self.events = {}

    def execute(self, intent, event=None):
        if intent.action == 'unsupported_player':
            return ControlResult(False, 'Chưa có bộ điều khiển video cho dịch vụ này; anh hãy dùng nút của trình phát.')
        if intent.action == 'invalid':
            return ControlResult(False, 'Lệnh chưa đủ rõ hoặc chưa được hỗ trợ; không thực hiện thao tác.')
        with self.lock:
            key, now = (intent.action, intent.text), self.clock()
            if event is not None:
                self.events = {k: at for k, at in self.events.items() if now-at < 30}
                if event.identity in self.events:
                    return ControlResult(False, 'Đoạn âm thanh này đã được xử lý.', True)
                # Reserve even a failed event: uncertain native outcomes must not replay.
                self.events[event.identity] = now
                if len(self.events) > 128:
                    self.events.pop(next(iter(self.events)))
                if event.deadline <= time.time():
                    return ControlResult(False, 'Lệnh điều khiển đã quá hạn; bỏ qua.')
            # Không dùng HWND trong khóa: Alt+Tab/Win+D đổi foreground sau lệnh đầu.
            if event is None and key in self.recent and now - self.recent[key] < self.duplicate_seconds:
                return ControlResult(False, 'Bỏ qua lệnh trùng trong 2,5 giây.', True)
            self.recent = {k: value for k, value in self.recent.items() if now - value < self.duplicate_seconds}
            try:
                hwnd = event.hwnd if event is not None else self.backend.foreground()
                if not hwnd:
                    return ControlResult(False, 'Chưa xác định cửa sổ đang chọn; đã bỏ qua.')
                result = (self.backend.perform(intent, hwnd, deadline=event.deadline) if event is not None
                          else self.backend.perform(intent, hwnd))
            except OSError:
                return ControlResult(False, 'Không truy cập được cửa sổ đang chọn; đã bỏ qua.')
            if result.performed:
                self.recent[key] = self.clock()
            return result


@dataclass(frozen=True)
class ControlEvent:
    identity: str
    hwnd: int
    deadline: float


class ControlDispatcher:
    def __init__(self, executor, clock=time.perf_counter, permission_guard=None):
        self.executor, self.clock = executor, clock
        self.permission_guard=permission_guard or (lambda:True)
        self.queue = queue.Queue(maxsize=4)
        self.thread = None
        self.stopping = threading.Event()
        self.lock = threading.Lock()

    def start(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._worker, daemon=True, name='voice-controls')
                self.thread.start()

    def submit(self, intent, event):
        if not self.permission_guard():return ControlResult(False,'Quyền điều khiển đang khóa.')
        self.start()
        try:
            self.queue.put_nowait((intent,event,self.clock()))
            return ControlResult(False, 'Đã nhận lệnh; đang kiểm tra cửa sổ.')
        except queue.Full:
            return ControlResult(False, 'Hàng đợi điều khiển đầy; bỏ qua lệnh mới.')

    def _worker(self):
        self.executor.backend.warmup()
        while not self.stopping.is_set():
            try:
                intent,event,queued = self.queue.get(timeout=.1)
            except queue.Empty:
                continue
            started = self.clock()
            try:
                if self.stopping.is_set() or not self.permission_guard():
                    continue
                result = self.executor.execute(intent, event=event)
                print(f'[Điều khiển/{intent.action}]: {result.reason} '
                      f'[hàng đợi={(started-queued)*1000:.0f}ms; xử lý={(self.clock()-started)*1000:.0f}ms]')
            except Exception as exc:
                print(f'[Điều khiển]: Bỏ qua lỗi {type(exc).__name__}; không tự gửi lại lệnh.')
            finally:
                self.queue.task_done()

    def close(self):
        self.stopping.set()
        self.executor.backend.close()
