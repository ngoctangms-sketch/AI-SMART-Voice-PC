"""Tab Việc & tài liệu: tự tải, thêm/sửa/hủy nhắc việc, bản nháp mới. Kho dữ liệu tạm, không đụng dữ liệu thật."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_pc_organizer import Organizer, VIETNAM


class NoTray:
    available = False
    def __init__(self, events): pass
    def start(self): pass
    def close(self): return True


class TasksPageTests(unittest.TestCase):
    def setUp(self):
        import ai_pc_desktop, run_ai_pc
        patcher = patch.object(ai_pc_desktop, 'NativeTray', NoTray); patcher.start(); self.addCleanup(patcher.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.enterContext(patch('ai_pc_startup.status', return_value={'state':'DISABLED'}))
        self.panel = ai_pc_desktop.DesktopPanel(run_ai_pc); self.panel.window.withdraw()
        self.addCleanup(self.panel.window.destroy)
        self.page = self.panel.productivity_page
        self.page.store = Organizer(Path(self.temp.name))
        now = datetime.now(VIETNAM)
        self.page.store.add_reminder('uống thuốc', now+timedelta(hours=2), now)
        self.gone = self.page.store.add_reminder('đã hủy', now+timedelta(hours=1), now); self.page.store.cancel(self.gone)

    def open_tab(self):
        self.panel.tabs.select(self.page.page); self.panel.window.update()

    def test_opening_tab_loads_pending_only_by_default(self):
        self.open_tab()
        texts = [self.page.reminders.item(i, 'values')[1] for i in self.page.reminders.get_children()]
        self.assertEqual(texts, ['uống thuốc'])
        self.page.show_all.set(True); self.page.refresh_reminders()
        self.assertEqual(len(self.page.reminders.get_children()), 2)

    def test_new_reminder_from_dialog(self):
        with patch.object(self.page, 'reminder_dialog', return_value=('gọi điện cho mẹ', 'sau 30 phút')):
            self.page.new_reminder()
        self.assertIn('gọi điện cho mẹ', [r['text'] for r in self.page.store.reminders()])
        self.assertIn('Đã hẹn', self.panel.notice.get())

    def test_bad_time_is_explained_and_nothing_saved(self):
        with patch.object(self.page, 'reminder_dialog', return_value=('x', 'hôm qua')):
            self.page.new_reminder()
        self.assertEqual(len(self.page.store.reminders()), 2)
        self.assertNotIn('Đã hẹn', self.panel.notice.get())

    def test_edit_text_only_keeps_time_then_reschedule(self):
        self.open_tab()
        row = next(r for r in self.page.store.reminders() if r['text'] == 'uống thuốc')
        self.page.reminders.selection_set(str(row['id']))
        when = datetime.fromtimestamp(row['due'], VIETNAM).strftime('%H:%M')
        with patch.object(self.page, 'reminder_dialog', return_value=('uống thuốc tối', when)):
            self.page.edit_selected()
        after = next(r for r in self.page.store.reminders() if r['id'] == row['id'])
        self.assertEqual((after['text'], after['due']), ('uống thuốc tối', row['due']))
        self.page.reminders.selection_set(str(row['id']))
        with patch.object(self.page, 'reminder_dialog', return_value=('uống thuốc tối', 'sau 10 phút')):
            self.page.edit_selected()
        self.assertLess(next(r for r in self.page.store.reminders() if r['id'] == row['id'])['due'], row['due'])

    def test_cancel_asks_first(self):
        self.open_tab()
        row = next(r for r in self.page.store.reminders() if r['text'] == 'uống thuốc')
        self.page.reminders.selection_set(str(row['id']))
        with patch('ai_pc_productivity_ui.messagebox.askyesno', return_value=False): self.page.cancel()
        self.assertEqual(next(r for r in self.page.store.reminders() if r['id'] == row['id'])['state'], 'pending')
        with patch('ai_pc_productivity_ui.messagebox.askyesno', return_value=True): self.page.cancel()
        self.assertEqual(next(r for r in self.page.store.reminders() if r['id'] == row['id'])['state'], 'cancelled')

    def test_new_draft_save_and_unsaved_guard(self):
        identity = self.page.store.create_draft('Ghi chú A')
        self.page.refresh_drafts(select=identity)
        self.page.editor.insert('1.0', 'mua sữa'); self.page.save_draft()
        self.assertEqual(self.page.store.draft(identity)['body'], 'mua sữa')
        other = self.page.store.create_draft('Ghi chú B'); self.page.refresh_drafts(select=identity)
        self.page.editor.insert('end', ' và bánh')
        self.page.draft_box.selection_clear(0, 'end'); self.page.draft_box.selection_set(0)  # B mới nhất ở đầu
        with patch('ai_pc_productivity_ui.messagebox.askyesno', return_value=False): self.page.select_draft()
        self.assertEqual(self.page.draft['id'], identity)  # giữ bản đang sửa
        with patch('ai_pc_productivity_ui.messagebox.askyesno', return_value=True): self.page.select_draft()
        self.assertEqual(self.page.draft['id'], other)

    def test_kids_lock_hides_and_blocks(self):
        self.open_tab()
        with patch.object(self.panel, 'locked', return_value=True):
            self.page.privacy_tick()
            self.assertEqual(self.page.reminders.get_children(), ())
            with patch.object(self.page, 'reminder_dialog') as dialog:
                self.page.new_reminder(); dialog.assert_not_called()


if __name__ == '__main__':
    unittest.main()
