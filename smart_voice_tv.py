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
from ai_pc_product import PRODUCT_NAME,VERSION,RUNTIME_STATUS,APP_STATUS,VOICE_STATUS
import logging
from smart_tv_info import InfoEngine, InfoError, load_config, normalize
from smart_tv_voice_profiles import VoiceSelectionManager, parse_voice_setting
from smart_tv_natural_audio import NaturalSpeechOutput
from smart_tv_audio import SpeechOutput
from smart_tv_app_registry import AliasStore, parse_app_request, key as _app_key
from collections import deque
from smart_tv_app_discovery import ApplicationEngine, AppDispatcher
from smart_tv_apps import WindowsAppLauncher, app_news_query, app_question_topic, parse_open_app
from smart_tv_web import SITES, launch_web, parse_web_command, requested_news_site, url_intent
from smart_tv_controls import ControlDispatcher, ControlEvent, ControlExecutor, parse_control_command
from smart_tv_voice import (WAKE_WORD_NAME, VoiceGate, capture_blocked, diagnostic_text,
                            extract_wake_command, google_recognition, inspect_wake, negated_action)
from smart_tv_chat import ChatNavigator, parse_chat_command
from smart_tv_chat_choice import ChatChoiceDialog
from smart_tv_math import is_math_intent, normalize_math_command
from smart_tv_math_trace import MathRouteTrace
from smart_tv_conversation import ConversationSession, is_conversation_intent, is_consequential, ends_session
from smart_tv_diagnostics import Diagnostics, VoiceStatusWriter
from smart_tv_input import CaptureWorker, RecognitionWorker
from ai_pc_devices import ResilientCapture, MissingMicrophone, refresh_devices, audio_owner
from smart_tv_kids import entry_intent as kids_entry_intent, parse_table_intent, Reply as KidsReply
from smart_tv_routing_trace import CommandRouteTrace, global_session_intent
from smart_tv_kids_runtime import KidsRuntime
from smart_tv_parent import ParentGate, ParentConsole
from smart_tv_safety import ConfirmationGate, protected_action, is_shutdown_cancel

BASE_DIR = Path(__file__).resolve().parent
VOICE_STATUS_WRITER = VoiceStatusWriter(BASE_DIR / VOICE_STATUS)
CONFIG = load_config(BASE_DIR / "smart_voice_tv_config.json")
INFO_ENGINE = InfoEngine(CONFIG, BASE_DIR / "smart_tv_gold_history.json")
VOICE_SETTINGS = VoiceSelectionManager(BASE_DIR / 'smart_tv_voice_profiles.json', CONFIG['tts_voice'], CONFIG.get('tts_google_fallback_enabled') is True)
SPEECH_OUTPUT = NaturalSpeechOutput(VOICE_SETTINGS)
APP_LAUNCHER = WindowsAppLauncher()
APP_VOCABULARY = AliasStore(BASE_DIR / 'smart_tv_app_aliases.json')
APPLICATION_ENGINE = ApplicationEngine(APP_VOCABULARY, allow_web=CONFIG.get('app_web_fallback_enabled') is True)
APPLICATION_DISPATCHER = None


def app_execution_feedback(result):
    print('[AI PC/Ứng dụng/'+result.status+']: '+result.message)
    accepted=None
    if result.status not in {'WEB_REQUESTED','LAUNCH_REQUESTED','FOCUSED','STARTING','DUPLICATE','CANCELLED'}:
        accepted=bool(speak(result.message))
        print('[Ứng dụng/TTS]: '+('Đã nhận vào hàng đợi.' if accepted else 'Chưa nhận vào hàng đợi.'))
    # Offline tests cannot manufacture a live runtime status file.
    if DIAGNOSTICS.values.get('runtime')=='RUNNING':
        try:
            status=dict(APPLICATION_ENGINE.last_diagnostic,tts_enqueued=accepted)
            target=BASE_DIR/APP_STATUS;temporary=target.with_suffix('.tmp')
            temporary.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(temporary,target)
        except OSError:print('[Ứng dụng]: Chưa lưu được trạng thái chẩn đoán.')


def handle_discovered_application(request,event=None):
    if APPLICATION_DISPATCHER is not None:
        APPLICATION_DISPATCHER.submit(request,ControlEvent(event.identity,event.hwnd,time.time()+55) if event else None)
    else:
        # Synchronous injection point for offline production-router tests; no import-time worker.
        app_execution_feedback(APPLICATION_ENGINE.execute(request,event))
    return True

CONTROL_EXECUTOR = ControlExecutor()
CONTROL_DISPATCHER = None
VOICE_GATE = VoiceGate(CONFIG.get('voice_min_confidence', .45))
MUTEX_NAME = "Global\\MeoMeo_VoiceAI_SingleInstance_Mutex"
_mutex = None
_info_queue = queue.Queue(maxsize=1)
_info_lock = threading.RLock()
_info_sequence = 0
_info_thread = None
_chat_queue = queue.Queue(maxsize=1)
_chat_lock = threading.RLock()
_chat_sequence = 0
_chat_cancel = None
_chat_thread = None
_chat_navigator = None
_chat_stop = threading.Event()
_chat_choices = None
CONVERSATION = ConversationSession(CONFIG)
MATH_TRACE = MathRouteTrace()
RUNNING_VERSION=VERSION
MODULE_PATH=str(BASE_DIR/'smart_voice_tv.py')
ROUTE_TRACE=CommandRouteTrace(RUNNING_VERSION,lambda:str(__file__),MODULE_PATH)
DIAGNOSTICS = Diagnostics(BASE_DIR / RUNTIME_STATUS,version=VERSION)
CONFIRMATIONS = ConfirmationGate()
PARENT_GATE = ParentGate(BASE_DIR)
PARENT_CONSOLE = None
KIDS = KidsRuntime(PARENT_GATE,SPEECH_OUTPUT,lambda text:speak(text,kids_authorized=True),config_path=BASE_DIR/'smart_tv_kids_config.json')
from ai_pc_productivity import Productivity
PRODUCTIVITY = Productivity(BASE_DIR)
_last_capture_activity = 0.
CAPTURE_OWNER = None
_automatic_mic_identity = None
# --- G4.9.6: Adaptive STT backoff — giảm request thừa khi môi trường ồn ---
_stt_invalid_streak = 0
_stt_invalid_total_suppressed = 0
_stt_invalid_last_log_time = 0.
_stt_backoff_until = 0.
_stt_threshold_boost = 0.
_STT_BACKOFF_TIERS = ((5, 2.), (10, 5.), (20, 8.))  # (streak, pause_seconds)
_STT_THRESHOLD_BOOST_PER_TIER = 200.  # RMS boost per tier to reduce false VAD triggers
_STT_LOG_INTERVAL = 10.  # seconds between suppressed-count log messages
# --- G4.9.6: độ chính xác khi ra lệnh ---
# Đoạn âm có ít tiếng nói hơn mức này (giây, tính theo khối 100ms vượt ngưỡng)
# không gửi lên Google: tiếng gõ/ho/click chỉ gây STT_NO_MATCH.
_MIN_SPEECH_SECONDS = .3
_MIN_SPEECH_SECONDS_FOLLOWUP = .2   # trẻ em trả lời "bốn", câu nối tiếp ngắn
_short_audio_dropped = 0
_short_audio_last_log = 0.
_PRE_ROLL_CHUNKS = 5                 # 500ms trước khi vượt ngưỡng, tránh mất chữ "meo"
# Ngưỡng VAD tự theo mức ồn nền (TV/quạt bật sau khi khởi động).
_NOISE_LEVELS = deque(maxlen=300)    # ~30 giây khối 100ms
_NOISE_RECALIBRATE_SECONDS = 30.
_NOISE_MIN_SAMPLES = 200
_NOISE_PERCENTILE = 60
_last_noise_recalibration = 0.
# Hỏi lại trước khi mở ứng dụng/trang khi nghe chưa chắc.
_APP_CONFIRM_BELOW = .6
_APP_CONFIRM_SECONDS = 15.
_APP_CONFIRM_YES = {'dung','dung roi','dung vay','dung the','co','co mo di','mo di','ok','oke','u','uh','vang','da'}
_APP_CONFIRM_NO = {'khong','khong phai','sai','sai roi','huy','thoi'}
_last_recognition_confidence = None
_last_recognition_alternative = False
_pending_app_confirmation = None     # (lệnh gốc, hạn dùng)
from ai_pc_session import DesktopCommands
DESKTOP_COMMANDS = DesktopCommands()
_runtime_stop = threading.Event()
_cleanup_incomplete = False
_restart_requested = False
_info_stop = threading.Event()
_hotkey_thread = None
_last_audio_error_seen='NONE'
_conversation_queue = queue.Queue(maxsize=1)
_conversation_lock = threading.RLock()
_conversation_sequence = 0
_conversation_cancel = None
_conversation_thread = None
_conversation_stop = threading.Event()

