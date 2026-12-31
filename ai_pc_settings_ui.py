"""Một trang Cài đặt: âm thanh, giọng đọc, thời tiết, khởi động, kiểm tra, nâng cao.

Lưu dùng lại các hàm đã kiểm chứng (save_settings, VoiceSelectionManager, ai_pc_startup).
"Lưu & áp dụng" khi trợ lý đang chạy: dừng phiên của cửa sổ này → lưu → chạy lại.
"""
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox
import urllib.parse
import urllib.request
from ai_pc_theme import CARD,BORDER,INK,ACCENT,font,heading

SPEED_LABELS={'slow':'Chậm','normal':'Bình thường','fast':'Nhanh'}
VOICE_NAMES={'edge-hoaimy':'Hoài My (Edge)','legacy-edge':'Edge (cấu hình cũ)','google-vi':'Google tiếng Việt'}


def geocode(name,*,opener=urllib.request.urlopen):
    """Tìm tọa độ theo tên (Open-Meteo, chỉ khi anh bấm Tìm). Trả [(nhãn, tên, vĩ độ, kinh độ)]."""
    name=name.strip()
    if not 2<=len(name)<=80:raise ValueError('Nhập tên tỉnh/thành 2–80 ký tự.')
    query=urllib.parse.urlencode({'name':name,'count':6,'language':'vi','format':'json'})
    with opener('https://geocoding-api.open-meteo.com/v1/search?'+query,timeout=6) as response:
        data=json.loads(response.read(262144))
    rows=[]
    for item in data.get('results') or []:
        try:lat,lon=float(item['latitude']),float(item['longitude'])
        except (KeyError,TypeError,ValueError):continue
        if not (-90<=lat<=90 and -180<=lon<=180):continue
        place=str(item.get('name',''))[:80]
        where=', '.join(str(item[k]) for k in ('admin1','country') if item.get(k))
        rows.append((place+(' · '+where if where else '')+f' ({lat:.2f}, {lon:.2f})',place,round(lat,4),round(lon,4)))
    return rows


def actual_voice(directory):
    """Giọng AI PC thực sự dùng gần nhất (đọc AI_PC_VOICE_STATUS.json); None nếu chưa có."""
    try:
        data=json.loads((Path(directory)/'AI_PC_VOICE_STATUS.json').read_text(encoding='utf-8'))
        meta=data.get('last_synthesis') or {}
        edge=(data.get('provider_availability') or {}).get('edge')
        provider='Google' if str(meta.get('provider','')).startswith('Google') else 'Hoài My (Edge)' if meta.get('provider') else None
        if provider is None:return None
        return provider+(' — Edge hiện không dùng được' if provider=='Google' and edge in ('BLOCKED','ERROR') else '')
    except (OSError,ValueError,AttributeError):return None


