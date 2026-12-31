"""Visible controls and explicit setup actions; no automatic camera or PIN input."""
from collections import deque
from datetime import datetime
import json
import math
import os
from pathlib import Path
import queue
import re
import tempfile
import time
import tkinter as tk
from tkinter import ttk,messagebox
from smart_tv_parent import ParentGate
from ai_pc_presence import PresenceMonitor

LABELS={'STOPPED':'Sẵn sàng khởi động','STARTING':'Đang khởi động','CONNECTING':'Đang kết nối microphone',
        'WAITING_DEVICE':'Đang chờ microphone • cắm lại webcam để tiếp tục',
        'DEVICE_ERROR':'Chưa mở được microphone • kiểm tra thiết bị và quyền truy cập',
        'READY':'Sẵn sàng nghe “meo meo”','PAUSED':'Đã tạm ngưng nghe','MEETING':'Đang họp • mic và giọng đọc đã tạm ngưng',
        'PROCESSING':'Đang nhận diện câu nói','SPEAKING':'Đang chuẩn bị hoặc đọc câu trả lời'}
# G4.9.6: màu, font và thẻ lấy từ ai_pc_theme (Sun Valley hoặc giao diện cũ).
from ai_pc_theme import STATE_COLORS,CARD as WHITE,PAPER,INK,MUTED,ACCENT as TEAL,SOFT,AMBER,YOU,FONT,ICONS,font,heading,card


class SessionHistory:
    """Lệnh và câu trả lời của phiên này. Chỉ trong RAM; xóa khi khóa trẻ em hoặc thoát."""
    def __init__(self,limit=40,clock=lambda:datetime.now().strftime('%H:%M')):
        self.rows=deque(maxlen=limit);self.clock=clock;self.version=0

    def add(self,who,text):
        text=re.sub(r'\s+',' ',str(text)).strip()
        if not text:return False
        self.rows.append((self.clock(),who,text[:500]));self.version+=1;return True

    def clear(self):
        if self.rows:self.rows.clear();self.version+=1


class QuickStore:
    """Nút "Mở nhanh" do anh chọn, lưu trong ai_pc_ui.json. File hỏng thì giữ nguyên và dùng mặc định."""
    DEFAULT=(('YouTube','mở YouTube'),('OLM','mở OLM'),('VTV Go','mở VTV Go'))
    LIMIT=8

    def __init__(self,path):
        self.path=Path(path);self.items=list(self.DEFAULT);self.load_error=False
        try:
            if self.path.exists():
                data=json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(data,dict) or data.get('schema')!=1:raise ValueError('schema')
                self.items=[self.validate(row.get('label'),row.get('command')) for row in data.get('quick',[])][:self.LIMIT]
        except (OSError,ValueError,TypeError,AttributeError):
            self.items=list(self.DEFAULT);self.load_error=True

    @staticmethod
    def validate(label,command):
        if not isinstance(label,str) or not isinstance(command,str):raise ValueError('Tên và lệnh phải là chữ.')
        label,command=label.strip(),re.sub(r'\s+',' ',command).strip()
        if not 1<=len(label)<=20:raise ValueError('Tên nút cần 1–20 ký tự.')
        if not 2<=len(command)<=120:raise ValueError('Lệnh cần 2–120 ký tự.')
        if any(ord(c)<32 for c in label+command):raise ValueError('Lệnh có ký tự không hợp lệ.')
        return label,command

    def add(self,label,command):
        if self.load_error:raise ValueError('File ai_pc_ui.json đang lỗi; sửa hoặc xóa file trước.')
        if len(self.items)>=self.LIMIT:raise ValueError('Tối đa '+str(self.LIMIT)+' nút mở nhanh.')
        self.items.append(self.validate(label,command));self.save()

    def remove(self,index):
        if self.load_error:raise ValueError('File ai_pc_ui.json đang lỗi; sửa hoặc xóa file trước.')
        del self.items[index];self.save()

    def save(self):
        data={'schema':1,'quick':[{'label':l,'command':c} for l,c in self.items]}
        fd,tmp=tempfile.mkstemp(prefix=self.path.name+'.',suffix='.tmp',dir=self.path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump(data,stream,ensure_ascii=False,indent=2)
            os.replace(tmp,self.path)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)