def initialize_runtime():
    global _mutex, CONTROL_DISPATCHER, _hotkey_thread, APPLICATION_DISPATCHER, PARENT_CONSOLE
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    _mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not _mutex:
        raise RuntimeError("Không tạo được khóa đơn tiến trình.")
    if kernel32.GetLastError() == 183:
        print("[AI PC]: Đã có trợ lý giữ khóa chung; bản này CHƯA chạy. Hãy thoát đúng phiên cũ trước.")
        print('[Launcher yêu cầu]: '+str(Path(__file__).resolve()))
        kernel32.CloseHandle(_mutex)
        _mutex = None
        return False
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    DIAGNOSTICS.start()
    DIAGNOSTICS.update(provider={'LOCAL':'LOCAL_CONFIGURED_NOT_VERIFIED','EXTERNAL':'EXTERNAL_CONFIGURED_NOT_VERIFIED'}.get(CONVERSATION.provider.kind,'LIMITED_OFFLINE'))
    print('[AI PC]: Tính toán offline; hội thoại '+CONVERSATION.provider.kind+'. Mic/loa cần kiểm tra riêng.')
    print('[Launcher]: '+str(Path(__file__).resolve())+'; PID='+str(os.getpid()))
    SPEECH_OUTPUT.start()
    APPLICATION_DISPATCHER = AppDispatcher(APPLICATION_ENGINE, app_execution_feedback)
    APPLICATION_DISPATCHER.start()
    CONTROL_DISPATCHER = ControlDispatcher(CONTROL_EXECUTOR,permission_guard=lambda:not KIDS.active)
    CONTROL_DISPATCHER.start()
    threading.Thread(target=APP_LAUNCHER.warmup, daemon=True, name="installed-apps").start()
    _hotkey_thread=threading.Thread(target=_interrupt_hotkey, daemon=True, name="voice-interrupt")
    _hotkey_thread.start()
    PARENT_CONSOLE=ParentConsole(PARENT_GATE,lambda:bool(ctypes.windll.user32.GetAsyncKeyState(0x78)&0x8000),_runtime_stop,pause_kids_for_parent)
    PARENT_CONSOLE.start()
    print('[AI PC]: F9 tại console để phụ huynh nhập mã (ẩn). Không nói mã qua microphone.')
    return True

def invalidate_pending_answer(*, preserve_chat_choice=False):
    global _info_sequence
    with _info_lock:
        _info_sequence += 1
    if APPLICATION_DISPATCHER is not None:APPLICATION_DISPATCHER.invalidate()
    cancel_pending_chat(clear_choice=not preserve_chat_choice)
    cancel_pending_conversation()
    SPEECH_OUTPUT.cancel()


def cancel_pending_conversation():
    global _conversation_sequence
    with _conversation_lock:
        _conversation_sequence += 1
        if _conversation_cancel is not None:
            _conversation_cancel.set()
        try:
            _conversation_queue.get_nowait()
            _conversation_queue.task_done()
        except queue.Empty:
            pass
    CONVERSATION.cancel_request()


def _conversation_worker():
    while not _conversation_stop.is_set():
        try:
            sequence, text, authorized, cancelled = _conversation_queue.get(timeout=.2)
        except queue.Empty:
            continue
        try:
            provider_started=time.perf_counter()
            reply = CONVERSATION.reply(text,wake_authorized=authorized,cancel=cancelled)
            DIAGNOSTICS.timing('provider_ms',(time.perf_counter()-provider_started)*1000)
            if reply.kind=='provider_fallback':DIAGNOSTICS.update(last_error='PROVIDER')
            with _conversation_lock:
                if sequence!=_conversation_sequence or cancelled.is_set() or reply.cancelled:
                    continue
                print('[Hội thoại]: Đã xử lý trong phiên; không lưu nội dung riêng tư.')
                if reply.handled and reply.text:
                    speak(reply.text)
        except Exception:
            with _conversation_lock:
                if sequence==_conversation_sequence and not cancelled.is_set():
                    DIAGNOSTICS.update(last_error='PROVIDER')
                    speak('Chưa trả lời được. Anh thử lại một câu ngắn nhé.')
        finally:
            _conversation_queue.task_done()


def request_conversation(text,*,wake_authorized=True):
    ROUTE_TRACE.mark('CONVERSATION',reason='CONVERSATION_REQUEST')
    global _conversation_cancel, _conversation_thread
    MATH_TRACE.mark('conversation',reason='not_math')
    if wake_authorized:
        CONVERSATION.activate()
    with _conversation_lock:
        _conversation_cancel=threading.Event()
        if _conversation_thread is None or not _conversation_thread.is_alive():
            _conversation_stop.clear()
            _conversation_thread=threading.Thread(target=_conversation_worker,daemon=True,name='smart-conversation')
            _conversation_thread.start()
        _conversation_queue.put_nowait((_conversation_sequence,text,wake_authorized,_conversation_cancel))


def close_conversation():
    _conversation_stop.set()
    cancel_pending_conversation()
    CONVERSATION.clear()
    if _conversation_thread is not None and _conversation_thread is not threading.current_thread():
        _conversation_thread.join(timeout=3)


def has_learned_alias(text):
    q=normalize(text)
    return any(alias in q for group in ('aliases','custom_web') for alias in SMART_MEMORY.get(group,{}))


def handle_math_command(text,*,wake_authorized=True):
    if not is_math_intent(text):return False
    ROUTE_TRACE.mark('MATH')
    if not wake_authorized and not CONVERSATION.active:
        MATH_TRACE.mark('rejected',reason='no_wake_or_session')
        ROUTE_TRACE.mark('REJECTED',reason='NO_WAKE_OR_SESSION')
        return True
    invalidate_pending_answer()
    command=normalize_math_command(text)
    try:
        reply=CONVERSATION.reply(command,wake_authorized=wake_authorized)
        if not reply.handled or reply.kind not in ('math','math_error'):
            raise ValueError('Math handler did not consume arithmetic')
    except Exception:
        queued=speak('Bộ tính chưa xử lý được phép tính này. Anh đọc lại từng bước nhé.')
        MATH_TRACE.mark('math',reason='math_handler_unavailable',tts_enqueued=queued)
        ROUTE_TRACE.mark('MATH',reason='MATH_HANDLER_UNAVAILABLE')
        print('[ROUTER] math; lỗi bộ tính, không chuyển tìm kiếm.')
        return True
    queued=speak(reply.text)
    ROUTE_TRACE.mark('MATH',result=reply.calculator_result or None,reason='MATH_INVALID' if reply.kind=='math_error' else 'NONE')
    reason='math_invalid' if reply.kind=='math_error' else ('none' if queued is True else 'tts_queue_rejected')
    MATH_TRACE.mark('math',reason=reason,result=reply.calculator_result or None,tts_enqueued=queued)
    print('[ROUTER] math')
    if MATH_TRACE.enabled and reply.calculator_expression:
        print('[MATH] '+reply.calculator_expression+' = '+reply.calculator_result)
    print('[TTS] response queued' if queued is True else '[TTS] response not queued')
    return True


def handle_g45_intent(text,*,wake_authorized=True,respect_aliases=True):
    if handle_math_command(text,wake_authorized=wake_authorized):return True
    if wake_authorized and respect_aliases and has_learned_alias(text):
        return False
    if ends_session(text):
        reply=CONVERSATION.reply(text,wake_authorized=wake_authorized)
        if reply.handled and reply.text:
            speak(reply.text)
        return reply.handled
    if not is_conversation_intent(text) or (is_consequential(text) and not CONVERSATION.continuation(text)):
        return False
    live_topic=INFO_ENGINE.classify(normalize(text))
    if live_topic in ('weather','gold','news'):
        return False
    request_conversation(text,wake_authorized=wake_authorized)
    return True


def cancel_pending_chat(*, clear_choice=True):
    global _chat_sequence
    with _chat_lock:
        _chat_sequence += 1
        if _chat_cancel is not None:
            _chat_cancel.set()
        try:
            _chat_queue.get_nowait()
            _chat_queue.task_done()
        except queue.Empty:
            pass
    if _chat_choices is not None:
        _chat_choices.close()
    if clear_choice and _chat_navigator is not None:
        _chat_navigator.invalidate_pending()


