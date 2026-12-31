"""Core latency regression: injected Windows boundaries; no real launch."""
import subprocess
import unittest
from unittest.mock import patch
import test_smart_tv_app_discovery_g47 as fixtures
from smart_tv_app_registry import AppRequest


class DiscoveryCooldownTests(unittest.TestCase):
    setUp=fixtures.DiscoveryTests.setUp

    def test_repeated_service_commands_do_not_repeat_failed_inventory(self):
        self.backend.discover.side_effect=subprocess.TimeoutExpired('probe',40)
        with patch('smart_tv_app_discovery.webbrowser.open',return_value=True) as browser:
            for app in ('olm','vtvgo','zing'):
                self.assertEqual(self.engine.execute(AppRequest('launch',app)).status,'WEB_REQUESTED')
            self.assertEqual(browser.call_count,3)
        self.backend.discover.assert_called_once()
        self.backend.launch.assert_not_called()

    def test_retry_after_cooldown_recovers_installed_app(self):
        self.backend.discover.side_effect=TimeoutError()
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'ERROR')
        self.now[0]+=31;self.backend.discover.side_effect=None
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'LAUNCH_REQUESTED')
        self.assertEqual(self.backend.discover.call_count,2)
        self.assertEqual(self.engine.discovery_retry_at,0)

    def test_explicit_refresh_can_recover_immediately(self):
        self.backend.discover.side_effect=TimeoutError()
        self.engine.execute(AppRequest('launch','vscode'))
        self.backend.discover.side_effect=None
        self.assertEqual(self.engine.execute(AppRequest('refresh')).status,'REFRESHED')
        self.now[0]+=3
        self.assertEqual(self.engine.execute(AppRequest('launch','vscode')).status,'LAUNCH_REQUESTED')
        self.assertEqual(self.backend.discover.call_count,2)

    def test_cooldown_never_enables_web_without_permission(self):
        self.engine.allow_web=False;self.backend.discover.side_effect=TimeoutError()
        with patch('smart_tv_app_discovery.webbrowser.open') as browser:
            for app in ('olm','vtvgo'):
                self.assertEqual(self.engine.execute(AppRequest('launch',app)).status,'ERROR')
        browser.assert_not_called();self.backend.discover.assert_called_once()
