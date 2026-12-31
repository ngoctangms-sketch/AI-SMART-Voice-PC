"""Hardware-free recovery, Startup, desktop command and privacy regressions."""
from contextlib import ExitStack
import hashlib,json,queue,tempfile,threading,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from ai_pc_devices import ResilientCapture,MissingMicrophone,refresh_devices
from ai_pc_session import DesktopCommands,DesktopSession
from ai_pc_presence import PresenceFilter,PresenceMonitor
import ai_pc_startup as startup
import run_ai_pc

class RecoveryTests(unittest.TestCase):
    def run_worker(self,failures):
        states=[];delays=[];count=[0]
        def recover():
            count[0]+=1
            if count[0]<=failures:raise MissingMicrophone()
        def listen(stop):worker.update_level(100);stop.set();return 'discard-after-stop'
        worker=ResilientCapture(listen,recover,on_state=states.append)
        worker._wait=delays.append;worker._run()
        return worker,states,delays,count[0]

    def test_no_device_keeps_retrying_and_recovers_after_more_than_three_attempts(self):
        worker,states,delays,count=self.run_worker(7)
        self.assertEqual(count,8);self.assertIn('WAITING_DEVICE',states);self.assertIn('READY',states)
        self.assertEqual(delays,[.5,1,2,5,10,10,10]);self.assertIsNone(worker.poll())

    def test_disconnect_closes_old_listener_then_reopens_serially(self):
        calls=[];count=[0];worker=None
        def listen(stop):
            count[0]+=1;calls.append('listen')
            if count[0]==1:raise OSError('lost')
            stop.set();return None
        worker=ResilientCapture(listen,lambda:calls.append('configure'));worker._wait=lambda seconds:None
        worker._run();self.assertEqual(calls,['configure','listen','configure','listen'])

    def test_pause_never_opens_device_and_close_interrupts_wait(self):
        recover=Mock();worker=ResilientCapture(Mock(),recover,paused=lambda:True)
        worker.start();time.sleep(.03);self.assertTrue(worker.close());recover.assert_not_called()

    def test_stop_interrupts_device_wait_without_ten_second_join(self):
        worker=ResilientCapture(Mock(),Mock(side_effect=MissingMicrophone))
        worker.start();time.sleep(.03);started=time.monotonic()
        self.assertTrue(worker.close());self.assertLess(time.monotonic()-started,1)

    def test_manual_retry_interrupts_backoff(self):
        worker=ResilientCapture(Mock(),Mock());worker.retry.set()
        start=time.monotonic();worker._wait(10);self.assertLess(time.monotonic()-start,.2)

    def test_disconnect_clears_pre_disconnect_audio(self):
        worker=ResilientCapture(Mock(),Mock());worker.results.put('stale')
        worker.discard();self.assertIsNone(worker.poll())

    def test_level_expires_and_is_zero_when_paused(self):
        clock=[1.];worker=ResilientCapture(Mock(),Mock(),clock=lambda:clock[0])
        worker.update_level(500);self.assertEqual(worker.snapshot()['rms'],500)
        clock[0]=3;self.assertEqual(worker.snapshot()['rms'],0)
        worker.update_level(500);worker.set_state('PAUSED');self.assertEqual(worker.snapshot()['rms'],0)

    def test_error_details_are_not_exposed(self):
        worker=ResilientCapture(Mock(),Mock(side_effect=OSError('private driver response')))
        worker._wait=lambda delay:worker.stop.set();worker._run()
        self.assertEqual(worker.last_error,'OPEN_ERROR');self.assertNotIn('private',json.dumps(worker.snapshot()))

    def test_refresh_uses_only_current_process_backend_and_version_guard(self):
        sd=Mock();sd.__version__='0.5.6';sd._initialized=1;refresh_devices(sd)
        sd._terminate.assert_called_once();sd._initialize.assert_called_once()
        sd.__version__='unknown';sd.reset_mock()
        with self.assertRaises(OSError):refresh_devices(sd)
        sd._terminate.assert_not_called()

    def test_failed_initialization_can_retry_without_unbalanced_terminate(self):
        sd=Mock();sd.__version__='0.5.6';sd._initialized=0;refresh_devices(sd)
        sd._terminate.assert_not_called();sd._initialize.assert_called_once()

    def test_device_configuration_alone_does_not_claim_input_ready(self):
        states=[]
        worker=ResilientCapture(lambda stop:stop.set(),Mock(),on_state=states.append)
        worker._run();self.assertNotIn('READY',states)

