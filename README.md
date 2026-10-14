# AI Smart TV

Trợ lý giọng nói dành cho Windows. Chương trình chính là `smart_voice_tv.py`;
các module Python và hai file điều khiển Windows phải nằm cạnh chương trình.

## Cấu hình riêng

`smart_voice_tv_config.json` là cấu hình thật và được loại trừ khỏi Git.
Không ghi token, mật khẩu, đường dẫn tài khoản cá nhân hoặc vị trí riêng vào mã nguồn.
API key Brave Search, nếu sử dụng, được đọc từ biến môi trường
`BRAVE_SEARCH_API_KEY`; tìm kiếm trả phí mặc định tắt.

File mẫu `smart_voice_tv_config.example.json` không chứa vị trí cá nhân.
`weather_location: null` nghĩa là chưa cấu hình thời tiết. Khi không có địa điểm,
chương trình yêu cầu cấu hình và không tự lấy vị trí qua GPS/IP.

Chỉ khi chưa có cấu hình thật, có thể tạo bản riêng trong thư mục dự án:

```powershell
if (-not (Test-Path -LiteralPath .\smart_voice_tv_config.json)) {
    Copy-Item -LiteralPath .\smart_voice_tv_config.example.json -Destination .\smart_voice_tv_config.json
}
```

Trong file riêng, thay `weather_location` bằng object có `name`, `latitude`,
`longitude`. Ví dụ cấu trúc dưới đây chỉ để minh họa; thay cả ba giá trị bằng
địa điểm muốn sử dụng, không dùng nguyên tọa độ minh họa:

```json
{
  "name": "DIA_DIEM_CUA_BAN",
  "latitude": 0.0,
  "longitude": 0.0
}
```

Không tự ghi đè cấu hình thật đã có. Địa điểm hiện dùng được giữ trong cấu hình
riêng, không còn được ghi cứng trong mặc định của mã nguồn.

## Phụ thuộc

`requirements.txt` ghi phiên bản bốn thư viện có trong môi trường Python đã
kiểm tra. `requirements-dev.txt` bổ sung Playwright cho script kiểm tra trình
duyệt thủ công. Không có thư viện nào được cài đặt trong quá trình chuẩn bị này.
Chưa xác nhận đầy đủ hoạt động với thiết bị âm thanh hoặc các máy Windows khác.

Bộ điều khiển Windows cần giữ cả `smart_tv_control_host.ps1` và
`smart_tv_control_native.cs`. VLC được mã nguồn dùng khi tìm thấy; khả năng
phát âm thanh còn cần kiểm tra trên máy đích.

## Kiểm thử an toàn

Từ thư mục dự án, chạy riêng bộ kiểm thử chuẩn bị:

```powershell
python -B -m unittest -v test_repository_preparation
```

Bộ này dùng thư viện chuẩn, trích riêng hàm cấu hình và biểu thức đường dẫn từ
AST. Nó không import chương trình chính, không khởi động trợ lý, không dùng
microphone, không truy cập mạng và không thay đổi cấu hình Windows.

`test_chrome.py`, `test_search.py`, `setup_startup.py` và `setup_fast_boot.py`
có thao tác thực tế khi chạy/import. Không dùng lệnh tự động khám phá mọi
`test_*.py` để kiểm tra an toàn. Các bộ kiểm thử lịch sử được nhắc trong
`SMART_TV_UPGRADE.md` chưa có đầy đủ trong bản sao này; tài liệu đó mô tả lịch sử,
không phải xác nhận lại các kết quả cũ.

## Dữ liệu không đưa lên Git

`.gitignore` loại trừ cấu hình thật, lịch sử giá vàng, bộ nhớ người dùng, file
xác thực, môi trường Python, cache, log, backup và file tạm. Không loại trừ toàn
bộ JSON. File nhớ được chương trình đặt trong thư mục người dùng Windows;
quá trình chuẩn bị và kiểm thử này không đọc hoặc ghi file nhớ đó.

Repository đã có Git và origin GitHub Private. Trước mỗi lần đồng bộ, cần kiểm
tra lại danh sách file và nội dung các file mới; tên file riêng khác với các
mẫu đã loại trừ vẫn cần được rà soát.

## G5.0 — Kiểm tra cập nhật thủ công

`check_github_update.ps1` chỉ fetch, so sánh commit và liệt kê file thay đổi.
Nó không cài đặt, pull, đổi nhánh hoặc khởi động lại trợ lý. Xem điều kiện an
toàn, cách chạy và cách dừng tại [hướng dẫn G5.0](G5_SAFE_GITHUB_UPDATE.md).

Kiểm thử giả lập, không truy cập GitHub hoặc thiết bị:

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File .\tests\test_safe_github_update.ps1
```

G5.0 FINAL bổ sung kiểm tra mỗi 6 giờ bằng Task Scheduler (chỉ fetch/log),
`apply_approved_update.ps1` có xác nhận cuối cùng, backup SHA-256 và rollback
mã nguồn. Xem cùng [hướng dẫn G5.0](G5_SAFE_GITHUB_UPDATE.md) để nhận và áp dụng
commit đã review. Không tự cài đặt hoặc khởi động lại trợ lý.