def pending_confirmation(app,now=None):
    """(tên ứng dụng, số giây còn lại) khi AI PC đang hỏi lại trước khi mở; ngược lại None."""
    pending=getattr(app,'_pending_app_confirmation',None) if app is not None else None
    if not isinstance(pending,tuple) or len(pending)<2:return None
    left=pending[1]-(time.monotonic() if now is None else now)
    if left<=0:return None
    name=str(pending[0])
    try:
        request=app.parse_app_request(pending[0],app.APP_VOCABULARY.vocabulary())
        spec=app.APP_VOCABULARY.specs().get(request.target) if request is not None else None
        if spec is not None:name=spec.name
    except Exception:pass
    return name,int(math.ceil(left))


def next_reminder(rows,now):
    """(giờ, nội dung, số mục khác) của nhắc việc đang chờ gần nhất."""
    upcoming=sorted((r for r in rows if r.get('state')=='pending' and r.get('due',0)>=now),key=lambda r:r['due'])
    if not upcoming:return None
    return upcoming[0]['due'],upcoming[0]['text'],len(upcoming)-1


class ControlCenter:
    def __init__(self,panel):
        self.p=panel;self.gate=ParentGate(panel.directory);self.presence=PresenceMonitor()
        self.auth_window=None;self.startup_state=None
        self.history=SessionHistory();self.shown_history=-1;self.quick=QuickStore(panel.directory/'ai_pc_ui.json')
        self.upcoming_checked=0.;self.was_locked=False
        home=panel.home
        home.columnconfigure(0,weight=1);home.rowconfigure(3,weight=1)

        # Thẻ trạng thái: biểu tượng mic trong vòng tròn màu, trạng thái, mức mic, giọng, nút chính.
        bar=card(home,padx=18,pady=14);bar.grid(row=0,column=0,sticky='ew')
        bar.columnconfigure(2,weight=1)
        self.dot=tk.Canvas(bar,width=44,height=44,bg=WHITE,highlightthickness=0);self.dot.grid(row=0,column=0,rowspan=2,padx=(0,14))
        self.dot_id=self.dot.create_oval(2,2,42,42,fill=STATE_COLORS['STOPPED'],outline='')
        self.dot.create_text(22,23,text='\ue720',fill='white',font=(ICONS,15))
        self.state_text=tk.StringVar(value=LABELS['STOPPED'])
        tk.Label(bar,textvariable=self.state_text,bg=WHITE,fg=INK,font=heading(14)).grid(row=0,column=1,columnspan=2,sticky='w')
        meters=tk.Frame(bar,bg=WHITE);meters.grid(row=1,column=1,columnspan=2,sticky='w',pady=(4,0))
        tk.Label(meters,text='Mức mic',bg=WHITE,fg=MUTED).pack(side='left')
        self.level=ttk.Progressbar(meters,maximum=100,length=150,style='Mic.Horizontal.TProgressbar')
        self.level.pack(side='left',padx=(8,16))
        self.voice_text=tk.StringVar(value='')
        tk.Label(meters,textvariable=self.voice_text,bg=WHITE,fg=MUTED).pack(side='left')
        transport=tk.Frame(bar,bg=WHITE);transport.grid(row=0,column=3,sticky='e')
        panel.start_button=ttk.Button(transport,text='Bắt đầu trợ lý',style='Accent.TButton',command=panel.start)
        panel.pause_button=ttk.Button(transport,text='Tạm ngưng nghe',style='Accent.TButton',command=panel.toggle_pause)
        for button in (panel.start_button,panel.pause_button):button.grid(row=0,column=1,sticky='e')
        panel.pause_button.grid_remove()
        self.stop_reading=ttk.Button(transport,text='Dừng đọc',command=lambda:panel.command('stop_reading'))
        self.stop_reading.grid(row=0,column=0,padx=(0,8));self.stop_reading.grid_remove()
        extra=tk.Frame(bar,bg=WHITE);extra.grid(row=1,column=3,sticky='e',pady=(4,0))
        self.meeting_button=ttk.Button(extra,text='Chế độ họp',style='Link.TButton',command=self.meeting)
        self.meeting_button.pack(side='left')
        self.reconnect=ttk.Button(extra,text='Kết nối lại mic',style='Link.TButton',command=lambda:panel.command('retry_mic'))
        self.reconnect.pack(side='left')

        # Ô lệnh và nút mở nhanh.
        composer=card(home,padx=18,pady=14);composer.grid(row=1,column=0,sticky='ew',pady=(12,0))
        composer.columnconfigure(0,weight=1)
        self.entry=ttk.Entry(composer,style='Command.TEntry')
        self.entry.grid(row=0,column=0,sticky='ew')
        self.entry.bind('<Return>',lambda event:self.submit())
        ttk.Button(composer,text='Gửi',style='Accent.TButton',command=self.submit).grid(row=0,column=1,padx=(8,0),sticky='ns')
        self.chips=tk.Frame(composer,bg=WHITE);self.chips.grid(row=1,column=0,columnspan=2,sticky='w',pady=(10,0))
        self.render_chips()

        # Thẻ hỏi lại: hiện khi AI PC chờ xác nhận mở ứng dụng/trang.
        amber=AMBER
        self.confirm=tk.Frame(home,bg=amber,padx=16,pady=10,highlightthickness=1,highlightbackground='#f1d48a');self.confirm.grid(row=2,column=0,sticky='ew',pady=(12,0))
        self.confirm.columnconfigure(0,weight=1)
        self.confirm_text=tk.StringVar()
        tk.Label(self.confirm,textvariable=self.confirm_text,bg=amber,fg=INK,font=font(11,'bold')).grid(row=0,column=0,sticky='w')
        ttk.Button(self.confirm,text='Đúng, mở đi',style='Accent.TButton',command=lambda:self.answer('đúng rồi')).grid(row=0,column=1,padx=(8,0))
        ttk.Button(self.confirm,text='Không',command=lambda:self.answer('không')).grid(row=0,column=2,padx=(8,0))
        self.confirm.grid_remove()

        # Lịch sử phiên: chỉ trong RAM.
        log=card(home,padx=18,pady=14);log.grid(row=3,column=0,sticky='nsew',pady=(12,0))
        log.columnconfigure(0,weight=1);log.rowconfigure(1,weight=1)
        top=tk.Frame(log,bg=WHITE);top.grid(row=0,column=0,columnspan=2,sticky='ew')
        tk.Label(top,text='Phiên này',bg=WHITE,fg=INK,font=heading(12)).pack(side='left')
        tk.Label(top,text='chỉ hiện trên màn hình, không lưu',bg=WHITE,fg=MUTED).pack(side='left',padx=8)
        ttk.Button(top,text='Xóa',style='Link.TButton',command=self.clear_history).pack(side='right')
        self.reply=tk.Text(log,height=6,wrap='word',font=font(11),fg=INK,bg=SOFT,state='disabled',
                           relief='flat',padx=12,pady=8,spacing1=2,spacing3=4,cursor='arrow')
        self.reply.tag_configure('time',foreground='#8a8a8a',font=font(9))
        self.reply.tag_configure('you',foreground=YOU,font=font(11,'bold'))
        self.reply.tag_configure('meo',foreground=INK)
        self.reply.tag_configure('hint',foreground=MUTED,font=font(10,'italic'))
        scroll=ttk.Scrollbar(log,command=self.reply.yview);self.reply.configure(yscrollcommand=scroll.set)
        self.reply.grid(row=1,column=0,sticky='nsew',pady=(6,0));scroll.grid(row=1,column=1,sticky='ns',pady=(6,0))

        # Nhắc việc sắp tới.
        soon=card(home,pady=8);soon.grid(row=4,column=0,sticky='ew',pady=(12,0))
        tk.Label(soon,text='\ue823',font=(ICONS,13),fg=TEAL,bg=WHITE).pack(side='left',padx=(0,10))
        self.upcoming=tk.StringVar(value='')
        tk.Label(soon,textvariable=self.upcoming,bg=WHITE,fg=INK).pack(side='left')
        ttk.Button(soon,text='Xem tất cả',style='Link.TButton',command=self.open_tasks).pack(side='right')
        panel.window.bind('<Control-Return>',lambda event:self.submit())
        panel.window.bind('<Control-Shift-M>',lambda event:self.meeting())
        self.render_history()

    # ---------------------------------------------------------- mở nhanh
    def render_chips(self):
        for child in self.chips.winfo_children():child.destroy()
        tk.Label(self.chips,text='Mở nhanh',bg=WHITE,fg=MUTED).pack(side='left',padx=(0,8))
        for index,(label,command) in enumerate(self.quick.items):
            chip=ttk.Button(self.chips,text=label,style='Chip.TButton',command=lambda c=command:self.submit(c))
            chip.pack(side='left',padx=(0,6))
            chip.bind('<Button-3>',lambda event,i=index:self.chip_menu(event,i))
        if len(self.quick.items)<self.quick.LIMIT:
            ttk.Button(self.chips,text='+ Thêm',style='Link.TButton',command=self.add_chip).pack(side='left')

    def chip_menu(self,event,index):
        menu=tk.Menu(self.p.window,tearoff=False)
        menu.add_command(label='Xóa nút "'+self.quick.items[index][0]+'"',command=lambda:self.remove_chip(index))
        menu.tk_popup(event.x_root,event.y_root)

    def add_chip(self):
        if self.p.locked():self.p.notice.set('Chế độ trẻ em đang khóa thao tác này.');return
        window=tk.Toplevel(self.p.window);window.title('Thêm nút mở nhanh');window.transient(self.p.window);window.resizable(False,False)
        frame=ttk.Frame(window,padding=16);frame.pack()
        label,command=tk.StringVar(),tk.StringVar(value='mở ')
        ttk.Label(frame,text='Tên nút').grid(row=0,column=0,sticky='w',pady=4)
        first=ttk.Entry(frame,textvariable=label,width=34);first.grid(row=0,column=1,pady=4)
        ttk.Label(frame,text='Lệnh gửi').grid(row=1,column=0,sticky='w',pady=4)
        ttk.Entry(frame,textvariable=command,width=34).grid(row=1,column=1,pady=4)
        ttk.Label(frame,text='Ví dụ: tên "Zalo", lệnh "mở Zalo". Nhấn chuột phải vào nút để xóa.',style='Muted.TLabel').grid(row=2,column=0,columnspan=2,sticky='w',pady=(6,8))
        def save():
            try:self.quick.add(label.get(),command.get())
            except (ValueError,OSError) as exc:self.p.notice.set(str(exc) or 'Chưa lưu được nút.');return
            window.destroy();self.render_chips();self.p.notice.set('Đã thêm nút mở nhanh.')
        ttk.Button(frame,text='Lưu',style='Accent.TButton',command=save).grid(row=3,column=1,sticky='e')
        window.bind('<Return>',lambda event:save());first.focus_set()

    def remove_chip(self,index):
        try:self.quick.remove(index)
        except (ValueError,OSError,IndexError) as exc:self.p.notice.set(str(exc) or 'Chưa xóa được nút.');return
        self.render_chips();self.p.notice.set('Đã xóa nút mở nhanh.')

    # ------------------------------------------------------------- lệnh
    def submit(self,command=None):
        text=self.entry.get() if command is None else command
        if not text.strip():
            self.entry.focus_set()
            self.p.notice.set('Nhập lệnh hoặc chọn một nút Mở nhanh.')
        elif self.p.session.submit_text(text):
            if command is None:self.entry.delete(0,'end')
            if not self.p.locked():self.history.add('you',text)
            self.p.notice.set('Đã gửi lệnh.')
        else:
            self.p.notice.set('Bắt đầu trợ lý hoặc kết thúc chế độ họp để gửi lệnh.')
        return 'break'

    def answer(self,text):
        if self.p.session.submit_text(text):self.history.add('you','Trả lời: '+text)
        else:self.p.notice.set('Phiên chưa chạy hoặc đang họp; chưa gửi được câu trả lời.')

    def clear_history(self):
        self.history.clear();self.p.notice.set('Đã xóa lịch sử trên màn hình.')

    def open_tasks(self):
        page=getattr(getattr(self.p,'productivity_page',None),'page',None)
        if page is not None:self.p.tabs.select(page)

    def render_history(self):
        if self.shown_history==self.history.version:return
        self.shown_history=self.history.version
        self.reply.configure(state='normal');self.reply.delete('1.0','end')
        if not self.history.rows:
            self.reply.insert('end','Gọi “meo meo …” hoặc gõ lệnh ở trên. Lệnh và câu trả lời của phiên này sẽ hiện ở đây.','hint')
        for at,who,text in self.history.rows:
            self.reply.insert('end',at+'  ','time')
            self.reply.insert('end',('Anh: ' if who=='you' else 'Meo meo: ')+text+'\n','you' if who=='you' else 'meo')
        self.reply.configure(state='disabled');self.reply.see('end')

    def update_controls(self,running):
        for button in (self.meeting_button,self.reconnect):button.configure(state='normal' if running else 'disabled')

    def meeting(self):
        app=self.p.session.app
        if app is None or not self.p.session.running:self.p.notice.set('Cửa sổ này chưa có phiên đang chạy.');return
        active=app.DESKTOP_COMMANDS.meeting.is_set()
        self.p.command('meeting_off' if active else 'meeting_on')
        if not active:self.stop_camera()
        else:self.p.notice.set('Đã kết thúc chế độ họp. Nhấn Tiếp tục nghe khi sẵn sàng.')

    def parent_dialog(self):
        if self.auth_window is not None and self.auth_window.winfo_exists():self.auth_window.lift();return
        app=self.p.session.app
        gate=app.PARENT_GATE if self.p.session.running and app is not None else self.gate
        new=not gate.configured
        if new and gate.path.exists():self.p.notice.set('File mã phụ huynh không hợp lệ; giữ nguyên để kiểm tra.');return
        window=self.auth_window=tk.Toplevel(self.p.window);window.title('Phụ huynh • nhập tại máy');window.transient(self.p.window)
        window.resizable(False,False)
        ttk.Label(window,text='Thiết lập mã 6–12 chữ số' if new else 'Nhập mã phụ huynh để mở khóa',padding=16).pack()
        first=ttk.Entry(window,show='•',width=30);first.pack(padx=20,pady=6)
        second=ttk.Entry(window,show='•',width=30) if new else None
        if second:second.pack(padx=20,pady=6)
        notice=tk.StringVar(value='Không đọc mã vào microphone.');ttk.Label(window,textvariable=notice,padding=12).pack()
        if app is not None and self.p.session.running and app.PARENT_CONSOLE is not None:
            app.PARENT_CONSOLE.prompting.set();app.invalidate_pending_answer()
        def close():
            first.delete(0,'end')
            if second:second.delete(0,'end')
            if app is not None and app.PARENT_CONSOLE is not None:app.PARENT_CONSOLE.prompting.clear()
            window.destroy();self.auth_window=None
        def confirm():
            pin=first.get();confirmation=second.get() if second else None
            first.delete(0,'end')
            if second:second.delete(0,'end')
            try:
                if new:
                    gate.setup(pin,confirmation);self.p.notice.set('Đã thiết lập mã tại máy. Nhấn Bắt đầu trợ lý.');close()
                elif gate.authenticate(pin):
                    if app is not None and self.p.session.running and app.PARENT_CONSOLE is not None:
                        app.PARENT_CONSOLE.authorized.set()
                    elif gate.consume_unlock():gate.store_lock(False)
                    self.p.notice.set('Đã xác thực phụ huynh tại máy.');close()
                else:notice.set('Mã chưa hợp lệ hoặc đang tạm khóa 60 giây.')
            except (ValueError,OSError):notice.set('Chưa lưu/xác thực được. Kiểm tra mã và nhập lại.')
            finally:del pin,confirmation
        ttk.Button(window,text='Xác nhận',command=confirm).pack(pady=12)
        window.protocol('WM_DELETE_WINDOW',close);first.focus_set()

    def startup(self,action):
        if self.p.locked():self.p.notice.set('Phụ huynh cần mở khóa trước.');return
        from ai_pc_startup import status,enable,disable,restore_previous
        try:
            before=status(self.p.directory)
            if action!='check':
                if not messagebox.askyesno('Startup AI PC','Áp dụng thay đổi Startup cho tài khoản Windows này?\nKhông dừng phiên đang chạy.',parent=self.p.window):return
                if action=='enable':enable(self.p.directory,expected=before['current'])
                elif action=='disable':disable(self.p.directory)
                else:restore_previous(self.p.directory)
            value=status(self.p.directory)
            self.startup_label.set({'ENABLED':'Đã bật: bản AI PC trong thư mục này.','DISABLED':'Chưa bật tự khởi động.','OTHER_VERSION':'Startup đang trỏ đến phiên bản khác.'}[value['state']])
        except Exception as exc:self.p.notice.set('Chưa đổi Startup: '+type(exc).__name__)

    def start_camera(self):
        p=self.p
        if p.locked() or not p.session.running or p.session.app.DESKTOP_COMMANDS.meeting.is_set():p.notice.set('Cần phiên AI PC đang chạy, chế độ người lớn và không đang họp.');return
        if self.presence.process is not None:return
        from ai_pc_presence import capability
        if not capability():
            p.notice.set('OpenCV hiện tại chưa có bộ phát hiện khuôn mặt/model phù hợp. Chưa mở camera; không tự tải hoặc cài thêm.');return
        if not messagebox.askyesno('Bật webcam','Cho phép mở camera đã chọn cho phiên này?\nXử lý tại máy, không lưu hình. Không cần bật camera để dùng microphone.',parent=p.window):return
        try:self.presence.start(int(self.camera.get()),consent=True)
        except Exception as exc:p.notice.set('Chưa mở camera: '+type(exc).__name__)

    def stop_camera(self):
        self.presence.stop()
        app=self.p.session.app
        if app is not None:app.DESKTOP_COMMANDS.presence_absent.clear()

    def recover(self):
        if self.p.locked():return
        if not messagebox.askyesno('Khôi phục','Tạo một thư mục khôi phục riêng?\nCấu hình hiện tại được giữ lại; chưa khởi chạy bản khôi phục.',parent=self.p.window):return
        from ai_pc_recovery import restore_copy
        self.p.run_job('recovery',lambda:str(restore_copy(self.p.directory)))

    def tick(self):
        p=self.p;app=p.session.app;running=p.session.running
        snapshot=p.session.snapshot();rms=snapshot['rms'];state=snapshot['state']
        locked=p.locked()
        self.level['value']=max(0,min(100,(20*math.log10(max(rms,1)/32768)+60)*100/60))
        self.dot.itemconfigure(self.dot_id,fill=STATE_COLORS.get(state,'#a0a0a0'))
        label=LABELS.get(state,'Chưa xác định trạng thái')
        self.state_text.set(label)
        if state=='SPEAKING':self.stop_reading.grid()
        else:self.stop_reading.grid_remove()
        voice=''
        if app is not None and running:
            meta=getattr(app.SPEECH_OUTPUT,'last_synthesis',None) or {}
            provider=str(meta.get('provider',''))
            voice='Giọng: Hoài My' if provider.startswith('Edge') else 'Giọng: Google' if provider.startswith('Google') else ''
            self.meeting_button.configure(text='Kết thúc họp' if app.DESKTOP_COMMANDS.meeting.is_set() else 'Chế độ họp')
            for source,who in ((app.DESKTOP_COMMANDS.heard,'you'),(app.DESKTOP_COMMANDS.responses,'meo')):
                while True:
                    try:value=source.get_nowait()
                    except queue.Empty:break
                    if not locked:self.history.add(who,value)
        self.voice_text.set(voice)
        confirm=None if locked or not running else pending_confirmation(app)
        if confirm:
            self.confirm_text.set('Em nghe là mở '+confirm[0]+'. Mở không?   ('+str(confirm[1])+' giây)')
            self.confirm.grid()
        else:self.confirm.grid_remove()
        now=time.time()
        if locked:
            self.history.clear();self.upcoming.set('')
        elif self.was_locked or now-self.upcoming_checked>=30:
            self.upcoming_checked=now;self.refresh_upcoming(now)
        self.was_locked=locked
        self.render_history()
        if self.presence.process is not None and (not running or locked or app.DESKTOP_COMMANDS.meeting.is_set()):self.stop_camera()
        presence=self.presence.poll()
        self.presence_label.set('Camera: '+{'OFF':'TẮT','STARTING':'đang mở','PRESENT':'có khuôn mặt','UNKNOWN':'chưa xác định','ABSENT':'không thấy khuôn mặt • hoãn lời nhắc','ERROR':'chưa dùng được • đã ngừng thử'}[presence])
        if app is not None:
            if presence=='ABSENT':app.DESKTOP_COMMANDS.presence_absent.set()
            else:app.DESKTOP_COMMANDS.presence_absent.clear()
        return label

    def refresh_upcoming(self,now):
        page=getattr(self.p,'productivity_page',None)
        try:
            found=next_reminder(page.store.reminders(),now) if page is not None else None
        except Exception:
            found=None
        if not found:self.upcoming.set('Không có nhắc việc sắp tới.');return
        from ai_pc_organizer import VIETNAM
        due,text,others=found
        when=datetime.fromtimestamp(due,VIETNAM)
        day='' if when.date()==datetime.now(VIETNAM).date() else when.strftime(' %d/%m')
        self.upcoming.set('Sắp tới: '+when.strftime('%H:%M')+day+' · '+text[:60]+(' · và '+str(others)+' việc khác' if others else ''))