class TextAndMeetingTests(unittest.TestCase):
    def setUp(self):
        self.commands=DesktopCommands();self.app=Mock();self.app._runtime_stop=threading.Event()
        self.app.KIDS.active=False;self.capture=Mock();self.capture.poll.return_value=None

    def drain(self):self.commands.drain(self.app,Mock(),self.capture)

    def test_text_entry_is_explicit_bounded_and_expires(self):
        for i in range(4):self.assertTrue(self.commands.send_text('text '+str(i),clock=lambda:1))
        self.assertFalse(self.commands.send_text('overflow',clock=lambda:1))
        self.assertIsNone(self.commands.poll_text(clock=lambda:12))

    def test_duplicate_enter_does_not_execute_twice(self):
        self.assertTrue(self.commands.send_text('mở YouTube',clock=lambda:1))
        self.assertFalse(self.commands.send_text('mở YouTube',clock=lambda:1.1))
        self.assertEqual(self.commands.poll_text(clock=lambda:1.2),'mở YouTube')
        self.assertIsNone(self.commands.poll_text())

    def test_invalid_or_oversized_commands_are_rejected(self):
        for value in (None,'',' ','a'*2001,'abc\0def'):
            self.assertFalse(self.commands.send_text(value))

    def test_meeting_discards_pending_text_cancels_speech_and_pauses_capture(self):
        self.commands.send_text('mở YouTube');self.commands.send('meeting_on');self.drain()
        self.assertTrue(self.commands.meeting.is_set());self.assertTrue(self.commands.paused.is_set())
        self.assertIsNone(self.commands.poll_text());self.app.invalidate_pending_answer.assert_called_once()
        self.assertFalse(self.commands.send_text('50 nhân 4'))

    def test_resume_cannot_bypass_meeting_mode(self):
        self.commands.send('meeting_on');self.drain();self.commands.send('resume');self.drain()
        self.assertTrue(self.commands.paused.is_set())

    def test_end_meeting_requires_separate_explicit_resume(self):
        self.commands.send('meeting_on');self.drain();self.commands.send('meeting_off');self.drain()
        self.assertFalse(self.commands.meeting.is_set());self.assertTrue(self.commands.paused.is_set())
        self.commands.send('resume');self.drain();self.assertFalse(self.commands.paused.is_set())

    def test_retry_only_signals_owned_capture(self):
        self.commands.send('retry_mic');self.drain();self.capture.retry.set.assert_called_once()

    def test_stopped_session_does_not_accept_typed_commands(self):
        self.assertFalse(DesktopSession(Mock()).submit_text('mở YouTube'))

    def test_default_does_not_open_camera_or_claim_absence(self):
        self.assertFalse(self.commands.presence_absent.is_set())

class StartupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.current=['old launcher'];self.guards=ExitStack();self.addCleanup(self.guards.close)
        self.guards.enter_context(patch.object(startup,'command',return_value='new launcher --autostart'))
        self.guards.enter_context(patch.object(startup,'read_value',side_effect=lambda:self.current[0]))
        self.write=self.guards.enter_context(patch.object(startup,'write_value',side_effect=lambda v:self.current.__setitem__(0,v)))
        self.verify=self.guards.enter_context(patch('ai_pc_integrity.verify_runtime'))

    def test_enable_saves_exact_previous_value_and_verifies_new(self):
        self.assertEqual(startup.enable(self.root,expected='old launcher'),'ENABLED')
        receipt=json.loads((self.root/startup.RECEIPT).read_text())
        self.assertEqual(receipt['previous'],'old launcher');self.assertEqual(startup.status(self.root)['state'],'ENABLED')
        self.assertEqual(len(list(self.root.glob('AI_PC_STARTUP_BACKUP_*.json'))),1)

    def test_repeated_enable_does_not_overwrite_rollback(self):
        startup.enable(self.root,expected='old launcher');before=(self.root/startup.RECEIPT).read_bytes()
        startup.enable(self.root,expected=self.current[0]);self.assertEqual((self.root/startup.RECEIPT).read_bytes(),before)

    def test_conflicting_startup_change_is_preserved(self):
        with self.assertRaises(ValueError):startup.enable(self.root,expected='different')
        self.write.assert_not_called()

    def test_source_failure_prevents_startup_registration(self):
        self.verify.side_effect=RuntimeError
        with self.assertRaises(RuntimeError):startup.enable(self.root,expected='old launcher')
        self.write.assert_not_called()

    def test_backup_failure_prevents_registry_change(self):
        with patch.object(startup,'atomic_record',side_effect=OSError),self.assertRaises(OSError):startup.enable(self.root,expected='old launcher')
        self.write.assert_not_called()

    def test_restore_only_reverts_matching_own_registration(self):
        startup.enable(self.root,expected='old launcher');startup.restore_previous(self.root)
        self.assertEqual(self.current[0],'old launcher')

    def test_restore_refuses_newer_external_change(self):
        startup.enable(self.root,expected='old launcher');self.current[0]='external newer'
        with self.assertRaises(ValueError):startup.restore_previous(self.root)
        self.assertEqual(self.current[0],'external newer')

    def test_disable_cannot_remove_other_program_registration(self):
        with self.assertRaises(ValueError):startup.disable(self.root)
        self.write.assert_not_called()

    def test_absent_previous_value_can_be_restored(self):
        self.current[0]=None;startup.enable(self.root,expected=None);startup.restore_previous(self.root)
        self.assertIsNone(self.current[0])

    def test_cli_autostart_enters_panel_without_console_pin_or_voice(self):
        with patch.object(run_ai_pc,'verify_runtime'),patch.object(run_ai_pc,'missing_dependencies',return_value=[]),patch.object(run_ai_pc,'configuration_error',return_value=None),patch('ai_pc_desktop.main',return_value=0) as panel,patch.object(run_ai_pc,'load_application') as app,patch('smart_tv_parent.setup_console') as setup:
            self.assertEqual(run_ai_pc.main(['--autostart']),0)
            self.assertTrue(panel.call_args.kwargs['autostart']);app.assert_not_called();setup.assert_not_called()