def _chat_worker():
    global _chat_navigator, _chat_choices
    while not _chat_stop.is_set():
        try:
            sequence, intent, cancelled = _chat_queue.get(timeout=.2)
        except queue.Empty:
            continue
        try:
            if cancelled.is_set():
                continue
            if _chat_navigator is None:
                _chat_navigator = ChatNavigator()
            outcome = _chat_navigator.navigate(intent, cancel=cancelled, timeout=15)
            with _chat_lock:
                if sequence != _chat_sequence or cancelled.is_set():
                    continue
                # Messages are fixed local summaries; never read contact names,
                # candidate lists or chat content through an online TTS engine.
                print('[Chat]: Đã xử lý yêu cầu; nội dung riêng tư không ghi vào log.')
                if outcome.status in {'unsupported','error','unavailable'}:DIAGNOSTICS.update(last_error='CHAT_UI')
                if outcome.status == 'choice_required':
                    if _chat_choices is None:
                        _chat_choices = ChatChoiceDialog()
                    visible = _chat_choices.show(outcome.candidates,
                        lambda index, expected=sequence: select_owner_chat(index, expected))
                    if not visible:
                        DIAGNOSTICS.update(last_error='CHAT_UI')
                        _chat_navigator.invalidate_pending()
                        speak('Chưa hiển thị được danh sách chọn. Anh chọn liên hệ trực tiếp trong ứng dụng.')
                        continue
                if outcome.message:
                    speak(outcome.message)
        except Exception:
            # Provider/UI exceptions can contain names or window contents.
            with _chat_lock:
                if sequence == _chat_sequence and not cancelled.is_set():
                    DIAGNOSTICS.update(last_error='CHAT_UI')
                    speak('Chưa điều khiển được cửa sổ chat. Anh hãy mở ứng dụng và thử lại.')
        finally:
            _chat_queue.task_done()


def request_chat_navigation(intent):
    global _chat_cancel, _chat_thread
    with _chat_lock:
        _chat_cancel = threading.Event()
        if _chat_thread is None or not _chat_thread.is_alive():
            _chat_stop.clear()
            _chat_thread = threading.Thread(target=_chat_worker, daemon=True, name='chat-navigation')
            _chat_thread.start()
        _chat_queue.put_nowait((_chat_sequence, intent, _chat_cancel))


def close_chat_navigation():
    _chat_stop.set()
    cancel_pending_chat()
    if _chat_navigator is not None:
        _chat_navigator.close()
    if _chat_thread is not None and _chat_thread is not threading.current_thread():
        _chat_thread.join(timeout=3)


def select_owner_chat(index, expected_sequence):
    # GUI selection maps to the numbered local list, not guessed UIA order.
    with _chat_lock:
        if expected_sequence != _chat_sequence or _chat_stop.is_set():
            return
        execute_smart_tv_command('chọn liên hệ số ' + str(index))

def _interrupt_hotkey():
    was_down = False
    while not _runtime_stop.is_set():
        # F8 dừng đọc bằng phím; mic vẫn khóa khi phát để tránh tự nhận giọng.
        down = bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)
        if down and not was_down:
            invalidate_pending_answer()
            CONVERSATION.clear()
            CONFIRMATIONS.clear()
            if KIDS.active:KIDS.pause('F8_CANCELLED')
        was_down = down
        _runtime_stop.wait(.05)

def _information_worker():
    while not _info_stop.is_set():
        try:sequence, query, topic = _info_queue.get(timeout=.2)
        except queue.Empty:continue
        try:
            with _info_lock:
                if sequence != _info_sequence:
                    continue
            started = time.monotonic()
            # G46 session has already resolved references into the query. Do not
            # reintroduce older InfoEngine context from a cancelled/expired session.
            INFO_ENGINE.context_at=0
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
                    CONVERSATION.information_completed(query,answer)
                    speak(answer)
            DIAGNOSTICS.timing('information_ms',(time.monotonic()-started)*1000)
            print(f"[Thông tin]: xử lý trong {time.monotonic() - started:.2f} giây")
        except Exception:
            DIAGNOSTICS.update(last_error='INFORMATION')
            print('[Thông tin]: Tác vụ lỗi; worker vẫn sẵn sàng cho yêu cầu mới.')
            with _info_lock:
                if sequence==_info_sequence and not _info_stop.is_set():
                    speak('Nguồn thông tin chưa phản hồi hợp lệ. Anh thử lại sau nhé.')
        finally:
            _info_queue.task_done()

def request_information(query, topic=None):
    ROUTE_TRACE.mark('INFORMATION',reason='INFORMATION_REQUEST')
    global _info_thread
    MATH_TRACE.mark('information',reason='not_math')
    if not CONVERSATION.active:CONVERSATION.activate()
    selected=topic or INFO_ENGINE.classify(query) or 'search'
    turn=CONVERSATION.information_turn(query,selected,default_location=CONFIG.get('weather_location'))
    if turn is None:return
    if turn.prompt:
        speak(turn.prompt)
        return
    query,topic=turn.query,turn.topic
    with _info_lock:
        if _info_thread is None or not _info_thread.is_alive():
            _info_stop.clear()
            _info_thread = threading.Thread(target=_information_worker, daemon=True, name="information")
            _info_thread.start()
        try:
            _info_queue.get_nowait()
            _info_queue.task_done()
        except queue.Empty:
            pass
        _info_queue.put_nowait((_info_sequence, query, topic))

def close_information():
    _info_stop.set()
    if _info_thread is not None and _info_thread is not threading.current_thread():
        _info_thread.join(timeout=CONFIG['request_timeout_seconds']*4+2)
    return _info_thread is None or not _info_thread.is_alive()


def handle_information_reference(text):
    if has_learned_alias(text) or is_math_intent(text) or not CONVERSATION.information_followup(text):return False
    invalidate_pending_answer()
    request_information(text,CONVERSATION.information_topic)
    return True


# ================= 2. BỘ NHỚ TỰ HỌC =================
MEMORY_FILE = str(BASE_DIR / "meomeo_memory.json")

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


def configured_microphone():
    from ai_pc_settings import selected_microphone
    selected=selected_microphone(sd,CONFIG.get('microphone_device') or _automatic_mic_identity)
    return find_hikvision_mic() if selected is None else selected

SAMPLE_RATE = 16000

WAKE_WORDS = [WAKE_WORD_NAME]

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
def speak(text: str, *, kids_authorized=False):
    if DESKTOP_COMMANDS.meeting.is_set():return False
    if KIDS.active and not kids_authorized:return False
    try:DESKTOP_COMMANDS.responses.put_nowait(str(text)[:2000])
    except queue.Full:
        try:DESKTOP_COMMANDS.responses.get_nowait()
        except queue.Empty:pass
        try:DESKTOP_COMMANDS.responses.put_nowait(str(text)[:2000])
        except queue.Full:pass
    if not text:return False
    queued=SPEECH_OUTPUT.say(text) is True
    ROUTE_TRACE.note_tts(queued)
    if queued:
        print(f"-> [AI]: {WAKE_WORD_NAME} đã xếp phản hồi tiếng Việt ({len(text)} ký tự).")
        VOICE_GATE.remember_tts(text)
    return queued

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
    global _restart_requested
    _restart_requested = True
    print('[AI PC]: Đã nhận lệnh khởi động lại; đang đóng tài nguyên của phiên này.')
    # Dispatcher returns False next; the canonical launcher restarts only after
    # main's finally closes mic/STT/TTS workers and releases the shared mutex.

