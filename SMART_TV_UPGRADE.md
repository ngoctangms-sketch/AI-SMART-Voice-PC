# Nâng cấp trợ lý tiếng Việt trong source hiện có

Đã sửa trực tiếp `smart_voice_tv.py`, giữ bộ điều khiển Windows hiện có. Thư mục làm việc ban đầu là FaceVision, không phải dự án TV; bản sửa được chuẩn bị trong `.smart_tv_upgrade`, sau đó áp dụng cạnh file thật `${env:USERPROFILE}\smart_voice_tv.py`. Không tạo ứng dụng TV mới.

## Phạm vi kiểm tra ban đầu

Đã đọc toàn bộ file đang mở (31.899 byte), các import, bộ điều phối, thu âm, phát âm, học lệnh, YouTube, bản đồ, ứng dụng, phím media và vòng lặp chính. Không tìm thấy requirements/pyproject cạnh file bằng các đường dẫn đã kiểm tra. Không quét toàn bộ dữ liệu cá nhân trong hồ sơ Windows.

Python hiện có: 3.14.7. Dependencies đã có: numpy 2.5.3, sounddevice 0.5.6, SpeechRecognition 3.17.0, edge-tts 7.2.8. Không cài/gỡ/nâng cấp package hoặc thay interpreter. SpeechRecognition có cảnh báo `standard-aifc` trên Python 3.14 nhưng import thành công.

Source này điều khiển Windows bằng phím media, mở trình duyệt và shortcut desktop. Chưa thấy thư viện kết nối trực tiếp Samsung/LG/Android TV, lệnh Netflix hoặc giao thức ghép đôi TV. Vì vậy chưa thể khẳng định có kết nối TV trực tiếp chỉ từ source này.

## Những thay đổi

- `smart_tv_info.py`: nguồn dữ liệu tách khỏi điều khiển, kiểm tra kiểu/đơn vị/thời điểm, timeout, cache ngắn, phân loại câu hỏi, ngữ cảnh 90 giây, lịch sử vàng ghi nguyên tử.
- `smart_tv_audio.py`: giữ edge_tts giọng Hoài My và VLC/Windows; hàng đợi có giới hạn, hủy phát/sinh giọng, không cắt ở 12 giây, dọn MP3 tạm; thử voice tiếng Việt Windows đã có nếu mạng TTS lỗi.
- `smart_voice_tv_config.json`: ??a ?i?m ?? c?u h?nh (tọa độ trung tâm, không phải vị trí thiết bị), thời hạn chờ/cache/VAD/giọng đọc.
- `smart_voice_tv.py`: đưa câu hỏi vào đúng nhánh trước từ khóa web/media rộng, thông tin chạy trên một worker có hàng đợi thay thế; bỏ phản hồi cũ nếu có lệnh mới; sửa wake word, giới hạn độ dài thu âm, giữ 0,3 giây âm đầu câu.
- Không còn tắt các tiến trình pythonw khác khi mở trùng. Import không khởi động thread, microphone hoặc gửi phím. Mutex chỉ tạo trong main.
- Sửa các lỗi cũ phát hiện: “mở YouTube” tìm video tên “mở”; “tắt tiếng” đi vào nhánh đóng ứng dụng; “hủy tắt máy tính” có thể lập lịch tắt thay vì hủy.
- Giữ các hàm điều khiển TV/Windows, tìm microphone, mở desktop, YouTube, bản đồ, đóng YouTube và các cấu hình lệnh đã học. Có đối chiếu AST các hàm điều khiển trước/sau.

## Nguồn và hành vi khi thiếu dữ liệu

