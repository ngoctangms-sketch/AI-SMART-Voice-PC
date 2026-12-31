"""Real G4.7 production router with injected Windows boundaries. No real apps opened."""
from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import threading
import time
import subprocess
import unittest
from unittest.mock import Mock, patch
import test_smart_tv_controller as fixtures
from smart_tv_app_registry import AliasStore,AppRequest,SPECS,parse_app_request
from smart_tv_app_discovery import ApplicationEngine,AppDispatcher,Candidate,Outcome,validate_row,file_sha,WindowsDiscovery
from smart_tv_controls import parse_control_command,ControlEvent
from smart_tv_voice import inspect_wake,google_recognition


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.exe=self.root/'Code.exe';self.exe.write_bytes(b'MZ verified test fixture only')
        self.row={'path':str(self.exe),'sha256':file_sha(self.exe),'source':'start_menu','name':'Visual Studio Code',
            'product':'Visual Studio Code','company':'Microsoft Corporation','signature':'Valid','signer':'CN=Microsoft Corporation',
            'version':'1.105.0','args':[]}
        self.store=AliasStore(self.root/'aliases.json');self.backend=Mock()
        self.backend.discover.return_value={'complete':True,'candidates':[self.row],'approved_roots':[str(self.root)]}
        self.backend.focus.return_value={'status':'NO_WINDOW','confirmed':False}
        self.backend.launch.return_value={'requested':True,'confirmed':False}
        self.now=[100.];self.engine=ApplicationEngine(self.store,self.backend,clock=lambda:self.now[0])

    def test_all_five_real_discovery_source_kinds_validate_same_identity(self):
        for source in ('start_apps','start_menu','app_paths','known_directory','owner_mapping'):
            row={**self.row,'source':source}
            if source=='start_apps':row.update(aumid='Microsoft.Code_123abc!App',package_verified=True)
            self.assertEqual(validate_row(row,SPECS,[str(self.root)],[]).app,'vscode')

    def test_absolute_owner_hash_mapping_permits_unsigned_known_cad_only(self):
        row={**self.row,'product':'','company':'','signature':'NotSigned','signer':''}
        mapping={'path':str(self.exe),'sha256':file_sha(self.exe),'app':'nx'}
        self.assertIsNone(validate_row(row,SPECS,[str(self.root)],[]))
        candidate=validate_row(row,SPECS,[],[mapping]);self.assertEqual(candidate.app,'nx')
        self.assertIsNone(validate_row(row,SPECS,[],[{**mapping,'sha256':'0'*64}]))

    def test_name_and_filename_alone_never_establish_identity(self):
        for field,value in (('company','Evil'),('signer','Evil'),('signature','NotSigned'),('product','Code imposter'),('sha256','0'*64)):
            with self.subTest(field=field):self.assertIsNone(validate_row({**self.row,field:value},SPECS,[str(self.root)],[]))

    def test_invalid_missing_outside_paths_and_shell_executables_rejected(self):
        for path in ('missing.exe','https://example.org/Code.exe',str(self.root/'missing.exe')):
            self.assertIsNone(validate_row({**self.row,'path':path},SPECS,[str(self.root)],[]))
        self.assertIsNone(validate_row(self.row,SPECS,[str(self.root/'other')],[]))
        for name in ('cmd.exe','powershell.exe','python.exe','rundll32.exe','wscript.exe'):
            file=self.root/name;file.write_bytes(self.exe.read_bytes())
            self.assertIsNone(validate_row({**self.row,'path':str(file)},SPECS,[str(self.root)],[]))

    def test_shortcut_arguments_cannot_execute_files_or_shell_code(self):
        for args in (['evil.txt'],['--app=https://evil.example'],['& calc'],['--app-id='+'a'*32,'--load-extension=C:\\evil']):
            self.assertIsNone(validate_row({**self.row,'args':args},SPECS,[str(self.root)],[]))

    def test_aumid_requires_local_manifest_proof_and_valid_syntax(self):
        for row in ({'aumid':'x!App'},{'aumid':'Vendor.App_abc!App'}, {'aumid':'Vendor.App_abc!App & calc','package_verified':True}):
            self.assertIsNone(validate_row({**self.row,**row},SPECS,[str(self.root)],[]))

    def test_store_chatgpt_requires_verified_package_identity_not_filename(self):
        family='OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'
        row={**self.row,'name':'ChatGPT Classic','product':'ChatGPT Classic','company':'OpenAI',
            'signature':'NotSigned','signer':'','aumid':family+'!ChatGPT','package_family':family,
            'package_store_trusted':True,'package_verified':True,'source':'start_apps'}
        self.assertEqual(validate_row(row,SPECS,[str(self.root)],[]).app,'chatgpt')
        for extra in ({'package_store_trusted':False},{'package_family':'Evil.ChatGPT_abc'},{'signature':'HashMismatch'}):
            self.assertIsNone(validate_row({**row,**extra},SPECS,[str(self.root)],[]))

    def test_installer_is_not_visual_studio_ide(self):
        file=self.root/'setup.exe';file.write_bytes(self.exe.read_bytes())
        row={**self.row,'path':str(file),'product':'Microsoft Visual Studio Installer'}
        self.assertIsNone(validate_row(row,SPECS,[str(self.root)],[]))

    def test_vendor_utility_is_not_the_main_cad_or_pdf_application(self):
        for name,product,company in (('TaskScheduler.exe','Autodesk Inventor','Autodesk'),('AcrobatInfo.exe','Adobe Acrobat','Adobe')):
            file=self.root/name;file.write_bytes(self.exe.read_bytes())
            row={**self.row,'path':str(file),'product':product,'company':company,'signer':'CN='+company}
            self.assertIsNone(validate_row(row,SPECS,[str(self.root)],[]))

    def test_same_exe_app_paths_and_registered_aumid_are_one_installation(self):
        self.backend.discover.return_value['candidates']=[{**self.row,'source':'start_apps','aumid':'Microsoft.Code_abc!App','package_verified':True},{**self.row,'source':'app_paths'}]
        apps=self.engine.select(AppRequest('launch','vscode'));self.assertEqual(len(apps),1)
        self.assertEqual(apps[0].aumid,'Microsoft.Code_abc!App')

    def test_present_but_rejected_app_is_not_reported_as_not_installed(self):
        self.backend.discover.return_value['candidates']=[{**self.row,'product':'CIMCO Edit 8','company':'CIMCO','signature':'HashMismatch'}]
        self.assertEqual(self.engine.execute(AppRequest('launch','cimco_edit')).status,'NOT_VERIFIED')

    def test_pwa_manifest_origin_and_browser_signature_both_required(self):
        row={**self.row,'name':'Gemini','product':'Microsoft Edge','args':['--app-id='+'a'*32],
             'origin':'https://gemini.google.com/','pwa_manifest_verified':True}
        self.assertEqual(validate_row(row,SPECS,[str(self.root)],[]).app,'gemini')
        for extra in ({'pwa_manifest_verified':False},{'origin':'https://evil.example/'},{'signer':'CN=Evil'},{'name':'Cline Gemini'}):
            self.assertIsNone(validate_row({**row,**extra},SPECS,[str(self.root)],[]))

    def test_cache_deduplicates_registrations_and_expires(self):
        self.backend.discover.return_value['candidates']=[self.row,{**self.row,'source':'app_paths'}]
        self.assertEqual(len(self.engine.select(AppRequest('launch','vscode'))),1)
        self.engine.select(AppRequest('launch','vscode'));self.backend.discover.assert_called_once()
        self.now[0]+=301;self.engine.select(AppRequest('launch','vscode'));self.assertEqual(self.backend.discover.call_count,2)
        self.engine.invalidate();self.engine.select(AppRequest('launch','vscode'));self.assertEqual(self.backend.discover.call_count,3)

    def test_multiple_versions_require_version_or_configured_default(self):
        second=self.root/'second'/'Code.exe';second.parent.mkdir();second.write_bytes(self.exe.read_bytes())
        self.backend.discover.return_value['candidates'].append({**self.row,'path':str(second),'version':'2.0.0'})
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'AMBIGUOUS');self.backend.launch.assert_not_called()
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode','2')).status,'LAUNCH_REQUESTED')
        self.store.defaults['vscode']='1';self.now[0]+=3
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'LAUNCH_REQUESTED')

    def test_running_window_focused_before_any_start(self):
        self.backend.focus.return_value={'status':'FOCUSED','confirmed':True}
        result=self.engine.execute(AppRequest('launch','vscode'))
        self.assertEqual(result.status,'FOCUSED');self.assertTrue(result.confirmed);self.backend.launch.assert_not_called()

    def test_failed_activation_never_starts_duplicate_heavy_session(self):
        for status in ('FOCUS_FAILED','MULTIPLE_WINDOWS','UNSAFE_FOCUS','FOCUS_CHANGED','PWA_WINDOW_UNVERIFIED'):
            self.engine.recent.clear();self.backend.focus.return_value={'status':status,'confirmed':False}
            self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'FOCUS_FAILED')
        self.backend.launch.assert_not_called()

    def test_focus_only_missing_window_never_launches_or_opens_web(self):
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            self.assertEqual(self.engine.execute(AppRequest('focus','vscode')).status,'NO_WINDOW')
            self.assertEqual(self.engine.execute(AppRequest('focus','gemini')).status,'NO_WINDOW')
        browser.assert_not_called();self.backend.launch.assert_not_called()

    def test_missing_cad_is_not_installed_and_never_google(self):
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            for app in ('nx','cimco','cimco_edit'):
                self.assertEqual(self.engine.execute(AppRequest('launch',app)).status,'NOT_INSTALLED')
        browser.assert_not_called();self.backend.launch.assert_not_called()

    def test_approved_web_fallback_only_for_known_official_urls(self):
        with patch('smart_tv_app_discovery.webbrowser.open',return_value=True) as browser:
            for app in ('chatgpt','gemini','youtube','olm','netflix','vtvgo'):
                self.assertEqual(self.engine.execute(AppRequest('launch',app)).status,'WEB_REQUESTED')
                browser.assert_called_with(SPECS[app].web)
        self.engine.allow_web=False;self.now[0]+=3
        self.assertEqual(self.engine.execute(AppRequest('launch','gemini')).status,'NOT_INSTALLED')

    def test_incomplete_or_timed_out_discovery_uses_authorized_official_web_fallback(self):
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            self.backend.discover.return_value['complete']=False
            self.assertEqual(self.engine.execute(AppRequest('launch','gemini')).status,'WEB_REQUESTED')
            self.backend.discover.side_effect=TimeoutError()
            self.assertEqual(self.engine.execute(AppRequest('launch','chatgpt')).status,'WEB_REQUESTED')
        self.assertEqual(browser.call_count,2);self.backend.launch.assert_not_called()

    def test_valid_app_from_other_source_works_when_one_discovery_source_failed(self):
        self.backend.discover.return_value['complete']=False
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'LAUNCH_REQUESTED')
        self.backend.launch.assert_called_once()

    def test_cad_directory_limit_never_breaks_youtube_olm_web_fallback(self):
        self.backend.discover.return_value.update(complete=False,incomplete_apps=['nx'])
        with patch('smart_tv_app_discovery.webbrowser.open',return_value=True) as browser:
            for target in ('youtube','olm'):
                self.assertEqual(self.engine.execute(AppRequest('launch',target)).status,'WEB_REQUESTED')
                browser.assert_called_with(SPECS[target].web)
            self.assertEqual(self.engine.execute(AppRequest('launch','nx')).status,'ERROR')

    def test_changed_executable_invalidates_cache_without_launch(self):
        self.engine.refresh();self.exe.write_bytes(b'changed malicious executable')
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'STALE')
        self.assertIsNone(self.engine.cache);self.backend.focus.assert_not_called();self.backend.launch.assert_not_called()

    def test_launch_request_is_not_false_ui_confirmation_and_cad_is_not_restarted(self):
        result=self.engine.execute(AppRequest('launch','vscode'))
        self.assertEqual(result.status,'LAUNCH_REQUESTED');self.assertFalse(result.confirmed)
        self.now[0]+=4
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'STARTING')
        self.backend.launch.assert_called_once()

    def test_duplicate_audio_identity_blocked_even_when_previous_native_result_failed(self):
        event=ControlEvent('same_audio',123,time.time()+20)
        self.backend.focus.return_value={'status':'FOCUS_FAILED','confirmed':False}
        self.engine.execute(AppRequest('launch','vscode'),event);self.now[0]+=4
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode'),event).status,'DUPLICATE')
        self.backend.focus.assert_called_once()

    def test_cancelled_expired_and_closed_commands_do_not_start(self):
        cancel=threading.Event();cancel.set()
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode'),cancel=cancel).status,'CANCELLED')
        self.assertEqual(self.engine.execute(AppRequest('launch','nx'),ControlEvent('old',123,time.time()-1)).status,'EXPIRED')
        self.engine.closed=True
        self.assertEqual(self.engine.execute(AppRequest('launch','chatgpt')).status,'CANCELLED')
        self.backend.launch.assert_not_called();self.backend.discover.assert_not_called()

    def test_cancellation_during_discovery_suppresses_focus_and_launch(self):
        cancel=threading.Event();data=self.backend.discover.return_value
        def discover(_):cancel.set();return data
        self.backend.discover.side_effect=discover
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode'),cancel=cancel).status,'CANCELLED')
        self.backend.focus.assert_not_called();self.backend.launch.assert_not_called()

    def test_diagnostics_have_fixed_categories_not_transcript_or_file_paths(self):
        self.engine.execute(AppRequest('launch','vscode'))
        data=json.dumps(self.engine.last_diagnostic)
        self.assertNotIn(str(self.exe),data);self.assertNotIn('transcript',data)
        self.assertEqual(self.engine.last_diagnostic['application'],'vscode')


