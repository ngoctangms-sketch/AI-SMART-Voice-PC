# AI-SMART-Voice-PC

Trợ lý tiếng Việt cho Windows 11. Bản G4.9.6 cập nhật ngày 22/12/2026, giao diện **AI PC**, từ đánh thức **meo meo**.

## Cài đặt

Tải **Code → Download ZIP**, giải nén vào thư mục có quyền ghi. Dùng Python 3.14 x64 có Tkinter. Trong PowerShell tại thư mục dự án, chạy lần lượt:

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 run_ai_pc.py --check
.\.venv\Scripts\python.exe -B -X utf8 run_ai_pc.py --desktop
~~~

Bấm **Bắt đầu** trên bảng điều khiển. Tạo mã phụ huynh khi được hỏi. Kiểm tra thiết bị thu âm và địa điểm thời tiết trong Cài đặt. Chỉ mở một phiên trợ lý. Hai tệp CMD dùng Python 3.14 cài theo người dùng, không dùng môi trường ảo trên.

## Thử lệnh

- “Meo meo, 200 chia 5”, sau đó “chia tiếp cho 2”.
- “Meo meo, mở VTV Go”.
- “Meo meo, thời tiết hôm nay thế nào?”

Nhận dạng giọng nói, tổng hợp tiếng nói trực tuyến và truy vấn web có thể gửi âm thanh hoặc văn bản đến dịch vụ bên ngoài. Các tính năng này cần kết nối mạng. Không đưa cấu hình đã cá nhân hóa, mã phụ huynh, ghi âm hoặc dữ liệu nhắc việc vào Git.

## Kiểm tra ngoại tuyến

Trong bản giải nén mới, chạy ` .\.venv\Scripts\python.exe -B -X utf8 run_ai_pc_checks.py `. Bộ kiểm tra dùng dữ liệu thử và mô phỏng trạng thái Startup cho giao diện. Phép so sánh với mã gốc được bỏ qua khi thiếu bản lưu cũ.

`AI_PC_SOURCE_MANIFEST.json` kiểm tra tính toàn vẹn của mã chạy. Giữ nguyên xuống dòng khi sao chép. Tên mô-đun `smart_tv_*` được giữ để tương thích với bộ định tuyến lệnh.
