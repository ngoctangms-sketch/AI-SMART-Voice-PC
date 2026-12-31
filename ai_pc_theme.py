"""Màu, font và kiểu dáng chung của bảng điều khiển AI PC.

Dùng giao diện Sun Valley (sv-ttk, kiểu Windows 11) nếu đã cài; thiếu thì tự
quay về giao diện "clam" cũ. Thiếu giao diện không bao giờ làm AI PC dừng.
"""
import sys
from tkinter import ttk

# Windows 11 (build 22000+) có Segoe UI Variable; bản cũ hơn dùng Segoe UI.
_WIN11=sys.platform=='win32' and sys.getwindowsversion().build>=22000
FONT='Segoe UI Variable Text' if _WIN11 else 'Segoe UI'
DISPLAY='Segoe UI Variable Display Semib' if _WIN11 else 'Segoe UI Semibold'

PAPER='#fafafa'      # nền cửa sổ (trùng nền Sun Valley sáng)
SIDEBAR='#f0f0f0'    # thanh điều hướng trái
NAV_HOVER='#e4e4e4'  # nền mục điều hướng khi rê chuột / đang chọn
ICONS='Segoe Fluent Icons' if _WIN11 else 'Segoe MDL2 Assets'
CARD='white'         # thẻ nội dung
BORDER='#e5e5e5'     # viền mảnh của thẻ
INK='#1b1b1b'        # chữ chính
MUTED='#616161'      # chữ phụ
ACCENT='#005fb8'     # xanh nhấn Windows 11 (trùng nút Accent của Sun Valley)
SOFT='#f5f8fc'       # nền ô lịch sử
AMBER='#fff4ce'      # thẻ hỏi lại
YOU='#005fb8'        # lời anh trong lịch sử

STATE_COLORS={'READY':'#0f7b0f','PROCESSING':ACCENT,'SPEAKING':ACCENT,'STARTING':ACCENT,
              'CONNECTING':ACCENT,'PAUSED':'#9d5d00','MEETING':'#8a8a8a','STOPPED':'#a0a0a0',
              'WAITING_DEVICE':'#c42b1c','DEVICE_ERROR':'#c42b1c'}

ACTIVE=None  # 'sun-valley' hoặc 'clam' sau khi apply()


def font(size=10,weight='normal'):
    return (FONT,size,weight)


def heading(size=13):
    return (DISPLAY,size)


def card(parent,**options):
    """Khung thẻ trắng có viền mảnh (tk.Frame để đặt màu nền chính xác)."""
    import tkinter as tk
    options.setdefault('padx',16);options.setdefault('pady',12)
    return tk.Frame(parent,bg=CARD,highlightthickness=1,highlightbackground=BORDER,highlightcolor=BORDER,**options)


def _copy_layout(style,new,base):
    style.layout(new,style.layout(base))


def apply(window):
    """Áp giao diện cho cửa sổ gốc. Trả tên giao diện đang dùng."""
    global ACTIVE
    window.configure(bg=PAPER)
    style=ttk.Style(window)
    try:
        import sv_ttk
        sv_ttk.set_theme('light',root=window)
        ACTIVE='sun-valley'
    except Exception:
        ACTIVE='clam'
        _clam(window,style)
    if ACTIVE=='sun-valley':
        # Kiểu riêng của AI PC dựng trên phần tử Sun Valley: nút phẳng, chip, ô lệnh, thanh mức mic.
        for new,base in (('Quiet.TButton','Toolbutton'),('Link.TButton','Toolbutton'),
                         ('Chip.TButton','TButton'),('Command.TEntry','TEntry'),
                         ('Mic.Horizontal.TProgressbar','Horizontal.TProgressbar')):
            _copy_layout(style,new,base)
        style.configure('Quiet.TButton',padding=(10,5))
        style.configure('Link.TButton',padding=(10,5),foreground=ACCENT)
        style.configure('Chip.TButton',padding=(14,4))
        style.configure('Command.TEntry',padding=(10,8))
        style.configure('Mic.Horizontal.TProgressbar',thickness=6)
    style.configure('Muted.TLabel',foreground=MUTED)
    style.configure('Title.TLabel',font=(DISPLAY,22),foreground=INK)
    # Bộ chứa trang không có thanh tab: điều hướng nằm ở thanh bên trái.
    style.layout('Nav.TNotebook.Tab',[])
    style.layout('Nav.TNotebook',[])  # không vẽ khung viền quanh trang
    style.configure('Heading.TLabel',font=heading(13))
    window.option_add('*Font',font(10))
    if ACTIVE=='sun-valley':
        # Sun Valley tô lại màu MỌI widget tk (tk_setPalette) mỗi khi có <<ThemeChanged>>,
        # và mỗi lần chỉnh kiểu lại phát sự kiện đó, kể cả sau khi thẻ đã có màu riêng.
        # Tự chạy thủ tục màu một lần ngay bây giờ, rồi gỡ ràng buộc đó.
        window.tk.call('configure_colors')
        window.tk.call('bind',window.winfo_class(),'<<ThemeChanged>>','')
        window.configure(bg=PAPER)
    return ACTIVE


def _clam(window,style):
    """Giao diện dự phòng (trước G4.9.6) khi chưa có sv-ttk."""
    teal,paper,ink='#11645f',PAPER,INK
    style.theme_use('clam')
    style.configure('.',font=font(10),foreground=ink,background=paper)
    style.configure('TFrame',background=paper);style.configure('TLabel',background=paper)
    style.configure('TNotebook',background=paper,borderwidth=0)
    style.configure('TNotebook.Tab',background=paper,borderwidth=0,padding=(14,8))
    style.map('TNotebook.Tab',background=[('selected',teal),('active','#dcebe5')],foreground=[('selected','white')])
    style.configure('TButton',padding=(10,6),background='white',bordercolor='#bfceca',lightcolor='white',darkcolor='white',relief='flat',focuscolor=teal)
    style.map('TButton',background=[('disabled','#e5eae7'),('pressed','#cbded6'),('active','#e1ede7')],foreground=[('disabled','#596c68')])
    style.configure('Accent.TButton',background=teal,foreground='white',focuscolor='white',bordercolor=teal,lightcolor=teal,darkcolor=teal)
    style.map('Accent.TButton',background=[('disabled','#dce6e1'),('pressed','#103f3e'),('active','#18524f')],foreground=[('disabled','#536866'),('!disabled','white')])
    style.configure('Quiet.TButton',background=paper,borderwidth=0,padding=(8,4))
    style.map('Quiet.TButton',foreground=[('disabled','#9aa6a3')])
    style.configure('Link.TButton',background='white',borderwidth=0,padding=(8,4),foreground=teal)
    style.map('Link.TButton',background=[('active','#e1ede7')])
    style.configure('Chip.TButton',background='#eef5f1',bordercolor='#9fc2b6',lightcolor='#eef5f1',darkcolor='#eef5f1',padding=(12,5),borderwidth=1)
    style.map('Chip.TButton',background=[('pressed','#cbded6'),('active','#dcebe5')])
    style.configure('Command.TEntry',fieldbackground='white',bordercolor='#9ab2ac',padding=(10,8))
    style.configure('Mic.Horizontal.TProgressbar',background=teal,troughcolor='#c9dcd4',lightcolor=teal,darkcolor=teal,borderwidth=0,thickness=8)