# ================= 8. HỆ THỐNG & HỌC LỆNH =================
def handle_system_commands(cmd: str) -> bool:
    if is_shutdown_cancel(cmd):
        pending=bool(CONFIRMATIONS.pending);CONFIRMATIONS.clear()
        try:
            outcome=subprocess.run(['shutdown.exe','/a'],shell=False,check=False,timeout=5)
            if outcome.returncode==0:speak('Đã hủy lịch tắt máy của Windows.')
            elif outcome.returncode==1116:speak('Đã bỏ yêu cầu chờ xác nhận. Windows không có lịch tắt máy.' if pending else 'Windows không có lịch tắt máy để hủy.')
            else:speak('Đã bỏ yêu cầu chờ xác nhận; Windows chưa xác nhận hủy lịch tắt máy.')
        except (OSError,subprocess.SubprocessError):speak('Đã bỏ yêu cầu chờ xác nhận; chưa hủy được lịch tắt máy của Windows.')
        return True

    decision=CONFIRMATIONS.consider(cmd)
    if decision is not None:
        if decision.argv:
            try:
                outcome=subprocess.run(list(decision.argv),shell=False,check=False,timeout=5)
                if outcome.returncode:
                    DIAGNOSTICS.update(last_error='RUNTIME')
                    speak('Windows chưa hoàn tất thao tác. Không tự thử lại.')
                    return True
            except (OSError,subprocess.SubprocessError):
                DIAGNOSTICS.update(last_error='RUNTIME')
                speak('Chưa thực hiện được thao tác Windows. Không tự thử lại.')
                return True
        speak(decision.message)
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

    user_prof = os.environ.get("USERPROFILE", str(Path.home()))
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
    preserved = inspect_wake(raw_text, preserve_case=True).command
    if preserved is not None and (PRODUCTIVITY.accepts(preserved) or parse_chat_command(preserved) is not None):
        return preserved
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
    if APPLICATION_DISPATCHER is not None and intent.target not in {'browser','tv'}:
        from smart_tv_app_registry import AppRequest
        return handle_discovered_application(AppRequest('launch',intent.key))
    MATH_TRACE.mark('app',reason='not_math')
    result = APP_LAUNCHER.launch(intent, allow_web=CONFIG.get("app_web_fallback_enabled") is True)
    print(f"[Ứng dụng/{result.mode}]: {result.message}")
    # Không phát TTS khi Shell/trình duyệt đã nhận lệnh mở ứng dụng.
    if not result.requested:
        DIAGNOSTICS.update(last_error='BROWSER')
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
            success, name = (False, '') if APPLICATION_DISPATCHER is not None else open_app_on_desktop(target)
            if success:
                speak(f"Đang mở {name.replace('.lnk', '').replace('.exe', '')}")
                return True
    # URL đã học vẫn dùng được, nhưng phải qua kiểm tra HTTP/HTTPS và không TTS.
    if intent.mode == 'google' and not re.match(r'^(?:tìm|tìm kiếm|tra cứu)\b', normalize(cmd)):
        for alias, url in SMART_MEMORY.get('custom_web', {}).items():
            if alias in normalize(cmd):
                intent = url_intent(url)
                break
    MATH_TRACE.mark('search' if intent.mode=='google' else 'web',reason='not_math')
    ROUTE_TRACE.mark('GOOGLE_SEARCH' if intent.mode=='google' else 'WEB',reason='EXPLICIT_OR_GENERIC_WEB',web=True)
    if not launch_web(intent):DIAGNOSTICS.update(last_error='BROWSER')
    return True


def dispatch_control(control, event=None):
    if event is not None and CONTROL_DISPATCHER is not None:
        result = CONTROL_DISPATCHER.submit(control, event)
    else:
        result = CONTROL_EXECUTOR.execute(control) if event is None else CONTROL_EXECUTOR.execute(control, event=event)
    print(f"[Điều khiển/{control.action}]: {result.reason}")


def pause_kids_for_parent():
    if KIDS.active:KIDS.pause('PARENT_CONSOLE')
    invalidate_pending_answer()


def route_kids(cmd,*,wake_authorized):
    ROUTE_TRACE.mark('KIDS_LEARNING')
    if not KIDS.active:
        if not wake_authorized or not kids_entry_intent(cmd):
            ROUTE_TRACE.mark('REJECTED',reason='NO_WAKE_OR_SESSION');return True
        # Set the latch before cancelling adult callbacks: no adult TTS can leak.
        KIDS.enter()
        CONVERSATION.clear();CONFIRMATIONS.clear()
    if not wake_authorized and not KIDS.followup_allowed:
        ROUTE_TRACE.mark('REJECTED',reason='NO_WAKE_OR_SESSION');return True
    invalidate_pending_answer()
    return KIDS.command(cmd,wake=wake_authorized)


def poll_kids():
    if PARENT_CONSOLE is not None and PARENT_CONSOLE.authorized.is_set():
        PARENT_CONSOLE.authorized.clear()
        invalidate_pending_answer();CONVERSATION.clear();CONFIRMATIONS.clear()
        if KIDS.parent_exit():
            print('[AI PC]: Đã xác thực tại máy; về chế độ người lớn. Lệnh mới vẫn cần wake word.')
        else:print('[AI PC]: Chưa rời được Kids Mode; tiếp tục khóa quyền người lớn.')
    KIDS.poll()


def handle_global_session(cmd,*,wake_authorized):
    kind=global_session_intent(cmd)
    if kind is None:return False
    allowed=wake_authorized or (KIDS.followup_allowed if KIDS.active else CONVERSATION.allows_followup(cmd))
    if not allowed:
        ROUTE_TRACE.mark('REJECTED',reason='NO_WAKE_OR_SESSION');return True
    ROUTE_TRACE.mark('GLOBAL_SESSION')
    if kind=='END_LESSON' and KIDS.active:
        invalidate_pending_answer();KIDS.command('kết thúc giờ học',wake=wake_authorized);return True
    invalidate_pending_answer();CONVERSATION.clear();CONFIRMATIONS.clear()
    if KIDS.active:KIDS.pause('SESSION_CANCELLED')
    return True


def execute_smart_tv_command(cmd: str, *, control_event=None, wake_authorized=True, followup_authorized=False):
    if not PRODUCTIVITY.dictating:
        ROUTE_TRACE.begin_if_missing(cmd,wake_authorized,kids_entry_intent(cmd),is_math_intent(cmd))
    try:
        return _execute_routed_command(cmd,control_event=control_event,wake_authorized=wake_authorized,followup_authorized=followup_authorized)
    finally:ROUTE_TRACE.finish()


def handle_productivity_command(cmd, *, wake_authorized):
    if not PRODUCTIVITY.accepts(cmd):return False
    if KIDS.active or PARENT_GATE.locked():
        PRODUCTIVITY.end_dictation();return True
    if not wake_authorized and not PRODUCTIVITY.dictating:return True
    CONVERSATION.clear();CONFIRMATIONS.clear()
    if not PRODUCTIVITY.dictating:invalidate_pending_answer()
    return PRODUCTIVITY.handle(cmd,speak,wake=wake_authorized)


def _execute_routed_command(cmd: str, *, control_event=None, wake_authorized=True, followup_authorized=False):
    if PRODUCTIVITY.dictating and not KIDS.active:
        return handle_productivity_command(cmd,wake_authorized=wake_authorized)
    if KIDS.active:PRODUCTIVITY.end_dictation()
    # Authorized cancellation/session controls -> Kids -> arithmetic -> adult routes.
    if handle_global_session(cmd,wake_authorized=wake_authorized):return True

    # Child speech never enters the adult trace, provider, app, web or system router.
    if KIDS.active or kids_entry_intent(cmd):
        return route_kids(cmd,wake_authorized=wake_authorized)

    if MATH_TRACE.current is None:
        MATH_TRACE.begin(None,normalize_math_command(cmd),wake_match=wake_authorized,
            math_match=is_math_intent(cmd),authorized=wake_authorized or CONVERSATION.active)
    try:
        return _dispatch_smart_tv_command(cmd,control_event=control_event,
            wake_authorized=wake_authorized,followup_authorized=followup_authorized)
    finally:MATH_TRACE.finish()


def handle_voice_setting(setting):
    if setting=='preview':
        speak('Em sẽ đọc mẫu bằng giọng hiện có. Xin chào anh, em là meo meo. Em đã sẵn sàng hỗ trợ anh.')
    elif setting=='rollback':
        try:
            SPEECH_OUTPUT.cancel();VOICE_SETTINGS.rollback()
            speak('Đã quay về cấu hình giọng trước. Anh vẫn có thể nghe thử trước khi chọn giọng mới.')
        except (OSError,ValueError):speak('Chưa lưu được cấu hình giọng; giữ lựa chọn hiện tại.')
    else:
        try:
            if SPEECH_OUTPUT.set_speed(setting):
                speak('Đã đặt tốc độ '+{'slow':'chậm','normal':'bình thường','fast':'nhanh hơn'}[setting]+'. Giọng Google dự phòng chỉ hỗ trợ tốc độ chuẩn.')
            else:speak('Giọng dự phòng hiện tại chưa hỗ trợ đổi tốc độ. Em vẫn đọc ở tốc độ chuẩn.')
        except (OSError,ValueError):speak('Chưa lưu được tốc độ giọng nói; giữ cấu hình hiện tại.')
    return True


