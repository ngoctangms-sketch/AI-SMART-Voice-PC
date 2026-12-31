"""Trang Cài đặt gộp: tìm địa điểm, Lưu & áp dụng, Startup. Không ghi cấu hình thật, không mic, không icon khay."""
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ai_pc_settings_ui as ui
from ai_pc_startup import same_command


class FakeResponse(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


class PureTests(unittest.TestCase):
    def test_geocode_parses_and_filters_results(self):
        payload = {'results': [{'name': 'Thái Nguyên', 'latitude': 21.5928, 'longitude': 105.8442, 'admin1': 'Thái Nguyên', 'country': 'Việt Nam'},
                               {'name': 'Hỏng', 'latitude': 'x', 'longitude': 1}, {'name': 'Ngoài', 'latitude': 95, 'longitude': 1}]}
        seen = []
        def opener(url, timeout):
            seen.append(url); return FakeResponse(json.dumps(payload).encode())
        rows = ui.geocode(' Thái Nguyên ', opener=opener)
        self.assertEqual(rows, [('Thái Nguyên · Thái Nguyên, Việt Nam (21.59, 105.84)', 'Thái Nguyên', 21.5928, 105.8442)])
        self.assertIn('geocoding-api.open-meteo.com', seen[0]); self.assertIn('Th%C3%A1i+Nguy%C3%AAn', seen[0])
        with self.assertRaises(ValueError): ui.geocode('x', opener=opener)
        self.assertEqual(ui.geocode('Không có', opener=lambda u, timeout: FakeResponse(b'{}')), [])

    def test_startup_comparison_ignores_quotes_and_case_only(self):
        self.assertTrue(same_command(r'C:\P\pythonw.exe -B "E:\A B\run.py" --autostart', r'c:\p\PYTHONW.exe -B "e:\a b\run.py" --autostart'))
        self.assertTrue(same_command(r'C:\P\pythonw.exe "E:\A\run.py"', r'C:\P\pythonw.exe E:\A\run.py'))
        self.assertFalse(same_command(r'C:\P\pythonw.exe E:\A\run.py', r'C:\P\pythonw.exe E:\B\run.py'))
        self.assertFalse(same_command(r'C:\P\pythonw.exe E:\A\run.py', r'C:\P\pythonw.exe E:\A\run.py --x'))
        self.assertFalse(same_command(None, 'a')); self.assertTrue(same_command(None, None))


class NoTray:
    available = False
    def __init__(self, events): pass
    def start(self): pass
    def close(self): return True


class SettingsPageTests(unittest.TestCase):
    def setUp(self):
        import ai_pc_desktop, run_ai_pc
        patcher = patch.object(ai_pc_desktop, 'NativeTray', NoTray); patcher.start(); self.addCleanup(patcher.stop)
        self.enterContext(patch('ai_pc_startup.status', return_value={'state':'DISABLED'}))
        self.panel = ai_pc_desktop.DesktopPanel(run_ai_pc); self.panel.window.withdraw()
        self.addCleanup(self.panel.window.destroy)
        if self.panel.job: self.panel.job.join(10)
        self.page = self.panel.settings_page
        self.saved = []
        patcher = patch('ai_pc_settings.save_settings', side_effect=lambda root, h, **kw: (self.saved.append(kw) or ('hash2', None)))
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch('ai_pc_settings.read_settings', return_value=({'weather_location': {}}, 'hash2'))
        patcher.start(); self.addCleanup(patcher.stop)
        self.voice_saves = []
        patcher = patch.object(self.panel.voice, 'save', side_effect=self.voice_saves.append); patcher.start(); self.addCleanup(patcher.stop)

    def test_three_tabs_only(self):
        self.assertEqual([self.panel.tabs.tab(t, 'text') for t in self.panel.tabs.tabs()], ['Trang chính', 'Việc & tài liệu', 'Cài đặt'])

    def test_place_search_result_fills_coordinates(self):
        self.page.accept_places([('A', 'Hà Nội', 21.0285, 105.8542), ('B', 'Hà Nam', 20.5, 105.9)])
        self.assertEqual((self.panel.city.get(), self.panel.lat.get(), self.panel.lon.get()), ('Hà Nội', '21.0285', '105.8542'))
        self.page.place_box.current(1); self.page.pick_place()
        self.assertEqual(self.panel.city.get(), 'Hà Nam'); self.assertIn('20.5', self.page.coords.get())

    def test_invalid_coordinates_are_rejected_before_anything_stops(self):
        self.panel.lat.set('abc')
        self.panel.session = Mock(running=True, app=None)
        self.page.apply()
        self.panel.session.command.assert_not_called(); self.assertEqual(self.saved, [])
        self.assertIn('Tọa độ', self.panel.notice.get())

    def test_apply_when_stopped_saves_location_gain_and_speed(self):
        self.panel.lat.set('21.0'); self.panel.lon.set('105.8'); self.panel.city.set('Hà Nội'); self.page.gain.set(60)
        self.page.apply()
        self.assertEqual(self.saved[-1]['location'], {'name': 'Hà Nội', 'latitude': 21.0, 'longitude': 105.8})
        self.assertEqual(self.voice_saves[-1]['gain'], .6)
        self.assertIn('Đã lưu', self.panel.notice.get())

    def test_apply_while_running_stops_saves_then_restarts(self):
        session = Mock(running=True, app=None); session.start.return_value = (True, 'ok')
        self.panel.session = session
        with patch('ai_pc_settings_ui.messagebox.askyesno', return_value=True):
            self.page.apply()
        session.command.assert_called_once_with('stop'); self.assertEqual(self.saved, [])
        self.assertIsNotNone(self.panel.apply_pending)
        session.running = False
        self.page.finish_apply()
        self.assertEqual(len(self.saved), 1); session.start.assert_called_once()
        self.assertIsNone(self.panel.apply_pending)

    def test_apply_cancelled_keeps_session(self):
        self.panel.session = Mock(running=True, app=None)
        with patch('ai_pc_settings_ui.messagebox.askyesno', return_value=False):
            self.page.apply()
        self.panel.session.command.assert_not_called(); self.assertIsNone(self.panel.apply_pending)

    def test_kids_lock_blocks_apply(self):
        with patch.object(self.panel, 'locked', return_value=True):
            self.page.apply()
        self.assertEqual(self.saved, [])

    def test_check_results_go_to_the_check_box(self):
        self.assertTrue(self.page.handle('internet', 'Đã kết nối Open-Meteo.'))
        self.assertIn('Open-Meteo', self.panel.health_text.get('1.0', 'end'))
        self.assertFalse(self.page.handle('stopped', 'x'))


if __name__ == '__main__':
    unittest.main()
