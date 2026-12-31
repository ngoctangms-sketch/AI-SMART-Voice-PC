"""Test the local chooser with a fake toolkit: no real windows/contacts opened."""
import contextlib
import io
import threading
import unittest
from unittest.mock import Mock
from smart_tv_chat import ChatCandidate
from smart_tv_chat_choice import ChatChoiceDialog


class FakeWidget:
    def pack(self, **kwargs): pass


class FakeRows(FakeWidget):
    def __init__(self):
        self.labels=[]
        self.selected=()
    def insert(self, position, text): self.labels.append(text)
    def curselection(self): return self.selected


class FakeWindow:
    def __init__(self, ui): self.ui=ui;self.destroyed=False
    def title(self, text): self.caption=text
    def protocol(self, name, callback): self.close_action=callback
    def after(self, delay, callback): self.poll=callback
    def destroy(self): self.destroyed=True
    def mainloop(self): self.ui.plan(self.ui)


class FakeUi:
    def __init__(self, plan): self.plan=plan;self.buttons=[];self.rows=FakeRows()
    def Tk(self): self.window=FakeWindow(self);return self.window
    def Label(self, *args, **kwargs): return FakeWidget()
    def Listbox(self, *args, **kwargs): return self.rows
    def Button(self, *args, command, **kwargs): self.buttons.append(command);return FakeWidget()


class LocalChooserTests(unittest.TestCase):
    def setUp(self):
        self.candidates=(ChatCandidate('private-token1','Sang Nguyễn',True),ChatCandidate('private-token2','Sáng Nguyễn',True))

    def run_chooser(self, plan, *, expires=200, cancelled=None):
        ui=FakeUi(plan)
        dialog=ChatChoiceDialog(clock=lambda:100,ui_factory=lambda:ui)
        cancelled=cancelled or threading.Event()
        callback=Mock()
        dialog._run(self.candidates,callback,cancelled,threading.Event(),expires)
        return ui,callback

    def test_displayed_number_maps_exactly_to_selected_candidate_not_first_result(self):
        def select(ui):
            self.assertEqual(ui.rows.labels,['1. Sang Nguyễn','2. Sáng Nguyễn'])
            ui.rows.selected=(1,)
            ui.buttons[0]()
        _,callback=self.run_chooser(select)
        callback.assert_called_once_with(2)

    def test_no_default_selection_or_automatic_open(self):
        _,callback=self.run_chooser(lambda ui:ui.buttons[0]())
        callback.assert_not_called()

    def test_double_click_or_repeated_button_does_not_select_twice(self):
        def twice(ui):
            ui.rows.selected=(0,)
            ui.buttons[0]();ui.buttons[0]()
        _,callback=self.run_chooser(twice)
        callback.assert_called_once_with(1)

    def test_expired_choice_never_calls_open(self):
        def select(ui):
            ui.rows.selected=(0,)
            ui.buttons[0]();ui.window.poll()
        ui,callback=self.run_chooser(select,expires=99)
        callback.assert_not_called()
        self.assertFalse(hasattr(ui,'window'))

    def test_cancelled_or_closed_choice_never_calls_open(self):
        def select(ui):
            ui.window.close_action()
            ui.rows.selected=(0,)
            ui.buttons[0]()
        _,callback=self.run_chooser(select)
        callback.assert_not_called()

    def test_bad_selection_index_cannot_open_any_contact(self):
        def select(ui):
            ui.rows.selected=(99,)
            ui.buttons[0]()
        _,callback=self.run_chooser(select)
        callback.assert_not_called()

    def test_ui_failure_does_not_log_private_contact_or_token(self):
        def fail(): raise RuntimeError('private-token1 Sang Nguyễn private-conversation')
        dialog=ChatChoiceDialog(clock=lambda:100,ui_factory=fail)
        cancelled,ready=threading.Event(),threading.Event()
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            dialog._run(self.candidates,Mock(),cancelled,ready,200)
        self.assertEqual(capture.getvalue(),'')
        self.assertTrue(cancelled.is_set());self.assertTrue(ready.is_set())

    def test_owned_fake_ui_thread_finishes_and_is_joined(self):
        dialog=ChatChoiceDialog(ui_factory=lambda:FakeUi(lambda ui:ui.window.close_action()))
        dialog.show(self.candidates,Mock())
        dialog.close()
        self.assertFalse(dialog.visible)
        self.assertFalse(dialog._thread.is_alive())

    def test_empty_or_oversized_candidate_list_does_not_create_ui(self):
        factory=Mock()
        dialog=ChatChoiceDialog(ui_factory=factory)
        self.assertFalse(dialog.show((),Mock()))
        self.assertFalse(dialog.show(self.candidates*11,Mock()))
        factory.assert_not_called()
