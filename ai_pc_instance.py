"""One desktop panel per Windows session. Second launch only asks it to show."""
import ctypes as C
from ctypes import wintypes as W

class PanelInstance:
    MUTEX=r'Local\AI_PC_Desktop_Panel'
    SHOW=r'Local\AI_PC_Desktop_Show'

    def __init__(self):
        self.kernel=C.WinDLL('kernel32',use_last_error=True)
        for name,result,args in (
            ('CreateMutexW',W.HANDLE,[W.LPVOID,W.BOOL,W.LPCWSTR]),
            ('CreateEventW',W.HANDLE,[W.LPVOID,W.BOOL,W.BOOL,W.LPCWSTR]),
            ('SetEvent',W.BOOL,[W.HANDLE]),('WaitForSingleObject',W.DWORD,[W.HANDLE,W.DWORD]),
            ('CloseHandle',W.BOOL,[W.HANDLE])):
            fn=getattr(self.kernel,name);fn.restype=result;fn.argtypes=args
        self.mutex=self.kernel.CreateMutexW(None,False,self.MUTEX)
        if not self.mutex:raise OSError('PANEL_MUTEX')
        self.primary=C.get_last_error()!=183
        self.event=self.kernel.CreateEventW(None,False,False,self.SHOW)
        if not self.event:self.close();raise OSError('PANEL_SHOW_EVENT')
        if not self.primary:self.kernel.SetEvent(self.event)

    def requested(self):return self.kernel.WaitForSingleObject(self.event,0)==0

    def close(self):
        for attr in ('event','mutex'):
            handle=getattr(self,attr,None)
            if handle:self.kernel.CloseHandle(handle);setattr(self,attr,None)
