import os
import sys

# 1. Tự động lấy đường dẫn chính xác của Python trên máy tính
python_exe = sys.executable
# Chuyển sang pythonw.exe để AI chạy ngầm (không hiện bảng đen)
pythonw_exe = python_exe.replace("python.exe", "pythonw.exe")

if not os.path.exists(pythonw_exe):
    pythonw_exe = python_exe  # Dự phòng nếu máy không có pythonw

# 2. Lấy đường dẫn tuyệt đối của file AI giọng nói
script_path = os.path.abspath("smart_voice_tv.py")

if not os.path.exists(script_path):
    print(f"[LỖI] Không tìm thấy file {script_path}")
    print("Hãy đảm bảo bạn đang mở lệnh cmd ở cùng thư mục chứa file smart_voice_tv.py")
    sys.exit()

# 3. Tạo mã VBS an toàn, chống lỗi dấu cách bằng Chr(34)
vbs_content = f'''Set WshShell = CreateObject("WScript.Shell")
WshShell.Run Chr(34) & "{pythonw_exe}" & Chr(34) & " " & Chr(34) & "{script_path}" & Chr(34), 0
Set WshShell = Nothing
'''

# 4. Ghi trực tiếp vào thư mục Startup của Windows 11
startup_folder = os.path.join(os.environ["APPDATA"], "Microsoft\\Windows\\Start Menu\\Programs\\Startup")
vbs_file = os.path.join(startup_folder, "run_meomeo.vbs")

try:
    with open(vbs_file, "w", encoding="utf-8") as f:
        f.write(vbs_content)
    print("=" * 60)
    print(" THIẾT LẬP KHỞI ĐỘNG CÙNG WINDOWS 11 THÀNH CÔNG!")
    print("=" * 60)
    print(f"- Lõi Python đang dùng : {pythonw_exe}")
    print(f"- File AI được liên kết: {script_path}")
    print(f"- File Startup khởi tạo: {vbs_file}")
    print("\nTừ giờ AI Meo Meo sẽ tự động chạy ngầm mỗi khi bật máy tính!")
except Exception as e:
    print(f"Có lỗi xảy ra khi lưu file: {e}")