"""RAM-only local contact chooser; no default selection, persistence or logging."""
import threading
import time


class ChatChoiceDialog:
    def __init__(self, *, clock=time.monotonic, ui_factory=None):
        self.clock = clock
        self.ui_factory = ui_factory
        self._cancel = threading.Event()
        self._ready = threading.Event()
        self._thread = None
        self._lock = threading.RLock()

    @property
    def visible(self):
        with self._lock:
            return (self._ready.is_set() and not self._cancel.is_set()
                    and self._thread is not None and self._thread.is_alive())

    def show(self, candidates, on_select, *, ttl=45):
        self.close()
        if not candidates or len(candidates) > 20:
            return False
        cancelled, ready = threading.Event(), threading.Event()
        with self._lock:
            self._cancel, self._ready = cancelled, ready
            self._thread = threading.Thread(
                target=self._run, args=(tuple(candidates), on_select, cancelled, ready, self.clock()+ttl),
                name='chat-owner-choice', daemon=True)
            self._thread.start()
        ready.wait(1)
        visible = self.visible
        if not visible:
            cancelled.set()
        return visible

    def close(self):
        with self._lock:
            self._cancel.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1)

    def _run(self, candidates, on_select, cancelled, ready, expires):
        window = None
        try:
            if cancelled.is_set() or self.clock() >= expires:
                return
            if self.ui_factory is None:
                import tkinter as ui
            else:
                ui = self.ui_factory()
            window = ui.Tk()
            if cancelled.is_set() or self.clock() >= expires:
                return
            window.title('meo meo - Chọn cuộc trò chuyện')
            ui.Label(window, text='Chọn đúng liên hệ. Trợ lý chỉ mở chat, không gửi tin nhắn.').pack(padx=16, pady=10)
            rows = ui.Listbox(window, width=55, height=min(12, len(candidates)), exportselection=False)
            for index, candidate in enumerate(candidates, 1):
                rows.insert('end', f'{index}. {candidate.name}')
            rows.pack(padx=16, pady=4)
            # No selection_set and no invocation: the owner must select a row.
            def choose():
                if cancelled.is_set() or self.clock() >= expires:
                    return
                selected = rows.curselection()
                if len(selected) != 1 or not 0 <= selected[0] < len(candidates):
                    return
                on_select(selected[0]+1)
                cancelled.set()
            ui.Button(window, text='Mở cuộc trò chuyện đã chọn', command=choose).pack(padx=16, pady=8)
            ui.Button(window, text='Hủy', command=cancelled.set).pack(padx=16, pady=4)
            window.protocol('WM_DELETE_WINDOW', cancelled.set)
            def poll():
                if cancelled.is_set() or self.clock() >= expires:
                    cancelled.set()
                    window.destroy()
                else:
                    window.after(100, poll)
            window.after(100, poll)
            ready.set()
            window.mainloop()
        except Exception:
            # Neither Tk exceptions nor private contact labels belong in logs.
            cancelled.set()
            ready.set()
        finally:
            cancelled.set()
            ready.set()
            if window is not None:
                try:
                    window.destroy()
                except Exception:
                    pass
