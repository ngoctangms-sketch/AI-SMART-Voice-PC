"""Offline checks only: no STT/TTS network, microphone, browser or assistant startup."""
import contextlib
from datetime import datetime,timezone
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import tempfile
import unittest
from unittest.mock import patch
import webbrowser

ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'smart_tv_tests')]
import sounddevice

spec=importlib.util.spec_from_file_location('g44_integrity_check',ROOT/'ai_pc_loader.py')
launcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(launcher)
from ai_pc_integrity import verify_runtime
expected=verify_runtime(ROOT)
attempts=[]
original_popen=subprocess.Popen
original_connect=socket.socket.connect
original_socketpair=socket.socketpair
local_pair=threading.local()
allowed_scripts={str((ROOT/'smart_tv_tests'/name).resolve()).casefold() for name in
                 ('control_policy_checks.ps1','media_policy_checks.ps1','app_policy_checks.ps1')}
def deny(kind):
    def blocked(*args,**kwargs):
        attempts.append(kind)
        raise AssertionError('Offline verification blocked: '+kind)
    return blocked
def offline_connect(sock,address):
    if getattr(local_pair,'active',False) and isinstance(address,tuple) and address[0] in ('127.0.0.1','::1'):
        return original_connect(sock,address)
    return deny('network')(sock,address)
def offline_socketpair(*args,**kwargs):
    # Windows asyncio may build its self-pipe with an internal localhost socketpair.
    local_pair.active=True
    try:return original_socketpair(*args,**kwargs)
    finally:local_pair.active=False
def safe_popen(args,*rest,**kwargs):
    if isinstance(args,list) and args and Path(args[0]).name.casefold()=='powershell.exe' and '-File' in args and not kwargs.get('shell'):
        index=args.index('-File')+1
        if index<len(args) and str(Path(args[index]).resolve()).casefold() in allowed_scripts:
            return original_popen(args,*rest,**kwargs)
    attempts.append('unapproved-subprocess')
    raise AssertionError('Offline verification blocked an unapproved subprocess')

for path in sorted(ROOT.glob('*.py')) + sorted((ROOT/'smart_tv_tests').glob('*.py')):
    compile(path.read_text(encoding='utf-8-sig'),str(path),'exec')
output=io.StringIO()
production_db=ROOT/'ai_pc_organizer.sqlite3'
production_db_before=hashlib.sha256(production_db.read_bytes()).hexdigest() if production_db.exists() else None
with contextlib.ExitStack() as guards:
    # Production-router tests load the real module. Keep its lazily-created
    # Organizer away from the installed user's database, including PRAGMA writes.
    isolated_root=Path(guards.enter_context(tempfile.TemporaryDirectory(prefix='ai-pc-offline-organizer-')))
    from ai_pc_organizer import Organizer
    original_organizer_init=Organizer.__init__
    def isolated_organizer_init(self,root):
        return original_organizer_init(self,isolated_root if Path(root).resolve()==ROOT else root)
    guards.enter_context(patch.object(Organizer,'__init__',isolated_organizer_init))
    guards.enter_context(patch.object(socket.socket,'connect',offline_connect))
    guards.enter_context(patch.object(socket,'socketpair',offline_socketpair))
    guards.enter_context(patch.object(socket,'create_connection',deny('network')))
    guards.enter_context(patch.object(socket,'getaddrinfo',deny('dns')))
    guards.enter_context(patch.object(subprocess,'Popen',safe_popen))
    guards.enter_context(patch.object(webbrowser,'open',deny('browser')))
    guards.enter_context(patch.object(os,'startfile',deny('file-or-app-open')))
    guards.enter_context(patch.object(sounddevice,'RawInputStream',deny('microphone')))
    guards.enter_context(patch.object(sounddevice,'rec',deny('microphone')))
    guards.enter_context(patch.object(sounddevice,'play',deny('audio-playback')))
    guards.enter_context(patch('ai_pc_startup.read_value',deny('registry-read')))
    guards.enter_context(patch('ai_pc_startup.write_value',deny('registry-write')))
    approved_modules=('test_restoration_offline', 'test_smart_tv_apps', 'test_smart_tv_audio', 'test_smart_tv_chat', 'test_smart_tv_chat_audio', 'test_smart_tv_chat_backend', 'test_smart_tv_chat_choice', 'test_smart_tv_chat_identity', 'test_smart_tv_chat_provider_g45', 'test_smart_tv_chat_routing', 'test_smart_tv_controller', 'test_smart_tv_controls', 'test_smart_tv_conversation_g45', 'test_smart_tv_free', 'test_smart_tv_info', 'test_smart_tv_math_g45', 'test_smart_tv_routing_g45', 'test_smart_tv_voice', 'test_smart_tv_voice_repair', 'test_smart_tv_web', 'test_smart_tv_g46_defects', 'test_smart_tv_context_g46', 'test_smart_tv_input_g46', 'test_smart_tv_diagnostics_g46', 'test_smart_tv_recovery_g46', 'test_smart_tv_routing_g46', 'test_smart_tv_dispatch_g461', 'test_smart_tv_math_trace_g461','test_smart_tv_g47','test_smart_tv_app_discovery_g47','test_smart_tv_voice_g48','test_smart_tv_kids_g49','test_smart_tv_routing_g491','test_ai_pc','test_ai_pc_desktop','test_ai_pc_productivity','test_ai_pc_resilience','test_ai_pc_repair_20261106','test_ai_pc_core_20261117')
    approved_modules+=('test_ai_pc_accuracy_g496', 'test_ai_pc_home_ui', 'test_ai_pc_logging_bench_g496', 'test_ai_pc_settings_ui', 'test_ai_pc_shell_ui', 'test_ai_pc_tasks_ui', 'test_ai_pc_theme', 'test_ai_pc_voice_race_g496')
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in approved_modules)
    with contextlib.redirect_stdout(output),contextlib.redirect_stderr(output):
        result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
report={'checked_at':datetime.now(timezone.utc).isoformat(),'tests_run':result.testsRun,
        'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
        'failures':len(result.failures),'errors':len(result.errors),
        'skipped':[{'test':test.id(),'reason':reason} for test,reason in result.skipped],
        'successful':result.wasSuccessful() and not attempts,'blocked_unexpected_actions':attempts,
        'dependencies':{name:importlib.metadata.version(name) for name in ('numpy','sounddevice','SpeechRecognition','edge-tts')},
        'current_source_hashes_verified':all(hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==sha for name,sha in expected.items()),
        'internet_used':False,'asyncio_internal_socketpair_allowed':True,'microphone_tested':False,'real_audio_played':False,
        'browser_opened':False,'assistant_started':False,'windows_startup_or_tasks_changed':False}
report['approved_test_modules']=list(approved_modules)
report['broad_discovery_used']=False
production_db_after=hashlib.sha256(production_db.read_bytes()).hexdigest() if production_db.exists() else None
report['production_organizer_isolated']=True
report['production_organizer_unchanged']=production_db_before==production_db_after
if not report['production_organizer_unchanged']:report['successful']=False
prefix='AI_PC'
(ROOT/(prefix+'_TEST_RESULTS.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
(ROOT/(prefix+'_TEST_OUTPUT.log')).write_text(output.getvalue(),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
if not report['successful']:
    for test,detail in result.failures+result.errors:print(test.id(),detail)
    raise SystemExit(1)
