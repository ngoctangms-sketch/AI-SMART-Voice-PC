"""AI PC desktop panel. Tk stays on the main thread; bounded jobs never touch Tk."""
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk,messagebox

from ai_pc_product import PRODUCT_NAME,VERSION
from ai_pc_session import DesktopSession
from ai_pc_settings import read_settings,save_settings,input_devices,selected_microphone
from ai_pc_health import export
from ai_pc_tray import NativeTray


class DesktopPanel:
    def __init__(self,launcher,*,autostart=False,instance=None):
        self.launcher=launcher;self.directory=launcher.ROOT
        self.autostart=autostart;self.instance=instance;self.auto_pending=autostart
        self.session=DesktopSession(launcher);self.events=queue.Queue()
        self.session.quiet_start=autostart
        self.job=None;self.closing=False;self.receipt=None;self.preview=None
        self.config,self.config_hash=read_settings(self.directory)
        self.devices=[('Tự động',None)]
        self.window=tk.Tk();self.window.title('Meo Meo · AI PC')
        width = min(1120, self.window.winfo_screenwidth() - 32)
        height = min(760, self.window.winfo_screenheight() - 80)
        self.window.geometry(f'{width}x{height}')
        self.window.minsize(min(width, 900), min(height, 620))
        self._theme()
        self.status = tk.StringVar(value='Đang kiểm tra phiên…')
        self.notice = tk.StringVar(value='Nhấn Bắt đầu trợ lý để dùng giọng nói hoặc nhập lệnh.')
        # Bố cục kiểu Windows 11: thanh điều hướng trái + vùng nội dung có tiêu đề trang.
        self.window.columnconfigure(1, weight=1); self.window.rowconfigure(0, weight=1)
        content = ttk.Frame(self.window, padding=(28, 18, 28, 10))
        content.grid(row=0, column=1, sticky='nsew')
        content.columnconfigure(0, weight=1); content.rowconfigure(1, weight=1)
        self.page_title = tk.StringVar(value='Trang chính')
        from ai_pc_theme import DISPLAY
        ttk.Label(content, textvariable=self.page_title, font=(DISPLAY, 22)).grid(row=0, column=0, sticky='w', pady=(0, 14))
        # Notebook giữ nguyên làm bộ chứa trang (mã và test cũ dùng tabs.select/tabs.tab); thanh tab được ẩn.
        self.tabs = ttk.Notebook(content, style='Nav.TNotebook')
        self.tabs.grid(row=1, column=0, sticky='nsew')
        ttk.Label(content, textvariable=self.notice, style='Muted.TLabel',
                  wraplength=width - 320).grid(row=2, column=0, sticky='w', pady=(10, 0))
        self.home = ttk.Frame(self.tabs)
        self.tabs.add(self.home, text='Trang chính')
        from smart_tv_voice_profiles import VoiceSelectionManager
        self.voice=VoiceSelectionManager(self.directory/'smart_tv_voice_profiles.json',self.config['tts_voice'],self.config.get('tts_google_fallback_enabled') is True)
        self.apply_pending=None
        self._home()
        from ai_pc_productivity_ui import ProductivityPage
        self.productivity_page=ProductivityPage(self)
        from ai_pc_settings_ui import SettingsPage
        self.settings_page=SettingsPage(self)
        self._sidebar()
        self.tabs.bind('<<NotebookTabChanged>>', lambda event: self._sync_nav(), add='+')
        self._sync_nav()
        self._window_chrome()
        self.window.after(120, self._caption_color)
        self.tray=NativeTray(self.events);self.tray.start()
        self.window.protocol('WM_DELETE_WINDOW',self.hide)
        self.window.after(150,self.poll)
        self.run_job('devices',self._device_list)

    def _theme(self):
        import ai_pc_theme
        self.theme_name=ai_pc_theme.apply(self.window)

    # ------------------------------------------------------------ khung cửa sổ
    NAV=(('\ue80f','Trang chính','home'),('\ue9d5','Việc & tài liệu','tasks'),('\ue713','Cài đặt','settings'))

    def _sidebar(self):
        from ai_pc_theme import SIDEBAR,INK,MUTED,heading,font
        bar = self.sidebar = tk.Frame(self.window, bg=SIDEBAR, width=236)
        bar.grid(row=0, column=0, sticky='ns'); bar.grid_propagate(False); bar.pack_propagate(False)
        brand = tk.Frame(bar, bg=SIDEBAR); brand.pack(fill='x', padx=18, pady=(20, 22))
        self.logo = None
        try:self.logo = tk.PhotoImage(master=self.window, file=str(self.directory/'assets'/'meomeo_40.png'))
        except (tk.TclError, OSError):pass
        if self.logo is not None:tk.Label(brand, image=self.logo, bg=SIDEBAR).pack(side='left', padx=(0, 12))
        names = tk.Frame(brand, bg=SIDEBAR); names.pack(side='left')
        tk.Label(names, text='Meo Meo', font=heading(15), fg=INK, bg=SIDEBAR).pack(anchor='w')
        tk.Label(names, text='AI PC '+VERSION, font=font(9), fg=MUTED, bg=SIDEBAR).pack(anchor='w')
        pages = {'home': self.home, 'tasks': self.productivity_page.page, 'settings': self.settings_page.page}
        self.nav_items = []
        for glyph, text, key in self.NAV:
            page = pages[key]
            self.nav_items.append((page, self._nav_item(bar, glyph, text, lambda p=page: self.tabs.select(p))))
        bottom = tk.Frame(bar, bg=SIDEBAR); bottom.pack(side='bottom', fill='x', pady=(0, 14))
        self.nav_bottom = []
        for glyph, text, command in (('\ue8d7', 'Phụ huynh', lambda: self.center.parent_dialog()),
                                     ('\ue921', 'Ẩn xuống khay', lambda: self.hide()), ('\ue7e8', 'Thoát AI PC', lambda: self.quit())):
            self.nav_bottom.append(self._nav_item(bottom, glyph, text, command))

    def _nav_item(self, parent, glyph, text, command):
        """Một dòng điều hướng: vạch chọn + biểu tượng Fluent + chữ; đổi nền khi rê chuột."""
        from ai_pc_theme import SIDEBAR,NAV_HOVER,ACCENT,INK,ICONS,font
        row = tk.Frame(parent, bg=SIDEBAR, cursor='hand2'); row.pack(fill='x', padx=8, pady=1)
        mark = tk.Frame(row, bg=SIDEBAR, width=3, height=18); mark.pack(side='left', padx=(2, 0)); mark.pack_propagate(False)
        icon = tk.Label(row, text=glyph, font=(ICONS, 13), fg=INK, bg=SIDEBAR, width=2)
        icon.pack(side='left', padx=(10, 8), pady=9)
        label = tk.Label(row, text=text, font=font(10), fg=INK, bg=SIDEBAR, anchor='w')
        label.pack(side='left', fill='x', expand=True)
        item = {'row': row, 'mark': mark, 'parts': (row, icon, label), 'selected': False, 'command': command}
        def paint(hover=False):
            bg = NAV_HOVER if hover or item['selected'] else SIDEBAR
            for widget in item['parts']:widget.configure(bg=bg)
            mark.configure(bg=ACCENT if item['selected'] else bg)
        item['paint'] = paint
        for widget in item['parts']:
            widget.bind('<Enter>', lambda event: paint(True))
            widget.bind('<Leave>', lambda event: paint(False))
            widget.bind('<Button-1>', lambda event: command())
        paint()
        return item

    def _sync_nav(self):
        try:current = self.tabs.select()
        except tk.TclError:return
        for page, item in getattr(self, 'nav_items', ()):
            item['selected'] = current == str(page); item['paint']()
        if current:self.page_title.set(self.tabs.tab(current, 'text'))

    def _window_chrome(self):
        """Biểu tượng Meo Meo cho cửa sổ; thanh tiêu đề Windows 11 cùng màu thanh bên. Lỗi thì bỏ qua."""
        from ai_pc_theme import SIDEBAR
        icon = self.directory/'assets'/'meomeo.ico'
        try:
            if icon.exists():self.window.iconbitmap(default=str(icon))
        except tk.TclError:pass

    def _caption_color(self):
        """Thanh tiêu đề Windows 11 cùng màu thanh bên (cần cửa sổ đã hiện). Lỗi thì bỏ qua."""
        from ai_pc_theme import SIDEBAR
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.window.winfo_id())
            r, g, b = (int(SIDEBAR[i:i+2], 16) for i in (1, 3, 5))
            color = ctypes.c_uint(r | g << 8 | b << 16)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)  # DWMWA_CAPTION_COLOR
        except (OSError, AttributeError, ValueError):pass

    def label(self,parent,text,**kwargs):
        widget=ttk.Label(parent,text=text,wraplength=790,**kwargs);widget.pack(anchor='w',pady=(0,12));return widget

    def _home(self):
        from ai_pc_center import ControlCenter
        self.center=ControlCenter(self)

    def locked(self):
        from smart_tv_parent import ParentGate
        return ParentGate(self.directory).locked() or bool(self.session.app and self.session.app.KIDS.active)

    def editable(self,*,audio=False):
        if self.locked():self.notice.set('Chế độ trẻ em đang khóa cài đặt. Phụ huynh dùng F9 tại console.');return False
        if self.session.running:self.notice.set('Thoát phiên AI PC của cửa sổ này trước khi đổi cấu hình hoặc thử âm thanh.');return False
        if audio and self.launcher.another_assistant_running():
            self.notice.set('Phiên trợ lý khác đang dùng âm thanh. Chưa chạy thử để tránh tranh microphone/loa.');return False
        if self.job and self.job.is_alive():self.notice.set('Đợi thao tác hiện tại hoàn tất.');return False
        return True

    def _device_list(self):
        import sounddevice as sd
        from ai_pc_devices import refresh_devices
        refresh_devices(sd)
        return input_devices(sd)

    def refresh_inputs(self):
        if self.editable():self.run_job('devices',self._device_list)

    def run_job(self,kind,fn):
        if self.job and self.job.is_alive():return False
        def work():
            try:self.events.put((kind,fn()))
            except Exception as exc:self.events.put(('error','Thao tác '+kind+' lỗi: '+type(exc).__name__))
        self.job=threading.Thread(target=work,name='ai-pc-panel-'+kind,daemon=False);self.job.start();return True

    def start(self):
        if self.job and self.job.is_alive():self.notice.set('Đợi thao tác hiện tại hoàn tất.');return
        try:
            ok,message=self.session.start()
            self.notice.set('' if ok else message)
        except Exception as exc:self.notice.set('Chưa khởi động: '+type(exc).__name__)

    def command(self,action):
        if self.session.command(action):self.notice.set('Đã gửi thao tác đến phiên AI PC của cửa sổ này.')
        else:self.notice.set('Cửa sổ này chưa có phiên đang chạy; không thao tác vào phiên khác.')

    def toggle_pause(self):self.command('resume' if self.session.paused else 'pause')

    def sound_settings(self):
        if not self.locked():os.startfile('ms-settings:sound')
        else:self.notice.set('Chế độ trẻ em đang khóa thao tác này.')

    def test_microphone(self):
        if not self.editable(audio=True):return
        microphone=next(v for name,v in self.devices if name==self.mic_var.get())
        self.notice.set('Đang đo mức âm 3 giây; không lưu hoặc gửi bản ghi ra Internet.')
        def measure():
            import numpy as np
            import sounddevice as sd
            from ai_pc_devices import refresh_devices
            refresh_devices(sd)
            index=selected_microphone(sd,microphone)
            if index is None:
                devices=sd.query_devices()
                index=next((i for i,d in enumerate(devices) if d['max_input_channels']>0 and any(s in d['name'].lower() for s in ('hik','camera'))),sd.default.device[0])
            rate=int(sd.query_devices(index,'input')['default_samplerate'])
            levels=[]
            def callback(data,frames,timing,status):
                values=np.frombuffer(data,dtype=np.int16).astype(np.float32)
                if len(values):levels.append(float(np.sqrt(np.mean(values*values))))
            with sd.RawInputStream(device=index,samplerate=rate,channels=1,dtype='int16',callback=callback):time.sleep(3)
            if not levels:raise OSError('No input callbacks')
            return 'Mic có tín hiệu: mức RMS tối đa '+str(round(max(levels)))+'. Nhận lệnh tiếng Việt chưa được xác minh.'
        self.run_job('mic',measure)

    def preview_voice(self):
        if not self.editable(audio=True):return
        self.receipt=None;self.approve_button.configure(state='disabled')
        profile=self.voice_choices[self.voice_var.get()];speed=self.speed.get()
        from smart_tv_natural_audio import VoicePreview
        self.preview=VoicePreview(self.voice,self.directory/'voice_previews')
        self.notice.set('Đang tạo và phát mẫu ngắn. Chỉ xác nhận sau khi anh thực sự nghe rõ.')
        def audition():
            receipt=self.preview.generate(profile,sample=1,speed=speed)
            return self.preview.play(receipt['id'])
        self.run_job('voice',audition)

    def approve_voice(self):
        if not self.editable() or self.receipt is None:return
        if self.receipt.get('playback_process_status')!='PLAYBACK_PROCESS_SUCCESS':return
        actual=self.receipt['actual_profile'];speed=self.receipt['speed']
        if not messagebox.askyesno('Xác nhận giọng thực tế','Anh đã nghe rõ và muốn dùng '+actual+' / '+speed+'?\nChỉ giọng mẫu này được lưu.',parent=self.window):return
        try:
            self.preview.approve(self.receipt['id'],heard_and_approved=True)
            self.notice.set('Đã lưu giọng '+actual+'; áp dụng lần chạy sau.');self.approve_button.configure(state='disabled')
        except Exception as exc:self.notice.set('Chưa lưu giọng: '+type(exc).__name__)

    def diagnose(self):
        if self.run_job('diagnostic',lambda:export(self.directory,mutex_check=self.launcher.another_assistant_running)):
            self.notice.set('Đang kiểm tra nội bộ; không mở microphone.')

    def test_connection(self):
        from ai_pc_health import probe_weather_connection
        if self.locked():return
        self.run_job('internet',probe_weather_connection)

    def show(self):self.window.deiconify();self.window.lift()

    def hide(self):
        if self.tray.available:
            self.window.withdraw()
        else:self.notice.set('Khay hệ thống chưa sẵn sàng. Dùng nút Thoát để đóng an toàn.')

    def quit(self):
        self.closing=True;self.center.stop_camera();self.session.command('stop')
        self.notice.set('Đang đóng tài nguyên của phiên này; không dừng các trợ lý khác.')

    def poll(self):
        for source in (self.events,self.session.events):
            for _ in range(32):
                try:kind,value=source.get_nowait()
                except queue.Empty:break
                if kind=='tray':
                    if value=='show':self.show()
                    elif value=='quit':self.quit()
                    else:self.command(value)
                elif kind=='tray_error':self.show();self.notice.set(value)
                elif kind=='devices':
                    self.devices=[('Tự động',None)]
                    self.devices += [(str(i)+' · '+d['name']+' ['+d['hostapi']+']',d) for i,d in value]
                    self.mic_box.configure(values=[n for n,_ in self.devices])
                    selected=self.config.get('microphone_device')
                    match=next((name for name,d in self.devices if d==selected),None)
                    if match:self.mic_var.set(match)
                    elif selected:
                        name='Thiết bị đã lưu (chưa tìm thấy): '+selected['name']
                        self.devices.append((name,selected));self.mic_box.configure(values=[n for n,_ in self.devices]);self.mic_var.set(name)
                elif kind=='voice':
                    self.receipt=value
                    success=value['playback_process_status']=='PLAYBACK_PROCESS_SUCCESS'
                    self.approve_button.configure(state='normal' if success else 'disabled')
                    self.notice.set('Giọng thực tế: '+value['actual_profile']+' / '+value['speed']+'. '+('Anh nghe rõ thì mới nhấn xác nhận.' if success else 'Player lỗi; chưa cho phép lưu.'))
                elif kind=='local_files':self.productivity_page.accept_search(value)
                elif self.settings_page.handle(kind,value):pass
                elif kind=='diagnostic':
                    path,data=value
                    text='Mã nguồn: '+data['source_integrity']+'\nCấu hình: '+data['configuration']+'\nThư viện thiếu: '+(', '.join(k for k,v in data['dependencies'].items() if not v) or 'Không')+'\nSố đầu vào âm thanh: '+str(data['device_inventory'].get('input_count','Chưa xác định'))+'\nMic và loa thực tế: NOT_VERIFIED\nInternet: NOT_TESTED\n'+ '\n'.join(data.get('suggestions',[]))+'\n\nĐã lưu tại:\n'+str(path)
                    self.health_text.configure(state='normal');self.health_text.delete('1.0','end');self.health_text.insert('1.0',text);self.health_text.configure(state='disabled')
                    self.notice.set('Đã xuất chẩn đoán. Báo cáo chỉ lưu trên máy.')
                else:self.notice.set(value)
        self.productivity_page.privacy_tick()
        center_state=self.center.tick()
        if self.instance is not None and self.instance.requested():self.show()
        if self.auto_pending and not (self.job and self.job.is_alive()):
            self.auto_pending=False
            try:
                ok,message=self.session.start();self.notice.set('' if ok else message)
                if ok:self.hide()
                else:self.show()
            except Exception as exc:self.show();self.notice.set('Chưa tự khởi động: '+type(exc).__name__)
        if self.apply_pending is not None and not self.closing and not self.session.running and not (self.job and self.job.is_alive()):
            self.settings_page.finish_apply()
        if self.closing:
            if not self.session.running and not (self.job and self.job.is_alive()):
                if self.tray.close():self.window.destroy();return
                self.notice.set('Đang chờ khay hệ thống đóng…')
            self.window.after(200,self.poll);return
        try:
            if self.session.running:
                state=center_state
            elif self.launcher.another_assistant_running():state='Phiên meo meo khác đang chạy · AI PC chưa mở microphone'
            else:state='Sẵn sàng khởi động · Chưa mở microphone'
        except OSError:state='Chưa xác định được khóa trợ lý · Chưa mở microphone'
        self.status.set(state);self.center.state_text.set(state)
        running = self.session.running
        if running:
            self.start_button.grid_remove()
            self.pause_button.grid()
        else:
            self.pause_button.grid_remove()
            self.start_button.grid()
        meeting = running and self.session.app is not None and self.session.app.DESKTOP_COMMANDS.meeting.is_set()
        self.pause_button.configure(text='Tiếp tục nghe' if self.session.paused else 'Tạm ngưng nghe',
                                    state='disabled' if meeting else 'normal')
        self.start_button.configure(state='disabled' if self.job and self.job.is_alive() else 'normal')
        self.center.update_controls(running)
        self.window.after(350,self.poll)

    def run(self):self.window.mainloop();return 0


def main(launcher,*,autostart=False):
    from ai_pc_instance import PanelInstance
    instance=PanelInstance()
    try:
        if not instance.primary:return 0
        return DesktopPanel(launcher,autostart=autostart,instance=instance).run()
    finally:instance.close()
