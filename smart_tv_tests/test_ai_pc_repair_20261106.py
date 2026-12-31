"""Regression tests: no real shutdown, application launch, network or audio."""
import subprocess
import threading
import time
import unittest
from unittest.mock import Mock,patch
import test_smart_tv_controller as fixtures
import test_smart_tv_app_discovery_g47 as discovery_fixtures
from smart_tv_safety import ConfirmationGate,protected_action,is_shutdown_cancel
from smart_tv_web import parse_web_command,requested_news_site
from smart_tv_app_registry import AppRequest,parse_app_request,SPECS
from smart_tv_app_discovery import ApplicationEngine
from smart_tv_controls import ControlEvent
from smart_tv_voice import google_recognition


class SafetyRegression(unittest.TestCase):
    def test_short_confirmation_needs_pending_request_and_is_single_use(self):
        gate=ConfirmationGate();self.assertFalse(gate.consider('xác nhận').argv)
        gate.consider('khởi động lại máy tính');self.assertTrue(gate.consider('xác nhận').argv)
        self.assertFalse(gate.consider('xác nhận').argv)

    def test_shutdown_immediate_without_confirmation(self):
        gate=ConfirmationGate()
        decision=gate.consider('tắt máy tính')
        self.assertEqual(decision.argv,('shutdown.exe','/s','/t','10'))
        self.assertIn('Đang tắt máy tính',decision.message)

    def test_confirmation_allows_time_for_tts_but_expires(self):
        now=[0];gate=ConfirmationGate(clock=lambda:now[0])
        gate.consider('khởi động lại máy tính');now[0]=25
        self.assertTrue(gate.consider('xác nhận khởi động lại máy').argv)
        gate.consider('khởi động lại máy tính');now[0]=86
        self.assertFalse(gate.consider('xác nhận khởi động lại máy').argv)

    def test_wrong_confirmation_and_injection_remain_blocked(self):
        for text in ('xác nhận dọn thùng rác','xác nhận tắt máy tính & calc','đồng ý'):
            gate=ConfirmationGate();gate.consider('khởi động lại máy tính')
            reply=gate.consider(text);self.assertFalse(reply and reply.argv)
        for text in ('tắt máy tính rồi mở Chrome','giải thích tắt máy tính','tắt máy tính; calc'):
            self.assertFalse(protected_action(text))
        self.assertFalse(is_shutdown_cancel('giải thích hủy tắt máy tính'))


class WebsiteRegression(unittest.TestCase):
    def test_legacy_web_names_and_spoken_aliases(self):
        for command,url in (('vào OLM','https://olm.vn'),('mở trang OLM','https://olm.vn'),
                ('mở zing em pi ba','https://zingmp3.vn/'),('mở Zing MP3 trên web','https://zingmp3.vn/'),
                ('mở Zalo trên web','https://chat.zalo.me/'),('mở za lô trên trình duyệt','https://chat.zalo.me/'),
                ('mở trang vê tê vê gô','https://vtvgo.vn')):
            with self.subTest(command=command):self.assertEqual(parse_web_command(command).url,url)

    def test_new_service_sites_are_not_mislabelled_as_news_sources(self):
        self.assertIsNone(requested_news_site('đọc tin trên OLM'))
        self.assertEqual(requested_news_site('đọc tin trên Báo Mới'),'baomoi')

    def test_phonetic_app_names_are_recognized(self):
        for phrase,target in (('mở zing em pi ba','zing'),('mở ô eo em','olm'),('mở za lô','zalo')):
            self.assertEqual(parse_app_request(phrase).target,target)

    def test_explicit_domain_bypasses_installed_app_discovery(self):
        self.assertIsNone(parse_app_request('mở olm.vn'))
        self.assertEqual(parse_web_command('mở olm.vn').url,'https://olm.vn')


class ApplicationFailureRegression(unittest.TestCase):
    def setUp(self):
        self.backend=Mock();self.backend.discover.side_effect=subprocess.TimeoutExpired('probe',40)
        self.engine=ApplicationEngine(backend=self.backend)

    def test_timeout_uses_known_web_and_does_not_claim_app_absent(self):
        with patch('smart_tv_app_discovery.webbrowser.open',return_value=True) as browser:
            for target in ('olm','vtvgo','zing','zalo'):
                result=self.engine.execute(AppRequest('launch',target))
                self.assertEqual(result.status,'WEB_REQUESTED')
                self.assertIn('Chưa kiểm kê',result.message)
                browser.assert_called_with(SPECS[target].web)
        self.backend.launch.assert_not_called()

    def test_no_fallback_without_consent_for_focus_version_or_cad(self):
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            for request in (AppRequest('focus','zalo'),AppRequest('launch','zalo','1'),AppRequest('launch','nx')):
                self.assertEqual(self.engine.execute(request).status,'ERROR')
            self.engine.allow_web=False
            self.assertEqual(self.engine.execute(AppRequest('launch','olm')).status,'ERROR')
        browser.assert_not_called()

    def test_cancellation_or_expiry_during_failed_discovery_never_opens_web(self):
        cancel=threading.Event()
        def cancelled(_):cancel.set();raise TimeoutError()
        self.backend.discover.side_effect=cancelled
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            self.assertEqual(self.engine.execute(AppRequest('launch','olm'),cancel=cancel).status,'CANCELLED')
            self.backend.discover.side_effect=lambda _: (_ for _ in ()).throw(TimeoutError())
            with patch('smart_tv_app_discovery.time.time',side_effect=[1,100]):
                self.assertEqual(self.engine.execute(AppRequest('launch','zing'),ControlEvent('exp',0,50)).status,'EXPIRED')
        browser.assert_not_called()

    def test_browser_failure_is_reported_and_not_retried(self):
        with patch('smart_tv_app_discovery.webbrowser.open',side_effect=OSError()) as browser:
            self.assertEqual(self.engine.execute(AppRequest('launch','olm')).status,'WEB_FAILED')
            browser.assert_called_once()


class ProductionRoutingRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.app.CONVERSATION.clear();self.app.CONFIRMATIONS.clear()

    def test_web_requests_never_call_chat_discovery_ai_or_tts(self):
        for command in ('vào OLM','mở trang OLM','mở Zalo trên web','mở Zing MP3 trên web','mở VTV Go trên web'):
            with self.subTest(command=command),patch.object(self.app,'request_chat_navigation') as chat,patch.object(self.app,'handle_discovered_application') as apps:
                recognized=google_recognition({'alternative':[{'transcript':'Mèo mèo '+command,'confidence':.95}]})
                self.app.execute_smart_tv_command(self.app.extract_command(recognized.raw_text))
                chat.assert_not_called();apps.assert_not_called()
                self.request_information.assert_not_called();self.speak.assert_not_called()
        self.assertEqual(self.browser.call_count,5)

    def test_zalo_plain_and_phonetic_use_same_launcher_contact_search_unchanged(self):
        with patch.object(self.app,'handle_discovered_application') as apps,patch.object(self.app,'request_chat_navigation') as chat:
            for phrase in ('mở Zalo','mở za lô'):
                self.app.execute_smart_tv_command(phrase)
                self.assertEqual(apps.call_args.args[0].target,'zalo')
            self.assertEqual(apps.call_count,2);chat.assert_not_called()
            self.app.execute_smart_tv_command('mở Zalo tìm An Nguyễn')
            self.assertEqual(chat.call_args.args[0].contact,'An Nguyễn')
            self.assertEqual(apps.call_count,2)

    def test_shutdown_immediate_without_confirmation_and_reports_windows_failure(self):
        with patch.object(self.app.subprocess,'run',return_value=Mock(returncode=5)) as run:
            self.app.execute_smart_tv_command('tắt máy tính',wake_authorized=False);run.assert_not_called()
            self.app.execute_smart_tv_command('tắt máy tính');self.assertEqual(run.call_count,1)
            self.assertIn('chưa hoàn tất',self.speak.call_args.args[0])

    def test_short_confirmation_still_requires_fresh_wake(self):
        with patch.object(self.app.subprocess,'run',return_value=Mock(returncode=0)) as run:
            self.app.execute_smart_tv_command('khởi động lại máy tính')
            self.app.execute_smart_tv_command('xác nhận',wake_authorized=False);run.assert_not_called()
            self.app.execute_smart_tv_command('xác nhận')
            run.assert_called_once_with(['shutdown.exe','/r','/t','10'],shell=False,check=False,timeout=5)

    def test_cancel_pending_shutdown_clears_confirmation_and_checks_result(self):
        with patch.object(self.app.subprocess,'run',return_value=Mock(returncode=1116)) as run:
            self.app.execute_smart_tv_command('tắt máy tính')
            self.app.execute_smart_tv_command('hủy tắt máy tính')
            self.assertIn('không có lịch',self.speak.call_args.args[0])
            run.assert_called_with(['shutdown.exe','/a'],shell=False,check=False,timeout=5)


class RegisteredLauncherRegression(unittest.TestCase):
    setUp=discovery_fixtures.DiscoveryTests.setUp

    def test_directory_scan_does_not_erase_shortcut_registration(self):
        self.backend.discover.return_value['candidates']=[self.row,{**self.row,'source':'known_directory'}]
        self.assertEqual(self.engine.select(AppRequest('launch','vscode'))[0].source,'start_menu')

    def test_zalo_uses_unique_verified_registered_launcher_not_old_versions(self):
        from dataclasses import replace
        from smart_tv_app_discovery import Candidate
        base=Candidate('zalo',str(self.exe),self.row['sha256'],'start_menu','1.0.0.0')
        self.engine.cache=[base,replace(base,path=str(self.root/'old.exe'),source='known_directory',version='26.9')]
        self.engine.cache_at=self.now[0]
        self.assertEqual(self.engine.select(AppRequest('launch','zalo')),[base])
        self.assertEqual(self.engine.select(AppRequest('launch','zalo','26.9'))[0].version,'26.9')
        self.engine.cache.append(replace(base,path=str(self.root/'other.exe'),source='start_menu'))
        self.assertEqual(len(self.engine.select(AppRequest('launch','zalo'))),3)

    def test_unverified_service_binary_never_executes_but_authorized_web_is_available(self):
        self.backend.discover.return_value['candidates']=[{**self.row,'product':'Zing MP3','signature':'HashMismatch'}]
        with patch('smart_tv_app_discovery.webbrowser.open',return_value=True) as browser:
            self.assertEqual(self.engine.execute(AppRequest('launch','zing')).status,'WEB_REQUESTED')
            browser.assert_called_once_with(SPECS['zing'].web)
        self.backend.launch.assert_not_called()
