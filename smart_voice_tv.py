import ctypes
from ctypes import wintypes
import html as html_lib
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
import webbrowser
import numpy as np
import sounddevice as sd
import speech_recognition as sr

# ================= 1. KHỞI TẠO AN TOÀN =================
from pathlib import Path
import logging
from smart_tv_info import InfoEngine, InfoError, load_config, normalize
from smart_tv_audio import SpeechOutput
from smart_tv_apps import WindowsAppLauncher, app_news_query, app_question_topic, parse_open_app
from smart_tv_web import SITES, launch_web, parse_web_command, requested_news_site, url_intent
from smart_tv_controls import ControlDispatcher, ControlEvent, ControlExecutor, parse_control_command
from smart_tv_voice import VoiceGate, capture_blocked, extract_wake_command, google_recognition

BASE_DIR = Path(__file__).resolve().parent
CONFIG = load_config(BASE_DIR / "smart_voice_tv_config.json")
INFO_ENGINE = InfoEngine(CONFIG, BASE_DIR / "smart_tv_gold_history.json")
SPEECH_OUTPUT = SpeechOutput(CONFIG["tts_voice"])
APP_LAUNCHER = WindowsAppLauncher()
CONTROL_EXECUTOR = ControlExecutor()
CONTROL_DISPATCHER = None
VOICE_GATE = VoiceGate(CONFIG.get('voice_min_confidence', .45))
MUTEX_NAME = "Global\\MeoMeo_VoiceAI_SingleInstance_Mutex"
_mutex = None
_info_queue = queue.Queue(maxsize=1)
_info_lock = threading.RLock()
_info_sequence = 0
_info_thread = None

def initialize_runtime():
    global _mutex, CONTROL_DISPATCHER
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not _mutex:
        raise RuntimeError("Không tạo được khóa đơn tiến trình.")
    if kernel32.GetLastError() == 183:
        print("Trợ lý đã chạy; dừng bản mở trùng.")
        kernel32.CloseHandle(_mutex)
        _mutex = None
        return False
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    SPEECH_OUTPUT.start()
    CONTROL_DISPATCHER = ControlDispatcher(CONTROL_EXECUTOR)
    CONTROL_DISPATCHER.start()
    threading.Thread(target=APP_LAUNCHER.warmup, daemon=True, name="installed-apps").start()
    threading.Thread(target=_interrupt_hotkey, daemon=True, name="voice-interrupt").start()
    return True

def invalidate_pending_answer():
    global _info_sequence
    with _info_lock:
        _info_sequence += 1
    SPEECH_OUTPUT.cancel()

def _interrupt_hotkey():
    was_down = False
    while True:
        # F8 dừng đọc bằng phím; mic vẫn khóa khi phát để tránh tự nhận giọng.
        down = bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)
        if down and not was_down:
            invalidate_pending_answer()
        was_down = down
        time.sleep(.05)

def _information_worker():
    while True:
        sequence, query, topic = _info_queue.get()
        try:
            with _info_lock:
                if sequence != _info_sequence:
                    continue
            started = time.monotonic()
            news_site = requested_news_site(query) if topic == 'news' else None
            if news_site:
                if news_site in ('vnexpress', 'tuoitre') and news_site in CONFIG['news_sources']:
                    source_engine = InfoEngine(dict(CONFIG, news_sources=[news_site]), BASE_DIR / 'smart_tv_gold_history.json')
                    answer = source_engine.answer(query, 'news')
                    INFO_ENGINE.topic, INFO_ENGINE.last_query = 'news', query
                else:
                    answer = f"Chưa cấu hình nguồn RSS hợp lệ từ {SITES[news_site][0]} để đọc. Anh có thể yêu cầu mở website của báo."
            elif topic == 'news' and app_question_topic(query) == 'news':
                answer = INFO_ENGINE.answer(app_news_query(query), 'search')
            else:
                answer = INFO_ENGINE.answer(query, topic)
            with _info_lock:
                if sequence == _info_sequence:
                    INFO_ENGINE.context_at = time.monotonic()
                    speak(answer)
            print(f"[Thông tin]: xử lý trong {time.monotonic() - started:.2f} giây")
        finally:
            _info_queue.task_done()

def request_information(query, topic=None):
    global _info_thread
    with _info_lock:
        if _info_thread is None:
            _info_thread = threading.Thread(target=_information_worker, daemon=True, name="information")
            _info_thread.start()
        try:
            _info_queue.get_nowait()
            _info_queue.task_done()
        except queue.Empty:
            pass
        _info_queue.put_nowait((_info_sequence, query, topic))

# ================= 2. BỘ NHỚ TỰ HỌC =================
MEMORY_FILE = os.path.join((os.environ.get("USERPROFILE") or str(Path.home())), "meomeo_memory.json")

