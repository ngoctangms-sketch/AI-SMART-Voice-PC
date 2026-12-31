"""Local organizer UI. No auto paste/send, and clipboard requires a button click.

G4.9.6: tự tải khi mở tab, thêm mới từ giao diện, bấm đúp để sửa/mở.
"""
from datetime import datetime
import tkinter as tk
from tkinter import ttk,messagebox
from ai_pc_organizer import Organizer,VIETNAM,parse_time
from ai_pc_local_files import LocalFiles
from ai_pc_theme import CARD,BORDER,INK,ACCENT,font,heading

STATES={'pending':'Đang chờ','cancelled':'Đã hủy','queued':'Đã nhắc','missed':'Quá hạn'}
TIME_HINT='Ví dụ: sau 20 phút · lúc 21 giờ · 8 giờ tối ngày mai · 7:30'


class ProductivityPage:
    def __init__(self,panel):
        self.panel=panel;self.store=Organizer(panel.directory);self.files=LocalFiles(panel.directory)
        self.page=ttk.Frame(panel.tabs,padding=16);panel.tabs.add(self.page,text='Việc & tài liệu')
        self.rows=[];self.draft=None;self.file_results=[];self.draft_rows=[]
        self.tabs=tabs=ttk.Notebook(self.page);tabs.pack(fill='both',expand=True)
        self.reminder_tab=ttk.Frame(tabs,padding=10);self.document_tab=ttk.Frame(tabs,padding=10);self.draft_tab=ttk.Frame(tabs,padding=10)
        for frame,label in ((self.reminder_tab,'Nhắc việc'),(self.document_tab,'Tìm trên máy'),(self.draft_tab,'Bản nháp')):tabs.add(frame,text=label)
        self._reminders(self.reminder_tab);self._documents(self.document_tab);self._drafts(self.draft_tab)
        # Tự tải khi anh mở tab; không đọc gì khi đang khóa trẻ em.
        panel.tabs.bind('<<NotebookTabChanged>>',lambda event:self.on_show(),add='+')
        tabs.bind('<<NotebookTabChanged>>',lambda event:self.on_show(),add='+')

    # ------------------------------------------------------------ nhắc việc
    def _reminders(self,f):
        bar=ttk.Frame(f);bar.pack(fill='x',pady=(0,8))
        ttk.Button(bar,text='+ Nhắc việc mới',style='Accent.TButton',command=self.new_reminder).pack(side='left')
        ttk.Button(bar,text='Sửa',command=self.edit_selected).pack(side='left',padx=(8,0))
        ttk.Button(bar,text='Hủy nhắc',command=self.cancel).pack(side='left',padx=(8,0))
        self.show_all=tk.BooleanVar(value=False)
        ttk.Checkbutton(bar,text='Hiện cả mục đã nhắc/đã hủy',variable=self.show_all,command=self.refresh_reminders).pack(side='right')
        self.reminders=ttk.Treeview(f,columns=('when','text','state'),show='headings',selectmode='browse',height=10)
        for column,title,width,stretch in (('when','Giờ',130,False),('text','Nội dung',420,True),('state','Trạng thái',110,False)):
            self.reminders.heading(column,text=title,anchor='w');self.reminders.column(column,width=width,stretch=stretch,anchor='w')
        self.reminders.pack(fill='both',expand=True)
        self.reminders.bind('<Double-1>',lambda event:self.edit_selected())
        self.reminders.bind('<Delete>',lambda event:self.cancel())
        ttk.Label(f,text='Nói: “Meo meo nhắc anh nghỉ giải lao sau 20 phút”. Chỉ nhắc khi AI PC đang nghe và máy thức. Bấm đúp một dòng để sửa.',
                  style='Muted.TLabel',wraplength=760).pack(anchor='w',pady=(8,0))

    def guard(self):
        if self.panel.locked():
            self.panel.notice.set('Chế độ trẻ em đang khóa dữ liệu người lớn.');return False
        return True

    def run(self,operation):
        if not self.guard():return False
        try:operation();return True
        except ValueError as exc:self.panel.notice.set(str(exc))
        except Exception as exc:self.panel.notice.set('Thao tác chưa hoàn tất: '+type(exc).__name__)
        return False

    def on_show(self):
        try:
            if self.panel.tabs.select()!=str(self.page) or self.panel.locked():return
            current=self.tabs.select()
        except tk.TclError:return
        if current==str(self.reminder_tab):self.refresh_reminders(quiet=True)
        elif current==str(self.draft_tab) and self.draft is None:self.refresh_drafts(quiet=True)

    def refresh_reminders(self,quiet=False):self.run(lambda:self._refresh_reminders(quiet))

    def _refresh_reminders(self,quiet=False):
        rows=self.store.reminders()
        if not self.show_all.get():rows=[r for r in rows if r['state'] in ('pending','missed')]
        rows.sort(key=lambda r:(r['state']!='pending',r['due'] if r['state']=='pending' else -r['due']))
        self.rows=rows;self.reminders.delete(*self.reminders.get_children())
        for r in rows:
            self.reminders.insert('','end',iid=str(r['id']),values=(f"{datetime.fromtimestamp(r['due'],VIETNAM):%d/%m %H:%M}",r['text'],STATES.get(r['state'],'Chưa rõ')))
        if not quiet:self.panel.notice.set('Có '+str(sum(r['state']=='pending' for r in rows))+' nhắc việc đang chờ. Giờ Việt Nam.')

    def selected_reminder(self):
        selected=self.reminders.selection()
        if not selected:raise ValueError('Chọn một nhắc việc trong danh sách trước.')
        identity=int(selected[0])
        return next(r for r in self.rows if r['id']==identity)

    def reminder_dialog(self,title,text='',when=''):
        """Hộp thoại nội dung + giờ. Trả (nội dung, giờ) hoặc None."""
        window=tk.Toplevel(self.panel.window);window.title(title);window.transient(self.panel.window);window.resizable(False,False)
        frame=ttk.Frame(window,padding=16);frame.pack()
        content,due=tk.StringVar(value=text),tk.StringVar(value=when)
        ttk.Label(frame,text='Nội dung').grid(row=0,column=0,sticky='w',pady=4)
        first=ttk.Entry(frame,textvariable=content,width=44);first.grid(row=0,column=1,pady=4)
        ttk.Label(frame,text='Thời gian').grid(row=1,column=0,sticky='w',pady=4)
        ttk.Entry(frame,textvariable=due,width=44).grid(row=1,column=1,pady=4)
        ttk.Label(frame,text=TIME_HINT,style='Muted.TLabel').grid(row=2,column=1,sticky='w')
        result=[]
        def done():result.append((content.get(),due.get()));window.destroy()
        ttk.Button(frame,text='Lưu',style='Accent.TButton',command=done).grid(row=3,column=1,sticky='e',pady=(10,0))
        window.bind('<Return>',lambda event:done());window.bind('<Escape>',lambda event:window.destroy())
        first.focus_set();window.grab_set();self.panel.window.wait_window(window)
        return result[0] if result else None

    def new_reminder(self):
        if not self.guard():return
        values=self.reminder_dialog('Nhắc việc mới',when='sau 20 phút')
        if values is None:return
        def action():
            text,when=values
            if not text.strip():raise ValueError('Nhập nội dung nhắc việc.')
            now=datetime.now(VIETNAM);due=parse_time(when,now)
            self.store.add_reminder(text,due,now);self._refresh_reminders(quiet=True)
            self.panel.notice.set('Đã hẹn lúc '+due.strftime('%H:%M %d/%m')+'.')
        self.run(action)

    def edit_selected(self):
        if not self.guard():return
        try:row=self.selected_reminder()
        except ValueError as exc:self.panel.notice.set(str(exc));return
        if row['state']!='pending':
            # Mục đã nhắc/quá hạn: chỉ hẹn lại giờ.
            values=self.reminder_dialog('Hẹn lại',text=row['text'],when='sau 20 phút')
        else:
            values=self.reminder_dialog('Sửa nhắc việc',text=row['text'],when=datetime.fromtimestamp(row['due'],VIETNAM).strftime('%H:%M'))
        if values is None:return
        def action():
            text,when=values;now=datetime.now(VIETNAM)
            original=datetime.fromtimestamp(row['due'],VIETNAM).strftime('%H:%M')
            if when.strip()!=original or row['state']!='pending':
                if not self.store.reschedule(row['id'],parse_time(when,now),now):raise ValueError('Nhắc việc đã hủy hoặc không còn tồn tại.')
            if text.strip()!=row['text'] and not self.store.edit_reminder(row['id'],text):raise ValueError('Chỉ sửa nội dung nhắc việc đang chờ.')
            self._refresh_reminders(quiet=True);self.panel.notice.set('Đã cập nhật nhắc việc.')
        self.run(action)

    def cancel(self):
        if not self.guard():return
        try:row=self.selected_reminder()
        except ValueError as exc:self.panel.notice.set(str(exc));return
        if not messagebox.askyesno('Hủy nhắc việc','Hủy nhắc "'+row['text'][:60]+'"?',parent=self.panel.window):return
        def action():
            self.store.cancel(row['id']);self._refresh_reminders(quiet=True);self.panel.notice.set('Đã hủy nhắc việc.')
        self.run(action)

    # ------------------------------------------------------------ tài liệu
    def _documents(self,f):
        row=ttk.Frame(f);row.pack(fill='x')
        self.query=tk.StringVar()
        entry=ttk.Entry(row,textvariable=self.query);entry.pack(side='left',fill='x',expand=True)
        entry.bind('<Return>',lambda event:self.search())
        ttk.Button(row,text='Tìm theo tên',style='Accent.TButton',command=self.search).pack(side='left',padx=8)
        self.filebox=tk.Listbox(f,height=10,font=font(10),exportselection=False,activestyle='none',relief='flat',highlightthickness=1,highlightbackground=BORDER,highlightcolor=ACCENT,selectbackground=ACCENT)
        self.filebox.pack(fill='both',expand=True,pady=8)
        self.filebox.bind('<Double-1>',lambda event:self.open_file())
        self.filebox.bind('<Return>',lambda event:self.open_file())
        bottom=ttk.Frame(f);bottom.pack(fill='x')
        ttk.Button(bottom,text='Mở tài liệu',command=self.open_file).pack(side='left')
        self.scope=ttk.Label(bottom,text='Tìm trong Documents và Desktop đã cho phép, chỉ theo tên file. Bấm đúp để mở.',style='Muted.TLabel',wraplength=620)
        self.scope.pack(side='left',padx=10)

    def search(self):
        if not self.guard():return
        query=self.query.get()
        if self.panel.run_job('local_files',lambda:self.files.search(query)):
            self.panel.notice.set('Đang tìm theo tên trong phạm vi đã chọn…')

    def accept_search(self,value):
        if not self.guard():return
        self.file_results,truncated=value;self.filebox.delete(0,'end')
        for result in self.file_results:self.filebox.insert('end',str(result.path))
        self.panel.notice.set('Tìm thấy '+str(len(self.file_results))+' mục.'+(' Chưa quét hết thư mục do giới hạn thời gian/số lượng.' if truncated else '')+' Danh sách có hiệu lực 90 giây.')

    def open_file(self):
        def action():
            selected=self.filebox.curselection()
            if not selected:raise ValueError('Chọn một tài liệu trước khi mở.')
            self.files.open_result(selected[0]+1)
        self.run(action)

    # ------------------------------------------------------------ bản nháp
    def _drafts(self,f):
        f.columnconfigure(1,weight=1);f.rowconfigure(1,weight=1)
        bar=ttk.Frame(f);bar.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,8))
        ttk.Button(bar,text='+ Bản nháp mới',style='Accent.TButton',command=self.new_draft).pack(side='left')
        ttk.Button(bar,text='Lưu (Ctrl+S)',command=self.save_draft).pack(side='left',padx=(8,0))
        ttk.Button(bar,text='Sao chép',command=self.copy_draft).pack(side='left',padx=(8,0))
        self.draft_box=tk.Listbox(f,width=28,font=font(10),exportselection=False,activestyle='none',relief='flat',highlightthickness=1,highlightbackground=BORDER,highlightcolor=ACCENT,selectbackground=ACCENT)
        self.draft_box.grid(row=1,column=0,sticky='ns',padx=(0,8))
        self.draft_box.bind('<<ListboxSelect>>',lambda event:self.select_draft())
        self.editor=tk.Text(f,height=8,wrap='word',font=font(11),undo=True,relief='flat',highlightthickness=1,highlightbackground=BORDER,highlightcolor=ACCENT,padx=10,pady=8)
        self.editor.grid(row=1,column=1,sticky='nsew')
        self.editor.bind('<Control-s>',lambda event:(self.save_draft(),'break')[1])
        ttk.Label(f,text='Không tự chèn hay gửi đi; anh tự dán sau khi xem lại. Nói “bắt đầu ghi chú” để đọc chính tả, “kết thúc ghi chú” để dừng.',
                  style='Muted.TLabel',wraplength=760).grid(row=2,column=0,columnspan=2,sticky='w',pady=(8,0))
        # Giữ tên cũ cho mã khác dùng.
        self.draft_list=self.draft_box

    def refresh_drafts(self,quiet=False,select=None):
        def action():
            self.draft_rows=self.store.drafts();self.draft_box.delete(0,'end')
            for d in self.draft_rows:self.draft_box.insert('end',d['title'])
            self.draft=None;self.editor.delete('1.0','end')
            if select is not None:
                index=next((i for i,d in enumerate(self.draft_rows) if d['id']==select),None)
                if index is not None:self.draft_box.selection_set(index);self._load_draft(index)
            if not quiet:self.panel.notice.set('Có '+str(len(self.draft_rows))+' bản nháp.')
        self.run(action)

    def new_draft(self):
        if not self.guard():return
        window=tk.Toplevel(self.panel.window);window.title('Bản nháp mới');window.transient(self.panel.window);window.resizable(False,False)
        frame=ttk.Frame(window,padding=16);frame.pack()
        title=tk.StringVar(value='Ghi chú '+datetime.now(VIETNAM).strftime('%d/%m %H:%M'))
        ttk.Label(frame,text='Tên bản nháp').grid(row=0,column=0,sticky='w')
        entry=ttk.Entry(frame,textvariable=title,width=40);entry.grid(row=0,column=1,padx=8)
        result=[]
        def done():result.append(title.get());window.destroy()
        ttk.Button(frame,text='Tạo',style='Accent.TButton',command=done).grid(row=1,column=1,sticky='e',pady=(10,0))
        window.bind('<Return>',lambda event:done());window.bind('<Escape>',lambda event:window.destroy())
        entry.focus_set();entry.select_range(0,'end');window.grab_set();self.panel.window.wait_window(window)
        if not result:return
        created=[]
        if self.run(lambda:created.append(self.store.create_draft(result[0] or 'Ghi chú'))):
            self.refresh_drafts(quiet=True,select=created[0]);self.editor.focus_set()
            self.panel.notice.set('Đã tạo bản nháp. Gõ nội dung rồi nhấn Ctrl+S để lưu.')

    def _load_draft(self,index):
        self.draft=self.store.draft(self.draft_rows[index]['id'])
        self.editor.delete('1.0','end');self.editor.insert('1.0',self.draft['body']);self.editor.edit_reset()

    def select_draft(self):
        selected=self.draft_box.curselection()
        if not selected:return
        if self.draft is not None and self.editor.edit_modified():
            if not messagebox.askyesno('Bản nháp chưa lưu','Bỏ thay đổi chưa lưu của bản nháp đang mở?',parent=self.panel.window):
                return
        self.run(lambda:self._load_draft(selected[0]))
        self.editor.edit_modified(False)

    def save_draft(self):
        def action():
            if not self.draft:raise ValueError('Chọn hoặc tạo bản nháp trước khi lưu.')
            self.store.save_draft(self.draft['id'],self.editor.get('1.0','end-1c'),self.draft['revision'])
            self.draft=self.store.draft(self.draft['id']);self.editor.edit_modified(False)
            self.panel.notice.set('Đã lưu bản nháp trên máy; chưa gửi đi.')
        self.run(action)

    def copy_draft(self):
        def action():
            if not self.draft:raise ValueError('Chọn bản nháp trước khi sao chép.')
            self.panel.window.clipboard_clear();self.panel.window.clipboard_append(self.editor.get('1.0','end-1c'))
            self.panel.notice.set('Đã sao chép vào clipboard. Anh tự dán vào nơi mong muốn.')
        self.run(action)

    def privacy_tick(self):
        # Switching into Kids also hides already displayed adult data.
        if self.panel.locked() and (self.draft or self.rows or self.file_results or self.draft_rows):
            self.draft=None;self.rows=[];self.file_results=[];self.draft_rows=[]
            self.reminders.delete(*self.reminders.get_children());self.filebox.delete(0,'end');self.editor.delete('1.0','end')
            self.draft_box.delete(0,'end')
