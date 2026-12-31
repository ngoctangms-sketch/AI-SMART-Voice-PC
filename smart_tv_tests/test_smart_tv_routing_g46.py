import queue
import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_smart_tv_controller as fixtures
from smart_tv_diagnostics import Diagnostics
from smart_tv_input import RecognitionResult
from smart_tv_safety import ConfirmationGate


class G46RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.app.CONVERSATION.clear();self.app.CONFIRMATIONS.clear()
        self.app._runtime_stop.clear();self.app._info_stop.clear()

    def test_required_multiturn_200_40_100_uses_no_network_or_automation(self):
        self.app.execute_smart_tv_command('50 nhân 4')
        self.app.execute_smart_tv_command('chia tiếp cho 5',wake_authorized=False)
        self.assertIn('40',self.speak.call_args.args[0])
        self.app.execute_smart_tv_command('cộng thêm 60',wake_authorized=False)
        self.assertIn('100',self.speak.call_args.args[0])
        self.request_information.assert_not_called();self.browser.assert_not_called();self.control.assert_not_called()

    def test_information_location_and_date_followups_never_hit_browser(self):
        app=self.app
        app.CONVERSATION.information_turn('thời tiết','weather',wake_authorized=True)
        app.execute_smart_tv_command('Ở Hải Phòng.',wake_authorized=False)
        self.request_information.assert_called_once_with('Ở Hải Phòng.','weather')
        self.browser.assert_not_called();self.control.assert_not_called()

    def test_saved_alias_still_wins_over_information_reference_with_new_wake(self):
        app=self.app
        app.CONVERSATION.information_turn('thời tiết ở Hải Phòng','weather',wake_authorized=True)
        app.SMART_MEMORY['aliases']['còn cái đó']='mở Netflix'
        app.execute_smart_tv_command('còn cái đó')
        self.browser.assert_called_once()
        self.request_information.assert_not_called()

    def test_request_information_prompt_stays_local_and_does_not_start_worker(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('g46_prompt_only',fixtures.ROOT/'smart_voice_tv.py')
        app=importlib.util.module_from_spec(spec)
        with patch('threading.Thread.start') as start:
            spec.loader.exec_module(app)
            app.CONFIG=dict(app.CONFIG,weather_location=None)
            app.speak=Mock()
            app.request_information('hôm nay thời tiết thế nào','weather')
        self.assertTrue(app.CONVERSATION.pending_information)
        self.assertIn('tỉnh',app.speak.call_args.args[0]);start.assert_not_called()

    def test_continue_is_chat_in_context_but_explicit_video_stays_control(self):
        app=self.app
        app.CONVERSATION.reply('kể câu chuyện ngắn',wake_authorized=True)
        with patch.object(app,'request_conversation') as conversation:
            app.execute_smart_tv_command('tiếp tục',wake_authorized=False)
            conversation.assert_called_once()
        self.control.assert_not_called()
        app.execute_smart_tv_command('phát tiếp video')
        self.control.assert_called_once()

    def test_math_recall_does_not_clear_the_latest_result_before_worker(self):
        app=self.app
        app.execute_smart_tv_command('5*5')
        with patch.object(app.threading.Thread,'start'):
            app.request_conversation('chúng ta vừa nói đến chủ đề gì')
        self.assertIsNotNone(app.CONVERSATION.last_result)
        app.cancel_pending_conversation()

    def test_shutdown_command_shuts_down_immediately_without_confirmation(self):
        app=self.app
        with patch.object(app.subprocess,'run') as run:
            app.execute_smart_tv_command('tắt máy tính')
            run.assert_called_once_with(['shutdown.exe','/s','/t','10'],shell=False,check=False,timeout=5)

    def test_destructive_request_and_confirmation_need_two_wake_commands(self):
        app=self.app
        with patch.object(app.subprocess,'run') as run:
            app.execute_smart_tv_command('khởi động lại máy tính')
            run.assert_not_called()
            app.execute_smart_tv_command('xác nhận khởi động lại máy',wake_authorized=False)
            run.assert_not_called()
            app.execute_smart_tv_command('xác nhận khởi động lại máy')
            run.assert_called_once_with(['shutdown.exe','/r','/t','10'],shell=False,check=False,timeout=5)
            app.execute_smart_tv_command('xác nhận khởi động lại máy')
            self.assertEqual(run.call_count,1)

    def test_bare_wake_starts_session_but_ambient_controls_remain_blocked(self):
        app=self.app;app.execute_smart_tv_command('')
        self.assertTrue(app.CONVERSATION.active)
        for text in ('mở Chrome','mở Zalo','hiển thị Desktop','xác nhận khởi động lại máy','phát tiếp video'):
            app.execute_smart_tv_command(text,wake_authorized=False)
        self.browser.assert_not_called();self.control.assert_not_called();self.request_information.assert_not_called()

    def test_added_control_variants_reuse_existing_executor(self):
        for text in ('hiển thị Desktop','quay lại trang trước','tạm dừng video','phát tiếp video'):
            self.app.execute_smart_tv_command(text)
        self.assertEqual(self.control.call_count,4)
        self.browser.assert_not_called();self.speak.assert_not_called()

    def test_stop_conversation_clears_authority_immediately_without_async_worker(self):
        app=self.app;app.CONVERSATION.reply('5*5',wake_authorized=True)
        with patch.object(app,'request_conversation') as request:
            app.execute_smart_tv_command('dừng trò chuyện')
        request.assert_not_called()
        self.assertFalse(app.CONVERSATION.active)
        self.assertFalse(app.CONVERSATION.allows_followup('chia tiếp cho 5'))

    def test_protected_windows_failure_is_not_retried_and_assistant_remains_available(self):
        app=self.app
        with patch.object(app.subprocess,'run',side_effect=OSError()) as run:
            self.assertTrue(app.execute_smart_tv_command('khóa máy'))
            self.assertTrue(app.execute_smart_tv_command('xác nhận khóa máy'))
        self.assertEqual(run.call_count,1)
        self.assertIn('Không tự thử lại',self.speak.call_args.args[0])

    def test_duplicate_instance_returns_before_workers_devices_or_status(self):
        app=self.app;kernel=Mock();kernel.CreateMutexW.return_value=123;kernel.GetLastError.return_value=183
        with patch.object(app.ctypes,'windll',Mock(kernel32=kernel)),patch.object(app.SPEECH_OUTPUT,'start') as start,patch.object(app.DIAGNOSTICS,'start') as diag:
            self.assertFalse(app.initialize_runtime())
        kernel.CloseHandle.assert_called_once_with(123);start.assert_not_called();diag.assert_not_called()

    def test_information_worker_survives_exception_and_processes_next_request(self):
        app=self.app
        class StopTest(Exception):pass
        fake=Mock();fake.get.side_effect=[(app._info_sequence,'first','weather'),(app._info_sequence,'second','weather'),StopTest()]
        with patch.object(app,'_info_queue',fake),patch.object(app.INFO_ENGINE,'answer',side_effect=[RuntimeError('private'), 'fixed successful answer']),patch.object(app,'DIAGNOSTICS',Diagnostics()):
            with self.assertRaises(StopTest):app._information_worker()
        self.assertEqual(fake.task_done.call_count,2)
        self.assertEqual(self.speak.call_args.args[0],'fixed successful answer')

    def test_native_sample_rate_is_validated_before_using_it(self):
        app=self.app
        def check(**kwargs):
            if kwargs['samplerate']==16000:raise app.sd.PortAudioError('Unsupported')
        with patch.object(app,'find_hikvision_mic',return_value=4),patch.object(app,'_automatic_mic_identity',None),patch.object(app.sd,'query_hostapis',return_value={'name':'MME'}),patch.object(app.sd,'query_devices',side_effect=lambda *args:[{'max_input_channels':1}] if not args else {'name':'Mic','hostapi':0,'max_input_channels':1,'default_samplerate':48000}),patch.object(app.sd,'check_input_settings',side_effect=check),patch.object(app,'calibrate_noise_level',return_value=600) as calibration:
            app.configure_microphone()
        self.assertEqual(app.SAMPLE_RATE,48000);calibration.assert_called_once_with(4,48000)
        app.SAMPLE_RATE=16000

    def test_runtime_dispatches_stt_result_then_closes_owned_resources(self):
        app=self.app
        ticket=Mock(identity='one',speech_epoch=app.SPEECH_OUTPUT.capture_epoch)
        wav=Mock(foreground_hwnd=123,control_deadline=time.time()+2,vad_tail_ms=600)
        payload={'alternative':[{'transcript':'meo meo 5 nhân 5','confidence':.99}]}
        capture=Mock();capture.poll.return_value=None;capture.close.return_value=True
        stt=Mock();stt.poll.return_value=RecognitionResult(1,payload,(ticket,wav),milliseconds=20)
        stt.close.return_value=True
        with patch.object(app,'initialize_runtime',return_value=True),patch.object(app,'configure_microphone'),patch.object(app,'ResilientCapture',return_value=capture),patch.object(app,'RecognitionWorker',return_value=stt),patch.object(app,'play_startup_chime'),patch.object(app,'execute_smart_tv_command',return_value=False) as execute,patch.object(app,'close_chat_navigation'),patch.object(app,'close_conversation'),patch.object(app,'close_information',return_value=True),patch.object(app.SPEECH_OUTPUT,'close',return_value=True),patch.object(app,'DIAGNOSTICS',Diagnostics()),patch.object(app,'_mutex',None),patch.object(app,'_hotkey_thread',None):
            app.main()
            execute.assert_called_once()
            self.assertTrue(execute.call_args.kwargs['wake_authorized'])
            self.assertEqual(app.DIAGNOSTICS.values['runtime'],'STOPPED')
        capture.close.assert_called_once();stt.close.assert_called_once()
        app._runtime_stop.clear()