def load_memory():
    if os.path.exists(MEMORY_FILE):
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("Bộ nhớ không phải JSON object")
                for key in ("custom_web", "custom_apps", "aliases"):
                    if not isinstance(data.get(key), dict):
                        data[key] = {}
                return data
        except Exception:
            pass
    return {"custom_web": {}, "custom_apps": {}, "aliases": {}}

def save_memory(data):
    try:
        temporary = MEMORY_FILE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        os.replace(temporary, MEMORY_FILE)
        return True
    except Exception:
        return False

SMART_MEMORY = load_memory()

# ================= 3. CẤU HÌNH PHẦN CỨNG & PHÍM TẮT =================
def find_hikvision_mic():
    devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        name = dev['name'].lower()
        if dev['max_input_channels'] > 0:
            if "hik" in name or "camera" in name:
                return idx
    return sd.default.device[0]

SAMPLE_RATE = 16000

WAKE_WORDS = [
    "meo meo", "mèo mèo", "meo mèo", "mèo meo",
    "meomeo", "mèomeo", "này meo meo"
]

VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_MEDIA_STOP = 0xB2
VK_LCONTROL, VK_LWIN, VK_SPACE, VK_ESCAPE = 0x11, 0x5B, 0x20, 0x1B
VK_LEFT, VK_RIGHT, VK_W, VK_D, VK_F, VK_N = 0x25, 0x27, 0x57, 0x44, 0x46, 0x4E
VK_SHIFT = 0x10
VK_MENU = 0x12
VK_F4 = 0x73

DYNAMIC_THRESHOLD = 500

