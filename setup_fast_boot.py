import os
import sys
import subprocess
import ctypes

# Kiểm tra quyền Admin (Bắt buộc để đăng ký Task Scheduler ưu tiên cao)
if not ctypes.windll.shell32.IsUserAnAdmin():
    print("=" * 60)
    print("[LỖI TỪ CHỐI TRUY CẬP] BẠN CHƯA MỞ BẰNG QUYỀN ADMINISTRATOR!")
    print("Vui lòng đóng cửa sổ này, mở Start Menu -> gõ cmd -> chọn 'Run as administrator' rồi chạy lại lệnh.")
    print("=" * 60)
    sys.exit()

python_exe = sys.executable
pythonw_exe = python_exe.replace("python.exe", "pythonw.exe")
if not os.path.exists(pythonw_exe):
    pythonw_exe = python_exe

script_path = os.path.abspath("smart_voice_tv.py")
current_dir = os.path.dirname(script_path)

if not os.path.exists(script_path):
    print(f"Không tìm thấy {script_path}. Đảm bảo bạn đang chạy file này cùng nơi với smart_voice_tv.py")
    sys.exit()

# 1. Dọn dẹp file VBS cũ ở thư mục Startup (để tránh load 2 lần)
startup_folder = os.path.join(os.environ["APPDATA"], "Microsoft\\Windows\\Start Menu\\Programs\\Startup")
old_vbs = os.path.join(startup_folder, "run_meomeo.vbs")
if os.path.exists(old_vbs):
    try:
        os.remove(old_vbs)
        print("- Đã gỡ bỏ hàng chờ Startup cũ chậm chạp.")
    except:
        pass

# 2. Tạo file chạy ngầm VBS mới ngay tại thư mục hiện tại
vbs_path = os.path.join(current_dir, "run_meomeo_fast.vbs")
vbs_content = f'''Set WshShell = CreateObject("WScript.Shell")
WshShell.Run Chr(34) & "{pythonw_exe}" & Chr(34) & " " & Chr(34) & "{script_path}" & Chr(34), 0
Set WshShell = Nothing
'''
with open(vbs_path, "w", encoding="utf-8") as f:
    f.write(vbs_content)

# 3. Đăng ký Task Scheduler chạy ngay khi Log on với quyền cao nhất
task_name = "MeoMeo_VoiceAI_SuperFast"
# Lệnh schtasks sẽ gọi file VBS thông qua wscript.exe
schtasks_cmd = f'schtasks /create /tn "{task_name}" /tr "wscript.exe \\"{vbs_path}\\"" /sc onlogon /rl highest /f'

try:
    subprocess.run(schtasks_cmd, shell=True, check=True, stdout=subprocess.DEVNULL)
    print("=" * 60)
    print(" TỐI ƯU HÓA KHỞI ĐỘNG SIÊU TỐC THÀNH CÔNG!")
    print("=" * 60)
    print("AI Meo Meo đã được cấp quyền Highest Privileges (Ưu tiên tuyệt đối).")
    print("Nó sẽ bỏ qua hàng chờ của Windows 11 và kích hoạt ngay khoảnh khắc bạn đăng nhập vào máy.")
    print("\nHãy khởi động lại máy tính (Restart) để tận hưởng tốc độ mới!")
except Exception as e:
    print(f"[LỖI] Đăng ký không thành công: {e}")