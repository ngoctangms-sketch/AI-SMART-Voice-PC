"""Canonical interactive launcher. Inspection never starts mic/audio/workers."""
import argparse
import ctypes
from ctypes import wintypes
import importlib.util
import json
import os
from pathlib import Path
import sys

from ai_pc_product import PRODUCT_NAME,VERSION,RUNTIME_STATUS,ROUTING_TRACE,MUTEX_NAME
from ai_pc_integrity import IntegrityError,verify_runtime

ROOT = Path(__file__).resolve().parent
DEPENDENCIES = ('numpy','sounddevice','speech_recognition','edge_tts')


def another_assistant_running():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenMutexW.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.LPCWSTR]
    kernel.OpenMutexW.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenMutexW(0x100000,False,MUTEX_NAME)
    if handle:
        kernel.CloseHandle(handle)
        return True
    if ctypes.get_last_error() not in (0,2):
        raise OSError('Không xác định được khóa trợ lý.')
    return False


def missing_dependencies():
    return [name for name in DEPENDENCIES if importlib.util.find_spec(name) is None]


def configuration_error():
    from smart_tv_info import InfoError,load_config
    from ai_pc_settings import validate_microphone
    try:validate_microphone(load_config(ROOT/'smart_voice_tv_config.json').get('microphone_device'))
    except (InfoError,OSError,ValueError,TypeError):return 'CONFIGURATION'
    memory=ROOT/'meomeo_memory.json'
    if memory.exists():
        try:
            value=json.loads(memory.read_text(encoding='utf-8'))
            if not isinstance(value,dict):return 'MEMORY_JSON'
            if any(not isinstance(value.get(k,{}),dict) for k in ('custom_web','custom_apps','aliases')):
                return 'MEMORY_JSON'
        except (OSError,ValueError,TypeError):return 'MEMORY_JSON'
    return None


def status_snapshot():
    from smart_tv_diagnostics import read_status
    snapshot=read_status(ROOT/RUNTIME_STATUS,expected_version=VERSION)
    snapshot.update(product=PRODUCT_NAME,launcher=str(ROOT/'run_ai_pc.py'),source_directory=str(ROOT))
    try:snapshot['shared_assistant_mutex_present']=another_assistant_running()
    except OSError:snapshot['shared_assistant_mutex_present']='NOT_VERIFIED'
    return snapshot


def load_application():
    # This adapter preserves configuration names and the existing dispatch API.
    from ai_pc_loader import load_restored
    app=load_restored()
    app.__file__=str(ROOT/'run_ai_pc.py')
    return app


def restart_after_cleanup():
    # No shell, pythonw, timed detached helper or forced os._exit. Reuse the
    # interactive console only after app.main() has completed its cleanup.
    os.execv(sys.executable,[sys.executable,'-B','-u','-X','utf8',str(ROOT/'run_ai_pc.py')])


