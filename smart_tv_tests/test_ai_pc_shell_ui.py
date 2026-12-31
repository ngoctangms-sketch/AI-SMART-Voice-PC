"""Khung cửa sổ: thanh điều hướng trái, tiêu đề trang, biểu tượng. Cửa sổ ẩn, không mic, không icon khay."""
import unittest
from unittest.mock import patch


class NoTray:
    available = False
    def __init__(self, events): pass
    def start(self): pass
    def close(self): return True


class ShellTests(unittest.TestCase):
    def setUp(self):
        import ai_pc_desktop, run_ai_pc
        patcher = patch.object(ai_pc_desktop, 'NativeTray', NoTray); patcher.start(); self.addCleanup(patcher.stop)
        self.enterContext(patch('ai_pc_startup.status', return_value={'state':'DISABLED'}))
        self.panel = ai_pc_desktop.DesktopPanel(run_ai_pc); self.panel.window.withdraw()
        self.addCleanup(self.panel.window.destroy)

    def test_nav_items_switch_pages_and_title(self):
        pages = [page for page, _ in self.panel.nav_items]
        self.assertEqual([self.panel.tabs.tab(p, 'text') for p in pages], ['Trang chính', 'Việc & tài liệu', 'Cài đặt'])
        for page, item in reversed(self.panel.nav_items):
            item['command'](); self.panel._sync_nav()
            self.assertEqual(self.panel.tabs.select(), str(page))
            self.assertEqual(self.panel.page_title.get(), self.panel.tabs.tab(page, 'text'))
            self.assertEqual([i['selected'] for _, i in self.panel.nav_items], [p == page for p, _ in self.panel.nav_items])

    def test_tab_strip_is_hidden(self):
        from tkinter import ttk
        layout = ttk.Style(self.panel.window).layout('Nav.TNotebook.Tab')
        self.assertNotIn('tab', str(layout).lower().replace('nav.tnotebook.tab', ''))

    def test_bottom_items_call_parent_hide_and_quit(self):
        calls = []
        with patch.object(self.panel.center, 'parent_dialog', lambda: calls.append('parent')), \
             patch.object(self.panel, 'hide', lambda: calls.append('hide')), \
             patch.object(self.panel, 'quit', lambda: calls.append('quit')):
            for item in self.panel.nav_bottom:
                item['command']()
        self.assertEqual(calls, ['parent', 'hide', 'quit'])

    def test_hover_and_selection_colors(self):
        from ai_pc_theme import ACCENT, SIDEBAR, NAV_HOVER
        page, item = self.panel.nav_items[1]
        self.panel.tabs.select(self.panel.home); self.panel._sync_nav()
        item['paint'](True); self.assertEqual(item['row'].cget('bg'), NAV_HOVER)
        item['paint'](False); self.assertEqual((item['row'].cget('bg'), item['mark'].cget('bg')), (SIDEBAR, SIDEBAR))
        self.panel.tabs.select(page); self.panel._sync_nav()
        self.assertEqual((item['row'].cget('bg'), item['mark'].cget('bg')), (NAV_HOVER, ACCENT))

    def test_two_windows_each_keep_their_logo(self):
        import ai_pc_desktop, run_ai_pc
        other = ai_pc_desktop.DesktopPanel(run_ai_pc); other.window.withdraw(); self.addCleanup(other.window.destroy)
        self.assertIsNotNone(other.logo); self.assertIsNotNone(self.panel.logo)

    def test_icon_assets_present(self):
        root = self.panel.directory/'assets'
        self.assertTrue((root/'meomeo.ico').exists() and (root/'meomeo_40.png').exists())


if __name__ == '__main__':
    unittest.main()
