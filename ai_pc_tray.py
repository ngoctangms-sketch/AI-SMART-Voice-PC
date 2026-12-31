"""Windows notification-area icon using ctypes only. GUI events go through a queue."""
import ctypes as C
from ctypes import wintypes as W
import os
import threading

LRESULT=C.c_ssize_t
WNDPROC=C.WINFUNCTYPE(LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)


class WNDCLASS(C.Structure):
    _fields_=[('style',W.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',C.c_int),('cbWndExtra',C.c_int),
              ('hInstance',W.HINSTANCE),('hIcon',W.HICON),('hCursor',W.HANDLE),('hbrBackground',W.HBRUSH),
              ('lpszMenuName',W.LPCWSTR),('lpszClassName',W.LPCWSTR)]


class GUID(C.Structure):
    _fields_=[('Data1',W.DWORD),('Data2',W.WORD),('Data3',W.WORD),('Data4',C.c_ubyte*8)]


class NOTIFYICONDATA(C.Structure):
    _fields_=[('cbSize',W.DWORD),('hWnd',W.HWND),('uID',W.UINT),('uFlags',W.UINT),
              ('uCallbackMessage',W.UINT),('hIcon',W.HICON),('szTip',W.WCHAR*128),
              ('dwState',W.DWORD),('dwStateMask',W.DWORD),('szInfo',W.WCHAR*256),
              ('uVersion',W.UINT),('szInfoTitle',W.WCHAR*64),('dwInfoFlags',W.DWORD),
              ('guidItem',GUID),('hBalloonIcon',W.HICON)]


class NativeTray:
    MENU=((1,'Mở cửa sổ AI PC','show'),(2,'Tạm ngưng nghe','pause'),
          (3,'Tiếp tục nghe','resume'),(4,'Dừng giọng đọc','stop_reading'),(5,'Thoát AI PC này','quit'))
    MESSAGE=0x8001

    def __init__(self,events):
        self.events=events;self.hwnd=None;self.thread=None
        self.ready=threading.Event();self.available=False;self.error=None

    def start(self):
        self.thread=threading.Thread(target=self._run,name='ai-pc-tray',daemon=True)
        self.thread.start();self.ready.wait(3)
        return self.available

    def close(self):
        if self.hwnd:self.user.PostMessageW(self.hwnd,0x0010,0,0)
        if self.thread:self.thread.join(timeout=3)
        return not self.thread or not self.thread.is_alive()

    def _bind(self):
        self.user=C.WinDLL('user32',use_last_error=True)
        self.shell=C.WinDLL('shell32',use_last_error=True)
        self.kernel=C.WinDLL('kernel32',use_last_error=True)
        for dll,name,restype,args in (
            (self.kernel,'GetModuleHandleW',W.HMODULE,[W.LPCWSTR]),
            (self.user,'RegisterClassW',W.ATOM,[C.POINTER(WNDCLASS)]),
            (self.user,'UnregisterClassW',W.BOOL,[W.LPCWSTR,W.HINSTANCE]),
            (self.user,'CreateWindowExW',W.HWND,[W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,W.LPVOID]),
            (self.user,'DefWindowProcW',LRESULT,[W.HWND,W.UINT,W.WPARAM,W.LPARAM]),
            (self.user,'DestroyWindow',W.BOOL,[W.HWND]),
            (self.user,'PostMessageW',W.BOOL,[W.HWND,W.UINT,W.WPARAM,W.LPARAM]),
            (self.user,'PostQuitMessage',None,[C.c_int]),
            (self.user,'GetMessageW',W.BOOL,[C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT]),
            (self.user,'TranslateMessage',W.BOOL,[C.POINTER(W.MSG)]),
            (self.user,'DispatchMessageW',LRESULT,[C.POINTER(W.MSG)]),
            (self.user,'LoadIconW',W.HICON,[W.HINSTANCE,W.LPCWSTR]),
            (self.user,'LoadImageW',W.HANDLE,[W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT]),
            (self.user,'GetSystemMetrics',C.c_int,[C.c_int]),
            (self.user,'RegisterWindowMessageW',W.UINT,[W.LPCWSTR]),
            (self.user,'CreatePopupMenu',W.HMENU,[]),
            (self.user,'AppendMenuW',W.BOOL,[W.HMENU,W.UINT,C.c_size_t,W.LPCWSTR]),
            (self.user,'DestroyMenu',W.BOOL,[W.HMENU]),
            (self.user,'GetCursorPos',W.BOOL,[C.POINTER(W.POINT)]),
            (self.user,'SetForegroundWindow',W.BOOL,[W.HWND]),
            (self.user,'TrackPopupMenu',W.UINT,[W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,C.POINTER(W.RECT)]),
            (self.shell,'Shell_NotifyIconW',W.BOOL,[W.DWORD,C.POINTER(NOTIFYICONDATA)])):
            fn=getattr(dll,name);fn.restype=restype;fn.argtypes=args

    def _app_icon(self):
        """Biểu tượng Meo Meo cỡ khay (assets/meomeo.ico); None thì dùng biểu tượng chung của Windows."""
        path=os.path.join(os.path.dirname(os.path.abspath(__file__)),'assets','meomeo.ico')
        if not os.path.isfile(path):return None
        size=self.user.GetSystemMetrics(49) or 16  # SM_CXSMICON
        return self.user.LoadImageW(None,path,1,size,size,0x10) or None  # IMAGE_ICON, LR_LOADFROMFILE

    def _menu(self,hwnd):
        menu=self.user.CreatePopupMenu()
        if not menu:return
        try:
            for identity,label,_ in self.MENU:self.user.AppendMenuW(menu,0,identity,label)
            point=W.POINT()
            if not self.user.GetCursorPos(C.byref(point)):return
            self.user.SetForegroundWindow(hwnd)
            choice=self.user.TrackPopupMenu(menu,0x0100|0x0002,point.x,point.y,0,hwnd,None)
            for identity,_,action in self.MENU:
                if choice==identity:self.events.put(('tray',action))
            self.user.PostMessageW(hwnd,0,0,0)
        finally:self.user.DestroyMenu(menu)

    def _window_proc(self,hwnd,message,wparam,lparam):
        try:
            if message==self.MESSAGE:
                if lparam==0x0203:self.events.put(('tray','show'))
                elif lparam==0x0205:self._menu(hwnd)
                return 0
            if message==self.taskbar_created:
                self.available=bool(self.shell.Shell_NotifyIconW(0,C.byref(self.icon)))
                if not self.available:self.events.put(('tray_error','Khay hệ thống chưa sẵn sàng.'))
                return 0
            if message==0x0010:self.user.DestroyWindow(hwnd);return 0
            if message==0x0002:self.user.PostQuitMessage(0);return 0
        except Exception:self.events.put(('tray_error','Lỗi khay hệ thống; cửa sổ vẫn dùng được.'))
        return self.user.DefWindowProcW(hwnd,message,wparam,lparam)

    def _run(self):
        registered=False
        try:
            self._bind()
            self.taskbar_created=self.user.RegisterWindowMessageW('TaskbarCreated')
            self.callback=WNDPROC(self._window_proc)
            self.class_name='AI_PC_Tray_'+str(os.getpid())+'_'+str(id(self))
            instance=self.kernel.GetModuleHandleW(None)
            wc=WNDCLASS();wc.lpfnWndProc=self.callback;wc.hInstance=instance;wc.lpszClassName=self.class_name
            if not self.user.RegisterClassW(C.byref(wc)):raise C.WinError(C.get_last_error())
            registered=True
            self.hwnd=self.user.CreateWindowExW(0,self.class_name,'AI PC tray',0,0,0,0,0,None,None,instance,None)
            if not self.hwnd:raise C.WinError(C.get_last_error())
            self.icon=NOTIFYICONDATA();self.icon.cbSize=C.sizeof(self.icon)
            self.icon.hWnd=self.hwnd;self.icon.uID=1;self.icon.uFlags=1|2|4
            self.icon.uCallbackMessage=self.MESSAGE
            self.icon.hIcon=self._app_icon() or self.user.LoadIconW(None,C.cast(C.c_void_p(32512),W.LPCWSTR))
            self.icon.szTip='AI PC • meo meo | Nhấp đúp để mở'
            if not self.shell.Shell_NotifyIconW(0,C.byref(self.icon)):raise C.WinError(C.get_last_error())
            self.available=True;self.ready.set()
            message=W.MSG()
            while True:
                code=self.user.GetMessageW(C.byref(message),None,0,0)
                if code==0:break
                if code==-1:raise C.WinError(C.get_last_error())
                self.user.TranslateMessage(C.byref(message));self.user.DispatchMessageW(C.byref(message))
        except Exception as exc:
            self.error=type(exc).__name__;self.events.put(('tray_error','Không tạo được biểu tượng khay: '+self.error))
        finally:
            if hasattr(self,'icon'):self.shell.Shell_NotifyIconW(2,C.byref(self.icon))
            if self.hwnd:self.user.DestroyWindow(self.hwnd)
            self.hwnd=None;self.available=False;self.ready.set()
            if registered:self.user.UnregisterClassW(self.class_name,instance)
