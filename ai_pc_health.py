"""Allowlisted local diagnostic export. Never copy logs, config, PIN or speech."""
from datetime import datetime,timezone
import importlib.util
import json
import os
from pathlib import Path
import platform
import tempfile
from ai_pc_product import PRODUCT_NAME,VERSION,RUNTIME_STATUS


def collect(root,*,mutex_check=None):
    from ai_pc_integrity import verify_runtime,IntegrityError
    from ai_pc_settings import read_settings
    from smart_tv_diagnostics import read_status
    result={'schema':1,'product':PRODUCT_NAME,'version':VERSION,
        'checked_at_utc':datetime.now(timezone.utc).isoformat(),'python_version':platform.python_version(),
        'dependencies':{n:importlib.util.find_spec(n) is not None for n in
                        ('tkinter','numpy','sounddevice','speech_recognition','edge_tts')},
        'microphone':'NOT_VERIFIED','physical_speaker':'NOT_VERIFIED','internet':'NOT_TESTED',
        'network_requests_made':False,'audio_recorded':False,'transcripts_included':False,
        'credentials_included':False,'output_device':'WINDOWS_DEFAULT'}
    try:result.update(source_integrity='PASS',source_files_verified=len(verify_runtime(root)))
    except (IntegrityError,OSError):result['source_integrity']='ERROR'
    try:read_settings(root);result['configuration']='PASS'
    except Exception:result['configuration']='ERROR'
    if mutex_check is not None:
        try:result['assistant_mutex_present']=bool(mutex_check())
        except OSError:result['assistant_mutex_present']='NOT_VERIFIED'
    try:
        state=read_status(Path(root)/RUNTIME_STATUS,expected_version=VERSION)
        # Do not serialize arbitrary status-file strings, paths or injected values.
        safe_values={'NOT_VERIFIED','RUNNING','STARTING','STOPPED','ERROR','PASS','REQUESTING',
                     'SYNTHESIS_SUCCESS','PLAYBACK_PROCESS_SUCCESS','COMPLETED','IDLE','NO_MATCH','CANCELLED'}
        result['runtime']={k:v if isinstance(v,str) and v in safe_values else 'NOT_VERIFIED'
                           for k,v in state.items() if k in ('runtime','microphone','stt','tts_synthesis','player')}
    except Exception:result['runtime']={'runtime':'NOT_VERIFIED'}
    try:
        import sounddevice as sd
        devices=sd.query_devices()
        result['device_inventory']={'input_count':sum(d['max_input_channels']>0 for d in devices),
                                    'output_count':sum(d['max_output_channels']>0 for d in devices),
                                    'capture_started':False}
    except Exception:result['device_inventory']={'status':'ERROR','capture_started':False}
    result['suggestions']=[]
    for issue,failed in (
        ('Kiểm tra backup và khôi phục mã nguồn đã xác minh.',result['source_integrity']!='PASS'),
        ('Kiểm tra file cấu hình; không ghi đè file lỗi.',result['configuration']!='PASS'),
        ('Cắm lại webcam/microphone và kiểm tra đầu vào trong Cài đặt âm thanh Windows.',result['device_inventory'].get('input_count')==0),
        ('Kiểm tra Python đang dùng và các thư viện đã có; không tự cài mới.',not all(result['dependencies'].values()))):
        if failed:result['suggestions'].append(issue)
    return result


def probe_weather_connection():
    """Explicit button only. Fixed test coordinates; no user's location is sent."""
    import urllib.request
    try:
        with urllib.request.urlopen('https://api.open-meteo.com/v1/forecast?latitude=0&longitude=0&current=temperature_2m',timeout=4) as response:
            data=json.loads(response.read(32768))
        return 'Đã kết nối Open-Meteo.' if isinstance(data.get('current',{}).get('temperature_2m'),(float,int)) else 'Nguồn trả dữ liệu chưa hợp lệ.'
    except Exception:return 'Chưa kết nối được Open-Meteo; kiểm tra mạng hoặc thử lại sau. Chưa kết luận toàn bộ Internet bị mất.'


def export(root,**kwargs):
    data=collect(root,**kwargs)
    folder=Path(root)/'diagnostics';folder.mkdir(exist_ok=True)
    # Exclusive unique file: never overwrite an earlier diagnostic.
    fd,name=tempfile.mkstemp(prefix='AI_PC_DIAGNOSTIC_'+datetime.now().strftime('%Y%m%d-%H%M%S')+'_',suffix='.json',dir=folder)
    with os.fdopen(fd,'w',encoding='utf-8') as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
    return Path(name),data