class SettingsPage:
    def __init__(self,panel):
        self.p=p=panel;self.geo_rows=[];self.advanced_open=False
        page=self.page=ttk.Frame(p.tabs,padding=(16,12));p.tabs.add(page,text='Cài đặt')
        page.columnconfigure(0,weight=11,uniform='c');page.columnconfigure(1,weight=9,uniform='c');page.rowconfigure(0,weight=1)
        left=ttk.Frame(page);left.grid(row=0,column=0,sticky='nsew',padx=(0,24))
        right=ttk.Frame(page);right.grid(row=0,column=1,sticky='nsew');right.columnconfigure(0,weight=1)
        left.columnconfigure(1,weight=1)
        self._audio(left);self._weather(left);self._apply(left)
        self._startup(right);self._checks(right);self._advanced(right)

    @staticmethod
    def heading(parent,text,row,**grid):
        ttk.Label(parent,text=text,font=heading(13)).grid(row=row,column=0,columnspan=3,sticky='w',pady=(10,4),**grid)

    # ----------------------------------------------------------- âm thanh
    def _audio(self,f):
        p=self.p
        self.heading(f,'Âm thanh',0)
        ttk.Label(f,text='Microphone').grid(row=1,column=0,sticky='w',pady=4)
        p.mic_var=tk.StringVar(value=p.devices[0][0])
        p.mic_box=ttk.Combobox(f,textvariable=p.mic_var,state='readonly',values=[p.devices[0][0]])
        p.mic_box.grid(row=1,column=1,sticky='ew',padx=8)
        tools=ttk.Frame(f);tools.grid(row=1,column=2,sticky='e')
        ttk.Button(tools,text='⟳',width=3,command=p.refresh_inputs).pack(side='left')
        ttk.Button(tools,text='Thử mic',command=p.test_microphone).pack(side='left',padx=(6,0))
        ttk.Label(f,text='Loa').grid(row=2,column=0,sticky='w',pady=4)
        ttk.Label(f,text='Đầu ra mặc định của Windows',style='Muted.TLabel').grid(row=2,column=1,sticky='w',padx=8)
        ttk.Button(f,text='Chọn loa…',command=p.sound_settings).grid(row=2,column=2,sticky='e')
        ttk.Label(f,text='Âm lượng giọng').grid(row=3,column=0,sticky='w',pady=4)
        self.gain=tk.IntVar(value=round(p.voice.data['gain']*100))
        row=ttk.Frame(f);row.grid(row=3,column=1,columnspan=2,sticky='ew',padx=8)
        self.gain_label=ttk.Label(row,width=5,text=str(self.gain.get())+'%')
        ttk.Scale(row,from_=0,to=100,variable=self.gain,command=lambda v:self.gain_label.configure(text=str(round(float(v)))+'%')).pack(side='left',fill='x',expand=True)
        self.gain_label.pack(side='left',padx=(8,0))

        self.heading(f,'Giọng đọc',4)
        now=actual_voice(p.directory)
        ttk.Label(f,text='Đang dùng: '+(now or 'chưa đọc lần nào trong phiên này'),style='Muted.TLabel').grid(row=5,column=0,columnspan=3,sticky='w')
        p.voice_choices={VOICE_NAMES[k]:k for k in ('edge-hoaimy','legacy-edge')}
        if p.voice.google_authorized:p.voice_choices[VOICE_NAMES['google-vi']]='google-vi'
        current=next((k for k,v in p.voice_choices.items() if v==p.voice.profile.id),VOICE_NAMES['legacy-edge'])
        p.voice_var=tk.StringVar(value=current)
        self.speed_label=tk.StringVar(value=SPEED_LABELS[p.voice.data['speed']])
        p.speed=tk.StringVar(value=p.voice.data['speed'])
        self.speed_label.trace_add('write',lambda *a:p.speed.set({v:k for k,v in SPEED_LABELS.items()}[self.speed_label.get()]))
        row=ttk.Frame(f);row.grid(row=6,column=0,columnspan=3,sticky='ew',pady=(6,0))
        ttk.Combobox(row,textvariable=p.voice_var,values=list(p.voice_choices),state='readonly',width=20).pack(side='left')
        ttk.Combobox(row,textvariable=self.speed_label,values=list(SPEED_LABELS.values()),state='readonly',width=11).pack(side='left',padx=6)
        row2=ttk.Frame(f);row2.grid(row=7,column=0,columnspan=3,sticky='w',pady=(6,0))
        ttk.Button(row2,text='Nghe mẫu',command=p.preview_voice).pack(side='left')
        p.approve_button=ttk.Button(row2,text='Dùng giọng này',command=p.approve_voice,state='disabled')
        p.approve_button.pack(side='left',padx=(6,0))
        ttk.Label(f,text='Đổi giọng: nghe mẫu trước, nghe rõ rồi mới bấm "Dùng giọng này". Google chỉ đọc tốc độ bình thường.',
                  style='Muted.TLabel',wraplength=430).grid(row=8,column=0,columnspan=3,sticky='w',pady=(4,0))

    # ----------------------------------------------------------- thời tiết
    def _weather(self,f):
        p=self.p
        self.heading(f,'Thời tiết',9)
        location=p.config.get('weather_location') or {'name':'','latitude':'','longitude':''}
        p.city=tk.StringVar(value=location['name']);p.lat=tk.StringVar(value=str(location['latitude']));p.lon=tk.StringVar(value=str(location['longitude']))
        ttk.Label(f,text='Địa điểm').grid(row=10,column=0,sticky='w',pady=4)
        city=ttk.Entry(f,textvariable=p.city);city.grid(row=10,column=1,sticky='ew',padx=8)
        city.bind('<Return>',lambda event:self.search_place())
        ttk.Button(f,text='Tìm',command=self.search_place).grid(row=10,column=2,sticky='e')
        self.places=tk.StringVar()
        self.place_box=ttk.Combobox(f,textvariable=self.places,state='readonly')
        self.place_box.bind('<<ComboboxSelected>>',lambda event:self.pick_place())
        self.place_box.grid(row=11,column=1,columnspan=2,sticky='ew',padx=(8,0),pady=2);self.place_box.grid_remove()
        self.coords=tk.StringVar()
        ttk.Label(f,textvariable=self.coords,style='Muted.TLabel').grid(row=12,column=1,columnspan=2,sticky='w',padx=8)
        for var in (p.lat,p.lon):var.trace_add('write',lambda *a:self.show_coords())
        self.show_coords()

    def show_coords(self):
        self.coords.set('Tọa độ: '+self.p.lat.get()+', '+self.p.lon.get())

    def search_place(self):
        if self.p.locked():self.p.notice.set('Chế độ trẻ em đang khóa cài đặt.');return
        name=self.p.city.get()
        if self.p.run_job('geocode',lambda:geocode(name)):self.p.notice.set('Đang tìm tọa độ "'+name.strip()+'" (Open-Meteo)…')

    def accept_places(self,rows):
        self.geo_rows=rows
        if not rows:self.place_box.grid_remove();self.p.notice.set('Không tìm thấy địa điểm. Thử tên tỉnh/thành khác.');return
        self.place_box.configure(values=[r[0] for r in rows]);self.place_box.current(0);self.place_box.grid()
        self.pick_place();self.p.notice.set('Chọn đúng địa điểm trong danh sách, rồi bấm Lưu & áp dụng.')

    def pick_place(self):
        index=self.place_box.current()
        if 0<=index<len(self.geo_rows):
            _,name,lat,lon=self.geo_rows[index];self.p.city.set(name);self.p.lat.set(str(lat));self.p.lon.set(str(lon))

    # ----------------------------------------------------------- lưu
    def _apply(self,f):
        row=ttk.Frame(f);row.grid(row=13,column=0,columnspan=3,sticky='w',pady=(16,0))
        ttk.Button(row,text='Lưu & áp dụng',style='Accent.TButton',command=self.apply).pack(side='left')
        ttk.Label(row,text='Đang chạy thì trợ lý tự khởi động lại vài giây.',style='Muted.TLabel').pack(side='left',padx=10)

    def collect(self):
        """Đọc và kiểm tra mọi ô trước khi dừng phiên. Lỗi → ValueError, chưa đụng gì."""
        p=self.p
        microphone=next((v for name,v in p.devices if name==p.mic_var.get()),None)
        if microphone is None and p.mic_var.get()!=p.devices[0][0]:raise ValueError('Chọn microphone hợp lệ.')
        try:location={'name':p.city.get().strip(),'latitude':float(p.lat.get()),'longitude':float(p.lon.get())}
        except ValueError:raise ValueError('Tọa độ không hợp lệ; bấm Tìm để chọn địa điểm.') from None
        gain=round(self.gain.get())/100
        if not 0<=gain<=1:raise ValueError('Âm lượng phải từ 0 đến 100%.')
        return {'microphone':microphone,'location':location,'gain':gain,'speed':p.speed.get()}

    def apply(self):
        p=self.p
        if p.locked():p.notice.set('Chế độ trẻ em đang khóa cài đặt. Phụ huynh mở khóa trước.');return
        if p.job and p.job.is_alive():p.notice.set('Đợi thao tác hiện tại hoàn tất.');return
        try:values=self.collect()
        except ValueError as exc:p.notice.set(str(exc));return
        if p.session.running:
            if not messagebox.askyesno('Lưu & áp dụng','Lưu cài đặt và khởi động lại trợ lý?\nMic sẽ tạm ngưng vài giây.',parent=p.window):return
            p.apply_pending=values;p.session.command('stop');p.notice.set('Đang dừng phiên để áp dụng cài đặt…')
        else:
            if self.save(values):p.notice.set('Đã lưu. Áp dụng khi bấm Bắt đầu trợ lý.')

    def save(self,values):
        """Lưu cấu hình (sao lưu bản cũ). Trả True khi thành công."""
        p=self.p
        from ai_pc_settings import save_settings,read_settings
        try:
            p.config_hash,_=save_settings(p.directory,p.config_hash,microphone=values['microphone'],location=values['location'])
            p.config,_=read_settings(p.directory)
            data=dict(p.voice.data,gain=values['gain'])
            if values['speed']!=p.voice.data['speed']:
                if not p.voice.profile.capabilities.synthesis_rate and values['speed']!='normal':
                    p.notice.set('Giọng hiện tại chỉ đọc tốc độ bình thường; đã lưu các mục khác.');values['speed']='normal'
                data['speed']=values['speed']
            if data!=p.voice.data:p.voice.save(data)
            return True
        except (ValueError,OSError,StopIteration) as exc:
            p.notice.set('Chưa lưu: '+(str(exc) or type(exc).__name__));return False

    def finish_apply(self):
        """Gọi từ poll khi phiên đã dừng hẳn."""
        p=self.p;values,p.apply_pending=p.apply_pending,None
        if not self.save(values):return
        ok,message=p.session.start()
        p.notice.set('Đã lưu và khởi động lại trợ lý.' if ok else 'Đã lưu. '+message)

    # ----------------------------------------------------------- khởi động
    def _startup(self,f):
        c=self.p.center
        self.heading(f,'Khởi động',0)
        self.autostart=tk.BooleanVar(value=False)
        ttk.Checkbutton(f,text='Tự chạy AI PC khi đăng nhập Windows',variable=self.autostart,command=self.toggle_startup).grid(row=1,column=0,columnspan=3,sticky='w')
        c.startup_label=tk.StringVar(value='')
        ttk.Label(f,textvariable=c.startup_label,style='Muted.TLabel',wraplength=320).grid(row=2,column=0,columnspan=3,sticky='w')
        self.refresh_startup()

    def refresh_startup(self):
        from ai_pc_startup import status
        try:state=status(self.p.directory)['state']
        except Exception:self.p.center.startup_label.set('Chưa đọc được Startup.');return
        self.autostart.set(state=='ENABLED')
        self.p.center.startup_label.set({'ENABLED':'Đang bật cho bản AI PC này.','DISABLED':'Đang tắt.',
                                        'OTHER_VERSION':'Startup đang trỏ đến bản AI PC khác.'}[state])

    def toggle_startup(self):
        self.p.center.startup('enable' if self.autostart.get() else 'disable');self.refresh_startup()

    # ----------------------------------------------------------- kiểm tra
    def _checks(self,f):
        p=self.p
        self.heading(f,'Kiểm tra',3)
        grid=ttk.Frame(f);grid.grid(row=4,column=0,columnspan=3,sticky='ew');grid.columnconfigure((0,1),weight=1,uniform='k')
        for i,(text,command) in enumerate((('Xuất chẩn đoán',p.diagnose),('Kiểm tra Internet',p.test_connection),
                                           ('Mở file log',self.open_log),('Đo giọng nói…',self.voice_bench))):
            ttk.Button(grid,text=text,command=command).grid(row=i//2,column=i%2,padx=(0,6) if i%2==0 else 0,pady=3,sticky='ew')
        p.health_text=tk.Text(f,height=6,width=30,wrap='word',font=font(9),bg=CARD,fg=INK,relief='flat',highlightthickness=1,highlightbackground=BORDER,highlightcolor=ACCENT,padx=8,pady=6,state='disabled')
        p.health_text.grid(row=5,column=0,columnspan=3,sticky='ew',pady=(6,0))

    def open_log(self):
        path=self.p.directory/'AI_PC_DESKTOP.log'
        if self.p.locked():self.p.notice.set('Chế độ trẻ em đang khóa thao tác này.');return
        if path.exists():os.startfile(path)
        else:self.p.notice.set('Chưa có file log (log chỉ ghi khi AI PC chạy nền).')

    def voice_bench(self):
        if self.p.locked():self.p.notice.set('Chế độ trẻ em đang khóa thao tác này.');return
        tool=self.p.directory/'AI PC Do giong noi.cmd'
        if not tool.exists():self.p.notice.set('Không thấy công cụ đo giọng nói.');return
        if self.p.session.running and not self.p.session.paused:
            self.p.notice.set('Nhấn Tạm ngưng nghe trước khi đo, để câu thử không mở thật ứng dụng.');return
        os.startfile(tool)

    # ----------------------------------------------------------- nâng cao
    def _advanced(self,f):
        c=self.p.center
        self.toggle=ttk.Button(f,text='▸ Tùy chọn nâng cao',style='Quiet.TButton',command=self.toggle_advanced)
        self.toggle.grid(row=6,column=0,columnspan=3,sticky='w',pady=(14,0))
        box=self.advanced=ttk.Frame(f);box.grid(row=7,column=0,columnspan=3,sticky='ew');box.grid_remove()
        ttk.Label(box,text='Webcam (xử lý tại máy, mặc định tắt)',font=font(10,'bold')).pack(anchor='w',pady=(6,2))
        ttk.Label(box,text='Chỉ hoãn lời nhắc khi 30 giây không thấy khuôn mặt. Không nhận dạng, không lưu hay gửi hình.',
                  style='Muted.TLabel',wraplength=360).pack(anchor='w')
        row=ttk.Frame(box);row.pack(anchor='w',pady=4)
        ttk.Label(row,text='Camera số').pack(side='left');c.camera=tk.StringVar(value='0')
        ttk.Combobox(row,textvariable=c.camera,values=[str(i) for i in range(10)],state='readonly',width=3).pack(side='left',padx=6)
        ttk.Button(row,text='Bật',command=c.start_camera).pack(side='left')
        ttk.Button(row,text='Tắt',command=c.stop_camera).pack(side='left',padx=6)
        c.presence_label=tk.StringVar(value='Camera: TẮT');ttk.Label(box,textvariable=c.presence_label,style='Muted.TLabel').pack(anchor='w')
        ttk.Label(box,text='Khôi phục',font=font(10,'bold')).pack(anchor='w',pady=(10,2))
        row=ttk.Frame(box);row.pack(anchor='w')
        ttk.Button(row,text='Khôi phục Startup trước',command=lambda:(c.startup('restore'),self.refresh_startup())).pack(side='left')
        ttk.Button(row,text='Tạo bản khôi phục',command=c.recover).pack(side='left',padx=6)

    def toggle_advanced(self):
        self.advanced_open=not self.advanced_open
        if self.advanced_open:self.advanced.grid();self.toggle.configure(text='▾ Tùy chọn nâng cao')
        else:self.advanced.grid_remove();self.toggle.configure(text='▸ Tùy chọn nâng cao')

    # ----------------------------------------------------------- sự kiện từ poll
    def handle(self,kind,value):
        if kind=='geocode':self.accept_places(value);return True
        if kind in ('mic','internet'):
            self.p.health_text.configure(state='normal');self.p.health_text.delete('1.0','end')
            self.p.health_text.insert('1.0',value);self.p.health_text.configure(state='disabled')
            self.p.notice.set(value);return True
        return False