class PresenceTests(unittest.TestCase):
    def test_absence_needs_thirty_seconds_and_presence_recovers_immediately(self):
        clock=[0.];filter=PresenceFilter(lambda:clock[0])
        clock[0]=29;self.assertEqual(filter.update(False),'UNKNOWN')
        clock[0]=31;self.assertEqual(filter.update(False),'ABSENT');self.assertEqual(filter.update(True),'PRESENT')
        clock[0]=32;self.assertEqual(filter.update(False),'UNKNOWN')

    def test_constructor_and_poll_never_open_camera(self):
        with patch('ai_pc_presence.subprocess.Popen') as popen:
            monitor=PresenceMonitor();self.assertEqual(monitor.poll(),'OFF');monitor.stop();popen.assert_not_called()

    def test_camera_requires_explicit_consent_and_integer_device(self):
        with patch('ai_pc_presence.subprocess.Popen') as popen:
            for camera,consent in ((0,False),('0',True),(-1,True),(10,True),(True,True)):
                with self.assertRaises(ValueError):PresenceMonitor().start(camera,consent=consent)
            popen.assert_not_called()

    def test_hung_camera_process_is_reported_not_retried_forever(self):
        monitor=PresenceMonitor();monitor.process=Mock();monitor.process.poll.return_value=None;monitor.last_update=0
        with patch.object(monitor,'stop') as stop:
            self.assertEqual(monitor.poll(),'ERROR');stop.assert_called_once()

    def test_optional_backend_unavailable_does_not_install_anything(self):
        import ai_pc_presence
        with patch.dict('sys.modules',{'cv2':None}):self.assertFalse(ai_pc_presence.capability())

class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'AI-PC';self.backup=Path(self.tmp.name)/'backup';self.root.mkdir();self.backup.mkdir()
        (self.backup/'old.py').write_text('x=1')
        (self.backup/'AI_PC_SOURCE_MANIFEST.json').write_text(json.dumps({'runtime_sha256':{'old.py':hashlib.sha256(b'x=1').hexdigest()}}))
        (self.root/'AI_PC_RECOVERY_POINT.json').write_text(json.dumps({'backup_project':str(self.backup),'manifest_sha256':hashlib.sha256((self.backup/'AI_PC_SOURCE_MANIFEST.json').read_bytes()).hexdigest()}))

    def test_restore_is_separate_and_preserves_current_personal_settings(self):
        from ai_pc_recovery import restore_copy
        (self.backup/'meomeo_memory.json').write_text('{"old":true}')
        (self.root/'meomeo_memory.json').write_text('{"current":true}')
        restored=restore_copy(self.root)
        self.assertNotEqual(restored,self.root);self.assertEqual((restored/'meomeo_memory.json').read_text(),'{"current":true}')
        self.assertEqual((self.backup/'meomeo_memory.json').read_text(),'{"old":true}')

    def test_changed_backup_source_blocks_restore(self):
        from ai_pc_recovery import restore_copy
        (self.backup/'old.py').write_text('tampered')
        with self.assertRaises(ValueError):restore_copy(self.root)
        self.assertEqual(len(list(self.root.parent.glob('AI-PC-RECOVERED-*'))),0)

    def test_changed_backup_manifest_blocks_restore(self):
        from ai_pc_recovery import restore_copy
        (self.backup/'AI_PC_SOURCE_MANIFEST.json').write_text('{}')
        with self.assertRaises(ValueError):restore_copy(self.root)