def send_key(key_code, repeat=1):
    for _ in range(repeat):
        ctypes.windll.user32.keybd_event(key_code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(key_code, 0, 2, 0)

def hotkey(*keys):
    for k in keys: ctypes.windll.user32.keybd_event(k, 0, 0, 0)
    for k in reversed(keys): ctypes.windll.user32.keybd_event(k, 0, 2, 0)

def play_startup_chime():
    try:
        ctypes.windll.kernel32.Beep(800, 150)
        time.sleep(0.05)
        ctypes.windll.kernel32.Beep(1200, 200)
    except:
        pass

# ================= 4. GIỌNG NÓI & THÔNG TIN CÓ NGUỒN =================
def speak(text: str):
    if text:
        print(f"-> [AI]: {text}")
        VOICE_GATE.remember_tts(text)
        SPEECH_OUTPUT.say(text)

def search_and_speak_answer(query: str):
    request_information(query)

# ================= 6. QUẢN LÝ TIẾN TRÌNH & ĐIỀU KHIỂN =================
user32 = ctypes.windll.user32

def focus_window_by_keyword(keyword: str) -> bool:
    matched_hwnds = []

    def enum_cb(hwnd, extra):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                if keyword.lower() in buff.value.lower():
                    matched_hwnds.append(hwnd)
                    return False
        return True

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

    if matched_hwnds:
        target_hwnd = matched_hwnds[0]
        user32.ShowWindow(target_hwnd, 9)
        user32.SetForegroundWindow(target_hwnd)
        return True
    return False

PROCESS_MAP = {
    "chrome": ["chrome.exe"], "google chrome": ["chrome.exe"],
    "cốc cốc": ["browser.exe"], "coc coc": ["browser.exe"],
    "edge": ["msedge.exe"], "zalo": ["Zalo.exe"],
    "nx": ["ugraf.exe"], "nờ ích": ["ugraf.exe"],
    "inventor": ["Inventor.exe"], "in ven tơ": ["Inventor.exe"],
    "cimco": ["CIMCOEdit.exe"], "sim cô": ["CIMCOEdit.exe"],
    "code": ["Code.exe"], "v s code": ["Code.exe"],
    "visual studio code": ["Code.exe"], "vlc": ["vlc.exe"],
    "notepad": ["notepad.exe", "notepad++.exe"], "ghi chú": ["notepad.exe", "notepad++.exe"],
    "ultraviewer": ["UltraViewer_Desktop.exe", "UltraViewer.exe"],
    "máy tính": ["calc.exe", "CalculatorApp.exe"], "paint": ["mspaint.exe"], "vẽ": ["mspaint.exe"]
}

def kill_process_by_name(target_name: str) -> bool:
    for spoken, exes in PROCESS_MAP.items():
        if spoken in target_name:
            for exe in exes:
                subprocess.run(f"taskkill /im {exe} /f", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    return False

def close_youtube_tab_safely():
    if focus_window_by_keyword("youtube"):
        time.sleep(0.25)
        hotkey(VK_LCONTROL, VK_W)
        return True
    if focus_window_by_keyword("chrome"):
        time.sleep(0.25)
        send_key(VK_MEDIA_STOP)
        hotkey(VK_LCONTROL, VK_W)
        return True
    send_key(VK_MEDIA_STOP)
    return False

# ================= 7. KHỞI ĐỘNG LẠI TRỢ LÝ =================
def restart_ai_process():
    speak("Đang khởi động lại trợ lý.")
    time.sleep(2.5)

    python_exe = sys.executable
    pythonw_exe = python_exe.replace("python.exe", "pythonw.exe")
    script_path = os.path.abspath(__file__)

    spawn_cmd = f'cmd /c timeout /t 2 /nobreak >nul & start "" "{pythonw_exe}" "{script_path}"'
    subprocess.Popen(spawn_cmd, shell=True)
    os._exit(0)

# ================= 8. HỆ THỐNG & HỌC LỆNH =================
def handle_system_commands(cmd: str) -> bool:
    if any(w in cmd for w in ["hủy tắt máy", "đừng tắt máy", "không tắt nữa", "hủy lệnh tắt"]):
        subprocess.run("shutdown /a", shell=True)
        speak("Đã hủy lệnh tắt máy tính thành công.")
        return True

    if any(w in cmd for w in ["tắt máy tính", "tắt máy đi", "shutdown", "tắt pc"]):
        speak("Máy tính sẽ tắt sau 10 giây. Hãy nói hủy tắt máy nếu muốn dừng.")
        subprocess.run("shutdown /s /t 10", shell=True)
        return True

    if any(w in cmd for w in ["khởi động lại máy tính", "khởi động lại máy", "restart pc"]):
        speak("Đang khởi động lại máy tính sau 10 giây.")
        subprocess.run("shutdown /r /t 10", shell=True)
        return True

    if any(w in cmd for w in ["đi ngủ", "chế độ ngủ", "ngủ đi", "sleep"]):
        speak("Máy tính đang chuyển sang chế độ ngủ.")
        time.sleep(1.5)
        subprocess.run("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)
        return True

    if any(w in cmd for w in ["dọn thùng rác", "xóa thùng rác"]):
        speak("Đang làm sạch thùng rác.")
        subprocess.run('powershell -Command "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"', shell=True)
        return True

    if any(w in cmd for w in ["cài đặt máy", "mở cài đặt", "settings"]):
        speak("Đang mở cài đặt Windows.")
        subprocess.run("start ms-settings:", shell=True)
        return True

    if any(w in cmd for w in ["chụp màn hình", "chụp ảnh màn hình"]):
        speak("Đang mở công cụ chụp ảnh.")
        subprocess.run("snippingtool.exe", shell=True)
        return True

    return False

def handle_learning(cmd: str) -> bool:
    global SMART_MEMORY
    learn_pattern = r"(?:học lệnh|dạy lệnh|ghi nhớ)\s+(?:gọi\s+)?(.+?)\s+(?:là|thành)\s+(?:mở\s+)?(.+)"
    match = re.search(learn_pattern, cmd)
    if match:
        alias_name = match.group(1).strip().lower()
        target_action = match.group(2).strip()

        if "http://" in target_action or "https://" in target_action or target_action.endswith(".com") or target_action.endswith(".vn"):
            if not target_action.startswith("http"):
                target_action = "https://" + target_action
            SMART_MEMORY["custom_web"][alias_name] = target_action
            save_memory(SMART_MEMORY)
            speak(f"Đã học xong. Từ giờ gọi {alias_name} sẽ mở trang tương ứng.")
            return True
        else:
            SMART_MEMORY["aliases"][alias_name] = target_action
            save_memory(SMART_MEMORY)
            speak(f"Đã ghi nhớ lệnh {alias_name}.")
            return True
    return False

# ================= 9. MỞ ỨNG DỤNG TỪ DESKTOP =================
DESKTOP_SHORTCUTS = {
    "nờ ích": "NX 12.0", "en nờ ích": "NX 12.0", "nx": "NX 12.0", "thiết kế": "NX 12.0",
    "in ven tơ": "Autodesk Inventor", "inventor": "Autodesk Inventor",
    "sim cô": "CIMCO Edit 8", "cimco": "CIMCO Edit 8",
    "code": "Visual Studio Code", "v s code": "Visual Studio Code",
    "ultraviewer": "UltraViewer", "un tra view": "UltraViewer", "điều khiển từ xa": "UltraViewer",
    "ghi chú": "Notepad++", "cốc cốc": "Cốc Cốc", "chrome": "Google Chrome", "zalo": "Zalo",
    "zing": "Zing MP3", "nhạc zing": "Zing MP3", "vlc": "VLC media player",
    "xem phim": "VLC media player", "pdf": "Adobe Acrobat", "a đô bi": "Adobe Acrobat"
}

def open_app_on_desktop(keyword):
    if not keyword: return False, ""

    candidate_desktops = []
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
        desk_val, _ = winreg.QueryValueEx(key, "Desktop")
        candidate_desktops.append(os.path.expandvars(desk_val))
    except Exception:
        pass

    user_prof = (os.environ.get("USERPROFILE") or str(Path.home()))
    candidate_desktops.extend([
        os.path.join(user_prof, "Desktop"),
        os.path.join(user_prof, "OneDrive", "Desktop"),
        r"C:\Users\Public\Desktop"
    ])

    target_name = ""
    for spoken, actual_name in DESKTOP_SHORTCUTS.items():
        if spoken in keyword:
            target_name = actual_name.lower()
            break

    if not target_name: target_name = keyword.lower()

    for desktop_path in candidate_desktops:
        if not desktop_path or not os.path.exists(desktop_path): continue
        for file in os.listdir(desktop_path):
            if file.endswith(".lnk") or file.endswith(".exe"):
                if target_name in file.lower():
                    full_path = os.path.join(desktop_path, file)
                    try:
                        os.startfile(full_path)
                        return True, file
                    except: pass
    return False, ""

# ================= 10. YOUTUBE ZERO-CLICK & MAPS =================
def play_first_youtube_video(query: str):
    speak(f"Đang phát {query}")
    def _run():
        try:
            search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
            req = urllib.request.Request(
                search_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                html = resp.read().decode("utf-8")
                video_ids = re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
                if not video_ids: video_ids = re.findall(r'/watch\?v=([a-zA-Z0-9_-]{11})', html)

                if video_ids:
                    target_url = f"https://www.youtube.com/watch?v={video_ids[0]}&autoplay=1"
                    chrome_paths = [
                        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe")
                    ]
                    for path in chrome_paths:
                        if os.path.exists(path):
                            subprocess.Popen([path, target_url])
                            return
                    webbrowser.open(target_url)
                    return
        except: pass
        webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}")
    threading.Thread(target=_run, daemon=True).start()

def handle_google_maps(cmd: str):
    loc = cmd
    for p in ["mở google map", "mở google maps", "google map", "google maps", "gúc gồ map", "gúc gồ", "mở bản đồ", "bản đồ", "tìm đường đến", "chỉ đường đến", "đường đến", "chỉ đường", "tìm đường"]:
        loc = loc.replace(p, "")
    loc = clean_fillers(loc).replace("trên chrome", "").strip()

    if not loc:
        speak("Đang mở bản đồ")
        webbrowser.open("https://www.google.com/maps")
    else:
        speak(f"Đang chỉ đường tới {loc}")
        url = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote(loc)}"
        webbrowser.open(url)
    return True

# ================= 11. BỘ LỌC TỪ & ĐIỀU PHỐI LỆNH =================
CHANNELS_AND_SITES = {
    "olm": "https://olm.vn", "facebook": "https://www.facebook.com",
    "zalo web": "https://chat.zalo.me", "dịch": "https://translate.google.com",
    "vtv1": "https://vtvgo.vn/xem-truc-tuyen-kenh-vtv1-1.html",
    "vtv3": "https://vtvgo.vn/xem-truc-tuyen-kenh-vtv3-2.html",
    "thời sự": "https://vtvgo.vn", "tin tức": "https://vnexpress.net"
}

def clean_fillers(text: str) -> str:
    if normalize(text) in {"mở", "bật", "vào", "phát", "xem", "nghe", "tìm", "tìm kiếm", "tra cứu"}:
        return ""
    for p in [r"^hãy\s+", r"^làm ơn\s+", r"^cho tôi\s+", r"^bật\s+", r"^mở\s+", r"^vào\s+", r"^phát\s+", r"^xem\s+", r"^nghe\s+", r"^tìm kiếm\s+", r"^tìm\s+", r"^tra cứu\s+"]:
        text = re.sub(p, "", text, flags=re.IGNORECASE).strip()
    return text

def extract_command(raw_text: str):
    return extract_wake_command(raw_text)

def handle_vtv_command(cmd: str) -> bool:
    # Chỉ nhận lệnh mở/xem hoặc tên kênh; câu hỏi về VTV vẫn đi qua AI.
    match = re.fullmatch(
        r"(?:(?:hãy|làm ơn|cho tôi|cho anh)\s+)?"
        r"(?:(?:mở|bật|vào|xem)\s+)?"
        r"(?:(?:ứng dụng|kênh)\s+)?"
        r"(?:vtv|v\s+t\s+v|vê\s+tê\s+vê)\s*(?:go|gô)?"
        r"(?:\s*(?:kênh\s*)?(\d{1,2}))?"
        r"(?:\s+(?:trên|bằng)\s+(?:chrome|web))?"
        r"(?:\s+(?:đi|nhé|cho tôi|cho anh|giúp tôi|giúp anh))?",
        cmd,
    )
    if not match:
        return False
    channel = f"vtv{match.group(1)}" if match.group(1) else None
    if channel and channel in CHANNELS_AND_SITES:
        url = CHANNELS_AND_SITES[channel]
        message = f"Đang mở {channel.upper()} trên VTV Go"
    else:
        url = "https://vtvgo.vn"
        message = "Đang mở VTV Go"
        if channel:
            message = f"Chưa cấu hình đường dẫn riêng cho kênh {channel.upper()}. {message}"
    speak(message)
    webbrowser.open(url)
    return True

def handle_open_app(intent):
    result = APP_LAUNCHER.launch(intent, allow_web=CONFIG.get("app_web_fallback_enabled") is True)
    print(f"[Ứng dụng/{result.mode}]: {result.message}")
    # Không phát TTS khi Shell/trình duyệt đã nhận lệnh mở ứng dụng.
    if not result.requested:
        speak(result.message)
    return True

def handle_web_command(cmd, deferred=False):
    # Một lệnh chỉ được tiêu thụ bởi một bộ mở; ứng dụng đã biết giữ ưu tiên.
    if parse_open_app(cmd) is not None:
        return False
    intent = parse_web_command(cmd)
    if intent is None:
        return False
    if not intent.explicit and not deferred:
        target = normalize(intent.query)
        # Giữ lệnh desktop/media rõ ràng; chuỗi tìm website không được lọt vào
        # các nhánh hệ thống vốn nhận diện bằng từ khóa nằm giữa câu.
        desktop_names = set(DESKTOP_SHORTCUTS) | {normalize(name) for name in DESKTOP_SHORTCUTS.values()}
        learned = any(alias in normalize(cmd) for group in ('aliases', 'custom_web')
                      for alias in SMART_MEMORY.get(group, {}))
        if (target in desktop_names or learned
                or re.fullmatch(r'(?:cài đặt(?: máy(?: tính)?| windows)?|settings|màn hình chính|desktop|(?:kênh\s+)?(?:vtv|v t v|vê tê vê)\s*(?:go|gô)?\s*(?:kênh\s*)?\d{1,2})', target)
                or re.match(r'^(?:bản đồ|google maps|maps?)(?:\s|$)', target)
                or re.match(r'^(?:nhạc|bài hát|phim|video|liên khúc|remix|rimix|karaoke|youtube|you tube|yt)\b', target)):
            return False
        if target in CHANNELS_AND_SITES:
            intent = url_intent(CHANNELS_AND_SITES[target])
        elif not any(alias in target for alias in DESKTOP_SHORTCUTS):
            success, name = open_app_on_desktop(target)
            if success:
                speak(f"Đang mở {name.replace('.lnk', '').replace('.exe', '')}")
                return True
    # URL đã học vẫn dùng được, nhưng phải qua kiểm tra HTTP/HTTPS và không TTS.
    if intent.mode == 'google' and not re.match(r'^(?:tìm|tìm kiếm|tra cứu)\b', normalize(cmd)):
        for alias, url in SMART_MEMORY.get('custom_web', {}).items():
            if alias in normalize(cmd):
                intent = url_intent(url)
                break
    launch_web(intent)
    return True


def dispatch_control(control, event=None):
    if event is not None and CONTROL_DISPATCHER is not None:
        result = CONTROL_DISPATCHER.submit(control, event)
    else:
        result = CONTROL_EXECUTOR.execute(control) if event is None else CONTROL_EXECUTOR.execute(control, event=event)
    print(f"[Điều khiển/{control.action}]: {result.reason}")


def execute_smart_tv_command(cmd: str, *, control_event=None):
    control = parse_control_command(cmd)
    if control is not None:
        invalidate_pending_answer()
        dispatch_control(control, control_event)
        return True
    invalidate_pending_answer()
    raw_cmd = cmd
    cmd = normalize(cmd)
    print(f"\n[Lệnh Thực Thi]: \"{cmd}\"")
    if not cmd:
        speak("Dạ, em nghe đây")
        return True

    # Từ khóa tìm Google là dữ liệu tìm kiếm, không được chạy như lệnh hệ thống.
    if handle_web_command(raw_cmd):
        return True

    # Cập nhật mã chỉ thực hiện trong VS Code; không nạp lại mã qua lệnh này.
    if re.match(r"^(?:(?:hãy|làm ơn|giúp tôi|giúp anh)\s+)?(?:update code|cập nhật code|cập nhật ai|load lại code)(?:\s|$)", cmd):
        speak("Lệnh cập nhật mã bằng giọng nói đã được tắt. Anh hãy quản lý mã trong VS Code.")
        return True

    # Giữ các lệnh khởi động lại trợ lý rõ ràng đã có.
    if any(w in cmd for w in [
        "khởi động lại ai", "khởi động lại trợ lý", "khởi động lại meo meo",
        "restart ai", "reset ai"
    ]):
        restart_ai_process()
        return False

    # 2. Tự học
    if handle_learning(cmd):
        return True

    # Câu hỏi về phim/dịch vụ không được kích hoạt alias hoặc YouTube.
    app_topic = app_question_topic(cmd) if parse_open_app(cmd) is None else None
    if app_topic:
        request_information(cmd, app_topic)
        return True

    if re.match(r'^(?:đọc|tóm tắt|tổng hợp)\b.*\b(?:tin mới|tin tức|tin nổi bật)\b', cmd):
        request_information(cmd, 'news')
        return True

    # Giữ ưu tiên web đã học cho lệnh khác; dịch vụ đã biết dùng bộ mở riêng.
    if parse_open_app(cmd) is None:
        for custom_alias, custom_url in SMART_MEMORY.get("custom_web", {}).items():
            if custom_alias in cmd:
                if parse_web_command(cmd) is not None:
                    launch_web(url_intent(custom_url))
                else:
                    speak(f"Đang mở {custom_alias}")
                    webbrowser.open(custom_url)
                return True

    # Giữ alias đã học; lệnh mở app sau khi ánh xạ vẫn qua cùng một bộ mở.
    if parse_open_app(cmd) is None:
        for custom_alias, mapped_cmd in SMART_MEMORY.get("aliases", {}).items():
            if custom_alias in cmd:
                cmd = normalize(mapped_cmd)
                break

    control = parse_control_command(cmd)
    if control is not None:
        dispatch_control(control, control_event)
        return True

    if handle_web_command(cmd):
        return True

    app_topic = app_question_topic(cmd) if parse_open_app(cmd) is None else None
    if app_topic:
        request_information(cmd, app_topic)
        return True

    if any(w in cmd for w in ["dừng đọc", "ngừng đọc", "im lặng"]):
        return True

    # Lệnh hệ thống và mở app được xử lý độc quyền trước module thông tin.
    intent = parse_open_app(cmd)
    topic = INFO_ENGINE.classify(cmd) if intent is None else None
    if intent is None and topic is None and handle_system_commands(cmd):
        return True
    if intent is not None:
        return handle_open_app(intent)

    # Nhận diện chủ đề không gọi mạng/TTS; câu hỏi tránh các từ khóa media rộng.
    if topic is None:
        # 5. Lệnh tắt / đóng
        if (cmd.startswith("tắt ") or cmd.startswith("đóng ")) and not cmd.startswith(("tắt tiếng", "tắt âm lượng")):
            target = cmd.replace("tắt ", "").replace("đóng ", "").strip()
            target = re.sub(r"^(ứng dụng|phần mềm|cửa sổ|trình duyệt)\s+", "", target).strip()

            if target in ["tab", "trang web", "tab này"]:
                hotkey(VK_LCONTROL, VK_W)
                speak("Đã đóng tab")
                return True

            if kill_process_by_name(target):
                speak(f"Đang đóng {target}")
                return True

            if focus_window_by_keyword(target):
                time.sleep(0.2)
                hotkey(VK_MENU, VK_F4)
                speak(f"Đã đóng {target}")
                return True
            else:
                speak(f"Không tìm thấy ứng dụng {target} đang mở")
                return True

    if topic:
        request_information(cmd, topic)
        return True

    # 7. Bản đồ
    if any(m in cmd for m in ["map", "maps", "bản đồ", "chỉ đường", "đường đến", "tìm đường"]):
        return handle_google_maps(cmd)

    # 8. YouTube Zero-Click
    media_keywords = ["nhạc", "bài hát", "remix", "rimix", "karaoke", "youtube", "yt", "phim", "video", "liên khúc"]
    media_verbs = ["nghe", "bật bài", "phát bài", "hát", "bật nhạc", "mở nhạc", "phát nhạc"]
    web_intent = parse_web_command(cmd)
    media_request = web_intent is None or re.match(r'^(?:mở|bật|vào)\s+(?:nhạc|bài hát|phim|video|liên khúc|youtube|yt|remix|rimix|karaoke)\b', cmd)
    if media_request and (any(kw in cmd for kw in media_keywords) or any(cmd.startswith(v) for v in media_verbs)):
        query = clean_fillers(cmd.replace("trên youtube", "").replace("youtube", "").replace("yt", ""))
        if query: play_first_youtube_video(query)
        else:
            speak("Đang mở YouTube")
            webbrowser.open("https://www.youtube.com")
        return True

    core_kw = clean_fillers(re.sub(r"\s+(trên|bằng)\s+(chrome|web)$", "", cmd))

    # 9. Mở app Desktop
    success, opened_name = open_app_on_desktop(core_kw)
    if success:
        clean_name = opened_name.replace(".lnk", "").replace(".exe", "")
        speak(f"Đang mở {clean_name}")
        return True

    # 10. Web / Kênh cố định
    if handle_vtv_command(cmd):
        return True
    for name, url in CHANNELS_AND_SITES.items():
        if name in core_kw:
            speak(f"Đang mở {name}"); webbrowser.open(url); return True

    # 11. Hệ thống
    if any(w in cmd for w in ["màn hình chính", "desktop"]): hotkey(VK_LWIN, VK_D); return True
    if any(w in cmd for w in ["khóa máy", "khóa màn hình"]): subprocess.run("rundll32.exe user32.dll,LockWorkStation", shell=True); return True
    if any(w in cmd for w in ["thoát tool"]): speak("Tạm biệt anh!"); return False

    # 12. TÌM KIẾM THÔNG TIN & ĐỌC TỨC THÌ (DƯỚI 2 GIÂY)
    if core_kw:
        if handle_web_command(raw_cmd if cmd == normalize(raw_cmd) else cmd, deferred=True):
            return True
        if re.match(r"^(?:(?:hãy|làm ơn)\s+)?(?:mở|bật|vào|khởi chạy|khởi động)\s+", cmd):
            speak("Chưa xác định được ứng dụng hoặc địa chỉ cần mở. Anh hãy nói rõ tên.")
            return True
        search_and_speak_answer(core_kw)
        return True

    return True

# ================= 12. VÒNG LẶP THU ÂM VAD (KHÓA MIC CHỐNG DỘI) =================
def calibrate_noise_level(device_index, samplerate):
    audio = sd.rec(int(2 * samplerate), samplerate=samplerate, channels=1, dtype='int16', device=device_index)
    sd.wait()
    rms = np.sqrt(np.mean(np.square(audio.astype(np.float32))))
    return rms + 300

def listen_dynamically(device_index, samplerate=16000):
    q = queue.Queue(maxsize=12)
    def callback(indata, frames, time_info, status):
        # Bỏ ngay âm phát từ trợ lý; tránh giữ âm cũ trong hàng đợi.
        captured_at = time.monotonic()
        epoch = SPEECH_OUTPUT.capture_epoch
        if capture_blocked(SPEECH_OUTPUT, captured_at):
            return
        try:
            q.put_nowait((bytes(indata), epoch, captured_at))
        except queue.Full:
            pass

    audio_buffer = bytearray()
    recording = False
    silence_start, started = None, None
    pre_roll = []
    epoch = SPEECH_OUTPUT.capture_epoch
    foreground_hwnd = 0
    with sd.RawInputStream(samplerate=samplerate, blocksize=1600,
                           device=device_index, dtype='int16',
                           channels=1, callback=callback):
        while True:
            if capture_blocked(SPEECH_OUTPUT, time.monotonic()) or epoch != SPEECH_OUTPUT.capture_epoch:
                audio_buffer.clear()
                pre_roll.clear()
                recording = False
                epoch = SPEECH_OUTPUT.capture_epoch
                while not q.empty():
                    try: q.get_nowait()
                    except queue.Empty: break
            try:
                chunk, chunk_epoch, now = q.get(timeout=.15)
            except queue.Empty:
                continue
            if capture_blocked(SPEECH_OUTPUT, time.monotonic()) or chunk_epoch != SPEECH_OUTPUT.capture_epoch:
                continue
            audio_array = np.frombuffer(chunk, dtype=np.int16)
            rms = np.sqrt(np.mean(np.square(audio_array.astype(np.float32))))
            if rms > DYNAMIC_THRESHOLD:
                if not recording:
                    recording, started = True, now
                    epoch = chunk_epoch
                    try:
                        foreground_hwnd = CONTROL_EXECUTOR.backend.foreground()
                    except OSError:
                        foreground_hwnd = 0
                    audio_buffer.extend(b"".join(pre_roll))
                    pre_roll.clear()
                audio_buffer.extend(chunk)
                silence_start = now
            elif recording:
                audio_buffer.extend(chunk)
                if now - silence_start >= CONFIG["vad_silence_seconds"]:
                    break
            else:
                pre_roll.append(chunk)
                pre_roll = pre_roll[-3:]
            if recording and now - started >= CONFIG["max_utterance_seconds"]:
                break
    byte_io = io.BytesIO()
    with wave.open(byte_io, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(bytes(audio_buffer))
    byte_io.seek(0)
    byte_io.capture_epoch = epoch
    byte_io.foreground_hwnd = foreground_hwnd
    byte_io.vad_tail_ms = max(0, (now-silence_start)*1000)
    return byte_io

def is_information_followup(candidate):
    # Lệnh mở web vẫn cần wake word; câu hỏi nối tiếp không được mở trình duyệt.
    return (parse_control_command(candidate) is None and parse_web_command(candidate) is None and parse_open_app(candidate) is None
            and (INFO_ENGINE.classify(candidate) or app_question_topic(candidate)))


def recognized_command(recognition, ticket, followup_until):
    reason = VOICE_GATE.rejection(recognition,ticket,SPEECH_OUTPUT.capture_epoch,
                                  capture_blocked(SPEECH_OUTPUT,time.monotonic()),SPEECH_OUTPUT.last_finished)
    if reason:
        return None, reason
    command = extract_command(recognition.text)
    if command is None and time.monotonic() <= followup_until and is_information_followup(recognition.text):
        command = normalize(recognition.text)
    return command, ''


def main():
    global DYNAMIC_THRESHOLD, MIC_INDEX
    if not initialize_runtime():
        return
    time.sleep(6)
    recognizer = sr.Recognizer()
    recognizer.operation_timeout = CONFIG["request_timeout_seconds"]
    try:
        MIC_INDEX = find_hikvision_mic()
        DYNAMIC_THRESHOLD = calibrate_noise_level(MIC_INDEX, SAMPLE_RATE)
    except (sd.PortAudioError, OSError):
        print("[Microphone]: Không mở được mic. Kiểm tra thiết bị và quyền microphone Windows rồi chạy lại.")
        SPEECH_OUTPUT.cancel()
        if CONTROL_DISPATCHER is not None:
            CONTROL_DISPATCHER.close()
        if _mutex:
            ctypes.windll.kernel32.CloseHandle(_mutex)
        return
    play_startup_chime()
    speak("Trợ lý đã sẵn sàng. Nhấn F8 để dừng giọng đọc.")
    followup_until = 0
    was_speaking = SPEECH_OUTPUT.busy
    last_request_error = 0
    try:
        while True:
            try:
                speaking = capture_blocked(SPEECH_OUTPUT, time.monotonic())
                if speaking:
                    was_speaking = True
                    time.sleep(.05)
                    continue
                if was_speaking:
                    followup_until = time.monotonic() + CONFIG["followup_seconds"]
                    was_speaking = False
                wav_stream = listen_dynamically(MIC_INDEX, SAMPLE_RATE)
                with sr.AudioFile(wav_stream) as src:
                    audio_data = recognizer.record(src)
                ticket = VOICE_GATE.begin_audio(audio_data.frame_data, wav_stream.capture_epoch)
                if ticket is None:
                    print('[Nhận giọng]: Bỏ đoạn âm thanh trùng; không gửi nhận diện lại.')
                    continue
                stt_started = time.perf_counter()
                response = recognizer.recognize_google(audio_data, language="vi-VN", show_all=True)
                stt_ms = (time.perf_counter()-stt_started)*1000
                try:
                    recognition = google_recognition(response)
                except ValueError:
                    raise sr.UnknownValueError()
                # Không mở quyền lệnh hệ thống/TV nếu thiếu wake word.
                # Chỉ cho câu hỏi nối tiếp cùng chủ đề trong cửa sổ ngắn.
                followup_until = max(followup_until, SPEECH_OUTPUT.last_finished + CONFIG["followup_seconds"])
                cmd, rejection = recognized_command(recognition,ticket,followup_until)
                if rejection:
                    print('[Nhận giọng]: ' + rejection)
                    continue
                if cmd is not None:
                    event = ControlEvent(ticket.identity, wav_stream.foreground_hwnd, time.time()+2.5)
                    dispatch_started = time.perf_counter()
                    keep_running = execute_smart_tv_command(cmd, control_event=event)
                    confidence = 'không được engine cung cấp' if recognition.confidence is None else str(recognition.confidence)
                    print(f'[Độ trễ]: đuôi VAD={wav_stream.vad_tail_ms:.0f}ms; STT={stt_ms:.0f}ms; '
                          f'định tuyến={(time.perf_counter()-dispatch_started)*1000:.0f}ms; confidence={confidence}')
                    if not keep_running:
                        break
                    followup_until = time.monotonic() + CONFIG["followup_seconds"]
            except sr.UnknownValueError:
                pass
            except sr.RequestError:
                if time.monotonic() - last_request_error > 30:
                    print("[Nhận giọng]: Không kết nối được dịch vụ Google; hãy kiểm tra Internet.")
                    last_request_error = time.monotonic()
                time.sleep(.5)
            except (sd.PortAudioError, OSError):
                print("[Microphone]: Thiết bị lỗi; thử nhận diện lại sau 2 giây.")
                time.sleep(2)
                try:
                    MIC_INDEX = find_hikvision_mic()
                except (sd.PortAudioError, OSError):
                    pass
    except KeyboardInterrupt:
        pass
    finally:
        invalidate_pending_answer()
        if CONTROL_DISPATCHER is not None:
            CONTROL_DISPATCHER.close()
        if _mutex:
            ctypes.windll.kernel32.CloseHandle(_mutex)

if __name__ == "__main__":
    main()