def request_app_confirmation(cmd, app_request):
    """G4.9.6: nghe chưa chắc (độ tin cậy thấp hoặc tên lấy từ phương án khác) thì hỏi lại."""
    global _pending_app_confirmation
    if app_request is None or app_request.action!='launch' or not app_request.target:
        return False
    uncertain=_last_recognition_alternative or (
        _last_recognition_confidence is not None and _last_recognition_confidence < _APP_CONFIRM_BELOW)
    if not uncertain:
        return False
    spec=APP_VOCABULARY.specs().get(app_request.target)
    name=spec.name if spec is not None else app_request.alias
    _pending_app_confirmation=(cmd,time.monotonic()+_APP_CONFIRM_SECONDS)
    CONVERSATION.clear();invalidate_pending_answer()
    print(f'[Hỏi lại]: Nghe chưa chắc; chờ xác nhận mở {name} trong {_APP_CONFIRM_SECONDS:.0f} giây.')
    speak(f'Em nghe là mở {name}. Anh nói meo meo đúng rồi để mở, hoặc meo meo không để hủy.')
    return True


def answer_app_confirmation(cmd):
    """Lệnh gốc khi anh xác nhận; True khi đã hủy; None khi không có câu hỏi đang chờ."""
    global _pending_app_confirmation
    pending,_pending_app_confirmation=_pending_app_confirmation,None
    if pending is None or time.monotonic()>pending[1]:
        return None
    answer=_app_key(cmd)
    if answer in _APP_CONFIRM_YES:
        print('[Hỏi lại]: Đã xác nhận.')
        return pending[0]
    if answer in _APP_CONFIRM_NO:
        print('[Hỏi lại]: Đã hủy.')
        speak('Em đã hủy, không mở gì.')
        return True
    return None  # Lệnh mới khác: bỏ câu hỏi cũ, xử lý lệnh mới như bình thường.


def _dispatch_smart_tv_command(cmd: str, *, control_event=None, wake_authorized=True, followup_authorized=False):
    if handle_global_session(cmd,wake_authorized=wake_authorized):return True
    if KIDS.active or kids_entry_intent(cmd):
        return route_kids(cmd,wake_authorized=wake_authorized)

    if negated_action(cmd):
        MATH_TRACE.mark('rejected',reason='admission_rejected')
        return True
    if handle_productivity_command(cmd,wake_authorized=wake_authorized):return True
    voice_setting=parse_voice_setting(cmd)
    if voice_setting is not None:
        if not wake_authorized:return True
        CONVERSATION.clear();invalidate_pending_answer()
        return handle_voice_setting(voice_setting)
    # Arithmetic consumes success AND errors before aliases/information/web.
    # The handler verifies the wake/session boundary before calculating.
    if handle_math_command(cmd,wake_authorized=wake_authorized):return True
    confirmed_app=False
    if wake_authorized:
        reply=answer_app_confirmation(cmd)
        if reply is True:return True
        if isinstance(reply,str):cmd,confirmed_app=reply,True
    app_request = parse_app_request(cmd, APP_VOCABULARY.vocabulary())
    if app_request is not None and not wake_authorized:
        return True  # Focus, correction, alias learning also need a fresh wake word.
    if not confirmed_app and request_app_confirmation(cmd,app_request):return True
    if not wake_authorized:
        # Never run the legacy action router for wake-free speech, even if a
        # provider replies with an imperative or an app name.
        if is_consequential(cmd) and not CONVERSATION.continuation(cmd):
            return True
        if handle_information_reference(cmd):return True
        if CONVERSATION.allows_followup(cmd):
            invalidate_pending_answer()
            if not handle_g45_intent(cmd,wake_authorized=False):
                if is_information_followup(cmd) and INFO_ENGINE.classify(normalize(cmd)) in ('weather','gold','news'):
                    request_information(cmd,INFO_ENGINE.classify(normalize(cmd)))
                else:
                    request_conversation(cmd,wake_authorized=False)
        elif followup_authorized and is_information_followup(cmd):
            invalidate_pending_answer()
            request_information(cmd,INFO_ENGINE.classify(normalize(cmd)) or app_question_topic(cmd))
        return True
    if handle_information_reference(cmd):return True
    if protected_action(cmd) or CONFIRMATIONS.is_confirmation(cmd) or is_shutdown_cancel(cmd):
        CONVERSATION.clear()
        invalidate_pending_answer()
        handle_system_commands(normalize(cmd))
        return True
    CONFIRMATIONS.clear()
    control = None if CONVERSATION.continuation(cmd) else parse_control_command(cmd)
    if control is not None:
        CONVERSATION.clear()
        invalidate_pending_answer()
        MATH_TRACE.mark('windows',reason='not_math')
        dispatch_control(control, control_event)
        return True
    chat = parse_chat_command(cmd)
    if app_request is not None and app_request.target == 'zalo' and (chat is None or chat.action == 'open'):
        CONVERSATION.clear();invalidate_pending_answer()
        return handle_discovered_application(app_request,control_event)
    # On this PC these three services have a known web entry point. An explicit
    # app request ("mở ứng dụng ...") still belongs to Windows discovery.
    direct_service = (
        APPLICATION_DISPATCHER is not None
        and app_request is not None
        and app_request.action == 'launch'
        and not app_request.version
        and app_request.target in {'vtvgo', 'olm', 'youtube'}
        and CONFIG.get('app_web_fallback_enabled') is True
    )
    web_intent = parse_web_command(cmd) if app_request is None or direct_service else None
    if direct_service and web_intent is not None and web_intent.url != SITES[app_request.target][1]:
        web_intent = None
    if web_intent is not None and web_intent.mode == 'website' and web_intent.url in {row[1] for row in SITES.values()}:
        CONVERSATION.clear();invalidate_pending_answer()
        if not launch_web(web_intent):DIAGNOSTICS.update(last_error='BROWSER')
        return True
    if chat is not None:
        MATH_TRACE.mark('chat',reason='not_math')
        CONVERSATION.clear()
        if chat.action == 'select' and (_chat_choices is None or not _chat_choices.visible):
            invalidate_pending_answer()
            speak('Chưa có danh sách chọn hợp lệ. Anh chọn liên hệ trực tiếp trong ứng dụng.')
            return True
        invalidate_pending_answer(preserve_chat_choice=chat.action == 'select')
        request_chat_navigation(chat)
        return True
    if app_request is not None and (APPLICATION_DISPATCHER is not None or
            app_request.target not in {'netflix','vieon','hbo','youtube','vtvgo','fptplay','tv360','galaxyplay'}):
        CONVERSATION.clear()
        invalidate_pending_answer()
        MATH_TRACE.mark('app',reason='not_math')
        return handle_discovered_application(app_request,control_event)
    if cmd and (has_learned_alias(cmd) or (is_consequential(cmd) and not CONVERSATION.continuation(cmd)) or (not is_math_intent(cmd) and not is_conversation_intent(cmd))):
        CONVERSATION.clear()
    invalidate_pending_answer()
    raw_cmd = cmd
    cmd = normalize(cmd)
    print(f"\n[Lệnh Thực Thi]: {diagnostic_text(WAKE_WORD_NAME+' '+cmd)}")
    if not cmd:
        CONVERSATION.activate()
        speak(f"{WAKE_WORD_NAME} đang nghe anh.")
        return True
    if handle_g45_intent(raw_cmd):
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

    if cmd != normalize(raw_cmd) and handle_g45_intent(cmd,respect_aliases=False):
        return True
    if cmd != normalize(raw_cmd) and APPLICATION_DISPATCHER is not None:
        mapped_app_request=parse_app_request(cmd,APP_VOCABULARY.vocabulary())
        if mapped_app_request is not None:
            return handle_discovered_application(mapped_app_request,control_event)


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
        if (topic=='search' and CONVERSATION.provider.general_available
                and not re.match(r'^(?:tìm|tra cứu|tìm kiếm)\b',cmd) and not is_consequential(cmd)):
            request_conversation(raw_cmd)
            return True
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
    success, opened_name = (False, '') if APPLICATION_DISPATCHER is not None else open_app_on_desktop(core_kw)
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
    if any(w in cmd for w in ["khóa máy", "khóa màn hình"]):
        speak('Anh hãy nói rõ meo meo khóa máy để xác nhận riêng thao tác này.')
        return True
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
def configure_microphone():
    global MIC_INDEX,SAMPLE_RATE,DYNAMIC_THRESHOLD,_automatic_mic_identity
    if not any(d['max_input_channels']>0 for d in sd.query_devices()):raise MissingMicrophone()
    identity=CONFIG.get('microphone_device') or _automatic_mic_identity
    if identity:
        from ai_pc_settings import input_devices
        if not any(candidate==identity for _,candidate in input_devices(sd)):raise MissingMicrophone()
    MIC_INDEX=configured_microphone()
    if MIC_INDEX is None or MIC_INDEX<0:raise MissingMicrophone()
    device=sd.query_devices(MIC_INDEX,'input')
    if not device.get('max_input_channels',0):raise MissingMicrophone()
    if CONFIG.get('microphone_device') is None and _automatic_mic_identity is None:
        _automatic_mic_identity={'name':device['name'],'hostapi':sd.query_hostapis(device['hostapi'])['name']}
    rates=list(dict.fromkeys([16000,int(device['default_samplerate'])]))
    for rate in rates:
        try:sd.check_input_settings(device=MIC_INDEX,channels=1,dtype='int16',samplerate=rate)
        except (sd.PortAudioError,ValueError):continue
        SAMPLE_RATE=rate
        _NOISE_LEVELS.clear()
        if not capture_blocked(SPEECH_OUTPUT,time.monotonic()):
            DYNAMIC_THRESHOLD=calibrate_noise_level(MIC_INDEX,rate)
        print(f'[Microphone]: Định dạng mono int16, {rate} Hz; VAD={DYNAMIC_THRESHOLD:.0f}.')
        return
    raise OSError('Unsupported input format')