def main(argv=None):
    parser=argparse.ArgumentParser(description='AI PC — trợ lý meo meo cho Windows 11')
    parser.add_argument('--version',action='version',version=PRODUCT_NAME+' '+VERSION)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--check',action='store_true',help='Kiểm tra nguồn/thư viện; không mở microphone')
    modes.add_argument('--desktop','--settings',dest='desktop',action='store_true',help='Mở bảng điều khiển; chỉ mở mic sau khi nhấn Bắt đầu')
    modes.add_argument('--autostart',action='store_true',help='Mở bảng điều khiển khi đăng nhập; tự bắt đầu nếu cấu hình và khóa sẵn sàng')
    modes.add_argument('--diagnostic-export',action='store_true',help='Xuất chẩn đoán nội bộ, không ghi âm hoặc gọi mạng')
    modes.add_argument('--status','--diagnostics',dest='status',action='store_true')
    modes.add_argument('--diagnose-transcript',action='append',metavar='TEST_TEXT')
    modes.add_argument('--diagnose-suite',action='store_true')
    parser.add_argument('--trace-routing',action='store_true',help='180 giây/12 câu thử được cho phép; không lưu audio')
    args=parser.parse_args(argv)
    try:hashes=verify_runtime(ROOT)
    except IntegrityError as exc:
        print('[AI PC/SOURCE_ERROR]: '+str(exc));return 3
    missing=missing_dependencies()
    config_error=configuration_error() if not args.status else None
    if args.check:
        print(json.dumps({'product':PRODUCT_NAME,'version':VERSION,'source_files_verified':len(hashes),
            'source_directory':str(ROOT),'python':sys.executable,'missing_dependencies':missing,'configuration_error':config_error,
            'microphone':'NOT_VERIFIED','speaker':'NOT_VERIFIED','assistant_started':False},ensure_ascii=False,indent=2))
        return 4 if missing else 5 if config_error else 0
    if args.status:
        print(json.dumps(status_snapshot(),ensure_ascii=False,indent=2));return 0
    if args.diagnostic_export:
        from ai_pc_health import export
        path,_=export(ROOT,mutex_check=another_assistant_running)
        print(str(path));return 0
    if missing:
        print('[AI PC/DEPENDENCY_ERROR]: Chưa có '+', '.join(missing)+'. Không tự cài thư viện.');return 4
    if config_error:
        print('[AI PC/'+config_error+']: File cấu hình/bộ nhớ không hợp lệ; giữ nguyên file để sửa, chưa khởi động.');return 5
    if args.desktop or args.autostart:
        from ai_pc_desktop import main as desktop_main
        if args.autostart:return desktop_main(sys.modules[__name__],autostart=True)
        return desktop_main(sys.modules[__name__])
    if args.diagnose_transcript or args.diagnose_suite:
        from smart_tv_routing_diagnostic import diagnose,diagnostic_suite
        try:
            result=diagnostic_suite(str(ROOT/'run_ai_pc.py')) if args.diagnose_suite else diagnose(args.diagnose_transcript,launcher_path=ROOT/'run_ai_pc.py')
        except ValueError:
            print('Chỉ nhận các câu thử được cho phép; không ghi nội dung riêng tư.');return 1
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    try:busy=another_assistant_running()
    except OSError:
        print('[AI PC]: Chưa xác định được khóa trợ lý; chưa khởi động.');return 2
    if busy:
        print('[AI PC]: Phiên meo meo khác đang chạy. Thoát đúng phiên cũ trước; AI PC chưa mở microphone.');return 2
    from smart_tv_parent import ParentGate,setup_console
    from smart_tv_info import InfoError
    gate=ParentGate(ROOT)
    if not gate.configured:
        try:setup_console(gate)
        except (OSError,ValueError,RuntimeError,EOFError,KeyboardInterrupt,Warning):
            print('[AI PC]: Cần thiết lập mã phụ huynh nhập ẩn tại console; không nói mã.');return 1
    try:
        app=load_application()
        if args.trace_routing:
            app.ROUTE_TRACE.arm(ROOT/ROUTING_TRACE)
            print('[AI PC]: Trace đã bật, tối đa 180 giây/12 câu thử trong whitelist; không ghi audio.')
        ctypes.windll.kernel32.SetConsoleTitleW(PRODUCT_NAME+' '+VERSION+' - meo meo')
        print('[AI PC '+VERSION+']: '+str(ROOT/'run_ai_pc.py'))
        result=app.main()
        if result not in (None,0):return result
        if getattr(app,'_restart_requested',False):
            restart_after_cleanup()
        return 0
    except (IntegrityError,ImportError,OSError,InfoError,ValueError,RuntimeError) as exc:
        print('[AI PC]: Không khởi động/khởi động lại được ('+type(exc).__name__+').');return 1


class TimestampedLog:
    """G4.9.6: mỗi dòng log có ngày giờ; file tự xoay vòng khi quá lớn.

    AI_PC_DESKTOP.log -> .log.1 -> .log.2 -> .log.3 (bản cũ nhất bị xóa).
    Không bao giờ để lỗi ghi log làm dừng trợ lý."""
    MAX_BYTES=2*1024*1024
    BACKUPS=3

    def __init__(self,path,*,clock=None,max_bytes=None,backups=None):
        import threading
        from datetime import datetime
        self.path=Path(path);self.clock=clock or (lambda:datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        self.max_bytes=max_bytes or self.MAX_BYTES;self.backups=self.BACKUPS if backups is None else backups
        self.lock=threading.RLock();self.at_line_start=True;self.stream=None
        self._open()

    def _open(self):
        if self.path.exists() and self.path.stat().st_size>=self.max_bytes:
            try:self._rotate()
            except OSError:pass  # File đang bị khóa: ghi tiếp vào file cũ.
        self.stream=self.path.open('a',encoding='utf-8',buffering=1)
        self.size=self.path.stat().st_size

    def _rotate(self):
        if self.stream is not None:
            self.stream.close();self.stream=None
        for index in range(self.backups,0,-1):
            source=self.path.with_name(self.path.name+('.'+str(index-1) if index>1 else ''))
            target=self.path.with_name(self.path.name+'.'+str(index))
            if source.exists():os.replace(source,target)
        if self.backups==0 and self.path.exists():self.path.unlink()

    def write(self,text):
        if not text:return 0
        with self.lock:
            try:
                if self.at_line_start and self.size>=self.max_bytes:
                    try:self._rotate();self._open()
                    except OSError:
                        # OneDrive/antivirus đang giữ file: ghi tiếp, thử lại sau max_bytes nữa.
                        if self.stream is None:self.stream=self.path.open('a',encoding='utf-8',buffering=1)
                        self.size=0
                parts=[]
                for piece in str(text).splitlines(keepends=True):
                    if self.at_line_start and piece.strip():parts.append('['+self.clock()+'] ')
                    parts.append(piece);self.at_line_start=piece.endswith('\n')
                data=''.join(parts);self.stream.write(data)
                self.size+=len(data.encode('utf-8'))
            except (OSError,ValueError):pass
        return len(text)

    def flush(self):
        with self.lock:
            try:self.stream.flush()
            except (OSError,ValueError,AttributeError):pass

    def isatty(self):return False

    @property
    def encoding(self):return 'utf-8'


if __name__=='__main__':
    # pythonw has no standard streams. Keep diagnostics readable without a console.
    if sys.stdout is None or sys.stderr is None:
        log=TimestampedLog(ROOT/'AI_PC_DESKTOP.log')
        sys.stdout=sys.stderr=log
    raise SystemExit(main())
