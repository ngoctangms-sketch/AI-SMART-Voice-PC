import hashlib
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_smart_tv_controller as fixtures

ROOT=Path(__file__).resolve().parent.parent

class RestoredRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.ControllerTests.setUpClass.__func__(cls)
    setUp=fixtures.ControllerTests.setUp

    def test_olm_opens_the_original_official_url_without_ai_or_tts(self):
        self.app.execute_smart_tv_command(self.app.extract_command('Meo meo mở OLM'))
        self.browser.assert_called_once_with('https://olm.vn')
        self.speak.assert_not_called();self.request_information.assert_not_called()

    def test_windows_application_still_uses_the_existing_launcher(self):
        from smart_tv_app_discovery import Outcome
        with patch.object(self.app.APPLICATION_ENGINE,'execute',return_value=Outcome('LAUNCH_REQUESTED','Đã gửi yêu cầu mở Notepad.')) as open_app:
            self.app.execute_smart_tv_command(self.app.extract_command('Meo meo mở notepad'))
        open_app.assert_called_once()
        self.browser.assert_not_called();self.request_information.assert_not_called()

    def test_restoration_launcher_import_does_not_start_assistant_or_threads(self):
        spec=importlib.util.spec_from_file_location('restored_launcher',ROOT/'ai_pc_loader.py')
        launcher=importlib.util.module_from_spec(spec)
        with patch('threading.Thread.start') as start:
            spec.loader.exec_module(launcher)
            assistant=launcher.load_restored()
        start.assert_not_called()
        self.assertEqual(Path(assistant.MEMORY_FILE),ROOT/'meomeo_memory.json')
        self.assertEqual(Path(assistant.__file__),ROOT/'ai_pc_loader.py')
        self.assertEqual(assistant.BASE_DIR,ROOT)

    def test_release_runtime_matches_manifest(self):
        spec=importlib.util.spec_from_file_location('restored_integrity',ROOT/'ai_pc_loader.py')
        launcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(launcher)
        for name,sha in launcher.expected_source_hashes().items():
            self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),sha,name)