def calibrate_noise_level(device_index, samplerate):
    audio=sd.rec(int(samplerate),samplerate=samplerate,channels=1,dtype='int16',device=device_index)
    sd.wait()
    values=np.asarray(audio,dtype=np.float32).reshape(-1)
    if not len(values) or not np.all(np.isfinite(values)):raise OSError('Invalid calibration')
    block=max(1,int(samplerate*.1))
    levels=[float(np.sqrt(np.mean(chunk*chunk))) for chunk in np.array_split(values,max(1,len(values)//block))]
    return float(min(12000,max(450,np.percentile(levels,75)+350)))


def recalibrate_noise_level(now):
    """G4.9.6: đi dần ngưỡng VAD về mức ồn nền 30 giây gần nhất.

    Lấy phân vị 60 của mọi khối, kể cả lúc nói, nên câu nói ngắn
    không kéo ngưỡng lên; tiếng TV/quạt liên tục thì có. Chỉ gọi khi đang rảnh."""
    global DYNAMIC_THRESHOLD,_last_noise_recalibration
    if now-_last_noise_recalibration < _NOISE_RECALIBRATE_SECONDS or len(_NOISE_LEVELS) < _NOISE_MIN_SAMPLES:
        return False
    _last_noise_recalibration=now
    target=float(min(12000,max(450,np.percentile(np.fromiter(_NOISE_LEVELS,dtype=np.float32),_NOISE_PERCENTILE)+350)))
    updated=round(.5*DYNAMIC_THRESHOLD+.5*target)
    if abs(updated-DYNAMIC_THRESHOLD) < 50:
        return False
    print(f'[Microphone]: Ồn nền thay đổi; VAD {DYNAMIC_THRESHOLD:.0f} → {updated:.0f}.')
    DYNAMIC_THRESHOLD=float(updated)
    return True


def listen_dynamically(device_index, samplerate=16000, stop_event=None):
    q = queue.Queue(maxsize=12)
    last_callback = time.monotonic()
    def callback(indata, frames, time_info, status):
        global _last_capture_activity
        nonlocal last_callback
        # Bỏ ngay âm phát từ trợ lý; tránh giữ âm cũ trong hàng đợi.
        captured_at = time.monotonic()
        last_callback = captured_at
        epoch = SPEECH_OUTPUT.capture_epoch
        samples=np.frombuffer(indata,dtype=np.int16).astype(np.float32)
        rms_level=float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0.
        if CAPTURE_OWNER is not None:CAPTURE_OWNER.update_level(rms_level)
        if rms_level>DYNAMIC_THRESHOLD+(_stt_threshold_boost if captured_at<_stt_backoff_until else 0.):
            _last_capture_activity=captured_at
        if DESKTOP_COMMANDS.paused.is_set() or (PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set()) or capture_blocked(SPEECH_OUTPUT, captured_at):
            return
        try:
            q.put_nowait((bytes(indata), epoch, captured_at, rms_level))
        except queue.Full:
            pass

    audio_buffer = bytearray()
    consecutive_voiced = longest_voiced = voiced_chunks = 0
    recording = False
    silence_start, started = None, None
    pre_roll = []
    epoch = SPEECH_OUTPUT.capture_epoch
    foreground_hwnd = 0
    with sd.RawInputStream(samplerate=samplerate, blocksize=max(1,int(samplerate*.1)),
                           device=device_index, dtype='int16',
                           channels=1, callback=callback):
        while True:
            if DESKTOP_COMMANDS.paused.is_set() or (stop_event is not None and stop_event.is_set()):return None
            if (PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set()) or capture_blocked(SPEECH_OUTPUT, time.monotonic()) or epoch != SPEECH_OUTPUT.capture_epoch:
                audio_buffer.clear()
                pre_roll.clear()
                recording = False
                consecutive_voiced = longest_voiced = voiced_chunks = 0
                epoch = SPEECH_OUTPUT.capture_epoch
                while not q.empty():
                    try: q.get_nowait()
                    except queue.Empty: break
            try:
                chunk, chunk_epoch, now, rms = q.get(timeout=.15)
            except queue.Empty:
                if not (PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set()) and not capture_blocked(SPEECH_OUTPUT,time.monotonic()) and time.monotonic()-last_callback>3:
                    raise OSError('Microphone callback stopped')
                continue
            DIAGNOSTICS.update(microphone='PASS')
            if capture_blocked(SPEECH_OUTPUT, time.monotonic()) or chunk_epoch != SPEECH_OUTPUT.capture_epoch:
                continue
            _NOISE_LEVELS.append(rms)
            if not recording:
                recalibrate_noise_level(now)
            effective_threshold = DYNAMIC_THRESHOLD + (_stt_threshold_boost if now < _stt_backoff_until else 0.)
            if rms > effective_threshold:
                voiced_chunks += 1
                consecutive_voiced += 1
                longest_voiced = max(longest_voiced, consecutive_voiced)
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
                consecutive_voiced = 0
                audio_buffer.extend(chunk)
                if now - silence_start >= (max(1.2,CONFIG["vad_silence_seconds"]) if KIDS.active else CONFIG["vad_silence_seconds"]):
                    break
            else:
                pre_roll.append(chunk)
                pre_roll = pre_roll[-_PRE_ROLL_CHUNKS:]
            if recording and now - started >= (min(20,max(12,CONFIG["max_utterance_seconds"])) if KIDS.active else CONFIG["max_utterance_seconds"]):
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
    byte_io.capture_finished=time.monotonic()
    byte_io.sustained_input = longest_voiced >= 3
    byte_io.voiced_seconds = voiced_chunks * .1  # blocksize = 100ms
    byte_io.control_deadline=time.time()+2.5
    return byte_io

def is_information_followup(candidate):
    # Lệnh mở web vẫn cần wake word; câu hỏi nối tiếp không được mở trình duyệt.
    return (parse_control_command(candidate) is None and parse_web_command(candidate) is None and parse_open_app(candidate) is None
            and (INFO_ENGINE.classify(candidate) or app_question_topic(candidate)))


def recognized_command(recognition, ticket, followup_until):
    wake=inspect_wake(recognition.raw_text or recognition.text)
    candidate=wake.command if wake.command is not None else (recognition.raw_text or recognition.text)
    if not PRODUCTIVITY.dictating and (PARENT_CONSOLE is None or not PARENT_CONSOLE.prompting.is_set()):
        ROUTE_TRACE.begin(recognition.raw_text or recognition.text,candidate,wake.matched,kids_entry_intent(candidate),is_math_intent(candidate))
    command,reason=_admit_recognized_command(recognition,ticket,followup_until)
    if command is None:
        ROUTE_TRACE.mark('REJECTED',reason='ADMISSION_REJECTED' if reason else 'NO_WAKE_OR_SESSION');ROUTE_TRACE.finish()
    return command,reason


_OPEN_REQUEST = re.compile(r'^(?:(?:hay|lam on)\s+)?(?:mo|bat|khoi dong|khoi chay)\s+\S')


def _known_app_request(text, vocabulary):
    request = parse_app_request(text, vocabulary)
    return request is not None and request.action in ('launch','focus') and bool(request.target)


def prefer_app_alternative(recognition, command):
    """G4.9.6: "mở <tên lạ>" → dùng cách nghe khác của Google nếu đó là ứng dụng đã biết.

    Không đoán chữ bằng khoảng cách chuỗi; chỉ chọn trong các giả thuyết Google trả về."""
    global _last_recognition_alternative
    alternatives = getattr(recognition, 'alternatives', ())
    if not command or len(alternatives) < 2 or not _OPEN_REQUEST.match(_app_key(command)):
        return command
    vocabulary = APP_VOCABULARY.vocabulary()
    if _known_app_request(command, vocabulary):
        return command
    for position, alternative in enumerate(alternatives):
        if position == getattr(recognition, 'alternative_index', 0):
            continue
        candidate = extract_command(alternative)
        if candidate and _known_app_request(candidate, vocabulary):
            print(f'[Nhận giọng]: Tên ứng dụng lấy từ phương án nhận dạng thứ {position+1}; sẽ hỏi lại.')
            _last_recognition_alternative = True
            return candidate
    return command


def _admit_recognized_command(recognition, ticket, followup_until):
    global _last_recognition_confidence,_last_recognition_alternative
    _last_recognition_confidence = recognition.confidence
    _last_recognition_alternative = False
    reason = VOICE_GATE.rejection(recognition,ticket,SPEECH_OUTPUT.capture_epoch,
                                  capture_blocked(SPEECH_OUTPUT,time.monotonic()),SPEECH_OUTPUT.last_finished)
    if reason:
        return None, reason
    if PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set():return None,'Đang nhập mã tại máy; bỏ âm thanh.'
    if KIDS.active:
        wake=inspect_wake(recognition.text)
        command=extract_command(recognition.raw_text or recognition.text)
        if wake.matched and command is None:return None,wake.reason
        if command is None and KIDS.followup_allowed:command=recognition.raw_text or recognition.text
        if command is not None:KIDS.session.recognition_confidence=recognition.confidence
        return command,''
    command = extract_command(recognition.raw_text or recognition.text)
    wake=inspect_wake(recognition.text)
    if PRODUCTIVITY.dictating and not PARENT_GATE.locked():
        return (inspect_wake(recognition.raw_text or recognition.text,preserve_case=True).command
                if wake.matched else recognition.raw_text or recognition.text),'' 
    if wake.matched and command is None:
        return None,wake.reason
    if command is not None and wake.matched and kids_entry_intent(command):
        return command,''
    if command is not None and wake.matched:
        command = prefer_app_alternative(recognition, command)
    CONVERSATION.observe_tts_finished(SPEECH_OUTPUT.last_finished)
    if command is None:
        candidate=recognition.raw_text or recognition.text
        if CONVERSATION.allows_followup(candidate):
            command=candidate
        elif time.monotonic() <= followup_until and is_information_followup(recognition.text):
            command=normalize(recognition.text)
    if command is not None:
        MATH_TRACE.begin(recognition.raw_text or recognition.text,normalize_math_command(command),
            wake_match=wake.matched,math_match=is_math_intent(command),
            authorized=wake.matched or CONVERSATION.active)
    else:
        MATH_TRACE.begin(None,'',wake_match=wake.matched,math_match=False,authorized=False)
        MATH_TRACE.mark('rejected',reason='no_wake_or_session');MATH_TRACE.finish()
    return command, ''


def too_little_speech(wav_stream, followup_until):
    """G4.9.6: True khi đoạn âm quá ít tiếng nói để gửi lên Google (tiếng gõ, ho, click)."""
    global _short_audio_dropped,_short_audio_last_log
    voiced=getattr(wav_stream,'voiced_seconds',None)
    if type(voiced) not in (int,float):
        return False  # Nguồn âm không đo được thời lượng: giữ hành vi cũ.
    short_answers=(KIDS.active or PRODUCTIVITY.dictating or CONVERSATION.active
                   or time.monotonic()<=followup_until or _pending_app_confirmation is not None)
    minimum=_MIN_SPEECH_SECONDS_FOLLOWUP if short_answers else _MIN_SPEECH_SECONDS
    if voiced+1e-9 >= minimum:
        return False
    _short_audio_dropped+=1
    now=time.monotonic()
    if now-_short_audio_last_log >= 60:
        print(f'[STT]: Bỏ {_short_audio_dropped} tiếng động ngắn (<{minimum*1000:.0f}ms tiếng nói), không gửi nhận dạng.')
        _short_audio_dropped=0;_short_audio_last_log=now
    return True


def refresh_diagnostics():
    global _last_audio_error_seen
    DIAGNOSTICS.update(tts_synthesis=SPEECH_OUTPUT.synthesis_status,player=SPEECH_OUTPUT.player_status)
    if SPEECH_OUTPUT.last_error_category!='NONE' and SPEECH_OUTPUT.last_error_category!=_last_audio_error_seen:
        DIAGNOSTICS.update(last_error=SPEECH_OUTPUT.last_error_category)
        _last_audio_error_seen=SPEECH_OUTPUT.last_error_category
    if DIAGNOSTICS.values.get('runtime')=='RUNNING' and isinstance(SPEECH_OUTPUT,NaturalSpeechOutput):
        try:
            VOICE_STATUS_WRITER.poll(time.monotonic(), SPEECH_OUTPUT.health_snapshot)
        except OSError:DIAGNOSTICS.update(last_error='STATUS_IO')
    DIAGNOSTICS.flush()


def main():
    global CAPTURE_OWNER,_cleanup_incomplete,_stt_invalid_streak,_stt_invalid_total_suppressed,_stt_invalid_last_log_time,_stt_backoff_until,_stt_threshold_boost
    global _last_recognition_confidence,_last_recognition_alternative
    if not initialize_runtime():return 2
    recognizer=sr.Recognizer()
    recognizer.operation_timeout=min(8,CONFIG['request_timeout_seconds'])
    capture=stt=None
    exit_code=0
    try:
        def listen(stop):
            if DESKTOP_COMMANDS.paused.is_set():
                stop.wait(.1);return None
            try:
                with audio_owner():return listen_dynamically(MIC_INDEX,SAMPLE_RATE,stop)
            except (sd.PortAudioError,ValueError) as exc:raise OSError('Microphone unavailable') from exc
        def recover():
            try:
                with audio_owner():
                    refresh_devices(sd);configure_microphone()
            except (sd.PortAudioError,ValueError) as exc:raise OSError('Microphone recovery unavailable') from exc
        def microphone_error(category):
            DIAGNOSTICS.update(microphone='ERROR',last_error=category)
            print('[Microphone]: Đang chờ thiết bị; ứng dụng vẫn hoạt động. Thử lại tối đa mỗi 10 giây.')
            KIDS.input_error(category)
        def capture_state(state):
            DIAGNOSTICS.update(microphone='PASS' if state=='READY' else 'NOT_VERIFIED')
        capture=CAPTURE_OWNER=ResilientCapture(listen,recover,microphone_error,
            paused=DESKTOP_COMMANDS.paused.is_set,on_state=capture_state)
        def recognize(audio):
            return recognizer.recognize_google(audio,language='vi-VN',show_all=True)
        stt=RecognitionWorker(recognize,error_category=lambda exc:'STT_NO_MATCH' if isinstance(exc,sr.UnknownValueError) else 'STT_NETWORK',timeout=recognizer.operation_timeout)
        capture.start();stt.start()
        DIAGNOSTICS.update(runtime='RUNNING')
        if not DESKTOP_COMMANDS.quiet_start:play_startup_chime()
        if KIDS.active and not DESKTOP_COMMANDS.quiet_start:KIDS.deliver(KidsReply('Chế độ trẻ em vẫn bật. Meo meo là phần mềm hỗ trợ học. Con gọi meo meo học toán để bắt đầu nhé.'))
        elif not DESKTOP_COMMANDS.quiet_start:speak('AI PC đã mở. Anh gọi meo meo khi microphone sẵn sàng. Nhấn F8 để dừng giọng đọc.')
        followup_until=0.
        from types import SimpleNamespace
        desktop_context=SimpleNamespace(_runtime_stop=_runtime_stop, invalidate_pending_answer=invalidate_pending_answer,
                                        CONVERSATION=CONVERSATION,KIDS=KIDS)
        while not _runtime_stop.is_set():
            if DESKTOP_COMMANDS.drain(desktop_context,stt,capture):
                followup_until=0.;PRODUCTIVITY.end_dictation()
                if DIAGNOSTICS.values.get('stt')=='REQUESTING':
                    DIAGNOSTICS.update(stt='CANCELLED')
            if _runtime_stop.is_set():break
            typed=DESKTOP_COMMANDS.poll_text()
            if typed is not None and not (PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set()):
                # An explicit UI submission uses the same Kids/system-confirmation router.
                # Its foreground target is the panel itself: browser keys fail closed.
                stt.cancel();invalidate_pending_answer();followup_until=0.
                if DIAGNOSTICS.values.get('stt')=='REQUESTING':
                    DIAGNOSTICS.update(stt='CANCELLED')
                _last_recognition_confidence,_last_recognition_alternative=None,False  # gõ phím: không cần hỏi lại
                wake=inspect_wake(typed,preserve_case=True)
                command=wake.command if wake.matched else typed
                if command:
                    event=ControlEvent('typed-'+str(time.monotonic_ns()),CONTROL_EXECUTOR.backend.foreground(),time.time()+2.5)
                    if not execute_smart_tv_command(command,control_event=event,wake_authorized=True):break
            poll_kids()
            if DESKTOP_COMMANDS.paused.is_set():
                capture.poll();stt.cancel();refresh_diagnostics();_runtime_stop.wait(.1);continue
            refresh_diagnostics()
            PRODUCTIVITY.tick(speak,blocked=DESKTOP_COMMANDS.presence_absent.is_set() or KIDS.active or PARENT_GATE.locked() or SPEECH_OUTPUT.busy
                or (PARENT_CONSOLE is not None and PARENT_CONSOLE.prompting.is_set())
                or DIAGNOSTICS.values.get('stt')=='REQUESTING' or time.monotonic()-_last_capture_activity<3)
            wav_stream=capture.poll()
            if wav_stream is not None and too_little_speech(wav_stream,followup_until):
                wav_stream=None
            if wav_stream is not None:
                # G4.9.6: trong thời gian lọc ồn chỉ bỏ tiếng động ngắn, ngắt quãng.
                # Câu nói liên tục (>=300ms) luôn được nhận dạng, không còn chờ lượt 2 giây.
                if time.monotonic() < _stt_backoff_until and getattr(wav_stream,'sustained_input',False) is not True:
                    wav_stream=None
            if wav_stream is not None:
                # Never enqueue audio captured before a new TTS/playback epoch.
                if not capture_blocked(SPEECH_OUTPUT,time.monotonic()) and wav_stream.capture_epoch==SPEECH_OUTPUT.capture_epoch:
                    with sr.AudioFile(wav_stream) as src:audio=recognizer.record(src)
                    ticket=VOICE_GATE.begin_audio(audio.frame_data,wav_stream.capture_epoch)
                    if ticket is not None:
                        DIAGNOSTICS.timing('capture_queue_ms',max(0,(time.monotonic()-wav_stream.capture_finished)*1000))
                        stt.submit(audio,(ticket,wav_stream))
                        DIAGNOSTICS.update(stt='REQUESTING')
            result=stt.poll()
            if result is None:
                _runtime_stop.wait(.03)
                continue
            DIAGNOSTICS.timing('stt_ms',result.milliseconds)
            error = result.error
            if not error:
                try:recognition=google_recognition(result.payload)
                except ValueError:error='STT_INVALID'
            if error:
                if error=='STT_NO_MATCH':
                    DIAGNOSTICS.update(stt='NO_MATCH',wake_word='NO_MATCH')
                else:
                    DIAGNOSTICS.update(stt='ERROR',last_error=error)
                if error in ('STT_INVALID','STT_NO_MATCH'):
                    _stt_invalid_streak+=1
                    # Gom log: chỉ in chi tiết khi streak bắt đầu hoặc mỗi _STT_LOG_INTERVAL giây
                    now_log=time.monotonic()
                    if _stt_invalid_streak<=3 or now_log-_stt_invalid_last_log_time>=_STT_LOG_INTERVAL:
                        suppressed_msg=f' (đã bỏ {_stt_invalid_total_suppressed} lần không ghi log)' if _stt_invalid_total_suppressed else ''
                        print(f'[STT]: {error} lần {_stt_invalid_streak}; bỏ câu này.{suppressed_msg}')
                        _stt_invalid_last_log_time=now_log
                        _stt_invalid_total_suppressed=0
                    else:
                        _stt_invalid_total_suppressed+=1
                    # Adaptive backoff: tạm ngừng thu âm theo số lần lỗi liên tiếp
                    pause=0.
                    for tier_count,tier_pause in _STT_BACKOFF_TIERS:
                        if _stt_invalid_streak>=tier_count:pause=tier_pause
                    if pause>0:
                        _stt_backoff_until=time.monotonic()+pause
                        # Nâng ngưỡng VAD tạm thời để lọc tiếng ồn
                        tier_index=sum(1 for tc,_ in _STT_BACKOFF_TIERS if _stt_invalid_streak>=tc)
                        _stt_threshold_boost=_STT_THRESHOLD_BOOST_PER_TIER*tier_index
                        if _stt_invalid_streak in (t for t,_ in _STT_BACKOFF_TIERS):
                            print(f'[STT]: Lọc âm nền {pause:.0f}s sau {_stt_invalid_streak} lần không nhận được câu; VAD +{_stt_threshold_boost:.0f}.')
                else:
                    print('[STT]: '+error+'; bỏ câu này, không gửi lại hoặc thực thi.')
                if error!='STT_NO_MATCH':
                    KIDS.input_error(error)
                continue
            DIAGNOSTICS.update(stt='PASS')
            # Reset backoff khi nhận diện giọng nói thành công
            if _stt_invalid_streak>0:
                if _stt_invalid_streak>=5:print(f'[STT]: Nhận diện thành công sau {_stt_invalid_streak} lần STT_INVALID; reset backoff.')
                _stt_invalid_streak=0;_stt_backoff_until=0.;_stt_threshold_boost=0.
            wake=inspect_wake(recognition.text)
            DIAGNOSTICS.update(wake_word='MATCHED' if wake.matched else 'NO_MATCH')
            ticket,wav_stream=result.context
            print('[STT]: Đã nhận câu nói; wake word meo meo='+("khớp" if wake.matched else "không khớp")
                  +(f' (từ phương án nhận dạng thứ {recognition.alternative_index+1})' if getattr(recognition,'alternative_index',0) else '')+'.')
            followup_until=(max(followup_until,SPEECH_OUTPUT.last_finished+CONFIG['followup_seconds'])
                            if CONVERSATION.active else 0.)
            cmd,rejection=recognized_command(recognition,ticket,followup_until)
            if rejection:
                print('[Nhận giọng]: '+rejection)
                continue
            if cmd is None:continue
            event=ControlEvent(ticket.identity,wav_stream.foreground_hwnd,wav_stream.control_deadline)
            if not KIDS.active and hasattr(DESKTOP_COMMANDS,'note_heard'):DESKTOP_COMMANDS.note_heard(cmd)
            started=time.perf_counter()
            keep_running=execute_smart_tv_command(cmd,control_event=event,wake_authorized=wake.matched,followup_authorized=not wake.matched)
            DIAGNOSTICS.timing('vad_tail_ms',wav_stream.vad_tail_ms)
            DIAGNOSTICS.timing('dispatch_ms',(time.perf_counter()-started)*1000)
            print(f'[Độ trễ]: VAD={wav_stream.vad_tail_ms:.0f}ms; STT={result.milliseconds:.0f}ms; định tuyến={(time.perf_counter()-started)*1000:.0f}ms.')
            if not keep_running:break
            followup_until=time.monotonic()+CONFIG['followup_seconds']
    except KeyboardInterrupt:pass
    except Exception as exc:
        exit_code=1
        DIAGNOSTICS.update(last_error='RUNTIME')
        print('[Runtime]: Lỗi '+type(exc).__name__+'; đóng tài nguyên của phiên này.')
    finally:
        _runtime_stop.set();PRODUCTIVITY.end_dictation()
        if capture is not None and not capture.close():
            _cleanup_incomplete=True
            print('[Dọn dẹp]: Capture chưa đóng trong thời hạn; giữ khóa đơn phiên, không mở mic mới.')
        if stt is not None and not stt.close():print('[Dọn dẹp]: STT còn chờ timeout mạng; không dùng kết quả trễ.')
        invalidate_pending_answer()
        if APPLICATION_DISPATCHER is not None and not APPLICATION_DISPATCHER.close():print('[Dọn dẹp]: Bộ ứng dụng đang chờ timeout; kết quả đã bị hủy.')
        close_chat_navigation();close_conversation()
        if not close_information():print('[Dọn dẹp]: Nguồn thông tin còn chờ timeout, kết quả bị hủy.')
        if not SPEECH_OUTPUT.close():print('[Dọn dẹp]: Audio còn chờ tác vụ mạng kết thúc.')
        if _hotkey_thread is not None:_hotkey_thread.join(timeout=1)
        if PARENT_CONSOLE is not None:PARENT_CONSOLE.close()
        if CONTROL_DISPATCHER is not None:CONTROL_DISPATCHER.close()
        DIAGNOSTICS.update(runtime='ERROR' if _cleanup_incomplete else 'STOPPED',microphone='NOT_VERIFIED')
        DIAGNOSTICS.flush(force=True)
        if _mutex and not _cleanup_incomplete:ctypes.windll.kernel32.CloseHandle(_mutex)
    return exit_code


if __name__=='__main__':
    from run_ai_pc import main as launch
    raise SystemExit(launch())
