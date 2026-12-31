"""Trang chính mới: lịch sử phiên, nút mở nhanh, thẻ hỏi lại, nhắc việc sắp tới. Không mic, không icon khay."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ai_pc_center import QuickStore, SessionHistory, next_reminder, pending_confirmation
from ai_pc_session import DesktopCommands
from smart_tv_app_registry import AliasStore, parse_app_request

ROOT = Path(__file__).resolve().parents[1]


class HomeDataTests(unittest.TestCase):
    def test_history_is_bounded_trimmed_and_versioned(self):
        h = SessionHistory(limit=3, clock=lambda: '10:00')
        self.assertFalse(h.add('you', '   '))
        for i in range(5): h.add('you', f' lệnh\n{i} ')
        self.assertEqual([r[2] for r in h.rows], ['lệnh 2', 'lệnh 3', 'lệnh 4'])
        v = h.version; h.clear(); self.assertEqual((len(h.rows), h.version), (0, v+1))

    def test_quick_buttons_default_add_remove_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'ai_pc_ui.json'
            q = QuickStore(path)
            self.assertEqual([l for l, _ in q.items], ['YouTube', 'OLM', 'VTV Go'])
            q.add(' Zalo ', 'mở   Zalo')
            self.assertEqual(QuickStore(path).items[-1], ('Zalo', 'mở Zalo'))
            q.remove(0); self.assertEqual(QuickStore(path).items[0][0], 'OLM')
            for bad in (('', 'mở X'), ('X'*21, 'mở X'), ('X', 'm'), ('X', 'mở\x07X')):
                with self.assertRaises(ValueError): q.add(*bad)
            while len(q.items) < q.LIMIT: q.add('N', 'mở N')
            with self.assertRaises(ValueError): q.add('Thêm', 'mở thêm')

    def test_broken_quick_file_is_kept_and_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'ai_pc_ui.json'; path.write_text('{hỏng', encoding='utf-8')
            q = QuickStore(path)
            self.assertTrue(q.load_error); self.assertEqual(len(q.items), 3)
            with self.assertRaises(ValueError): q.add('Zalo', 'mở Zalo')
            self.assertEqual(path.read_text(encoding='utf-8'), '{hỏng')

    def test_pending_confirmation_shows_app_name_and_expires(self):
        app = SimpleNamespace(APP_VOCABULARY=AliasStore(ROOT/'smart_tv_app_aliases.json'), parse_app_request=parse_app_request,
                              _pending_app_confirmation=('mở netflix', 100.))
        self.assertEqual(pending_confirmation(app, now=88.2), ('Netflix', 12))
        self.assertIsNone(pending_confirmation(app, now=100.5))
        app._pending_app_confirmation = None
        self.assertIsNone(pending_confirmation(app, now=0))
        self.assertIsNone(pending_confirmation(None))

    def test_next_reminder_picks_nearest_pending_future(self):
        rows = [{'state': 'pending', 'due': 300, 'text': 'B'}, {'state': 'pending', 'due': 200, 'text': 'A'},
                {'state': 'cancelled', 'due': 150, 'text': 'X'}, {'state': 'pending', 'due': 50, 'text': 'cũ'}]
        self.assertEqual(next_reminder(rows, 100), (200, 'A', 1))
        self.assertIsNone(next_reminder(rows, 400))

    def test_heard_queue_is_ram_only_and_keeps_newest(self):
        commands = DesktopCommands()
        for i in range(12): commands.note_heard(f'lệnh {i}')
        commands.note_heard('  ')
        items = [commands.heard.get_nowait() for _ in range(commands.heard.qsize())]
        self.assertEqual(items, [f'lệnh {i}' for i in range(4, 12)])


class NoTray:
    available = False
    def __init__(self, events): pass
    def start(self): pass
    def close(self): return True


class HomePanelTests(unittest.TestCase):
    """Dựng cửa sổ thật (ẩn), phiên giả lập; lệnh chỉ ghi vào danh sách, không chạy."""
    def setUp(self):
        import ai_pc_desktop, run_ai_pc
        patcher = patch.object(ai_pc_desktop, 'NativeTray', NoTray); patcher.start(); self.addCleanup(patcher.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.enterContext(patch('ai_pc_startup.status', return_value={'state':'DISABLED'}))
        self.panel = ai_pc_desktop.DesktopPanel(run_ai_pc); self.panel.window.withdraw()
        self.addCleanup(self.panel.window.destroy)
        self.center = self.panel.center
        self.center.quick = QuickStore(Path(self.temp.name)/'ui.json')
        self.sent = []
        commands = DesktopCommands(); commands.send_text = lambda text, **k: self.sent.append(text) or True
        self.app = SimpleNamespace(
            DESKTOP_COMMANDS=commands, KIDS=SimpleNamespace(active=False),
            SPEECH_OUTPUT=SimpleNamespace(busy=False, last_synthesis={'provider': 'Google Translate TTS (vi)'}),
            DIAGNOSTICS=SimpleNamespace(values={}), CAPTURE_OWNER=SimpleNamespace(snapshot=lambda: {'state': 'READY', 'rms': 900.}),
            APP_VOCABULARY=AliasStore(ROOT/'smart_tv_app_aliases.json'), parse_app_request=parse_app_request,
            _pending_app_confirmation=None)
        self.panel.session.app = self.app
        self.panel.session.thread = SimpleNamespace(is_alive=lambda: True)

    def test_voice_commands_and_replies_appear_in_order(self):
        self.app.DESKTOP_COMMANDS.note_heard('mở YouTube'); self.app.DESKTOP_COMMANDS.responses.put_nowait('Đã mở YouTube.')
        self.assertEqual(self.center.tick(), 'Sẵn sàng nghe “meo meo”')
        self.assertEqual([(w, t) for _, w, t in self.center.history.rows], [('you', 'mở YouTube'), ('meo', 'Đã mở YouTube.')])
        self.assertIn('Anh: mở YouTube', self.center.reply.get('1.0', 'end'))
        self.assertEqual(self.center.voice_text.get(), 'Giọng: Google')

    def test_confirmation_card_buttons_send_answers_through_typed_path(self):
        self.center.tick(); self.assertFalse(self.center.confirm.winfo_ismapped() or self.center.confirm.grid_info())
        self.app._pending_app_confirmation = ('mở netflix', time.monotonic()+10)
        self.center.tick()
        self.assertTrue(self.center.confirm.grid_info())
        self.assertIn('Netflix', self.center.confirm_text.get())
        self.center.answer('đúng rồi'); self.center.answer('không')
        self.assertEqual(self.sent, ['đúng rồi', 'không'])

    def test_quick_button_and_entry_submit(self):
        self.center.submit('mở OLM')
        self.center.entry.insert(0, '25 nhân 4'); self.center.submit()
        self.assertEqual(self.sent, ['mở OLM', '25 nhân 4'])
        self.assertEqual(self.center.entry.get(), '')

    def test_kids_lock_clears_history_and_hides_confirmation(self):
        self.center.history.add('you', 'ghi chú riêng')
        self.app._pending_app_confirmation = ('mở netflix', time.monotonic()+10)
        self.app.KIDS.active = True
        self.app.DESKTOP_COMMANDS.responses.put_nowait('dữ liệu người lớn')
        self.center.tick()
        self.assertEqual(len(self.center.history.rows), 0)
        self.assertFalse(self.center.confirm.grid_info())
        self.assertNotIn('dữ liệu người lớn', self.center.reply.get('1.0', 'end'))

    def test_stop_reading_only_while_speaking(self):
        self.center.tick(); self.assertFalse(self.center.stop_reading.grid_info())
        self.app.SPEECH_OUTPUT.busy = True; self.center.tick()
        self.assertTrue(self.center.stop_reading.grid_info())


if __name__ == '__main__':
    unittest.main()
