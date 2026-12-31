"""Desktop/settings regressions. No physical audio, GUI windows, or network."""
from contextlib import ExitStack,redirect_stdout
import io,json,queue,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import ai_pc_settings as settings
import ai_pc_health as health
from ai_pc_session import DesktopCommands,DesktopSession
import run_ai_pc as launcher
import test_smart_tv_controller as fixtures


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.path=self.root/'smart_voice_tv_config.json'
        self.path.write_text(json.dumps({'private_unknown':{'keep':'opaque'},'paid_search_enabled':False}),encoding='utf-8')
        self.location={'name':'Thái Nguyên','latitude':21.5942,'longitude':105.8482}
        self.hash=settings.fingerprint(self.path)

    def save(self,**changes):
        return settings.save_settings(self.root,self.hash,microphone=changes.get('microphone'),location=changes.get('location',self.location))

    def test_save_preserves_unknown_config_and_exact_backup(self):
        before=self.path.read_bytes();digest,backup=self.save()
        self.assertEqual(before,backup.read_bytes())
        value=json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(value['private_unknown'],{'keep':'opaque'})
        self.assertFalse(value['paid_search_enabled']);self.assertEqual(value['weather_location'],self.location)
        self.assertEqual(digest,settings.fingerprint(self.path))

    def test_conflicting_update_is_never_overwritten(self):
        self.path.write_text('{"newer":true}')
        with self.assertRaises(ValueError):self.save()
        self.assertEqual(self.path.read_text(),'{"newer":true}')
        self.assertEqual(list(self.root.glob('*.bak')),[])

    def test_invalid_location_preserves_file(self):
        for value in (float('nan'),float('inf'),91,-91,True,'21'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.save(location=dict(self.location,latitude=value))
        self.assertEqual(settings.fingerprint(self.path),self.hash)

    def test_blank_control_or_oversized_place_rejected(self):
        for name in ('','   ','X\nY','a'*121):
            with self.subTest(name=name),self.assertRaises(ValueError):self.save(location=dict(self.location,name=name))

    def test_invalid_microphone_rejected(self):
        for value in ('1',1,{}, {'name':'x'},{'name':'x','hostapi':'a','index':2},{'name':'\0','hostapi':'b'}):
            with self.subTest(value=value),self.assertRaises(ValueError):self.save(microphone=value)

    def test_replace_failure_keeps_original_and_cleans_temp(self):
        with patch.object(settings.os,'replace',side_effect=OSError),self.assertRaises(OSError):self.save()
        self.assertEqual(settings.fingerprint(self.path),self.hash)
        self.assertEqual(list(self.root.glob('*.tmp')),[])
        self.assertEqual(len(list(self.root.glob('*.bak'))),1)

    def test_invalid_existing_json_is_preserved(self):
        self.path.write_text('private invalid text');self.hash=settings.fingerprint(self.path)
        with self.assertRaises(ValueError):self.save()
        self.assertEqual(self.path.read_text(),'private invalid text')

    def test_device_resolved_by_name_and_host_not_stale_index(self):
        sd=Mock();sd.query_hostapis.return_value=[{'name':'WASAPI'},{'name':'MME'}]
        sd.query_devices.return_value=[{'name':'Mic','hostapi':1,'max_input_channels':1},
                                      {'name':'Mic','hostapi':0,'max_input_channels':1}]
        self.assertEqual(settings.selected_microphone(sd,{'name':'Mic','hostapi':'WASAPI'}),1)
        sd.query_devices.return_value.reverse()
        self.assertEqual(settings.selected_microphone(sd,{'name':'Mic','hostapi':'WASAPI'}),0)

    def test_missing_or_duplicate_device_fails_closed(self):
        sd=Mock();sd.query_hostapis.return_value=[{'name':'WASAPI'}]
        sd.query_devices.return_value=[]
        device={'name':'Mic','hostapi':'WASAPI'}
        with self.assertRaises(OSError):settings.selected_microphone(sd,device)
        sd.query_devices.return_value=[dict(device,hostapi=0,max_input_channels=1)]*2
        with self.assertRaises(OSError):settings.selected_microphone(sd,device)

    def test_automatic_choice_does_not_enumerate_again(self):
        sd=Mock();self.assertIsNone(settings.selected_microphone(sd,None));sd.query_devices.assert_not_called()


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        (self.root/'smart_voice_tv_config.json').write_text('{"secret":"never-export"}')
        self.guards=ExitStack();self.addCleanup(self.guards.close)
        self.guards.enter_context(patch('ai_pc_integrity.verify_runtime',return_value={'a.py':'0'*64}))
        self.state=self.guards.enter_context(patch('smart_tv_diagnostics.read_status',return_value={'runtime':'STOPPED','stt':'secret injected','path':'private','raw_text':'secret speech'}))
        self.devices=self.guards.enter_context(patch('sounddevice.query_devices',return_value=[{'name':'private mic name','max_input_channels':1,'max_output_channels':0}]))

    def test_report_allowlist_never_copies_secrets_or_transcripts(self):
        data=health.collect(self.root,mutex_check=lambda:True);serialized=json.dumps(data)
        for bad in ('never-export','private','secret','speech'):
            # dependency speech_recognition is an explicit public package name.
            self.assertNotIn(bad,serialized.replace('speech_recognition',''))
        self.assertEqual(data['runtime']['stt'],'NOT_VERIFIED')
        self.assertEqual(data['microphone'],'NOT_VERIFIED');self.assertFalse(data['audio_recorded'])

    def test_errors_are_reported_without_raw_exception_details(self):
        from ai_pc_integrity import IntegrityError
        self.devices.side_effect=RuntimeError('sensitive path')
        with patch('ai_pc_integrity.verify_runtime',side_effect=IntegrityError('private source')):
            data=health.collect(self.root,mutex_check=Mock(side_effect=OSError('private mutex')))
        self.assertEqual(data['source_integrity'],'ERROR');self.assertEqual(data['device_inventory']['status'],'ERROR')
        self.assertNotIn('private',json.dumps(data));self.assertNotIn('sensitive',json.dumps(data))

    def test_export_creates_two_distinct_complete_local_reports(self):
        first,data=health.export(self.root);second,_=health.export(self.root)
        self.assertNotEqual(first,second);self.assertEqual(json.loads(first.read_text(encoding='utf-8')),data)
        self.assertEqual(first.parent,self.root/'diagnostics');self.assertFalse(data['network_requests_made'])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.control=DesktopCommands();self.app=Mock();self.app._runtime_stop=threading.Event()
        self.app.KIDS.active=True;self.stt=Mock();self.capture=Mock();self.capture.poll.side_effect=[object(),None]

    def test_pause_drops_pending_recognition_and_keeps_child_lock(self):
        self.control.send('pause');self.assertTrue(self.control.drain(self.app,self.stt,self.capture))
        self.assertTrue(self.control.paused.is_set());self.stt.cancel.assert_called_once()
        self.app.invalidate_pending_answer.assert_called_once();self.app.CONVERSATION.clear.assert_called_once()
        self.app.KIDS.pause.assert_called_once();self.app.KIDS.exit.assert_not_called()

    def test_resume_also_invalidates_pre_pause_audio(self):
        self.control.paused.set();self.control.send('resume');self.control.drain(self.app,self.stt,self.capture)
        self.assertFalse(self.control.paused.is_set());self.stt.cancel.assert_called_once()

    def test_stop_signals_owned_runtime_without_process_kill(self):
        self.control.send('stop');self.control.drain(self.app,self.stt,self.capture)
        self.assertTrue(self.app._runtime_stop.is_set())

    def test_stop_reading_does_not_pause_microphone(self):
        self.control.send('stop_reading');self.control.drain(self.app,self.stt,self.capture)
        self.assertFalse(self.control.paused.is_set());self.assertFalse(self.app._runtime_stop.is_set())

    def test_unknown_text_never_executes(self):
        with self.assertRaises(ValueError):self.control.send('shutdown.exe /s')
        self.assertFalse(self.control.drain(self.app,None,None));self.app.invalidate_pending_answer.assert_not_called()

    def test_command_queue_is_bounded(self):
        for _ in range(16):self.assertTrue(self.control.send('pause'))
        self.assertFalse(self.control.send('resume'))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.launcher=Mock();self.launcher.another_assistant_running.return_value=False
        self.launcher.configuration_error.return_value=None;self.session=DesktopSession(self.launcher)

    def test_existing_assistant_never_loads_another_application(self):
        self.launcher.another_assistant_running.return_value=True
        ok,message=self.session.start();self.assertFalse(ok);self.launcher.load_application.assert_not_called()

    def test_live_thread_loading_app_reports_starting(self):
        self.assertEqual(self.session.snapshot()['state'],'STOPPED')
        self.session.thread=Mock()
        self.session.thread.is_alive.return_value=True
        self.assertEqual(self.session.snapshot()['state'],'STARTING')

    def test_mutex_error_fails_closed(self):
        self.launcher.another_assistant_running.side_effect=OSError
        with self.assertRaises(OSError):self.session.start()
        self.launcher.load_application.assert_not_called()

    def test_stopped_panel_controls_do_nothing_to_existing_process(self):
        for action in DesktopCommands.ACTIONS:self.assertFalse(self.session.command(action))
        self.launcher.load_application.assert_not_called()

    def test_missing_parent_setup_does_not_auto_bypass_pin(self):
        with patch('smart_tv_parent.ParentGate') as gate:
            gate.return_value.configured=False
            self.assertFalse(self.session.start()[0]);gate.return_value.setup.assert_not_called()

    def test_own_worker_cleanup_and_error_reporting(self):
        self.launcher.load_application.return_value.main.side_effect=RuntimeError('private')
        with patch('smart_tv_parent.ParentGate') as gate:
            gate.return_value.configured=True;self.assertTrue(self.session.start()[0])
            self.session.thread.join(2)
        self.assertFalse(self.session.running)
        kind,message=self.session.events.get_nowait();self.assertEqual(kind,'error');self.assertNotIn('private',message)

    def test_start_failure_propagates_integrity_guard(self):
        self.launcher.verify_runtime.side_effect=RuntimeError
        with patch('smart_tv_parent.ParentGate') as gate:
            gate.return_value.configured=True
            with self.assertRaises(RuntimeError):self.session.start()
        self.launcher.load_application.assert_not_called()


class ProductionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ControllerTests.setUpClass();cls.app=fixtures.ControllerTests.app

    def test_saved_microphone_selected_before_legacy_auto_detection(self):
        with patch.dict(self.app.CONFIG,{'microphone_device':{'name':'Exact','hostapi':'A'}}),patch('ai_pc_settings.selected_microphone',return_value=7),patch.object(self.app.sd,'query_devices') as query:
            self.assertEqual(self.app.configured_microphone(),7);query.assert_not_called()

    def test_paused_capture_exits_stream_without_recognizing_audio(self):
        self.app.DESKTOP_COMMANDS.paused.set();self.addCleanup(self.app.DESKTOP_COMMANDS.paused.clear)
        with patch.object(self.app.sd,'RawInputStream') as stream:
            self.assertIsNone(self.app.listen_dynamically(0))
            stream.return_value.__exit__.assert_called_once()

    def test_desktop_mode_opens_panel_without_loading_or_starting_voice(self):
        with patch.object(launcher,'verify_runtime'),patch.object(launcher,'missing_dependencies',return_value=[]),patch.object(launcher,'configuration_error',return_value=None),patch('ai_pc_desktop.main',return_value=0) as panel,patch.object(launcher,'load_application') as app:
            self.assertEqual(launcher.main(['--desktop']),0);panel.assert_called_once();app.assert_not_called()

    def test_export_cli_does_not_start_assistant(self):
        with patch.object(launcher,'verify_runtime'),patch.object(launcher,'missing_dependencies',return_value=[]),patch.object(launcher,'configuration_error',return_value=None),patch('ai_pc_health.export',return_value=(Path('report.json'),{})) as export,patch.object(launcher,'load_application') as app,redirect_stdout(io.StringIO()):
            self.assertEqual(launcher.main(['--diagnostic-export']),0);export.assert_called_once();app.assert_not_called()

    def test_ui_edit_guard_blocks_audio_when_another_assistant_runs(self):
        from ai_pc_desktop import DesktopPanel
        panel=DesktopPanel.__new__(DesktopPanel);panel.notice=Mock();panel.locked=Mock(return_value=False)
        panel.session=Mock(running=False);panel.launcher=Mock();panel.launcher.another_assistant_running.return_value=True
        self.assertFalse(panel.editable(audio=True))

    def test_ui_settings_guard_preserves_kids_lock(self):
        from ai_pc_desktop import DesktopPanel
        panel=DesktopPanel.__new__(DesktopPanel);panel.notice=Mock();panel.locked=Mock(return_value=True)
        self.assertFalse(panel.editable())


if __name__=='__main__':unittest.main()