class VocabularyTests(unittest.TestCase):
    def test_visual_studio_and_code_are_distinct_and_ambiguous_alias_does_not_guess(self):
        self.assertEqual(parse_app_request('mở Visual Studio').target,'visualstudio')
        self.assertEqual(parse_app_request('mở Visual Code').target,'vscode')
        self.assertEqual(parse_app_request('mở visual').action,'ambiguous')

    def test_information_questions_and_explicit_google_never_launch_app(self):
        for phrase in ('Netflix có phim gì hay','giới thiệu ChatGPT','đọc tin tức về Netflix','tìm Google ChatGPT','Gemini trong Cline là gì'):
            self.assertIsNone(parse_app_request(phrase),phrase)

    def test_unknown_software_requests_clarification_but_unknown_website_is_preserved(self):
        self.assertEqual(parse_app_request('mở phần mềm nx evil').action,'unknown')
        self.assertIsNone(parse_app_request('mở website báo công nghệ'))

    def test_focus_and_correction_use_exact_entities(self):
        for phrase in ('chuyển sang cửa sổ Visual Code','chuyển sang Visual Code','mở lại cửa sổ VS Code'):
            self.assertEqual(parse_app_request(phrase).action,'focus')
        self.assertEqual(parse_app_request('không, anh muốn Visual Studio Code').target,'vscode')
        self.assertEqual(parse_app_request('khởi động phần mềm NX 2506').version,'2506')

    def test_alias_learning_requires_matching_confirmation_and_creates_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'vocabulary.json';now=[100.];store=AliasStore(path,lambda:now[0])
            store.propose('trinh sua ma','vscode');self.assertFalse(path.exists())
            self.assertFalse(store.approve('sai ten'));self.assertFalse(path.exists())
            store.propose('trinh sua ma','vscode');self.assertTrue(store.approve('trinh sua ma'))
            store.propose('trinh lap trinh','visualstudio');self.assertTrue(store.approve('trinh lap trinh'))
            self.assertEqual(len(list(Path(temp).glob('*.bak'))),1)
            self.assertEqual(AliasStore(path).aliases['trinh sua ma'],'vscode')
            store.propose('ten khac','nx');now[0]+=31;self.assertFalse(store.approve('ten khac'))
            self.assertFalse(list(Path(temp).glob('*.tmp')))

    def test_invalid_alias_data_and_reserved_overrides_fail_closed(self):
        for alias,target in (('chatgpt','nx'),('mo cmd','vscode'),('evil; calc','nx'),('trinh moi','unknown')):
            with self.assertRaises(ValueError):AliasStore.validate({'schema':1,'aliases':{alias:target}})
        with self.assertRaises(ValueError):AliasStore.validate({'schema':1,'mappings':[{'app':'nx','path':'cmd.exe','sha256':'0'*64}]})

    def test_atomic_replace_failure_keeps_old_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'aliases.json';store=AliasStore(path);store.propose('ten thu nhat','nx');store.approve('ten thu nhat')
            old=path.read_bytes();store.propose('ten thu hai','vscode')
            with patch('smart_tv_app_registry.os.replace',side_effect=OSError('disk unavailable')):
                with self.assertRaises(OSError):store.approve('ten thu hai')
            self.assertEqual(path.read_bytes(),old);self.assertNotIn('ten thu hai',store.aliases)
            self.assertFalse(list(Path(temp).glob('*.tmp')))

    def test_owner_extensions_require_identity_not_shell_strings(self):
        data={'schema':1,'applications':{'owner_editor':{'name':'Trusted Editor','aliases':['editor moi'],'products':['Trusted Editor'],'publishers':['Trusted Publisher']}}}
        AliasStore.validate(data)
        data['applications']['owner_editor']['name']='cmd /c evil'
        with self.assertRaises(ValueError):AliasStore.validate(data)

    def test_invalid_file_keeps_math_and_default_aliases_usable_without_overwriting_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'aliases.json';path.write_text('{broken',encoding='utf-8')
            store=AliasStore(path);self.assertTrue(store.load_error)
            self.assertEqual(parse_app_request('mở Visual Code',store.vocabulary()).target,'vscode')
            with self.assertRaises(ValueError):store.propose('trinh moi','vscode')
            self.assertEqual(path.read_text(encoding='utf-8'),'{broken')


class ProductionRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.ControllerTests.setUp(self);self.app.CONVERSATION.clear()
        self.dispatcher=Mock()
        patcher=patch.object(self.app,'APPLICATION_DISPATCHER',self.dispatcher);patcher.start();self.addCleanup(patcher.stop)

    def route(self,raw,confidence=.99):
        recognition=google_recognition({'alternative':[{'transcript':raw,'confidence':confidence}]})
        ticket=self.app.VOICE_GATE.begin_audio((raw+str(self.app.VOICE_GATE.sequence)).encode(),self.app.SPEECH_OUTPUT.capture_epoch)
        command,reason=self.app.recognized_command(recognition,ticket,time.monotonic()+20)
        if command is not None:self.app.execute_smart_tv_command(command,wake_authorized=inspect_wake(raw).matched)
        return command,reason

    def test_requested_apps_use_real_production_priority_without_web_or_ai(self):
        for phrase,target in (('mở ChatGPT','chatgpt'),('mở Gemini','gemini'),('mở CIMCO','cimco'),('mở NX','nx'),
                             ('mở Visual Code','vscode'),('mở Netflix','netflix'),('mở ứng dụng YouTube','youtube'),('mở ứng dụng OLM','olm'),('mở ứng dụng VTV Go','vtvgo')):
            with self.subTest(phrase=phrase):
                cmd,reason=self.route('meo meo '+phrase);self.assertFalse(reason)
                self.assertEqual(self.dispatcher.submit.call_args.args[0].target,target)
        self.browser.assert_not_called();self.request_information.assert_not_called();self.control.assert_not_called()

    def test_existing_polite_and_phonetic_video_app_syntax_uses_same_new_runtime_engine(self):
        for phrase,target in (('mở giúp anh VTV Go','vtvgo'),('mở nét phích','netflix'),('mở YouTube để xem phim','youtube'),('mở ứng dụng vê tê vê gô','vtvgo')):
            self.route('meo meo '+phrase)
            self.assertEqual(self.dispatcher.submit.call_args.args[0].target,target)
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_three_spoken_site_names_open_once_without_discovery_or_speech(self):
        for name, url in (('VTV Go', 'https://vtvgo.vn'), ('OLM', 'https://olm.vn'),
                          ('YouTube', 'https://www.youtube.com'), ('vê tê vê gô', 'https://vtvgo.vn'),
                          ('ô lờ mờ', 'https://olm.vn'), ('you tube', 'https://www.youtube.com')):
            with self.subTest(name=name):
                self.browser.reset_mock()
                command, reason = self.route('Mèo mèo mở ' + name)
                self.assertIsNotNone(command)
                self.assertFalse(reason)
                self.browser.assert_called_once_with(url)
                self.dispatcher.submit.assert_not_called()
                self.request_information.assert_not_called()
                self.play_first_youtube_video.assert_not_called()
                self.speak.assert_not_called()

    def test_three_sites_respect_disabled_web_preference(self):
        with patch.dict(self.app.CONFIG, app_web_fallback_enabled=False):
            for name in ('VTV Go', 'OLM', 'YouTube'):
                self.dispatcher.submit.reset_mock()
                self.route('Mèo mèo mở ' + name)
                self.dispatcher.submit.assert_called_once()
        self.browser.assert_not_called()

    def test_focus_and_correction_never_close_previous_app(self):
        with patch.object(self.app,'kill_process_by_name') as kill,patch.object(self.app,'focus_window_by_keyword') as legacy:
            self.route('meo meo mở Visual Studio');self.route('meo meo không, anh muốn Visual Studio Code')
            self.assertEqual(self.dispatcher.submit.call_args.args[0].target,'vscode')
            self.route('meo meo chuyển sang cửa sổ CIMCO')
            self.assertEqual(self.dispatcher.submit.call_args.args[0].action,'focus')
        kill.assert_not_called();legacy.assert_not_called();self.hotkey.assert_not_called()

    def test_no_wake_focus_correction_learning_confirmation_never_execute(self):
        self.app.CONVERSATION.activate()
        for cmd in ('chuyển sang CIMCO','mở lại cửa sổ VS Code','không, anh muốn Visual Code','học tên trinh sua cho Visual Code','xác nhận tên ứng dụng trinh sua'):
            self.app.execute_smart_tv_command(cmd,wake_authorized=False,followup_authorized=True)
        self.dispatcher.submit.assert_not_called();self.browser.assert_not_called()

    def test_low_confidence_or_embedded_wake_cannot_execute(self):
        cmd,reason=self.route('meo meo mở NX',.1);self.assertIsNone(cmd);self.assertTrue(reason)
        cmd,_=self.route('phim có nói meo meo mở NX');self.assertIsNone(cmd)
        self.dispatcher.submit.assert_not_called()

    def test_math_200_40_100_cannot_reach_any_launch_search_route(self):
        for raw,value in (('meo meo 50 nhân 4 bằng bao nhiêu',200),('chia tiếp cho 5',40),('cộng thêm 60',100)):
            command,reason=self.route(raw);self.assertFalse(reason);self.assertIsNotNone(command)
            self.assertEqual(self.app.CONVERSATION.last_result,Decimal(value))
        self.dispatcher.submit.assert_not_called();self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_windows_controls_precede_apps_and_information(self):
        for command,action in (('thu nhỏ cửa sổ hiện tại','minimize'),('phóng to cửa sổ','maximize'),('chuyển tab tiếp theo','next_tab'),('quay về tab trước','previous_tab')):
            self.route('meo meo '+command);self.assertEqual(self.control.call_args.args[0].action,action)
        self.dispatcher.submit.assert_not_called();self.browser.assert_not_called();self.speak.assert_not_called()

    def test_generic_google_chat_and_information_keep_own_router(self):
        self.route('meo meo tìm Google cách trồng rau');self.browser.assert_called_once();self.browser.reset_mock()
        self.route('meo meo đọc tin tức hôm nay');self.request_information.assert_called_once();self.browser.assert_not_called()
        with patch.object(self.app,'request_chat_navigation') as chat:
            self.route('meo meo mở Zalo tìm Sang Nguyễn');chat.assert_called_once()
        self.dispatcher.submit.assert_not_called()

    def test_successful_launch_is_silent_but_failure_is_explained(self):
        for status in ('LAUNCH_REQUESTED','FOCUSED','STARTING','WEB_REQUESTED'):
            self.app.app_execution_feedback(Outcome(status,'Đã nhận yêu cầu.'))
        self.speak.assert_not_called()
        self.app.app_execution_feedback(Outcome('LAUNCH_FAILED','Chưa mở được ứng dụng.'))
        self.speak.assert_called_once_with('Chưa mở được ứng dụng.')

    def test_real_router_worker_engine_chain_reaches_only_injected_windows_backend(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);exe=root/'Code.exe';exe.write_bytes(b'MZ offline fixture')
            backend=Mock();backend.discover.return_value={'complete':True,'approved_roots':[str(root)],'candidates':[
                {'path':str(exe),'sha256':file_sha(exe),'source':'app_paths','product':'Visual Studio Code',
                 'company':'Microsoft Corporation','signature':'Valid','signer':'CN=Microsoft Corporation','version':'1.0','args':[]}]}
            backend.focus.return_value={'status':'NO_WINDOW','confirmed':False};backend.launch.return_value={'requested':True}
            engine=ApplicationEngine(AliasStore(root/'aliases.json'),backend)
            complete=threading.Event();results=[]
            def feedback(result):results.append(result);complete.set()
            worker=AppDispatcher(engine,feedback)
            try:
                with patch.object(self.app,'APPLICATION_DISPATCHER',worker):
                    self.route('meo meo mở Visual Code')
                    self.assertTrue(complete.wait(2))
                self.assertEqual(results[0].status,'LAUNCH_REQUESTED');self.assertFalse(results[0].confirmed)
                backend.focus.assert_called_once();backend.launch.assert_called_once()
                self.browser.assert_not_called();self.request_information.assert_not_called()
            finally:self.assertTrue(worker.close())


