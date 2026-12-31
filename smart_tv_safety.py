"""One-shot exact confirmations for destructive/security-sensitive legacy actions."""
from dataclasses import dataclass
import re
import time
from smart_tv_math import fold


def key(text):return re.sub(r'\s+',' ',fold(text)).strip().rstrip('.!?')


ACTIONS={
    'shutdown':(('tat may tinh','tat may','tat may di','shutdown','tat pc'),'tắt máy',('shutdown.exe','/s','/t','10')),
    'restart':(('khoi dong lai may tinh','khoi dong lai may','restart pc'),'khởi động lại máy',('shutdown.exe','/r','/t','10')),
    'sleep':(('di ngu','che do ngu','ngu di','sleep'),'cho máy ngủ',('rundll32.exe','powrprof.dll,SetSuspendState','0,1,0')),
    'recycle':(('don thung rac','xoa thung rac'),'dọn thùng rác',('powershell.exe','-NoProfile','-NonInteractive','-Command','Clear-RecycleBin -Force -ErrorAction Stop')),
    'lock':(('khoa may','khoa man hinh'),'khóa máy',('rundll32.exe','user32.dll,LockWorkStation')),
}


def protected_action(text):
    q=key(text)
    return next((name for name,(phrases,label,argv) in ACTIONS.items() if q in phrases),'')


def is_shutdown_cancel(text):
    return key(text) in {'huy tat may','huy tat may tinh','dung tat may','dung tat may tinh',
                         'khong tat nua','huy lenh tat','huy lenh tat may','huy lenh tat may tinh'}

@dataclass(frozen=True)
class ConfirmationDecision:
    message:str
    argv:tuple=()


class ConfirmationGate:
    def __init__(self,*,clock=time.monotonic):self.clock=clock;self.clear()
    def clear(self):self.pending='';self.expires=0.
    def is_confirmation(self,text):return key(text).startswith('xac nhan')
    def consider(self,text):
        action=protected_action(text)
        if action=='shutdown':
            self.clear()
            return ConfirmationDecision('Đang tắt máy tính.', ACTIONS['shutdown'][2])
        if action:
            self.pending=action;self.expires=self.clock()+60
            label=ACTIONS[action][1]
            return ConfirmationDecision('Để '+label+', anh nói: meo meo xác nhận. Yêu cầu chờ tối đa một phút.')
        if not self.is_confirmation(text):return None
        selected=self.pending
        valid=bool(selected and self.clock()<self.expires
                   and (key(text)=='xac nhan' or key(text)=='xac nhan '+fold(ACTIONS[selected][1])
                        or protected_action(key(text)[len('xac nhan '):])==selected))
        self.clear()
        if not valid:return ConfirmationDecision('Không có xác nhận đúng và còn hạn; đã bỏ qua thao tác.')
        return ConfirmationDecision('Đã xác nhận '+ACTIONS[selected][1]+'.',ACTIONS[selected][2])