class AdditionalSafetyTests(unittest.TestCase):
    def test_missing_face_backend_never_opens_camera_or_asks_for_permissions(self):
        from ai_pc_center import ControlCenter
        center=ControlCenter.__new__(ControlCenter);center.p=Mock();center.p.locked.return_value=False
        center.p.session.running=True;center.p.session.app.DESKTOP_COMMANDS.meeting.is_set.return_value=False
        center.presence=Mock();center.presence.process=None
        with patch('ai_pc_presence.capability',return_value=False),patch('ai_pc_center.messagebox.askyesno') as prompt:
            center.start_camera();center.presence.start.assert_not_called();prompt.assert_not_called()
        self.assertIn('Chưa mở camera',center.p.notice.set.call_args.args[0])

    def test_incomplete_device_cleanup_prevents_new_owned_runtime(self):
        launcher=Mock();session=DesktopSession(launcher);session.app=SimpleNamespace(_cleanup_incomplete=True)
        self.assertFalse(session.start()[0]);launcher.load_application.assert_not_called()

    def test_parent_console_without_stdin_does_not_bypass_or_crash(self):
        from smart_tv_parent import ParentConsole
        stop=threading.Event();gate=Mock()
        def key():stop.set();return True
        console=ParentConsole(gate,key,stop)
        with patch('smart_tv_parent.sys.stdin',None):console._run()
        gate.authenticate.assert_not_called();self.assertFalse(console.authorized.is_set());self.assertFalse(console.prompting.is_set())

    def test_weather_connection_probe_has_bounded_request_and_no_user_coordinates(self):
        from ai_pc_health import probe_weather_connection
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.read.return_value=b'{"current":{"temperature_2m":25}}'
        with patch('urllib.request.urlopen',return_value=response) as request:
            self.assertIn('Đã kết nối',probe_weather_connection())
            self.assertEqual(request.call_args.kwargs['timeout'],4);self.assertIn('latitude=0&longitude=0',request.call_args.args[0])
            response.read.assert_called_once_with(32768)

    def test_weather_probe_failure_does_not_claim_entire_internet_is_down(self):
        from ai_pc_health import probe_weather_connection
        with patch('urllib.request.urlopen',side_effect=OSError('private')):
            result=probe_weather_connection();self.assertIn('Chưa kết luận',result);self.assertNotIn('private',result)

    def test_runtime_accepts_explicit_text_while_microphone_worker_is_waiting(self):
        import test_smart_tv_controller as fixtures
        fixtures.ControllerTests.setUpClass();app=fixtures.ControllerTests.app
        from smart_tv_diagnostics import Diagnostics
        commands=DesktopCommands();commands.quiet_start=True;commands.send_text('meo meo mở YouTube')
        capture=Mock();capture.poll.return_value=None;capture.close.return_value=True
        stt=Mock();stt.poll.return_value=None;stt.close.return_value=True
        app._runtime_stop.clear()
        with ExitStack() as stack:
            for name,value in (('initialize_runtime',Mock(return_value=True)),('DESKTOP_COMMANDS',commands),
                ('ResilientCapture',Mock(return_value=capture)),('RecognitionWorker',Mock(return_value=stt)),
                ('close_chat_navigation',Mock()),('close_conversation',Mock()),('close_information',Mock(return_value=True)),
                ('refresh_diagnostics',Mock()),('poll_kids',Mock()),('_mutex',None),('_hotkey_thread',None),
                ('DIAGNOSTICS',Diagnostics()),('PARENT_CONSOLE',None)):
                stack.enter_context(patch.object(app,name,value))
            execute=stack.enter_context(patch.object(app,'execute_smart_tv_command',return_value=False))
            stack.enter_context(patch.object(app.CONTROL_EXECUTOR.backend,'foreground',return_value=123))
            stack.enter_context(patch.object(app.SPEECH_OUTPUT,'close',return_value=True))
            self.assertEqual(app.main(),0)
            self.assertEqual(execute.call_args.args[0],'mở YouTube');self.assertTrue(execute.call_args.kwargs['wake_authorized'])
            capture.start.assert_called_once();capture.close.assert_called_once();stt.submit.assert_not_called()
        app._runtime_stop.clear()

    def test_stt_invalid_adaptive_backoff_suppresses_audio_and_resets(self):
        import io, wave
        from smart_tv_input import RecognitionResult
        import test_smart_tv_controller as fixtures
        fixtures.ControllerTests.setUpClass();app=fixtures.ControllerTests.app
        from smart_tv_diagnostics import Diagnostics
        app._runtime_stop.clear()
        app._stt_invalid_streak=0;app._stt_backoff_until=0.;app._stt_threshold_boost=0.
        commands=DesktopCommands();commands.quiet_start=True
        capture=Mock();capture.close.return_value=True
        def make_wav():
            b=io.BytesIO()
            with wave.open(b,'wb') as wf:
                wf.setnchannels(1);wf.setsampwidth(2);wf.setframerate(16000);wf.writeframes(b'\x00\x00'*160)
            b.seek(0);b.capture_epoch=app.SPEECH_OUTPUT.capture_epoch;b.foreground_hwnd=0
            b.control_deadline=time.time()+5;b.vad_tail_ms=50;b.capture_finished=time.monotonic()
            return b
        bio=make_wav()
        sustained=make_wav();sustained.sustained_input=True
        capture.poll.side_effect=[make_wav() for _ in range(6)]+[sustained,make_wav(),None]
        invalid_res=RecognitionResult(sequence=1,payload=None,context=(Mock(identity='t0'),bio),error='STT_INVALID')
        mock_rec=SimpleNamespace(text='meo meo mở YouTube')
        stt=Mock();stt.close.return_value=True
        malformed=RecognitionResult(sequence=5,payload={},context=(Mock(identity='t0'),bio),error='')
        no_match=RecognitionResult(sequence=4,payload=None,context=None,error='STT_NO_MATCH')
        results=[invalid_res]*3+[no_match,malformed,None,None,RecognitionResult(sequence=8,payload={'k':1},context=(Mock(identity='t1'),bio),error='')]
        def stt_poll():
            if results:return results.pop(0)
            app._runtime_stop.set();return None
        stt.poll.side_effect=stt_poll
        with ExitStack() as stack:
            for name,value in (('initialize_runtime',Mock(return_value=True)),('DESKTOP_COMMANDS',commands),
                ('ResilientCapture',Mock(return_value=capture)),('RecognitionWorker',Mock(return_value=stt)),
                ('close_chat_navigation',Mock()),('close_conversation',Mock()),('close_information',Mock(return_value=True)),
                ('refresh_diagnostics',Mock()),('poll_kids',Mock()),('_mutex',None),('_hotkey_thread',None),
                ('DIAGNOSTICS',Diagnostics()),('PARENT_CONSOLE',None)):
                stack.enter_context(patch.object(app,name,value))
            stack.enter_context(patch.object(app.CONTROL_EXECUTOR.backend,'foreground',return_value=123))
            stack.enter_context(patch.object(app.SPEECH_OUTPUT,'close',return_value=True))
            stack.enter_context(patch.object(app,'execute_smart_tv_command',return_value=True))
            stack.enter_context(patch.object(app.VOICE_GATE,'begin_audio',return_value=Mock(identity='probe')))
            stack.enter_context(patch.object(app,'google_recognition',side_effect=[ValueError(),mock_rec]))
            report=stack.enter_context(patch.object(app.DIAGNOSTICS,'update',wraps=app.DIAGNOSTICS.update))
            kids_error=stack.enter_context(patch.object(app.KIDS,'input_error'))
            stack.enter_context(patch.object(app,'recognized_command',return_value=('mở YouTube','')))
            stack.enter_context(patch.object(app,'capture_blocked',return_value=False))
            self.assertEqual(app.main(),0)
            classify=app.RecognitionWorker.call_args.kwargs['error_category']
            self.assertEqual(classify(app.sr.UnknownValueError()),'STT_NO_MATCH')
            self.assertEqual(classify(app.sr.RequestError()),'STT_NETWORK')
            report.assert_any_call(stt='NO_MATCH',wake_word='NO_MATCH')
            self.assertEqual([c.args[0] for c in kids_error.call_args_list],['STT_INVALID']*4)
            self.assertEqual(app._stt_invalid_streak,0)
            self.assertEqual(app._stt_threshold_boost,0.0)
            self.assertEqual(app._stt_backoff_until,0.0)
            self.assertEqual(stt.submit.call_count,6)
            self.assertIs(stt.submit.call_args.args[1][1],sustained)
        app._runtime_stop.clear()

if __name__=='__main__':unittest.main()
