"""Run supplied finite test transcripts through the production STT/router functions.

No microphone, synthesis, playback, browser, process launch, profile writes or
live assistant mutation. Speech uses the real queue API with its worker disabled.
"""
from contextlib import ExitStack,redirect_stdout,redirect_stderr
import io,json,socket,subprocess,sys,tempfile,threading,time,webbrowser
from pathlib import Path
from unittest.mock import patch
from smart_tv_routing_trace import approved_test
from ai_pc_product import PRODUCT_NAME,VERSION

def diagnose(transcripts,*,launcher_path):
    if not 1<=len(transcripts)<=12 or not all(approved_test(s) for s in transcripts):
        raise ValueError('Only the documented finite test commands are accepted; no arbitrary/private text')
    import sounddevice
    from ai_pc_loader import load_restored
    from smart_tv_voice import google_recognition,inspect_wake,VoiceGate
    from smart_tv_parent import ParentGate
    from smart_tv_kids_runtime import KidsRuntime
    from smart_tv_math import normalize_math_command
    blocked=[];browser=[]
    def deny(*args,**kwargs):blocked.append('UNEXPECTED_BOUNDARY');raise AssertionError('Offline diagnostic boundary')
    with tempfile.TemporaryDirectory(prefix='meomeo_g491_diagnostic_') as directory,ExitStack() as guards,redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
        for obj,name in ((socket.socket,'connect'),(socket,'create_connection'),(socket,'getaddrinfo'),(subprocess,'Popen'),(threading.Thread,'start'),(sounddevice,'RawInputStream'),(sounddevice,'rec'),(sounddevice,'play')):
            guards.enter_context(patch.object(obj,name,deny))
        app=load_restored();app.__file__=str(Path(launcher_path).resolve());output=app.SPEECH_OUTPUT
        guards.enter_context(patch.object(output,'start'))
        guards.enter_context(patch.object(webbrowser,'open',side_effect=lambda url:(browser.append(url) or True)))
        for name in ('request_information','request_conversation','request_chat_navigation','handle_discovered_application','send_key','hotkey','open_app_on_desktop'):
            guards.enter_context(patch.object(app,name,deny))
        guards.enter_context(patch.object(app.CONTROL_EXECUTOR,'execute',deny))
        app.KIDS=KidsRuntime(ParentGate(directory),output,lambda text:app.speak(text,kids_authorized=True))
        app.VOICE_GATE=VoiceGate(app.CONFIG.get('voice_min_confidence',.45))
        app.CONVERSATION.clear();app.ROUTE_TRACE.arm(Path(directory)/'trace.json',input_source='SUPPLIED_TEXT_NOT_MICROPHONE')
        utterances=[]
        for index,text in enumerate(transcripts):
            recognition=google_recognition({'alternative':[{'transcript':text,'confidence':.99}]})
            ticket=app.VOICE_GATE.begin_audio(('supplied-test-'+str(index)).encode(),output.capture_epoch)
            command,reason=app.recognized_command(recognition,ticket,0.)
            if command is not None:
                app.execute_smart_tv_command(command,wake_authorized=inspect_wake(text).matched,followup_authorized=not inspect_wake(text).matched)
            # Snapshot only the bounded synthetic response accepted into the real queue.
            with output.queue.mutex:queued=[entry[1] for entry in output.queue.queue]
            utterances.append({'input_index':index,'admission_rejected':bool(reason),'queued_responses':queued})
        records=list(app.ROUTE_TRACE.records)
        synthetic_kids_state={'active':app.KIDS.active,'level':app.KIDS.session.level,
                              'lesson_open':app.KIDS.session.lesson_open}
        paths={name:str(Path(module.__file__).resolve()) for name,module in sys.modules.items() if name.startswith('smart_tv_') and getattr(module,'__file__',None)}
        paths['smart_voice_tv']=app.MODULE_PATH
        output.cancel()
    return {'kind':'ACTUAL_PRODUCTION_DISPATCHER_WITH_SUPPLIED_TEXT','microphone_status':'NOT_VERIFIED',
        'real_speaker_status':'NOT_VERIFIED','tts_worker_disabled':True,'speech_queue_api':'NaturalSpeechOutput.say (real queue)',
        'browser_stub_invocations':browser,'browser_really_opened':False,'assistant_started':False,
        'source_modules_loaded_in_this_diagnostic':paths,'records':records,'utterances':utterances,
        'synthetic_kids_state':synthetic_kids_state,'unexpected_actions':blocked}

def diagnostic_suite(launcher_path):
    cases=[['meo meo đọc bảng nhân 2'],['meo meo đọc bảng nhân hai'],['meo meo đọc bảng cửu chương 2'],
        ['meo meo dạy con bảng nhân hai'],['meo meo đọc bảng nhân từ 2 đến 5'],['meo meo đọc lại bảng nhân hai'],
        ['meo meo bật chế độ học sinh lớp một'],['meo meo đọc bảng chia 2'],
        ['meo meo 50 nhân 4 bằng bao nhiêu','chia tiếp cho 5','cộng thêm 60'],
        ['meo meo tìm Google thời tiết hôm nay'],['meo meo mở bảng nhân 2']]
    return {'product':PRODUCT_NAME,'version':VERSION,'kind':'SUPPLIED_TEXT_NOT_LIVE_STT','cases':[diagnose(c,launcher_path=launcher_path) for c in cases]}