- Giá trong nước: [bảng chính thức Phú Quý](https://phuquygroup.vn/giavang), SJC và nhẫn 999.9, cột VNĐ/chỉ. Quy đổi 10 chỉ = 1 lượng. Đọc mua và bán riêng. Không đoán đơn vị bằng độ lớn số.
- Giá thế giới: [Gold API](https://gold-api.com/), endpoint `https://api.gold-api.com/price/XAU`, kiểm tra XAU, USD, updatedAt; giá giao ngay tham khảo, không giả thành bid/ask.
- Giá trong nước chỉ đọc là hiện tại khi cùng ngày Việt Nam và không quá 12 giờ. Giá thế giới giới hạn 15 phút. Thời điểm tương lai quá 5 phút bị bỏ qua. Dữ liệu cũ được thông báo ngày giờ, không đọc giá cũ thành hôm nay.
- Lịch sử: `smart_tv_gold_history.json` sinh khi chạy; giữ mẫu gần nhất mỗi ngày/loại/nguồn/đơn vị. So với đúng hôm qua cùng nguồn, báo rõ thời điểm mẫu; đây không phải giá đóng cửa chính thức nếu mẫu chưa phải cuối phiên. Lần đầu chưa có lịch sử sẽ nói thiếu dữ liệu, không suy ra từ snippet.
- Thời tiết: [Open-Meteo](https://open-meteo.com/en/docs), dữ liệu mô hình hiện tại và dự báo theo giờ/ngày; đọc cảm giác như, khả năng mưa, khoảng nhiệt độ. Không coi đây là số đo trạm tại nhà. Kiểm tra đơn vị °C, %, múi giờ và độ mới tối đa 1 giờ. Địa điểm khác có thể nói “thời tiết ở Hà Nội”, hỏi tiếp giữ địa điểm trong ngữ cảnh; hết ngữ cảnh trở lại mặc định.
- Điểm tin: RSS HTTPS VnExpress, Tuổi Trẻ và Google News RSS; kiểm tra ngày đăng/link, chọn 3–5 tin trong 24 giờ qua, lọc tiêu đề và URL trùng. Google News chỉ nhận nhà xuất bản trong danh sách nguồn báo đã cấu hình trong code. Chỉ đọc tiêu đề RSS, không lấy toàn văn hay vượt trang chặn. Nếu chỉ có một nguồn hoặc thiếu số tin yêu cầu sẽ nói rõ.
- Tìm kiếm/giải thích mặc định: Wikipedia tiếng Việt cho kiến thức bách khoa, RSS theo chủ đề cho thông tin mới. Trích đoạn liên quan không được trình bày thành câu trả lời suy luận AI đầy đủ hay tìm kiếm toàn bộ Internet. Nếu không đủ dữ liệu thì nói rõ giới hạn. Giờ/ngày và cộng trừ nhân chia được xử lý tại máy, không gọi API.
- [Brave Search API và Answers](https://api-dashboard.search.brave.com/documentation/resources/skills) vẫn được giữ như tùy chọn. Mặc định `paid_search_enabled: false`: kể cả môi trường có `BRAVE_SEARCH_API_KEY` vẫn không gọi Brave. Chỉ gọi khi người dùng tự bật cấu hình và tự cung cấp key; nếu lỗi sẽ thử nguồn miễn phí. Không đăng ký dịch vụ hoặc thay đổi biến môi trường của Windows. Không có OpenAI/Gemini SDK hoặc yêu cầu API của các dịch vụ đó trong source này.
- Mọi mô hình chỉ sinh văn bản; không được cấp quyền chạy lệnh hệ thống/TV. Việc model có liên kết nguồn chưa chứng minh mọi diễn giải đúng; cần kiểm thử chất lượng với khóa thật trước khi sử dụng như công cụ nghiên cứu đa nguồn.
- API lỗi, dữ liệu sai hoặc mất mạng: đọc thông báo thiếu dữ liệu, không thay bằng giá/nhiệt độ tưởng tượng. STT Google vẫn cần mạng theo kiến trúc cũ. Nếu cả edge_tts và voice Việt Windows không dùng được, chỉ còn thông báo console; chưa có gói TTS offline tự cài.

## Sử dụng

Khởi động lại đúng tiến trình trợ lý đang chạy để nạp source mới; thay file không thay code đã nạp trong tiến trình cũ. Không mở thêm một bản khi mutex của bản cũ còn tồn tại. Không tắt hàng loạt pythonw. Có thể chạy từ PowerShell bằng interpreter hiện có:

```powershell
python -X utf8 .\smart_voice_tv.py
```

Ví dụ: “mèo mèo giá vàng hôm nay”, “mèo mèo hôm nay bao nhiêu độ”, “mèo mèo chiều nay có mưa không”, “mèo mèo đọc tin tức nổi bật hôm nay”. Sau câu trả lời, cửa sổ 25 giây cho câu hỏi thông tin tiếp theo không cần wake word. Lệnh hệ thống/TV vẫn cần wake word. Âm thanh từ TV vẫn có thể làm STT nhận sai trong cửa sổ hội thoại; đặt `followup_seconds` thành 0 nếu môi trường loa lớn.

Nhấn **F8** để dừng đọc hoặc bỏ câu trả lời đang chờ. Microphone khóa trong lúc phát và đợi 0,35 giây cho âm dội tắt. Chưa hỗ trợ chen lời bằng giọng nói trong lúc trợ lý đang đọc vì chưa xác nhận khử vọng phần cứng. Các lệnh “dừng đọc” xử lý được khi microphone đang nghe, không phải lúc đang khóa.

Không cần khai báo khóa API để sử dụng các nguồn mặc định. Nếu chủ động dùng Brave thì cần cả `paid_search_enabled: true` trong JSON và `BRAVE_SEARCH_API_KEY` trong môi trường; người dùng tự kiểm tra điều kiện gói của mình. Không gửi khóa vào chat hoặc ghi vào source.

## Kiểm thử và giới hạn xác nhận

Trước khi áp dụng: 59 bài kiểm thử đạt (41 thông tin, 5 âm thanh, 13 điều phối). Gồm trường hợp mất mạng, timeout, HTTP 401/403/429/5xx, JSON/XML sai, giá không hợp lệ, cột bảng thay đổi, số NaN/Infinity, ngày cũ/tương lai, đơn vị sai, nguồn thiếu dữ liệu, so sánh khác nguồn, cache, ngữ cảnh và hủy âm thanh/phản hồi cũ.

Kiểm tra mạng thật: lấy được thời tiết ??a ?i?m ?? c?u h?nh, giá thế giới và RSS. Phú Quý trả đúng schema nhưng ghi 10/10/2026 lúc 16:23 ở lần kiểm tra sáng 12/10; hệ thống đã báo là dữ liệu cũ. PNJ/SJC không truy cập được trong bước khảo sát; không bỏ TLS hoặc vượt chặn để lấy giá. Tuổi Trẻ chưa trả bài phù hợp trong lần smoke test, nên điểm tin nói chỉ một nguồn khả dụng. Kết quả chi tiết ở `smart_tv_tests/live_smoke_results.json`.

Đã liệt kê được mic HIK và sinh MP3 tiếng Việt thật (26.928 byte); xem `smart_tv_tests/audio_smoke_results.json`. **Chưa thu âm câu lệnh thật, chưa nghe loa/TV, chưa điều khiển TV thật, chưa kiểm thử Brave có khóa thật.** Không có cam kết độ trễ cố định; thời gian đo API không bao gồm STT, TTS và phát loa.

Kiểm thử tại chỗ sau cài:

```powershell
python -X utf8 -m unittest discover -s .\smart_tv_tests -p 'test_smart_tv_*.py'
```

Bài đối chiếu AST với bản gốc có thể skip ở vị trí cài nếu baseline không ở cạnh source; phép đối chiếu đã chạy trước khi áp dụng. Các bài điều khiển đều mock gửi phím/mở web, không tác động Windows.

## Sao lưu và khôi phục

`smart_tv_backups/<thời điểm>/` chứa file chính trước nâng cấp, bộ nhớ/cấu hình nếu có và manifest SHA256. Kiểm tra hash source còn nguyên trước khi áp dụng. File cấu hình mới chỉ được tạo khi chưa có; không ghi đè cấu hình người dùng. Không tự đổi startup/task scheduler, không khởi chạy trợ lý nền khi cài.

Để quay lại, dừng đúng tiến trình trợ lý rồi chép `smart_voice_tv.py` từ thư mục backup về vị trí gốc. Không cần xóa dữ liệu mới; bản cũ không import các module mới. Bộ nhớ người dùng không bị thay đổi trong quá trình triển khai/kiểm thử. File `restore.ps1` trong backup thực hiện chép lại file chính.

## Điều chỉnh lệnh cập nhật mã (12/10/2026)

Đã kiểm tra: cơ chế trước đây chỉ khởi động lại tiến trình để nạp source trên đĩa, không tự viết/tải mã Python. Nay các câu “meo meo update code”, “cập nhật code”, “cập nhật AI”, “load lại code” chỉ thông báo tính năng cập nhật bằng giọng nói đã tắt và tiếp tục chạy. Không mở trình duyệt, tìm kiếm AI hoặc thoát/khởi động lại từ các câu này. Các lệnh “khởi động lại trợ lý”, “khởi động lại AI”, “restart ai”, “reset ai” được giữ riêng như trước.

Khởi động thủ công bằng lệnh PowerShell trong phần Sử dụng. Nếu bản cũ đang chạy ở terminal, nhấn Ctrl+C tại đúng terminal trước, rồi chạy lại. Nếu chạy ẩn bằng pythonw, thoát đúng tiến trình trợ lý (có thể dùng “meo meo thoát tool” khi mic đang nghe), tránh tắt tất cả Python. Chờ khoảng 8 giây hiệu chỉnh mic và lời báo sẵn sàng. Giữ yên trong thời gian hiệu chỉnh.

Thử lần lượt: “meo meo hôm nay bao nhiêu độ”, chờ đọc xong rồi “còn ngày mai”; “meo meo chiều nay có mưa không”; “meo meo tổng hợp giá vàng hôm nay”. Thời tiết mặc định ??a ?i?m ?? c?u h?nh. Giá vàng/thời tiết không cần khóa Brave. Giá vàng phải đọc tên nguồn, ngày giờ; nếu nguồn cũ/thiếu lịch sử phải báo rõ, không khẳng định giá mới hoặc tăng/giảm. Nhấn F8 để ngắt đọc. Mic khóa khi trợ lý đang phát; chờ nói xong hoặc nhấn F8 trước câu mới.

Để xác nhận lệnh đã tắt: nói “meo meo update code”; trợ lý phải báo lệnh cập nhật mã đã tắt và tiếp tục nghe. Để kiểm tra chức năng cũ: “meo meo mở YouTube”, “meo meo tăng âm lượng”, “meo meo giảm âm lượng”. Các bài tự động không thay thế việc nghe thử loa, nhận giọng thật và TV tại chỗ.

## Chế độ miễn phí (nâng cấp tiếp ngày 12/10/2026)

Sửa module thông tin, bổ sung cấu hình nguồn/cache/retry, cập nhật bộ kiểm thử và tài liệu. `smart_voice_tv.py` và `smart_tv_audio.py` được giữ nguyên so với bản sửa VTV Go/loa đã chạy. Không cài package, không tải model, không thay microphone hoặc thiết bị loa Windows. Không tạo dự án TV khác.

Các nguồn mặc định không cần key:

| Chức năng | Thứ tự nguồn | Kiểm tra trước khi đọc |
| --- | --- | --- |
| Thời tiết | Open-Meteo forecast, rồi GFS | Dữ liệu hiện tại tối đa 1 giờ; °C, %, múi giờ Việt Nam; bỏ nguồn sai schema hoặc cũ |
| Vàng trong nước | Phú Quý, PNJ/PJP, rồi Vàng.today | Mua/bán riêng, VND/lượng, cùng ngày Việt Nam, tối đa 12 giờ; thời điểm từ nguồn |
| Vàng thế giới | Gold API | XAU/USD, timestamp không quá 15 phút; giá giao ngay tham khảo |
| Điểm tin | VnExpress, Tuổi Trẻ, Google News RSS | Tin tối đa 24 giờ, liên kết HTTPS, bỏ trùng tiêu đề/URL; 3 tin mặc định, có thể yêu cầu 5 |
| Kiến thức | Wikipedia tiếng Việt, rồi RSS theo chủ đề | Nêu tên mục và ngày sửa đổi; từ chối trang định hướng, thiếu trích đoạn hoặc nguồn sai |

PNJ/PJP là adapter bảng HTML có kiểm tra đơn vị/ngày giờ từng hàng. Trang hiện có thể chỉ trả “đang tải dữ liệu”; lúc đó bỏ qua, không đoán nội dung JavaScript. SJC trả 403 ở phần dữ liệu trong khảo sát; không tích hợp cách vượt chặn. BTMC thiếu thông tin khối lượng rõ ràng trong bảng đã khảo sát nên chưa sử dụng số tiền của bảng này.

Nguồn cuối [Vàng.today](https://www.vang.today/en/api) công bố API miễn phí, không cần key, đơn vị VND/lượng. Trợ lý chỉ gọi endpoint từng mã SJL1L10/SJ9999, kiểm tra loại vàng, timestamp và ngày/giờ nhất quán. Đọc rõ đây là **nguồn tổng hợp tham khảo**, chưa đối chiếu trực tiếp doanh nghiệp ở lần đó. Không lấy `change_buy/change_sell` để giả so sánh hôm qua; so sánh vẫn dựa mẫu cùng nguồn/loại/đơn vị/URL đã lưu tại máy.

Mỗi GET có timeout 5 giây, tối đa một lần thử lại khi lỗi kết nối/5xx. Không thử lại 401/403/429 hoặc POST Brave; không vượt CAPTCHA, đăng nhập, TLS hay cơ chế chặn. Có giới hạn kích thước phản hồi 1,5 MB. Tác vụ thông tin giữ worker nền hiện có; lệnh mới hủy phản hồi cũ. Nhiều nguồn cùng lỗi có thể làm tổng thời gian chờ dài hơn timeout một request, nhưng số nguồn/số lần thử đều hữu hạn.

Các trường thêm trong `smart_voice_tv_config.json`:

- `weather_sources`, `gold_sources`, `news_sources`, `knowledge_sources`: danh sách tên nguồn trong bảng trên; chỉ nhận nguồn đã được hỗ trợ, không tự chạy URL/mã tùy ý.
- `request_retries: 1`: chỉ chấp nhận 0 hoặc 1.
- `news_count: 3`: số tin mặc định, từ 3 đến 5.
- `weather_cache_seconds: 120`, `gold_cache_seconds: 60`, `news_cache_seconds: 180`, `knowledge_cache_seconds: 3600`; cache tối đa 64 mục. Cache không biến vàng/thời tiết đã cũ thành dữ liệu hiện tại.
- `paid_search_enabled: false`: giữ mặc định này để không gọi Brave dù có key. `ai_enabled` là tùy chọn cũ, chỉ được xét bên trong nhánh Brave đã được bật riêng.

Điều kiện nguồn và ghi công:

- [Open-Meteo](https://open-meteo.com/en/terms) miễn phí cho sử dụng phi thương mại, bao gồm tự động hóa tại nhà; dữ liệu CC BY 4.0, [giấy phép](https://creativecommons.org/licenses/by/4.0/). Trợ lý chuyển dữ liệu thành bản đọc, luôn nêu nguồn và thời điểm mô hình. Giữ mức gọi thấp bằng cache.
- Wikipedia dùng [REST Search](https://www.mediawiki.org/wiki/API:REST_API/Reference) và [Page Summary](https://www.mediawiki.org/wiki/Page_Content_Service). Văn bản được trích ngắn, bỏ đánh dấu HTML; có tên bài/ngày sửa đổi trong lời đọc, liên kết bài trong log. Ghi công Wikipedia và các tác giả đóng góp, theo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) và [điều khoản Wikimedia](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use). Xem lịch sử bài tại URL nguồn để biết tác giả.
- Chỉ đọc tiêu đề do nguồn [VnExpress RSS](https://vnexpress.net/rss), [Tuổi Trẻ RSS](https://tuoitre.vn/rss.htm), [Google News RSS](https://news.google.com/rss?hl=vi&gl=VN&ceid=VN:vi) cung cấp; không tải/đọc toàn văn bài báo. Google News RSS không phải API tìm kiếm tổng quát có cam kết ổn định; khi lỗi dùng RSS báo còn hoạt động.

Kiểm thử mới: mất key; có key nhưng không bật dịch vụ thương mại; Brave lỗi thì dùng nguồn miễn phí; HTTP timeout/retry/403/429; forecast lỗi/cũ thì GFS; vàng chính thức lỗi/cũ thì nguồn sau; ngày/đơn vị/mua bán sai; không so khác nguồn; 5 tin, cache và bỏ trùng; RSS theo chủ đề không đọc tiêu đề ngoài chủ đề; Wikipedia thiếu nguồn/trang định hướng; đồng hồ và phép tính không gọi mạng. Mọi kiểm thử điều khiển/âm thanh cũ vẫn chạy.

Kết quả đầy đủ ở `smart_tv_tests/free_test_results.json`, log `free_test_output.log`; bản trước cài ở `free_preinstall_test_results.json`. Trước cài có file gốc cạnh bản sửa nên kiểm tra AST các hàm điều khiển chạy đầy đủ. Sau cài, đúng một test AST có thể bỏ qua vì file gốc nằm trong backup, không đặt cạnh ứng dụng; các test hành vi điều khiển vẫn chạy. Không có test phần cứng nào bị gọi là thành công nhờ mock.

`smart_tv_tests/free_live_smoke_results.json` ghi kiểm tra mạng thật không key: thời tiết forecast/GFS ??a ?i?m ?? c?u h?nh, Phú Quý SJC/nhẫn, Gold API, Vàng.today dự phòng, RSS 5 tin và tìm theo chủ đề, Wikipedia và phép tính. Các câu trả lời dữ liệu đạt kiểm tra ở lần chạy; không đảm bảo nguồn sẽ luôn đáp ứng. Edge TTS tạo MP3 tiếng Việt thật, chưa phát file trong bài smoke test. Không thu giọng thật hoặc kiểm tra TV/Netflix tại chỗ trong giai đoạn này.

STT Google, Edge TTS, dữ liệu mới, Wikipedia, RSS, YouTube và VTV Go vẫn cần Internet. Khi mất mạng, số liệu không được bịa; cache còn mới có thể phục vụ thông tin đã lấy. Chưa có STT/TTS offline tiếng Việt được cài thêm; chỉ dùng voice Windows Việt đã có nếu phù hợp. Mic vẫn khóa trong lúc đọc để tránh tự nhận âm loa; dùng F8 để ngắt trước câu mới.

Thử thực tế sau khi trợ lý báo sẵn sàng:

1. “Meo meo hôm nay bao nhiêu độ?” rồi “Còn chiều nay có mưa không?” — mặc định ??a ?i?m ?? c?u h?nh.
2. “Meo meo tổng hợp giá vàng hôm nay” — nghe nguồn, ngày giờ, mua/bán; thiếu lịch sử hôm qua phải nói rõ.
3. “Meo meo đọc 5 tin tức nổi bật hôm nay”.
4. “Meo meo mưa là gì?” hoặc “Meo meo tìm thông tin mới nhất về năng lượng tái tạo”.
5. “Meo meo mở VTV Go”, “Meo meo mở YouTube”, “Meo meo tăng âm lượng”.

Chờ lời đọc kết thúc hoặc nhấn F8 trước câu tiếp theo. Khởi động lại dùng đúng lệnh Python ở phần Sử dụng, hoặc “Meo meo khởi động lại trợ lý”; không mở hai bản cùng lúc. Cơ chế “update code” tiếp tục bị vô hiệu hóa như đã yêu cầu.

## G4 — mở ứng dụng trên PC Windows 11 (12/10/2026)

Người dùng xác nhận chạy trên PC Windows 11 và cho phép mở website chính thức khi chưa cài ứng dụng. Không thêm giao thức TV, không cài ứng dụng hoặc thư viện. Bản sao trước sửa: `${env:USERPROFILE}\smart_tv_backups\g4-apps-20261012-022036-401` (có manifest SHA256, mã nguồn, cấu hình và kiểm thử). Không ghi đè bộ nhớ người dùng.

`smart_tv_apps.py` nhận diện lệnh mở Netflix, VieON, HBO GO/HBO Max/Max, YouTube, VTV Go, FPT Play, TV360 và Galaxy Play. `smart_voice_tv.py` chuyển lệnh này vào bộ mở riêng trước tìm kiếm/đọc thông tin; hủy phản hồi đang chờ. Thành công gửi yêu cầu mở không phát TTS. Nếu lỗi chỉ đọc thông báo ngắn. Câu hỏi “Netflix có phim gì hay?”, “Giới thiệu phim trên VieON” đi đến nhánh thông tin; “Đọc tin tức về Netflix” lấy RSS theo chủ đề, không mở ứng dụng hoặc tự phát YouTube.

Thứ tự mở: AppID thực tế từ [Get-StartApps](https://learn.microsoft.com/en-us/powershell/module/startlayout/get-startapps?view=windowsserver2025-ps), rồi shortcut `.lnk`/`.exe` có tên chính xác, rồi website khi `app_web_fallback_enabled` là boolean `true`. Không tự tạo AppID. Danh sách ứng dụng cache 30 giây, PowerShell timeout 5 giây. Không xác định được danh sách hoặc có nhiều AppID thì báo lỗi rõ ràng. Nếu ứng dụng đã cài nhưng Windows mở lỗi thì không mở thêm website đồng thời. “Mở Netflix trên trình duyệt” chọn website trực tiếp. Yêu cầu rõ “trên TV” báo chưa có kết nối TV, vì triển khai hiện tại là PC.

Kiểm tra trực tiếp phiên Windows ngày 12/10 tìm thấy Netflix với AppID do Windows trả về. Không tìm thấy bảy dịch vụ còn lại trong Start Menu/shortcut Desktop, nên dùng website. Kết quả này có thể thay đổi khi người dùng cài/gỡ ứng dụng; không phải danh sách mọi phần mềm trên toàn bộ ổ đĩa.

| Lệnh/tên dịch vụ | Website chính thức khi dùng trình duyệt |
| --- | --- |
| Netflix | https://www.netflix.com/vn/ |
| VieON | https://vieon.vn/ |
| HBO GO / HBO Max / Max | https://www.hbomax.com/vn/vi |
| YouTube | https://www.youtube.com |
| VTV Go | https://vtvgo.vn |
| FPT Play | https://fptplay.vn/ |
| TV360 | https://tv360.vn/ |
| Galaxy Play | https://galaxyplay.vn/ |

[HBO Max Việt Nam](https://help.hbomax.com/vn-vi/answer/detail/000002564) xác nhận dịch vụ hiện hành và hỗ trợ máy tính. Tên nói “HBO GO” được nhận diện thành HBO Max, không cố chạy mã ứng dụng HBO GO cũ. Website có thể yêu cầu đăng nhập hoặc chặn truy cập tự động; không vượt chặn hoặc tự điền tài khoản. [Hướng dẫn TV360 trên web](https://static-zlr.tv360.vn/tv360-static/support/v1.0.2/hdsd/TV360_HD_WEB.pdf) xác nhận miền TV360. Các website vẫn cần Internet.

File thay đổi G4: `smart_voice_tv.py`, thêm `smart_tv_apps.py`, thêm duy nhất cấu hình `app_web_fallback_enabled`, cập nhật `test_smart_tv_controller.py`, thêm `test_smart_tv_apps.py` và tài liệu này. `smart_tv_info.py`, `smart_tv_audio.py`, vị trí ??a ?i?m ?? c?u h?nh, các nguồn dữ liệu, bộ nhớ người dùng và thao tác điều khiển Windows cũ được giữ nguyên. Các hàm điều khiển cũ đã đối chiếu AST trước cài.

Kiểm thử trước cài: 141/141 đạt, không bỏ qua. Có mock cho cả tám lệnh mở (sau tách wake word), câu hỏi thông tin/tin tức, AppID do Windows trả về, shortcut, thiếu ứng dụng, lỗi Shell/trình duyệt, danh sách lỗi/timeout/không rõ ràng, alias đã học và hủy giọng đọc. Lệnh mở rõ ràng luôn ưu tiên hơn alias trùng tên; bộ nhớ vẫn được giữ. Chạy lại toàn bộ bộ kiểm thử sau cài; đúng một kiểm thử AST có thể skip vì bản gốc được giữ trong backup thay vì cạnh ứng dụng. Báo cáo `smart_tv_tests/g4_test_results.json`, log `g4_test_output.log`, bản trước cài `g4_preinstall_test_results.json`. `g4_inventory_results.json` dùng danh sách Windows thật nhưng mock thao tác mở để không mở tám cửa sổ; không được coi là thử hiển thị ứng dụng thật.

Windows Shell nhận yêu cầu không chứng minh cửa sổ đã hiển thị, đăng nhập hoặc phát phim. Kiểm thử mock không thay thế nhận giọng thật, nghe loa và quan sát màn hình. Không tuyên bố đã mở ứng dụng trên Smart TV thật.

Thử trực tiếp Netflix lúc 09:43 ngày 12/10/2026: Windows nhận đúng một lệnh mở ứng dụng đã cài; tìm thấy cửa sổ Netflix hiển thị sau lệnh (trước đó chưa có). Không gọi TTS hoặc module thông tin. Báo cáo `smart_tv_tests/g4_launch_smoke_results.json`. Chưa thử microphone, đăng nhập hoặc phát phim. Sau khởi động lại, log trợ lý báo sẵn sàng và đã phát xong lời khởi động; cần người dùng nghe thực tế tại loa. Các dịch vụ còn lại mới kiểm tra đường dẫn và routing bằng mock, chưa xác nhận giao diện trên máy.

Sau khi trợ lý báo sẵn sàng, thử “Meo meo mở Netflix”, “Meo meo mở VieON”, “Meo meo mở HBO Go”, “Meo meo mở VTV Go”. Ứng dụng/website phải mở và không đọc giới thiệu tiếp theo. Người dùng tự đăng nhập. Thử “Meo meo Netflix có phim gì hay?” và “Meo meo đọc tin tức về Netflix”: chỉ đọc thông tin từ nguồn hỗ trợ, không mở dịch vụ. Thử lại “Meo meo hôm nay bao nhiêu độ?”, “Meo meo tổng hợp giá vàng hôm nay” và âm lượng để kiểm tra các chức năng cũ.

## G4.2 — mở website và Google Search (12/10/2026)

Sửa trực tiếp `smart_voice_tv.py`, thêm `smart_tv_web.py` và `smart_tv_tests/test_smart_tv_web.py`; cập nhật tài liệu này. Không thay đổi `smart_tv_info.py`, `smart_tv_audio.py`, `smart_tv_apps.py`, cấu hình, dữ liệu lịch sử vàng hoặc bộ nhớ người dùng; không cài package/model. Backup trước sửa: `${env:USERPROFILE}\smart_tv_backups\g42-web-20261012-025344-210`, gồm source, cấu hình, bộ kiểm thử và manifest SHA256.

Lệnh mở/tìm website được tiêu thụ một lần trước AI/RSS và các từ khóa điều khiển Windows. Mở ứng dụng đã biết vẫn ưu tiên cơ chế G4. Các lệnh desktop, phát nhạc/phim, VTV theo kênh và bản đồ rõ ràng được giữ. Lệnh mở web hủy lời đọc đang chờ, không gọi TTS cả khi trình duyệt lỗi; lỗi chỉ được ghi log và in thông báo ngắn. Không gọi API tìm kiếm, không lấy Google AI Overview.

| Tên đã xác minh | Địa chỉ mở trực tiếp |
| --- | --- |
| Báo Mới | https://baomoi.com |
| Báo 24h / báo 24 giờ / 24h.net | https://www.24h.com.vn |
| VnExpress / VN Express | https://vnexpress.net |
| Tuổi Trẻ | https://tuoitre.vn |
| Dân Trí | https://dantri.com.vn |
| Thanh Niên | https://thanhnien.vn |
| VietnamNet | https://vietnamnet.vn |
| Google | https://www.google.com |
| YouTube | https://www.youtube.com (G4 vẫn ưu tiên ứng dụng đã cài khi yêu cầu mở ứng dụng) |

Các miền trên do người dùng chỉ định; đã đối chiếu trang chính thức, riêng Báo Mới có thể timeout khi truy cập tự động. `24h.net` là cách gọi nhầm được sửa thành 24h.com.vn theo yêu cầu, không khẳng định miền .net thuộc báo. Alias chỉ khớp toàn bộ tên, không đổi miền tương tự như `24h.net.example.org`.

Hỗ trợ “mở”, “vào”, “truy cập”, “mở trang/web/website”, “cho anh xem”, “tìm trang web”; tên báo chấp nhận tiếng Việt có/không dấu. “Mở 24h chấm com chấm vn” mở đúng báo 24h. Tên miền được đọc trực tiếp được kiểm tra cú pháp và mở HTTPS, kể cả IDN, không tự suy đoán chủ sở hữu hay cam kết server đang hoạt động. URL nhập trực tiếp giữ nguyên chữ hoa/thường trong đường dẫn; nhận giọng nói có thể vẫn làm mất chữ hoa.

Chưa xác định URL: mở `https://www.google.com/search?q=...` bằng trình duyệt mặc định; dùng `urllib.parse.urlencode`, không nhấp kết quả đầu tiên/quảng cáo. “Tìm Google giá vàng hôm nay” mở kết quả Google; “giá vàng hôm nay” vẫn đọc báo cáo. Từ khóa “shutdown”, “khởi động lại AI” nằm trong truy vấn Google không được thực thi. Truy vấn có giới hạn 500 ký tự và URL tối đa 2048 ký tự. Không cần key, nhưng trình duyệt/Google và các website cần Internet.

Chỉ HTTP/HTTPS; HTTP được nâng lên HTTPS. Không mở URL chứa tài khoản/mật khẩu, scheme `file:`, `javascript:`, `shell:`, đường dẫn máy, IP/localhost, cổng ngoài 80/443, ký tự điều khiển hoặc liên kết có phần mở rộng tải tệp rõ ràng. Không dùng shell để mở URL, không đăng nhập, tải file bằng chương trình hoặc vượt CAPTCHA. Trình duyệt và server vẫn tự xử lý trang/redirect; trợ lý không xác minh mọi nội dung của website chưa biết. Lệnh mở web vẫn cần wake word “Meo meo”, không tự mở từ câu hỏi nối tiếp.

“Đọc tin tức hôm nay” giữ RSS. “Đọc tin mới trên Báo Mới” không mở web: khi chưa có RSS hợp lệ từ Báo Mới, đọc thông báo giới hạn. Yêu cầu đọc từ VnExpress/Tuổi Trẻ chỉ lấy feed tương ứng nếu nguồn đã bật; không đặt tên báo khác lên thông tin trả về. Không bổ sung scraper toàn văn hoặc nguồn RSS chưa xác minh.

Kiểm thử trước cài: 175/175 đạt, gồm toàn bộ 141 bài cũ và 34 bài mới, không skip. Sau cài chạy lại tất cả; một bài đối chiếu AST được skip do bản gốc ở backup, bài này đã đạt trước cài. Báo cáo `smart_tv_tests/g42_test_results.json`, `g42_test_output.log`, `g42_preinstall_test_results.json`; kiểm thử mock không chứng minh trình duyệt đã hiển thị hoặc microphone đã nhận giọng thật. Các module thông tin/âm thanh/ứng dụng và cấu hình được đối chiếu SHA256 để bảo đảm giữ nguyên.

Thử sau khi báo sẵn sàng: “Meo meo mở Báo Mới”, “Meo meo mở 24h.net”, “Meo meo vào trang web VnExpress”, “Meo meo mở một trang báo điện tử”, “Meo meo tìm Google giá vàng hôm nay”. Website hoặc kết quả Google phải hiện ra, không có lời giới thiệu. Tiếp tục thử “Meo meo đọc tin tức hôm nay”, “Meo meo hôm nay bao nhiêu độ”, “Meo meo tổng hợp giá vàng hôm nay”, “Meo meo mở Netflix” để kiểm tra các chức năng cũ. Không chạy thêm bản trợ lý nếu bản hiện tại đang nghe.

Kết quả sau cài: 174 đạt, không lỗi, đúng một bài AST skip như giải thích trên. Thử trực tiếp trên PC ngày 12/10: dùng bốn lệnh dạng văn bản đã tách wake word để mở Báo Mới, 24h.net, VnExpress và “một trang báo điện tử”. Đọc thanh địa chỉ qua Windows UI Automation xác nhận ba miền báo và Google Search có đúng truy vấn; không nhấp hoặc tự chọn kết quả. Cả bốn lệnh gọi trình duyệt đúng một lần, không gọi TTS hoặc nhánh thông tin. Ba homepage báo trả HTTPS 200 và HTML. Kết quả trong `smart_tv_tests/g42_live_results.json`; đây không phải kiểm thử nhận giọng thật qua microphone hay xác nhận toàn bộ nội dung trang. Không kiểm thử đăng nhập hoặc phát nội dung.

## G4.3 — điều khiển Windows, Chrome/Edge và video (12/10/2026)

Backup G4.2 trước sửa: `${env:USERPROFILE}\smart_tv_backups\g42-before-g43-20261012-032243-005`, gồm source, cấu hình, kiểm thử và manifest SHA256. Người dùng xác nhận G4.2 đã vượt 4/4 thử microphone; đó không phải kết quả thử microphone G4.3.

Sửa `smart_voice_tv.py` để phân loại các lệnh điều khiển chính xác trước mở ứng dụng/web/thông tin; sửa kiểm thử định tuyến `smart_tv_tests/test_smart_tv_controller.py`. Thêm `smart_tv_controls.py`, `smart_tv_control_host.ps1`, `smart_tv_control_native.cs`, `smart_tv_tests/test_smart_tv_controls.py` và `smart_tv_tests/control_policy_checks.ps1`. Module giá vàng/thời tiết/RSS, âm thanh, mở ứng dụng, mở web và cấu hình giữ nguyên, được đối chiếu SHA256 khi triển khai. Không cài thư viện/model, không thêm API, không yêu cầu chạy Administrator. C# chỉ là lớp gọi API Windows được PowerShell/.NET có sẵn biên dịch khi xử lý lệnh.

Mọi lệnh dưới đây cần tiền tố **“Meo meo”**. Không phát TTS khi thao tác hoặc khi bỏ qua; ghi kết quả ngắn vào log. Cùng một thao tác thành công bị lặp trong 2,5 giây được bỏ qua; muốn thực hiện lần nữa hãy đợi ít nhất 3 giây. Mỗi câu chỉ đi vào một nhánh xử lý. Khi một cửa sổ khác được chọn trong lúc chuẩn bị thao tác, lệnh bị bỏ qua; trợ lý không tự giành focus.

| Nhóm | Các câu lệnh | Cách thực hiện / giới hạn |
| --- | --- | --- |
| Windows | Tăng âm lượng; giảm âm lượng; tắt tiếng; bật tiếng | Core Audio cho thiết bị phát mặc định Windows. Tăng/giảm 10 điểm phần trăm; tắt/bật là trạng thái rõ ràng, không đảo tiếng mù. Giữ đầu ra loa máy tính hiện có. |
| Windows | Chuyển cửa sổ; thu nhỏ cửa sổ; hiện màn hình Desktop | Alt+Tab; ShowWindowAsync; Win+D. Không tắt máy, khởi động lại Windows hoặc đóng hàng loạt ứng dụng. |
| Chrome / Edge | Cuộn xuống; cuộn lên; quay lại; trang tiếp theo; mở tab mới; tải lại trang | Page Down/Up; Alt+Left/Right; Ctrl+T; F5, sau khi xác minh cửa sổ và vùng được chọn. |
| Chrome / Edge | Đóng tab này | Gọi nút đóng của đúng tab đang chọn qua UI Automation. Phải xác định được ít nhất hai tab trong cùng thanh tab; không đóng tab cuối, không dùng Alt+F4/Ctrl+W hay dừng tiến trình. |
| Chrome / Edge | Toàn màn hình; thoát toàn màn hình | F11 khi trạng thái cửa sổ cần đổi; nói lặp không đảo trạng thái ngoài ý muốn. Đây là toàn màn hình trình duyệt. |
| Chrome / Edge | Tìm trên trang từ khóa giá vàng | Ctrl+F; chỉ điền “giá vàng” khi đã xác định ô tìm của trình duyệt; kiểm tra giá trị được nhận, đóng thanh tìm bằng Escape và giữ đánh dấu kết quả. |
| YouTube trên Chrome / Edge | Tạm dừng phim; phát tiếp; tua tới 10 giây; tua lại 10 giây; toàn màn hình video | Chỉ khi thanh địa chỉ xác định đúng trang xem YouTube và UI Automation tìm được nút Play/Pause/Fullscreen tương ứng. Pause/Resume bấm đúng nút theo trạng thái; J/L tua 10 giây; không tự phát khi mở trang. |

Phím trình duyệt dựa trên tài liệu [Chrome](https://support.google.com/chrome/answer/157179?hl=en), [Microsoft Edge](https://support.microsoft.com/en-us/edge/keyboard-shortcuts-in-microsoft-edge); phím tua YouTube dựa trên [YouTube Help](https://support.google.com/youtube/answer/7631406?hl=en). Việc giao thức/phím tắt được tài liệu hỗ trợ không chứng minh đã thử thực tế trên mọi phiên bản hoặc trình phát.

Kiểm tra bảo vệ sử dụng HWND đang chọn, process/class, focus UI Automation và kiểm tra lại trước gửi thao tác. Cửa sổ không nhận diện, hộp thoại, ô mật khẩu và focus không thuộc cửa sổ đều bị bỏ qua. Không đọc giá trị mật khẩu. Các thao tác trình duyệt bị chặn trong ô nhập của trang; cuộn cũng bị chặn khi thanh địa chỉ/ô tìm đang được chọn. Khi Ctrl/Alt/Shift/Win hoặc nút chuột đang được giữ, lệnh bị bỏ qua để không phối hợp nhầm phím. Chỉ hỗ trợ cửa sổ Windows thuộc danh sách nhận diện (Chrome, Edge, Explorer, VS Code, Notepad/Notepad++, VLC, Firefox, ApplicationFrameHost); lệnh điều khiển trang/video chỉ dành cho Chrome và Edge. Không thao tác vào ứng dụng nâng quyền.

Giới hạn video: Netflix, VieON, HBO, VTV Go, FPT Play, TV360 và Galaxy Play vẫn mở như G4.2. Chưa có adapter xác định trình phát của các dịch vụ này, nên lệnh phát/dừng/tua/toàn màn hình video sẽ bỏ qua thay vì gửi phím chung. Nhãn UI Automation YouTube hỗ trợ tiếng Anh/Việt; đổi giao diện/ngôn ngữ, quảng cáo hoặc trang che trình phát có thể khiến lệnh bị bỏ qua. Các phím media chung không còn được gửi mù vào cửa sổ bất kỳ; các hàm cũ vẫn giữ trong source để tham chiếu. Không tuyên bố đã kiểm thử phát video thật.

Kiểm thử trước triển khai: **198/198 đạt**, không skip, gồm toàn bộ bộ kiểm thử hiện có và 23 bài mới. Test bảo vệ chạy chính các hàm chính sách PowerShell và kiểm tra kiểu tham số Win32 với HWND không hợp lệ, không gửi phím. Sau cài: **197 đạt, 0 lỗi, 1 skip**, báo cáo toàn bộ ở `smart_tv_tests/g43_test_results.json` và `g43_test_output.log`. Bài đối chiếu AST skip vì bản gốc ở backup; bài này đã đạt trước cài, các bài hành vi vẫn chạy. Đã khởi động lại đúng trợ lý, tiến trình mới báo sẵn sàng và không có lỗi khởi động trong stderr; PID và log ở `g43_runtime.json`.

Thử trực tiếp trên cửa sổ Chrome riêng với trang tĩnh cục bộ, không dùng tài khoản hoặc phát âm thanh: đã quan sát cuộn xuống/lên, nhập từ tìm, F11 vào/ra, quay lại/tiến tới đúng URL trong lịch sử, mở tab mới và đóng đúng tab đó; tab cuối được giữ lại. Lệnh tải lại được gửi, trang thử nhận request mới. Đã xác minh không gửi lệnh khi HWND khác hoặc ô mật khẩu giả đang được chọn. Báo cáo riêng `smart_tv_tests/g43_browser_live_results.json` ghi cả trạng thái và trường hợp bị bỏ qua, không coi `performed` đơn thuần là xác nhận màn hình/video đã thay đổi. Trạng thái âm lượng Core Audio đã đọc được; thao tác tăng/giảm, chuyển/thu nhỏ cửa sổ, Desktop, Edge, video và microphone G4.3 còn cần người dùng thử. Phép thử dùng mock không được tính là thử thiết bị thật.

Hướng dẫn thử trên máy:

1. Đợi thông báo sẵn sàng, chọn Chrome (hoặc Edge) có trang dài, bấm vào vùng trống của trang. Nói “Meo meo cuộn xuống”, “Meo meo cuộn lên”, “Meo meo tìm trên trang từ khóa giá vàng”.
2. Nói “Meo meo mở tab mới”, rồi “Meo meo đóng tab này”. Tab trước phải còn; nếu chỉ có một tab thì lệnh đóng bị bỏ qua. Mở hai trang liên tiếp để thử “quay lại”, “trang tiếp theo”, rồi “tải lại trang”.
3. Nói “Meo meo toàn màn hình”, rồi “Meo meo thoát toàn màn hình”. Tránh ô nhập khi thử. Thử “tắt tiếng”, “bật tiếng”, “tăng âm lượng”, “giảm âm lượng” và quan sát âm lượng Windows; chọn cửa sổ bình thường để thử chuyển/thu nhỏ/Desktop.
4. Mở một video YouTube do anh chọn, tự bấm phát lần đầu rồi thử “tạm dừng phim”, “phát tiếp”, “tua tới 10 giây”, “tua lại 10 giây”, “toàn màn hình video”. Nếu log báo không xác định được trình phát thì thao tác không được gửi; chưa mở rộng sang các website phim khác.
5. Thử lại “Meo meo mở Báo Mới”, “Meo meo mở Netflix”, “Meo meo hôm nay bao nhiêu độ”, “Meo meo tổng hợp giá vàng hôm nay”, “Meo meo đọc tin tức hôm nay”. Câu đọc tin không được cuộn trang; câu mở Netflix không được tìm kiếm.

Nếu không hoạt động, kiểm tra `g43_runtime.json` trong thư mục `smart_tv_tests` để biết PID và đường dẫn log. Không mở thêm bản trợ lý cùng lúc. Các thao tác Windows mới không cần Internet, nhưng nhận giọng Google hiện có vẫn cần mạng; Edge TTS, giá vàng/thời tiết/RSS và website cũng cần mạng như G4.2. Không thay cơ chế microphone hoặc TTS, vì vậy mic vẫn khóa trong lúc đọc; F8 dừng lời đọc.

Khôi phục G4.2 bằng PowerShell thường:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "${env:USERPROFILE}\smart_tv_backups\g42-before-g43-20261012-032243-005\restore-g42.ps1"
```

Script xác minh SHA256 file backup, dừng đúng tiến trình trợ lý, phục hồi source G4.2 và bài test định tuyến cũ, đổi tên bài test riêng G4.3 để không chạy nhầm, rồi khởi động lại G4.2. Không ghi đè cấu hình, lịch sử vàng hoặc dữ liệu người dùng; không đóng trình duyệt. Các module G4.3 không còn được import nhưng vẫn giữ trên đĩa để có thể xem lại. Log khôi phục nằm trong thư mục backup.

## G4.4 — media và ổn định giọng nói (12/10/2026)

Backup đầy đủ G4.3 trước thay đổi: `${env:USERPROFILE}\smart_tv_backups\g43-before-g44-20261012-040402-692`. Có source Python/PowerShell/C#, cấu hình, bộ nhớ/lịch sử nếu tồn tại, bộ kiểm thử và manifest SHA256. Các mục bên dưới bổ sung hoặc thay thế hành vi G4.3 tương ứng; không tạo dự án mới.

File sửa: `smart_voice_tv.py`, `smart_tv_audio.py`, `smart_tv_controls.py`, `smart_tv_control_host.ps1` và tài liệu này. File thêm: `smart_tv_voice.py`, `smart_tv_tests/test_smart_tv_voice.py`, `smart_tv_tests/media_policy_checks.ps1`. Giữ nguyên SHA256 module thông tin, mở ứng dụng, mở web, C# Windows và cấu hình; giữ nguyên mọi bài kiểm thử G4.3. Không thay engine Google SpeechRecognition, Edge TTS, microphone, loa mặc định; không cài package/model, extension hay API trả phí. Không nâng quyền Windows.

### Lệnh video và trạng thái hỗ trợ

Tất cả lệnh điều khiển bằng giọng nói phải bắt đầu bằng “Meo meo” (hoặc “Mèo mèo”, “Meomeo”, “Này meo meo”). Không phát TTS cho thao tác; kết quả hoặc lý do bỏ qua được ghi log. Lệnh Windows và điều khiển cục bộ được nhận trước mở ứng dụng/web/thông tin; câu “mở YouTube” vẫn mở ứng dụng/website, “YouTube có gì hay?” vẫn là câu hỏi.

| Câu nói sau “Meo meo” | Thao tác trên YouTube đã xác định |
| --- | --- |
| Tạm dừng phim / tạm dừng YouTube | Chỉ bấm nút Pause nếu video đang phát; nếu đã dừng thì giữ nguyên. |
| Phát tiếp | Chỉ bấm Play nếu video đang dừng; nếu đang phát thì giữ nguyên. |
| Tua tới 10 giây / tua lại 10 giây | J/L sau khi xác minh đúng URL, nút trình phát và focus. Không dùng trên Netflix/VieON/Max. |
| Bật toàn màn hình video | Bấm nút Fullscreen; không đảo trạng thái nếu đã toàn màn hình. |
| Thoát toàn màn hình video | Bấm nút Exit Fullscreen của trình phát đã xác định. |
| Video tiếp theo | Chỉ bấm một nút Next có nhãn hỗ trợ, duy nhất và đang hiển thị; không tự chọn video tìm kiếm. |

Trình phát được xác định bằng HTTPS, đúng host YouTube và đường dẫn xem, cộng với các nút UI Automation phù hợp tiếng Anh/Việt. Không dùng tên cửa sổ hoặc từ “YouTube” trong câu nói để suy đoán rằng trình phát đang được chọn là YouTube. Mỗi thao tác đọc lại trạng thái; nút mơ hồ, không hiển thị, URL không xác định hoặc focus thay đổi đều bị bỏ qua. Chỉ truy vấn các nhãn nút media đã biết; không đọc giá trị ô tài khoản/mật khẩu. Xác minh cơ chế J/L và Next dựa trên [YouTube Help](https://support.google.com/youtube/answer/7631406?hl=en), không đồng nghĩa đã thử video thật.

“Thoát toàn màn hình” ưu tiên nút thoát video YouTube khi xác định được. Với F11 do trợ lý bật, chỉ thoát F11 nếu vẫn là đúng cửa sổ và root UI Automation đã ghi nhận. Chế độ toàn màn hình khác thử Escape, không bật F11 mù; nếu vẫn toàn màn hình thì báo trong log để anh nhấn F11 thủ công. Nếu UI Automation không cung cấp đủ thông tin, thao tác bị bỏ qua. Bản G4.3 có thể gửi F11 khi người dùng đang toàn màn hình video; quy tắc mới và regression test ngăn việc này.

| Dịch vụ | Khảo sát / giới hạn G4.4 |
| --- | --- |
| YouTube trên Chrome / Edge | Có adapter UI Automation và kiểm thử mock. Chưa xác minh phát/dừng/tua/Next trên video thật hoặc Edge. Giao diện, quảng cáo, ngôn ngữ khác và Shorts có thể không cung cấp nút phù hợp. |
| Netflix | [Netflix Help](https://help.netflix.com/en/node/24855) hướng dẫn phím tắt, nhưng phím Play/Pause dạng đảo trạng thái chưa đủ bảo đảm lệnh “tạm dừng” luôn dừng. Chưa xác minh nút/state trên phiên thật; không bật adapter. |
| VieON | Đã khảo sát [trợ giúp chính thức](https://help.vieon.vn/); chưa xác minh được bộ nút và trạng thái trình phát tương thích. Không bật adapter. |
| HBO GO / HBO Max / Max | Đã khảo sát [trợ giúp accessibility](https://help.max.com/si-en/Answer/Detail/000002553); chưa đủ để xác minh cơ chế hiện tại trên PC này. Không bật adapter. |
| VTV Go / FPT Play / TV360 / Galaxy Play / VLC | Giữ cơ chế mở hiện có, chưa có adapter media được xác minh cho G4.4. |

Lệnh chỉ rõ dịch vụ chưa hỗ trợ như “tạm dừng Netflix” được tiêu thụ và ghi thông báo giới hạn, không gọi AI/tìm kiếm, không áp dụng phím YouTube sang dịch vụ khác. Không can thiệp DRM, đăng nhập, tài khoản hoặc tự phát nội dung trả phí.

### Giảm nhận nhầm và chống lặp

G4.3 chấp nhận “eo eo” và tìm wake word ở giữa câu. G4.4 bỏ cách gọi yếu “eo eo”, yêu cầu wake word ở đầu câu, xử lý Unicode NFC, hoa/thường, khoảng trắng và dấu câu. Ví dụ “phim nói meo meo tắt tiếng” không được kích hoạt điều khiển. Các câu hỏi nối tiếp thời tiết/giá vàng vẫn được phép trong cửa sổ ngữ cảnh; lệnh điều khiển và mở ứng dụng/web vẫn phải có wake word.

Giữ `recognize_google`, dùng `show_all=True` để lấy confidence thực nếu có theo [SpeechRecognition](https://github.com/Uberi/speech_recognition/blob/master/reference/library-reference.rst). Không dùng giá trị confidence 0,5 mặc định mà thư viện có thể tạo khi thiếu dữ liệu. Confidence không có hoặc không hợp lệ được ghi là không có; mặc định từ chối khi engine thật trả số dưới 0,45. Đây là ngưỡng chính sách, không phải xác suất chắc chắn đúng. Có thể tùy chọn thêm `"voice_min_confidence": 0.45` vào cấu hình, giá trị hợp lệ từ 0 đến 1; cấu hình hiện tại không bị sửa.

Mỗi đoạn PCM được băm trong RAM, tối đa 32 dấu vân tay, hết hạn sau 30 giây. Cùng đoạn âm thanh không gửi STT/thi hành lại; mỗi đoạn mới có ID riêng. Điều khiển bằng giọng nói chống trùng theo ID, không bắt đợi 2,5 giây như G4.3: có thể chủ động nói “tăng âm lượng” hoặc “cuộn xuống” liên tiếp bằng các câu mới. Cùng ID không được gửi lại kể cả khi kết quả trước không rõ ràng. Không lưu bản thu hay fingerprint xuống đĩa; PCM vẫn được gửi đến Google để nhận giọng như trước. Cách băm chỉ nhận diện âm thanh giống hệt, không phải nhận diện người nói hoặc phát hiện mọi đoạn phát lại.

Đầu ra TTS có epoch riêng; các chunk đã xếp hàng trước khi TTS bắt đầu/cancel được bỏ. Nếu TTS phát trong lúc thu hoặc chờ STT, câu đó bị loại. Mic chặn trong lúc tiến trình âm thanh của trợ lý phát và khoảng chống dội khoảng 350–470 ms, không chặn suốt thời gian tạo file TTS qua mạng. Vì vậy anh có thể nói lệnh mới để hủy phản hồi còn đang được tạo; F8 vẫn dừng lời đọc đang phát. So khớp ngắn với lời trợ lý vừa đọc trong 2 giây giúp bỏ một số trường hợp dội văn bản, có thể bỏ nhầm khi anh cố ý nhắc lại đúng lời đó ngay lập tức.

Đây không phải acoustic echo cancellation và không phân biệt tuyệt đối giọng anh với tiếng phim/người khác. Phim hoặc loa đọc đúng wake word ở đầu câu vẫn có thể gây lệnh giả. Không triển khai nhận dạng sinh trắc học. Khi thử, giảm âm lượng loa vừa đủ nghe và đặt microphone tránh hướng trực tiếp vào loa; nếu trợ lý đang đọc, nhấn F8 trước câu mới. Chưa đo độ chính xác microphone thực tế G4.4.

### Luồng điều khiển và tốc độ

Một worker điều khiển riêng, hàng đợi tối đa 4 lệnh, không chặn vòng thu microphone để chờ UI Automation. Ghi nhận cửa sổ lúc bắt đầu nói, kiểm tra lại khi thực hiện; không tự chọn cửa sổ mới nếu anh đã chuyển focus. Lệnh chờ quá 2,5 giây hoặc cửa sổ/ô nhập không phù hợp bị bỏ, không phát lại muộn. Bộ PowerShell ẩn và lớp C# được khởi tạo một lần; mỗi request JSON đi qua stdin/stdout, không chạy shell từ văn bản nhận giọng. Timeout 8 giây, không tự retry thao tác có kết quả không rõ; lỗi chỉ dừng tiến trình helper thuộc trợ lý. Không dừng ứng dụng của người dùng.

Log `[Độ trễ]` ghi đuôi VAD, STT và định tuyến; log worker ghi thời gian hàng đợi và thực hiện. Phép đo chỉ đọc cùng một cửa sổ, 3 mẫu: G4.3 846,80 / 773,20 / 780,56 ms; G4.4 đã khởi tạo 311,93 / 40,89 / 37,58 ms; trung vị **780,56 → 40,89 ms**, khởi tạo helper mới **484,60 ms**. Đây chỉ là lớp helper và kiểm tra UIA, **không phải** độ trễ từ ngừng nói đến thao tác hoặc tốc độ điều khiển video. STT mạng, VAD và từng trang vẫn ảnh hưởng đáng kể. Báo cáo `smart_tv_tests/g44_latency_results.json` ghi phạm vi phép đo.

### Kiểm thử và thử microphone

A. Tự động: **236/236 đạt trước cài**, gồm 198 bài cũ và 38 bài mới; không lỗi/skip. **Sau cài: 235 PASS, 0 FAIL, 0 ERROR, 1 SKIP**. Bao phủ wake word, confidence thiếu/thấp, âm thanh trùng, TTS epoch/capture, không khóa mic lúc tạo TTS, dọn player lỗi, lệnh liên tiếp, queue/timeout, định tuyến và trạng thái media. Các chính sách UIA/Windows/media chạy bằng code sản phẩm với mock cho hành động; không tính là thử phim thật. Báo cáo trước/sau cài: `g44_preinstall_test_results.json`, `g44_test_results.json`, `g44_test_output.log`. Bài đối chiếu AST skip sau cài vì file baseline nằm ở backup; đã đạt trước cài. Đã kiểm tra backup bằng `restore-g43.ps1 -ValidateOnly`, không thực hiện rollback thật. Đã khởi động lại đúng tiến trình trợ lý; phiên mới báo sẵn sàng và stderr khởi động không có lỗi.

B. Windows thực tế: cửa sổ Chrome riêng, profile thử không đăng nhập, trang cục bộ không video/âm thanh. Đã quan sát cuộn, lịch sử đúng URL, nhập từ tìm, toàn màn hình trình duyệt, mở/đóng đúng tab; chặn tab cuối, HWND khác, ô mật khẩu giả và trình phát không phải YouTube. Kết quả `g44_browser_live_results.json`. Chưa thử mới thao tác âm lượng/chuyển cửa sổ/thu nhỏ/Desktop hoặc Edge; code C# tương ứng giữ nguyên.

C. Microphone thực tế: **chưa thử G4.4**. G4.2 4/4 là kết quả người dùng đã xác nhận ở phiên bản trước.

D. Chưa xác minh: video YouTube thật (pause/resume, tua 10 giây, Next, toàn màn hình video), mọi dịch vụ phim khác, độ giảm lệnh giả và độ trễ giọng nói tổng thể. Không suy diễn từ mock hoặc request đã gửi thành phát video thành công.

Thử sau khi trợ lý báo sẵn sàng:

1. Chọn một video YouTube miễn phí do anh quyết định, tự bấm phát lần đầu. Bấm vùng trống, tránh ô tìm/bình luận, rồi nói “Meo meo tạm dừng YouTube”, “Meo meo phát tiếp”. Quan sát đúng trạng thái, nói “tạm dừng” hai lần không được phát lại.
2. Nói “Meo meo tua tới 10 giây”, “Meo meo tua lại 10 giây”; quan sát thanh thời gian. Sau đó thử “bật toàn màn hình video”, “thoát toàn màn hình”, “video tiếp theo”. Nếu log báo không nhận diện được trình phát/nút thì thao tác bị bỏ qua, không tự áp dụng phím khác.
3. Nói “Meo meo tăng âm lượng” hai câu liên tiếp hoặc “Meo meo cuộn xuống” hai câu trên trang dài; mỗi câu mới phải được nhận riêng, không còn yêu cầu chờ cố định 3 giây. Khi máy đang chuyển cửa sổ, đợi thao tác xong trước câu mới để đúng cửa sổ lúc bắt đầu nói.
4. Thử “tạm dừng phim” không có wake word: không được điều khiển. Trong lúc trợ lý đọc tin, F8 để dừng, rồi nói câu mới. Khi mới yêu cầu bản tin nhưng TTS chưa phát, có thể nói lệnh mới để hủy phản hồi đang chuẩn bị.
5. Thử lại mở Netflix/Báo Mới, thời tiết ??a ?i?m ?? c?u h?nh, giá vàng và RSS. Không cần API key mới. Internet vẫn cần cho STT Google, Edge TTS, dữ liệu và website; worker điều khiển Windows cục bộ không dùng Internet.

Đường dẫn log và PID nằm trong `smart_tv_tests/g44_runtime.json`. Không mở thêm bản trợ lý khi bản hiện tại đang chạy.

Khôi phục G4.3 trong PowerShell thường:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "${env:USERPROFILE}\smart_tv_backups\g43-before-g44-20261012-040402-692\restore-g43.ps1"
```

Thêm `-ValidateOnly` để chỉ kiểm tra SHA256 backup, không dừng hay thay đổi file. Script phục hồi source G4.3, đổi tên bài test G4.4 riêng để không chạy nhầm và khởi động lại G4.3; giữ nguyên cấu hình, bộ nhớ, lịch sử vàng, phiên đăng nhập và mọi cửa sổ trình duyệt. File mới G4.4 còn lưu trên đĩa nhưng G4.3 không import. Không chạy rollback thật trong kiểm thử vì sẽ thay bản đang dùng; chế độ kiểm tra backup và cú pháp script được kiểm tra riêng.
