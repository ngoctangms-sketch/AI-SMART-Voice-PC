"""AI PC rename/portable launcher regression; never start the real assistant."""
from contextlib import ExitStack,redirect_stdout
import hashlib,importlib.util,io,json,os
from pathlib import Path
import shutil,tempfile,unittest
from unittest.mock import Mock,patch
import run_ai_pc as launcher
from ai_pc_product import PRODUCT_NAME,VERSION,MUTEX_NAME
from ai_pc_integrity import expected_source_hashes,verify_runtime,IntegrityError,RUNTIME_FILES
import test_smart_tv_controller as fixtures

ROOT=Path(__file__).resolve().parent.parent


class IntegrityAndRenameTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='ai_pc_test_');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'AI PC renamed';self.root.mkdir()
        self.hashes={}
        for name in RUNTIME_FILES:
            shutil.copy2(ROOT/name,self.root/name)
            self.hashes[name]=hashlib.sha256((self.root/name).read_bytes()).hexdigest()
        self.data={'schema':1,'product':PRODUCT_NAME,'version':VERSION,'runtime_sha256':self.hashes,
                   'baseline':'Z:/backup/no_longer_available','backup':'Z:/backup/not_required'}
        self.save()

    def save(self):
        (self.root/'AI_PC_SOURCE_MANIFEST.json').write_text(json.dumps(self.data),encoding='utf-8')

    def test_local_hashes_work_after_folder_rename_without_old_backups(self):
        self.assertEqual(verify_runtime(self.root),self.hashes)

    def test_legacy_loader_integrity_is_also_portable(self):
        spec=importlib.util.spec_from_file_location('renamed_legacy_loader',self.root/'ai_pc_loader.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.assertEqual(module.expected_source_hashes(),self.hashes)

    def test_changed_source_is_rejected(self):
        (self.root/'smart_tv_math.py').write_text('changed',encoding='utf-8')
        with self.assertRaises(IntegrityError):verify_runtime(self.root)

    def test_missing_source_is_rejected(self):
        (self.root/'smart_tv_kids.py').unlink()
        with self.assertRaises(IntegrityError):verify_runtime(self.root)

    def test_cannot_remove_required_file_from_manifest(self):
        self.hashes.pop('smart_tv_parent.py');self.save()
        with self.assertRaises(IntegrityError):verify_runtime(self.root)

    def test_manifest_path_traversal_rejected(self):
        self.hashes['../outside.py']='0'*64;self.save()
        with self.assertRaises(IntegrityError):verify_runtime(self.root)

    def test_invalid_json_and_wrong_version_rejected(self):
        (self.root/'AI_PC_SOURCE_MANIFEST.json').write_text('not json')
        with self.assertRaises(IntegrityError):verify_runtime(self.root)
        self.data['version']='OLD';self.save()
        with self.assertRaises(IntegrityError):verify_runtime(self.root)

    def test_personal_configuration_changes_do_not_require_source_hash_changes(self):
        (self.root/'smart_voice_tv_config.json').write_text('{"location":"Thai Nguyen"}')
        self.assertEqual(verify_runtime(self.root),self.hashes)

    def test_shared_single_instance_key_is_unchanged(self):
        self.assertEqual(MUTEX_NAME,'Global\\MeoMeo_VoiceAI_SingleInstance_Mutex')

    def test_bad_user_config_is_reported_without_overwriting(self):
        path=self.root/'smart_voice_tv_config.json';path.write_text('private invalid JSON')
        with patch.object(launcher,'ROOT',self.root):self.assertEqual(launcher.configuration_error(),'CONFIGURATION')
        self.assertEqual(path.read_text(),'private invalid JSON')

    def test_bad_user_memory_is_preserved_and_blocks_start(self):
        path=self.root/'meomeo_memory.json';path.write_text('{"aliases":[]}')
        with patch.object(launcher,'ROOT',self.root):self.assertEqual(launcher.configuration_error(),'MEMORY_JSON')
        self.assertEqual(path.read_text(),'{"aliases":[]}')


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.out=io.StringIO();self.guards=ExitStack();self.addCleanup(self.guards.close)
        self.guards.enter_context(redirect_stdout(self.out))
        self.guards.enter_context(patch.object(launcher,'verify_runtime',return_value={'a.py':'0'*64}))
        self.guards.enter_context(patch.object(launcher,'missing_dependencies',return_value=[]))
        self.guards.enter_context(patch.object(launcher,'configuration_error',return_value=None))
        self.busy=self.guards.enter_context(patch.object(launcher,'another_assistant_running',return_value=False))
        self.load=self.guards.enter_context(patch.object(launcher,'load_application'))
        self.gate=self.guards.enter_context(patch('smart_tv_parent.ParentGate'))
        self.gate.return_value.configured=True
        self.setup=self.guards.enter_context(patch('smart_tv_parent.setup_console'))
        self.guards.enter_context(patch.object(launcher.ctypes.windll.kernel32,'SetConsoleTitleW'))
        self.restart=self.guards.enter_context(patch.object(launcher,'restart_after_cleanup'))
        self.app=self.load.return_value;self.app.main.return_value=0;self.app._restart_requested=False

    def test_check_never_loads_mic_or_changes_pin(self):
        self.assertEqual(launcher.main(['--check']),0)
        data=json.loads(self.out.getvalue());self.assertEqual(data['product'],'AI PC')
        self.assertFalse(data['assistant_started']);self.assertEqual(data['microphone'],'NOT_VERIFIED')
        self.load.assert_not_called();self.setup.assert_not_called();self.busy.assert_not_called()

    def test_missing_dependency_is_reported_without_installing_or_loading(self):
        with patch.object(launcher,'missing_dependencies',return_value=['sounddevice']):
            self.assertEqual(launcher.main([]),4)
        self.load.assert_not_called();self.setup.assert_not_called()

    def test_bad_source_does_not_load_any_application(self):
        with patch.object(launcher,'verify_runtime',side_effect=IntegrityError('fixed test')):
            self.assertEqual(launcher.main([]),3)
        self.load.assert_not_called();self.setup.assert_not_called()

    def test_bad_configuration_prevents_start_without_reset(self):
        with patch.object(launcher,'configuration_error',return_value='MEMORY_JSON'):
            self.assertEqual(launcher.main([]),5)
        self.load.assert_not_called();self.setup.assert_not_called()

    def test_old_instance_prevents_start_before_pin_prompt(self):
        self.busy.return_value=True
        self.assertEqual(launcher.main([]),2)
        self.load.assert_not_called();self.setup.assert_not_called()

    def test_mutex_permission_error_does_not_start_second_instance(self):
        self.busy.side_effect=OSError('fixed test')
        self.assertEqual(launcher.main([]),2);self.load.assert_not_called()

    def test_parent_setup_failure_does_not_start_or_reset_pin(self):
        self.gate.return_value.configured=False;self.setup.side_effect=RuntimeError('no interactive console')
        self.assertEqual(launcher.main([]),1);self.load.assert_not_called()

    def test_start_uses_canonical_launcher_without_changing_cwd(self):
        before=Path.cwd();self.assertEqual(launcher.main([]),0)
        self.app.main.assert_called_once();self.assertEqual(Path.cwd(),before)
        self.restart.assert_not_called()

    def test_runtime_start_failure_propagates_exit_code(self):
        self.app.main.return_value=1;self.app._restart_requested=True
        self.assertEqual(launcher.main([]),1);self.restart.assert_not_called()

    def test_restart_occurs_only_after_runtime_returns_from_cleanup(self):
        calls=[];self.app._restart_requested=True
        self.app.main.side_effect=lambda:(calls.append('runtime_cleaned') or 0)
        self.restart.side_effect=lambda:calls.append('restart')
        self.assertEqual(launcher.main([]),0);self.assertEqual(calls,['runtime_cleaned','restart'])

    def test_runtime_error_is_nonzero_and_private_exception_not_printed(self):
        self.app.main.side_effect=OSError('private error content')
        self.assertEqual(launcher.main([]),1)
        self.assertNotIn('private error content',self.out.getvalue())

    def test_configuration_changed_after_preflight_still_fails_cleanly(self):
        from smart_tv_info import InfoError
        self.load.side_effect=InfoError('private configuration changed')
        self.assertEqual(launcher.main([]),1)
        self.assertNotIn('private configuration changed',self.out.getvalue())

    def test_status_does_not_claim_busy_g44_is_ai_pc(self):
        with patch('smart_tv_diagnostics.read_status',return_value={'runtime':'STOPPED','version':VERSION}),patch.object(launcher,'another_assistant_running',return_value=True):
            data=launcher.status_snapshot()
        self.assertEqual(data['runtime'],'STOPPED');self.assertTrue(data['shared_assistant_mutex_present'])
        self.assertEqual(data['product'],'AI PC')

    def test_restart_uses_argument_list_and_current_interpreter(self):
        # Unpatch the launcher stub; only os.execv itself is mocked.
        from run_ai_pc import ROOT as root
        # Function source is exercised by re-importing an independent launcher.
        spec=importlib.util.spec_from_file_location('ai_pc_restart_test',ROOT/'run_ai_pc.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with patch.object(module.os,'execv') as execute:
            module.restart_after_cleanup()
        execute.assert_called_once_with(module.sys.executable,[module.sys.executable,'-B','-u','-X','utf8',str(root/'run_ai_pc.py')])


class ProductionCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp=fixtures.ControllerTests.setUp

    def test_new_identity_retains_meomeo_wake_word(self):
        self.assertEqual(self.app.RUNNING_VERSION,VERSION)
        self.assertEqual(self.app.DIAGNOSTICS.snapshot()['product'],'AI PC')
        self.assertEqual(self.app.extract_command('meo meo đọc bảng nhân 2'),'đọc bảng nhân 2')

    def test_restart_intent_only_requests_cleanup_no_process_or_shell(self):
        with patch.object(self.app.subprocess,'Popen') as popen,patch.object(self.app.os,'_exit') as forced:
            self.app._restart_requested=False
            self.assertFalse(self.app.execute_smart_tv_command('khởi động lại trợ lý'))
            self.assertTrue(self.app._restart_requested);self.app._restart_requested=False
        popen.assert_not_called();forced.assert_not_called()

    def test_old_loader_still_preserves_config_and_new_canonical_path(self):
        with patch('threading.Thread.start') as threads:
            app=launcher.load_application()
        self.assertEqual(Path(app.__file__),ROOT/'run_ai_pc.py')
        self.assertEqual(Path(app.MEMORY_FILE),ROOT/'meomeo_memory.json')
        self.assertEqual(app.BASE_DIR,ROOT);threads.assert_not_called()

    def test_canonical_production_diagnostic_preserves_tables_math_and_google(self):
        from smart_tv_routing_diagnostic import diagnostic_suite
        data=diagnostic_suite(ROOT/'run_ai_pc.py')
        self.assertEqual(data['product'],'AI PC');self.assertEqual(data['version'],VERSION)
        records=[record for case in data['cases'] for record in case['records']]
        self.assertEqual(len(records),13)
        self.assertEqual([r['CALCULATOR_RESULT'] for r in records if r['ROUTER_SELECTED']=='MATH'],['200','40','100'])
        self.assertEqual(sum(r['WEB_SEARCH_CALLED'] for r in records),1)
        for r in records:
            self.assertEqual(r['RUNNING_VERSION'],VERSION)
            self.assertEqual(Path(r['ACTIVE_LAUNCHER']),ROOT/'run_ai_pc.py')
            if r['ROUTER_SELECTED'] in ('KIDS_LEARNING','MATH'):
                self.assertTrue(r['TTS_RESPONSE_QUEUED']);self.assertFalse(r['WEB_SEARCH_CALLED'])


if __name__=='__main__':unittest.main()
