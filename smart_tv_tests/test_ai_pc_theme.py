"""Giao diện: Sun Valley nếu có, giao diện cũ nếu thiếu; màu thẻ không bị ghi đè."""
import builtins
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import ai_pc_theme


class ThemeTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk(); self.root.withdraw(); self.addCleanup(self.root.destroy)

    def test_custom_card_colors_survive_later_style_changes(self):
        ai_pc_theme.apply(self.root)
        frame = tk.Frame(self.root, bg='#ff0000'); frame.pack()
        card = ai_pc_theme.card(self.root); card.pack()
        self.root.update()
        ttk.Style(self.root).configure('Later.TLabel', foreground='red'); self.root.update()
        self.assertEqual((frame.cget('bg'), card.cget('bg')), ('#ff0000', ai_pc_theme.CARD))

    def test_app_styles_exist_in_active_theme(self):
        name = ai_pc_theme.apply(self.root)
        self.assertIn(name, ('sun-valley', 'clam'))
        for style in ('Accent.TButton', 'Quiet.TButton', 'Link.TButton', 'Chip.TButton', 'Command.TEntry', 'Mic.Horizontal.TProgressbar'):
            ttk.Button(self.root, style=style) if style.endswith('TButton') else None
        ttk.Entry(self.root, style='Command.TEntry'); ttk.Progressbar(self.root, style='Mic.Horizontal.TProgressbar')
        self.root.update()

    def test_missing_sun_valley_falls_back_to_clam(self):
        real_import = builtins.__import__
        def no_sv(name, *args, **kwargs):
            if name == 'sv_ttk': raise ImportError('not installed')
            return real_import(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=no_sv):
            self.assertEqual(ai_pc_theme.apply(self.root), 'clam')
        self.assertEqual(ttk.Style(self.root).theme_use(), 'clam')
        ttk.Button(self.root, text='x', style='Chip.TButton').pack(); self.root.update()


if __name__ == '__main__':
    unittest.main()
