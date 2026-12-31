"""Small, local settings edits. Unknown configuration keys are preserved."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_settings(root):
    from smart_tv_info import load_config
    path=Path(root)/'smart_voice_tv_config.json'
    config=load_config(path)
    validate_microphone(config.get('microphone_device'))
    return config,fingerprint(path)


def validate_microphone(device):
    if device is None:return
    if not isinstance(device,dict) or set(device)!={'name','hostapi'}:
        raise ValueError('Cấu hình microphone không hợp lệ.')
    for text in device.values():
        if not isinstance(text,str) or not 1<=len(text)<=256 or any(ord(c)<32 for c in text):
            raise ValueError('Tên microphone không hợp lệ.')


def input_devices(sd):
    hosts=sd.query_hostapis()
    return [(i,{'name':d['name'],'hostapi':hosts[d['hostapi']]['name']})
            for i,d in enumerate(sd.query_devices()) if d['max_input_channels']>0]


def selected_microphone(sd,device):
    validate_microphone(device)
    if device is None:return None
    matches=[index for index,candidate in input_devices(sd) if candidate==device]
    if len(matches)!=1:
        raise OSError('Microphone đã chọn không còn kết nối hoặc bị trùng tên; chọn lại trong Cài đặt.')
    return matches[0]


def save_settings(root,expected_hash,*,microphone,location):
    validate_microphone(microphone)
    if not isinstance(location,dict) or set(location)!={'name','latitude','longitude'}:
        raise ValueError('Địa điểm không hợp lệ.')
    name=location['name']
    if not isinstance(name,str) or not 1<=len(name.strip())<=120 or any(ord(c)<32 for c in name):
        raise ValueError('Nhập tên địa điểm hợp lệ.')
    for key,limit in (('latitude',90),('longitude',180)):
        value=location[key]
        if type(value) not in (int,float) or not math.isfinite(value) or not -limit<=value<=limit:
            raise ValueError('Tọa độ không hợp lệ.')
    path=Path(root)/'smart_voice_tv_config.json'
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected_hash:
        raise ValueError('Cấu hình đã đổi từ nơi khác. Đóng và mở lại cửa sổ trước khi lưu.')
    data=json.loads(raw.decode('utf-8-sig'))
    if not isinstance(data,dict):raise ValueError('Cấu hình không hợp lệ; giữ nguyên file.')
    data.update(microphone_device=microphone,weather_location=dict(location,name=name.strip()))
    fd,temp=tempfile.mkstemp(prefix='settings-',suffix='.tmp',dir=path.parent)
    backup=path.with_name(path.name+'.'+str(time.time_ns())+'.bak')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        from smart_tv_info import load_config
        load_config(temp)
        if fingerprint(path)!=expected_hash:raise ValueError('Cấu hình vừa thay đổi; chưa lưu.')
        shutil.copy2(path,backup)
        os.replace(temp,path)
        return fingerprint(path),backup
    finally:
        Path(temp).unlink(missing_ok=True)