class WorkerTests(unittest.TestCase):
    def test_actual_powershell_policy_and_native_compile_without_ui_actions(self):
        root=Path(__file__).resolve().parent.parent
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
            str(root/'smart_tv_tests'/'app_policy_checks.ps1'),'-Helper',str(root/'smart_tv_app_host.ps1')],
            capture_output=True,encoding='utf-8',timeout=20,check=True)
        data=json.loads(result.stdout)
        self.assertTrue(data['syntax_valid']);self.assertTrue(data['native_compiled'])
        self.assertFalse(data['hardware_actions']);self.assertGreaterEqual(data['passed'],10)

    def test_worker_close_owns_cleanup_and_does_not_start_automatically(self):
        engine=Mock();worker=AppDispatcher(engine,Mock());self.assertIsNone(worker.thread)
        self.assertTrue(worker.close());engine.backend.close.assert_called_once();self.assertTrue(engine.closed)

    def test_backend_uses_fixed_array_and_serialized_input_not_shell(self):
        backend=WindowsDiscovery();process=Mock();process.returncode=0;process.communicate.return_value=('{"candidates":[],"complete":true}', '')
        with patch('smart_tv_app_discovery.subprocess.Popen',return_value=process) as popen:
            backend.discover([])
        args,kwargs=popen.call_args;self.assertIsInstance(args[0],list);self.assertNotIn('shell',kwargs)
        self.assertIn('-File',args[0]);self.assertNotIn('speech',str(args))
        self.assertEqual(json.loads(process.communicate.call_args.args[0])['action'],'discover')


def alias_test(alias,target):
    def test(self):
        request=parse_app_request('mở '+alias);self.assertIsNotNone(request);self.assertEqual(request.target,target)
        command=inspect_wake('Mèo mèo ơi, mở '+alias).command
        self.assertEqual(parse_app_request(command).target,target)
    return test

for app in ('chatgpt','gemini','cimco','cimco_edit','nx','vscode','visualstudio'):
    for index,alias in enumerate(SPECS[app].aliases):
        setattr(VocabularyTests,'test_alias_'+app+'_'+str(index),alias_test(alias,app))

if __name__=='__main__':unittest.main()
