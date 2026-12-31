"""Current-user Startup registration. No tasks, admin rights or process kills."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import winreg

RUN_KEY=r'Software\Microsoft\Windows\CurrentVersion\Run'
VALUE='MeoMeo_VoiceAI'
RECEIPT='AI_PC_STARTUP_CHANGE.json'

def command(root):
    root=Path(root).resolve();pythonw=Path(sys.executable).with_name('pythonw.exe')
    if not pythonw.is_file() or not (root/'run_ai_pc.py').is_file():raise OSError('LAUNCHER_MISSING')
    return subprocess.list2cmdline([str(pythonw),'-B','-X','utf8',str(root/'run_ai_pc.py'),'--autostart'])

def read_value():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY) as key:
            value,kind=winreg.QueryValueEx(key,VALUE)
            if kind!=winreg.REG_SZ or not isinstance(value,str):raise ValueError('STARTUP_VALUE_TYPE')
            return value
    except FileNotFoundError:return None

def write_value(value):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_SET_VALUE) as key:
        if value is None:
            try:winreg.DeleteValue(key,VALUE)
            except FileNotFoundError:pass
        else:winreg.SetValueEx(key,VALUE,0,winreg.REG_SZ,value)

def split_command(value):
    """Tách dòng lệnh theo đúng quy tắc của Windows (CommandLineToArgvW)."""
    import ctypes
    from ctypes import wintypes
    shell=ctypes.WinDLL('shell32',use_last_error=True);kernel=ctypes.WinDLL('kernel32')
    shell.CommandLineToArgvW.argtypes=[wintypes.LPCWSTR,ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype=ctypes.POINTER(wintypes.LPWSTR)
    kernel.LocalFree.argtypes=[wintypes.HLOCAL];kernel.LocalFree.restype=wintypes.HLOCAL
    count=ctypes.c_int();argv=shell.CommandLineToArgvW(value,ctypes.byref(count))
    if not argv:raise OSError('STARTUP_PARSE_FAILED')
    try:return [argv[i] for i in range(count.value)]
    finally:kernel.LocalFree(argv)

def same_command(left,right):
    """Cùng một lệnh dù khác dấu ngoặc kép hoặc chữ hoa/thường ở đường dẫn."""
    if left is None or right is None:return left is right
    try:a,b=split_command(left),split_command(right)
    except OSError:return left==right
    return len(a)==len(b) and all(x.casefold()==y.casefold() for x,y in zip(a,b))

def status(root):
    value=read_value();desired=command(root)
    return {'state':'ENABLED' if same_command(value,desired) else 'DISABLED' if value is None else 'OTHER_VERSION',
            'current':value,'desired':desired}

def atomic_record(path,data):
    fd,tmp=tempfile.mkstemp(prefix='startup-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:Path(tmp).unlink(missing_ok=True)

def enable(root,*,expected):
    from ai_pc_integrity import verify_runtime
    root=Path(root).resolve();verify_runtime(root)
    new=command(root);old=read_value()
    if old!=expected:raise ValueError('STARTUP_CHANGED_ELSEWHERE')
    if same_command(old,new):return 'ALREADY_ENABLED'
    record={'schema':1,'previous':old,'installed':new,'at_utc':datetime.now(timezone.utc).isoformat()}
    # Preserve every earlier receipt, including the original G4.4 command.
    fd,backup=tempfile.mkstemp(prefix='AI_PC_STARTUP_BACKUP_',suffix='.json',dir=root)
    with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(record,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
    atomic_record(root/RECEIPT,record)
    if read_value()!=old:raise ValueError('STARTUP_CHANGED_ELSEWHERE')
    write_value(new)
    if read_value()!=new:raise OSError('STARTUP_VERIFICATION_FAILED')
    return 'ENABLED'

def restore_previous(root):
    root=Path(root).resolve();data=json.loads((root/RECEIPT).read_text(encoding='utf-8'))
    if data.get('schema')!=1 or data.get('installed')!=command(root):raise ValueError('INVALID_RECEIPT')
    old=data.get('previous')
    if old is not None and (not isinstance(old,str) or len(old)>32767 or '\0' in old):raise ValueError('INVALID_PREVIOUS')
    if read_value()!=data['installed']:raise ValueError('STARTUP_CHANGED_ELSEWHERE')
    write_value(old)
    if read_value()!=old:raise OSError('STARTUP_VERIFICATION_FAILED')
    return 'RESTORED'

def disable(root):
    if read_value()!=command(root):raise ValueError('STARTUP_OTHER_VERSION')
    write_value(None)
    if read_value() is not None:raise OSError('STARTUP_VERIFICATION_FAILED')
    return 'DISABLED'
