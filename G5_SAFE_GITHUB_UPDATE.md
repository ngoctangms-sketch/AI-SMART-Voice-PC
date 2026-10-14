# G5.0 — Kiểm tra cập nhật GitHub an toàn

G5.0 kiểm tra bản sao `AI-SMART-TV-GitHub` trên Windows 11 bằng PowerShell và
Git đã cài. Đích cố định là `https://github.com/ngoctangms-sketch/AI-SMART-TV.git`.
Không cài thêm thư viện, không dùng API trả phí.

## Phạm vi

Script `check_github_update.ps1` xác minh thư mục `.git` độc lập, repository
gốc, HTTPS origin, nhánh `main`, working tree sạch và các file sẵn có cục bộ.
Nó từ chối cả file chưa theo dõi, biến môi trường chuyển hướng Git, shallow
repository và đường dẫn symbolic link/junction.

Sau đó, nó chỉ fetch nhánh `main` vào `refs/remotes/origin/main`, so sánh hai
commit và hiển thị danh sách file khác nhau. Theo [tài liệu Git fetch](https://git-scm.com/docs/git-fetch),
fetch tải object và cập nhật remote-tracking ref. Vì vậy, đây không phải thao
tác hoàn toàn chỉ đọc: `.git/objects`, ref `origin/main` và reflog tương ứng có
thể thay đổi. File chương trình, local `main`, index và cấu hình riêng không
được cập nhật. Script không ghi `FETCH_HEAD`, không fetch tag/submodule, không
prune ref/tag, không dùng refmap cấu hình thêm và không tự chạy maintenance
hoặc ghi commit-graph.

Không có pull, merge, reset, checkout, cài đặt, push hoặc khởi động lại trợ lý.
Không import/chạy mã Python, microphone, PowerShell hay C# vừa tải về. Hooks,
fsmonitor, external diff và textconv bị vô hiệu hóa trong các lệnh Git của
script; không đổi cấu hình Git đã lưu hoặc cấu hình Windows.

## Cách chạy thủ công

Mở PowerShell tại bản sao repository. Không chạy từ thư mục chương trình gốc.

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File .\check_github_update.ps1
```

Có thể lấy kết quả JSON hoặc thay thời gian chờ cho mỗi lệnh Git (5–120 giây):

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File .\check_github_update.ps1 -AsJson -TimeoutSeconds 30
```

Script mặc định dùng thư mục chứa chính nó, không phụ thuộc thư mục làm việc
của terminal. `-RepositoryPath` chỉ dành cho bản sao repository đúng tên và
đúng origin; không dùng để trỏ tới chương trình gốc hoặc FaceVision.

Máy kiểm tra hiện chặn chạy `.ps1` trực tiếp. Các lệnh trên dùng
`-ExecutionPolicy Bypass` chỉ cho tiến trình PowerShell vừa chạy, sau khi đã
xem và tin cậy file; không gọi `Set-ExecutionPolicy` hoặc sửa chính sách toàn
máy. Có thể bỏ tham số này nếu chính sách hiện có đã cho phép chạy script.

## Đọc kết quả

| State | Ý nghĩa | Exit code |
|---|---|---|
| `UpToDate` | Hai commit trùng nhau tại thời điểm fetch | 0 |
| `UpdateAvailable` | Remote có commit mới, local không có commit riêng | 0 |
| `LocalAhead` | Local có commit chưa có trên remote; cần xem xét | 3 |
| `Diverged` | Hai phía đều có commit riêng; cần xem xét | 4 |
| Các trạng thái lỗi/dừng khác | Chưa xác minh được cập nhật an toàn | 2 |

`LocalCommit` và `RemoteCommit` là mã commit đã so sánh. `Ahead` đếm commit
riêng của local; `Behind` đếm commit chỉ có trên remote. Danh sách file là
khác biệt ròng từ local tới remote, không phải bản vá được thực thi: `A` thêm,
`M` sửa, `D` xóa. Rename được hiển thị thành xóa/thêm. Tên có ký tự đặc biệt
được Git quote/escape; không sao chép tên file vào lệnh rồi thực thi.

Nếu fetch lỗi/quá hạn, script dừng và không lấy `origin/main` cũ để kết luận
"đã có bản mới" hoặc "đã cập nhật". Script không dùng `--force` hay refspec `+`.
Git vẫn có thể cập nhật ref theo dõi `origin/main` khi remote viết lại lịch sử;
local `main` không bị thay đổi. Nếu kết quả là `LocalAhead` hoặc `Diverged`,
hãy dừng để kiểm tra thủ công.
Thông báo lỗi không in nguyên stderr, URL chứa credential hoặc token.

## GitHub Private và xác thực

Git dùng thông tin đăng nhập hiện có trong Git Credential Manager. Script
không chứa, ghi file hoặc hỏi token/mật khẩu, không tự mở hộp thoại đăng nhập.
Nếu thiếu quyền hoặc hết phiên, nó dừng; đăng nhập riêng bằng quy trình GitHub
chính thức rồi chạy lại. Không đưa mật khẩu/token vào chat, tham số URL hay log.

Script dùng Git, không gọi API kiểm tra visibility. Nó xác minh origin cố định
và fetch có quyền truy cập, nhưng không tự chứng nhận repository vẫn Private
ở thời điểm chạy; cần kiểm tra mục visibility trên GitHub khi quản trị repo.

## OneDrive, khóa Git và dấu hiệu bất thường

Trước khi đọc bằng Git, script duyệt metadata file/thư mục, không tải nội dung
placeholder. Nó dừng khi thấy các cờ Offline/RecallOnOpen/RecallOnDataAccess
([mô tả của Microsoft](https://learn.microsoft.com/en-us/windows/win32/fileio/file-attribute-constants)),
đường dẫn liên kết thật, khóa `.lock` trong `.git`, hoặc không đọc được metadata.
Reparse point OneDrive đã sẵn có cục bộ không bị coi là symbolic link.

Script so dấu vết metadata trước/sau kiểm tra, rồi xác nhận lại HEAD, nhánh,
origin, remote ref và working tree sau fetch. Nếu khác, kết quả bị từ chối.
Các kiểm tra này không xác định tuyệt đối trạng thái dịch vụ OneDrive và không
khóa được OneDrive khỏi thay đổi file ngay sau kiểm tra. Nếu biểu tượng OneDrive
đang báo sync pending/lỗi, hãy dừng và chờ đồng bộ ổn định; có thể chọn
"Always keep on this device" hoặc tạm dừng đồng bộ thủ công. Script không tự
thay đổi thiết lập OneDrive.

Nếu báo sai repo/nhánh/remote, có thay đổi local, phân kỳ hoặc khóa Git, không
xóa file, xóa khóa, stash, reset, đổi nhánh hay pull để né cảnh báo. Kiểm tra
nguyên nhân trước. Có thể nhấn `Ctrl+C` để hủy; mỗi lệnh Git cũng có timeout.
Fetch đã hoàn tất có thể đã cập nhật metadata `.git`; không có bước áp dụng
bản cập nhật nào theo sau.

Nếu repository có file chưa commit, script phải dừng trước fetch. Hãy review
thay đổi trước khi commit; bộ kiểm tra không tự commit để vượt điều kiện này.

## Kiểm thử an toàn

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File .\tests\test_safe_github_update.ps1
python -B -m unittest -v test_repository_preparation
```

Bộ PowerShell dùng phản hồi Git và trạng thái file giả lập trong bộ nhớ; không
fetch mạng và không thay đổi `.git`. Hai ca kiểm tra I/O/timeout chỉ tạo tiến
trình PowerShell con vô hại, không chạy Git hoặc mã trợ lý. Không cần Pester
hay package mới. Không chạy `setup_startup.py`, `setup_fast_boot.py`,
`test_chrome.py`, `test_search.py` hoặc khám phá tất cả `test_*.py` tự động.

## G5.0 FINAL: kiểm tra định kỳ và triển khai có xác nhận

`install_update_check_task.ps1` đăng ký `AISmartTV-G5-UpdateCheck` mỗi 6 giờ,
quyền Limited, chỉ khi người dùng đang đăng nhập; không cần lưu mật khẩu
Windows. Nó không ghi đè task cùng tên khác cấu hình. Khi máy tắt/đăng xuất,
không bảo đảm chạy đúng giờ; StartWhenAvailable cho phép chạy bù khi phù hợp.
Task gọi **duy nhất** `run_scheduled_update_check.ps1`, không gọi bộ triển khai.

Thông báo được ghi ở `.update-state/status.json` trong repository. Chưa có
toast Windows; cần mở file này để xem State, LocalCommit, RemoteCommit và
ChangedFiles. Đây là trạng thái kho Git, không phải bằng chứng phiên bản mà
tiến trình trợ lý đang chạy đã nạp vào bộ nhớ. Nếu mất mạng/hết quyền, log ghi
trạng thái dừng, không tự đăng nhập hoặc cài đặt. Có thể tắt task thủ công
trong Task Scheduler. Không dùng Administrator để ép đăng ký nếu bị từ chối.

**Một quy trình sử dụng:** xem `.update-state/status.json`, review commit mới
trên `main`, rồi chạy lệnh dưới đây tại repository (thay giá trị minh họa bằng
SHA đầy đủ đã review). Script tự hiển thị tóm tắt và hỏi xác nhận cuối cùng:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\apply_approved_update.ps1 -ApplicationPath $env:USERPROFILE -ApprovedCommit SHA_MAIN_40_KY_TU_DA_REVIEW
```

`ApplicationPath` phải đúng thư mục chứa chương trình gốc; ví dụ trên dùng thư
mục người dùng như bố trí hiện tại. Không chạy lệnh khi chưa review commit.
Không có nút tự động chấp nhận. Phải nhập nguyên `APPLY <SHA>` sau kiểm thử.
Nếu hủy hoặc kiểm thử lỗi, mã nguồn gốc chưa bị thay đổi.

Ứng viên được xuất từ Git object theo SHA, không checkout hoặc import. Engine
Python chỉ dùng thư viện chuẩn: kiểm tra cú pháp/import nội bộ bằng AST, kiểm
tra đúng phiên bản thư viện đã cài, parse PowerShell và biên dịch C# mà không
nạp DLL. Các kiểm thử thực thi dùng **mã kiểm thử tin cậy hiện tại**, không dùng
script kiểm thử mới tải từ remote. Không pip install hay đổi audio/device.

Chỉ triển khai 9 file: chương trình chính, 6 module `smart_tv_*`, PowerShell
control host và C# native. Không triển khai script Startup, updater, test hoặc
cấu hình thật. Updater vẫn dùng bản mã tin cậy trong checkout hiện tại; không
tự cập nhật chính nó. Repository có thay đổi chưa commit, local đi trước hoặc
phân kỳ đều bị từ chối. Commit chọn phải là tip `main` vừa fetch và được kiểm
tra lại với remote ngay trước lúc ghi file.

Mỗi lần chuẩn bị tạo thư mục riêng `.update-state/deployment-<id>/`, gồm
`candidate/`, `backup/`, `plan.json` với SHA-256. Không tái sử dụng hoặc ghi đè
backup cũ. Backup chỉ lưu mã nguồn, không sao chép cấu hình/lịch sử/bộ nhớ.
Cấu hình thật phải tồn tại và JSON hợp lệ. Hash các file riêng được kiểm tra
trước/sau; chúng không được ghi đè. Lần triển khai đầu chưa có receipt nên
phiên bản mã gốc được ghi nhận bằng hash, không suy đoán là phiên bản kho Git.
Người dùng cần xem kỹ danh sách thay đổi; các chỉnh sửa mã nguồn có trước lần
đầu được giữ trong backup. Những lần sau từ chối nếu mã gốc đã đổi so với
receipt triển khai trước.

Nếu thao tác file thất bại, engine khôi phục các file mã nguồn đã thay đổi từ
backup và kiểm tra lại hash. Nếu file bị sửa tiếp bởi tiến trình khác hoặc
backup hỏng, nó dừng và giữ backup, không ép ghi đè. Nếu mất điện/kill toàn bộ
tiến trình giữa chừng, không thể hứa rollback tự động; dùng khôi phục thủ công
sau khi kiểm tra backup. Không xóa backup hoặc `.update-state` tùy tiện.

Khôi phục chủ động dùng cùng script với `-RestoreTransaction` thay cho
`-ApprovedCommit`, trỏ tới thư mục deployment đã lưu; giữ đúng ApplicationPath.
Script hỏi nhập `RESTORE`, kiểm tra manifest/hash và chỉ khôi phục mã nguồn.

Receipt `.update-state/installed.json` ghi commit đã triển khai thành công vào
file, không chứng nhận microphone thật. Không đóng/restart trợ lý. Chỉ tự
khởi động lại khi người dùng quyết định; các bài thử giọng thật vẫn cần làm
thủ công. `.update-state/` được loại trừ hoàn toàn khỏi Git.

Kiểm thử bổ sung: `python -B -m unittest -v tests.test_safe_update_engine`.
Các ca triển khai/rollback chỉ dùng thư mục giả lập bên trong `.update-state`,
không dùng thư mục chương trình gốc. Không tự động merge Pull Request.
