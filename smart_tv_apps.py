"""Nhận diện ứng dụng và mở trên Windows; không chứa mã ứng dụng TV giả."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import webbrowser

from smart_tv_info import normalize


@dataclass(frozen=True)
class Service:
    name: str
    aliases: tuple
    installed_names: tuple
    url: str


# Đây là tên dịch vụ, không phải AppID. AppID chỉ lấy từ Get-StartApps trên máy.
SERVICES = {
    'netflix': Service('Netflix', ('netflix', 'nét flix', 'nét phích', 'nét flích'), ('netflix',), 'https://www.netflix.com/vn/'),
    'vieon': Service('VieON', ('vieon', 'vie on', 'vi on', 'vi ôn'), ('vieon', 'vie on'), 'https://vieon.vn/'),
    # HBO Max hiện có tại Việt Nam; tên gọi HBO GO cũ đi đến dịch vụ hiện hành.
    'hbo': Service('HBO Max', ('hbo go', 'hbo max', 'hbo', 'max', 'hát bê ô go'), ('hbo max', 'max'), 'https://www.hbomax.com/vn/vi'),
    'youtube': Service('YouTube', ('youtube', 'you tube', 'yu túp', 'du túp', 'yt'), ('youtube',), 'https://www.youtube.com'),
    'vtvgo': Service('VTV Go', ('vtv go', 'vtvgo', 'vtv gô', 'v t v go', 'vê tê vê gô', 'vê tê vê go'), ('vtv go', 'vtvgo'), 'https://vtvgo.vn'),
    'fptplay': Service('FPT Play', ('fpt play', 'fptplay', 'ép pi ti play'), ('fpt play',), 'https://fptplay.vn/'),
    'tv360': Service('TV360', ('tv360', 'tv 360', 'ti vi 360'), ('tv360', 'tv 360'), 'https://tv360.vn/'),
    'galaxyplay': Service('Galaxy Play', ('galaxy play', 'galaxyplay'), ('galaxy play',), 'https://galaxyplay.vn/'),
}
ALIASES = {alias: key for key, service in SERVICES.items() for alias in service.aliases}
APP_PATTERN = '|'.join(re.escape(alias) for alias in sorted(ALIASES, key=len, reverse=True))


@dataclass(frozen=True)
class OpenIntent:
    key: str
    target: str = 'pc'


def parse_open_app(command):
    q = normalize(command)
    match = re.fullmatch(
        r'(?:(?:hãy|làm ơn|cho tôi|cho anh|giúp tôi|giúp anh)\s+)?'
        r'(?:(?:mở|bật|vào|khởi chạy|khởi động|xem)\s+)?'
        r'(?:(?:giúp tôi|giúp anh|cho tôi|cho anh)\s+)?'
        r'(?:(?:ứng dụng|app|phần mềm|trang web|website)\s+)?'
        r'(' + APP_PATTERN + r')'
        r'(?:\s+(?:trên|bằng)\s+(chrome|web|trình duyệt|máy tính|pc|windows|tv|tivi|ti vi))?'
        r'(?:\s+(?:đi|nhé|cho tôi|cho anh|giúp tôi|giúp anh|cho tôi xem|cho anh xem))?'
        r'(?:\s+để\s+(?:xem|đăng nhập|sử dụng)\b.*)?', q)
    if not match:
        return None
    target = match.group(2)
    if target in ('chrome', 'web', 'trình duyệt') or re.search(r'\b(?:trang web|website)\b', q):
        target = 'browser'
    elif target in ('tv', 'tivi', 'ti vi'):
        target = 'tv'
    else:
        target = 'pc'
    return OpenIntent(ALIASES[match.group(1)], target)


def app_question_topic(command):
    q = normalize(command)
    if not re.search(r'(?<!\w)(?:' + APP_PATTERN + r')(?!\w)', q):
        return None
    if re.search(r'^(?:đọc|tóm tắt|tổng hợp).*(?:tin tức|tin mới|tin nổi bật)', q):
        return 'news'
    if re.match(r'^(?:giới thiệu|tìm|tra cứu|giải thích|tại sao|vì sao|so sánh|đánh giá|cho (?:tôi|anh) biết)\b', q) or re.search(r'\b(?:gì|thế nào|ra sao|bao nhiêu|không)\b', q):
        return 'search'
    return None


def app_news_query(command):
    q = normalize(command)
    subject = re.search(r'\b(?:về|của)\s+(.+)$', q)
    if subject:
        return 'tìm thông tin mới nhất về ' + subject.group(1)
    mention = re.search(r'(?<!\w)(?:' + APP_PATTERN + r')(?!\w)', q)
    return 'tìm thông tin mới nhất về ' + (mention.group(0) if mention else q)


@dataclass(frozen=True)
class LaunchResult:
    requested: bool
    mode: str
    message: str
    # Shell nhận yêu cầu không chứng minh ứng dụng đã hiển thị hoặc đăng nhập.
    confirmed: bool = False


class AppLookupError(Exception):
    pass


class WindowsAppLauncher:
    def __init__(self):
        self.lock = threading.Lock()
        self.cached_apps = None
        self.cached_at = 0

    def installed_apps(self):
        with self.lock:
            if self.cached_apps is not None and time.monotonic() - self.cached_at < 30:
                return self.cached_apps
            # Không ghép câu lệnh thoại hoặc khóa API vào PowerShell.
            script = ("$ErrorActionPreference='Stop'; "
                      "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); "
                      "$apps=@(Get-StartApps | Select-Object Name,AppID); "
                      "ConvertTo-Json -InputObject $apps -Compress")
            try:
                completed = subprocess.run(
                    ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                    capture_output=True, encoding='utf-8-sig', errors='strict',
                    timeout=5, creationflags=0x08000000, check=True)
                data = json.loads(completed.stdout)
                if not isinstance(data, list):
                    raise ValueError()
                apps = []
                for row in data:
                    if not isinstance(row, dict):
                        continue
                    name, app_id = row.get('Name'), row.get('AppID')
                    if not isinstance(name, str) or not isinstance(app_id, str):
                        continue
                    # Không đoán AppID từ tên. Loại dữ liệu Shell bất thường.
                    if not app_id or len(app_id) > 512 or re.search(r'[\x00-\x20"<>|]', app_id):
                        continue
                    for key, service in SERVICES.items():
                        if normalize(name) in service.installed_names:
                            apps.append((key, name, app_id))
                            break
                self.cached_apps, self.cached_at = apps, time.monotonic()
                return apps
            except (OSError, subprocess.SubprocessError, ValueError, UnicodeError):
                raise AppLookupError('Không đọc được danh sách ứng dụng Windows; anh hãy thử lại.') from None

    def warmup(self):
        try:
            self.installed_apps()
        except AppLookupError:
            pass

    def desktop_shortcuts(self, key):
        candidates = [Path(os.environ.get('USERPROFILE', str(Path.home()))) / 'Desktop',
                      Path(os.environ.get('USERPROFILE', str(Path.home()))) / 'OneDrive' / 'Desktop',
                      Path(os.environ.get('PUBLIC', r'C:\Users\Public')) / 'Desktop']
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as registry:
                candidates.insert(0, Path(os.path.expandvars(winreg.QueryValueEx(registry, 'Desktop')[0])))
        except OSError:
            pass
        found = []
        for directory in dict.fromkeys(candidates):
            try:
                for path in directory.iterdir():
                    if path.is_file() and path.suffix.lower() in ('.lnk', '.exe') and normalize(path.stem) in SERVICES[key].installed_names:
                        found.append(path)
            except OSError:
                continue
        return found

    def launch(self, intent, allow_web=False):
        service = SERVICES[intent.key]
        if intent.target == 'tv':
            return LaunchResult(False, 'unsupported', 'Hiện trợ lý chạy trên PC, chưa có kết nối điều khiển ứng dụng TV.')
        if intent.target != 'browser':
            discovery_error = None
            try:
                installed = [row for row in self.installed_apps() if row[0] == intent.key]
            except AppLookupError as exc:
                installed, discovery_error = [], str(exc)
            ids = list(dict.fromkeys(row[2] for row in installed))
            if len(ids) > 1:
                return LaunchResult(False, 'ambiguous', f'Có nhiều ứng dụng {service.name}; chưa xác định được bản cần mở.')
            shortcuts = [] if ids else self.desktop_shortcuts(intent.key)
            try:
                if ids:
                    os.startfile('shell:AppsFolder\\' + ids[0])
                    return LaunchResult(True, 'installed', f'Đã gửi yêu cầu mở {service.name} trên Windows.')
                if shortcuts:
                    os.startfile(str(shortcuts[0]))
                    return LaunchResult(True, 'shortcut', f'Đã gửi yêu cầu mở {service.name} từ shortcut đã có.')
            except OSError:
                return LaunchResult(False, 'failed', f'Windows chưa mở được {service.name}; anh hãy thử mở ứng dụng thủ công.')
            if discovery_error:
                return LaunchResult(False, 'unavailable', discovery_error)
            if not allow_web:
                return LaunchResult(False, 'not_installed', f'Chưa tìm thấy {service.name} đã cài trên PC. Anh có thể yêu cầu mở trên trình duyệt.')
        try:
            if not webbrowser.open(service.url):
                raise OSError()
            return LaunchResult(True, 'website', f'Đã gửi yêu cầu mở website {service.name}; anh tự đăng nhập nếu cần.')
        except (OSError, webbrowser.Error):
            return LaunchResult(False, 'failed', f'Không mở được trình duyệt cho {service.name}.')
