# Quiz V2: nối với khóa học và tối ưu luồng làm việc (25/12/2026)

## Khi triển khai

1. Cài lại `requirements.txt` (thêm PyMuPDF), rồi chạy `migrate`. So với bản chính ở 0308 có mười migration Quiz: 0281–0283, 0295–0299, 0309 và 0310. Đã chạy thử từ 0308 trên database trống và lùi, lên lại 0310.
2. Chạy `./make_style.sh` (đã đổi `contest.scss`), `collectstatic`, `compilemessages`.
3. Khởi động lại web, `green-celery` và `green-celery-beat`. Nhập LaTeX, AI và chấm lại nhiều bài chạy ở Celery; bài hết giờ mà học sinh đã đóng trang do beat chốt mỗi 15 giây. Chạy `recalculate_course_grades` một lần nếu hệ thống đã có bài Quiz V2 nộp trong khóa học.
4. Kiểm tra giới hạn dung lượng yêu cầu của máy chủ web: mỗi tệp bài làm tối đa 7 MB. `deploy/nginx/green.conf` đang cho 100 MB.
5. Kiểm tra `max_allowed_packet` của MariaDB/MySQL từ 16 MB trở lên. Tệp bài làm lưu trong database, nên tính cả dung lượng sao lưu.
6. Dựng LaTeX, hình TikZ và in đề ra PDF cần `QUIZ_TIKZ_URL`, đặt cho cả web và `green-celery` (xem `docs/QUIZ_NHIEU_PHAN.md`). Không đặt thì các phần khác vẫn dùng được.
7. AI mặc định tắt. Muốn bật, làm theo mục “AI hỗ trợ soạn đề” bên dưới.

## Giáo viên

- **Sổ điểm bài học** nhận điểm Quiz V2, phân biệt Chưa làm, Đang làm, Chờ chấm; đầu cột có liên kết tới các bài chờ chấm. Điểm V2 được tính khi mở khóa bài tiếp theo.
- **Sao chép** bài học và kỳ thi giữ đề, phiên bản, quy định. Giờ mở, giờ đóng và ngày xem lại không được chép.
- **Giao bài** chọn được nhiều bài học một lần. Nơi đã có người làm giữ cấu hình cũ và không chặn các nơi còn lại. Liên kết Tạo Quiz ở trang sửa bài học mang theo bài học đó tới bước Giao bài, trong cùng phiên đăng nhập.
- **Gia hạn** chọn từ danh sách lớp hoặc thí sinh, nhiều người một lần. Tài khoản ngoài khóa học hoặc ca thi bị từ chối. Ca thi riêng tư, theo nhóm hoặc trong khóa học cấp được lượt nghe trước khi thí sinh vào thi. Lớp trên 300 người tìm theo tên trên máy chủ.
- **Chấm từng câu** (`/quiz/paper/<mã>/delivery/<id>/essays/`): một câu tự luận cho cả lớp. Bài đã chấm ở cửa sổ khác không bị ghi đè. Ảnh chụp ngang xoay được ngay trên trang chấm; tệp gốc không đổi.
- **Câu nhiều đáp án** có thêm ba cách chấm trong Tùy chọn khác. Mặc định vẫn là đúng hết mới có điểm.
- **Tệp đáp án rời** nhận bảng chia theo PHẦN I, II, III. Có ô không đọc hoặc không ghép được thì báo lỗi và không đổi đáp án nào. Câu không có trong tệp giữ đáp án đang có và được liệt kê.

## Học sinh nộp ảnh bài làm

- Giáo viên bật cho từng câu tự luận trong Tùy chọn khác; mặc định tắt.
- Tệp mở trong khung cách ly, không chạy được mã trong tên miền của trang. Nhận JPG, PNG, WebP, PDF; tối đa 10 tệp mỗi câu, 40 tệp mỗi bài. Ảnh lớn được thu nhỏ trên máy học sinh trước khi gửi. Ảnh JPG và WebP được vẽ lại nên không còn vị trí chụp và tên máy.
- Chỉ người nộp và người chấm mở được tệp. Đang trong ca thi, học sinh không mở được tệp và kết quả của bài học khác. Câu chỉ có ảnh vẫn được tính là có trả lời và chờ chấm.
- Ca thi nghiêm ngặt không nhận tệp, vì mở máy ảnh hoặc hộp chọn tệp là rời màn hình thi và có thể làm học sinh bị khóa. Câu tự luận trong ca đó chỉ nhận bài gõ; giáo viên được báo khi giao.

## AI hỗ trợ soạn đề

**Bật trên máy chủ.** Đặt `QUIZ_AI_ENABLED = True` (mặc định là `False`, tắt hẳn) rồi khởi động lại web và Celery. Vào admin, mục **Khóa AI**, bấm "Thêm mới", dán khóa OpenRouter và đánh dấu **Quiz**. Đặt `None` thì AI chỉ bật khi có khóa như vậy; đặt `True` thì `OPENROUTER_API_KEY` cũng dùng được. Chạy `python manage.py quiz_ai_check` ngay trên máy chủ đó: lệnh hỏi mỗi mô hình một câu có hình và báo mô hình nào dùng được. Cấp quyền `judge.use_ai_features` cho giáo viên được dùng AI.

**Mục Khóa AI.**

- Chỉ tài khoản superuser mở được. Khóa lưu trong DB ở dạng mã hóa. Trang chỉ hiện 3 ký tự đầu và 3 ký tự cuối, không có chỗ xem lại. Muốn đổi thì nhập khóa mới.
- Mỗi khóa chọn được việc dùng: Quiz, Chuẩn hóa bài tập, Tác vụ AI khác. Khóa OpenRouter dùng được cho cả ba. Khóa Anthropic chỉ dùng cho Chuẩn hóa bài tập. Khóa Poe không chạy được AI của Quiz nhiều phần. Khóa mới chỉ đánh dấu sẵn Chuẩn hóa bài tập. Đánh dấu Quiz thì phần Quiz cũ (nhập đề, trợ giúp câu hỏi) chuyển sang khóa này ngay, kể cả khi `QUIZ_AI_ENABLED = False`. Đánh dấu Tác vụ AI khác thì các việc đó thôi dùng `POE_API_KEY`.
- Có thể thêm nhiều khóa. Số thứ tự nhỏ dùng trước. Khóa bị từ chối, hết tiền hoặc bị giới hạn yêu cầu thì chuyển sang khóa sau của cùng nhà cung cấp ngay trong lượt đó. Khóa của nhà cung cấp khác được dùng từ lượt sau. Mọi khóa dùng chung thời gian chờ của một lượt.
- Khóa trong biến môi trường chỉ được dùng khi trang này không có khóa nào đang bật cho việc đó.
- Khóa mã hóa theo `SECRET_KEY` của máy chủ (hoặc `AI_KEY_SECRET` nếu đặt riêng). Đổi giá trị này thì phải nhập lại khóa. Người có cả DB và `SECRET_KEY` vẫn giải mã được, nên giữ hai thứ tách nhau khi sao lưu.
- Tác vụ AI khác chạy bằng khóa OpenRouter sẽ dùng mô hình `SITE_AI_OPENROUTER_MODEL`, mặc định theo `QUIZ_AI_MODEL`. Trần chi phí là `SITE_AI_USD_PER_DAY` (mặc định 5 USD trong 24 giờ), độ dài trả lời là `SITE_AI_OPENROUTER_MAX_TOKENS`. Nhập Quiz từ tệp Word có hình thì cần lưu thành PDF. Nhập gói bài tập (Claude Code) chỉ có trên Poe. Tìm kiếm theo nghĩa vẫn dùng `GEMINI_API_KEY`.
- Lệnh chuẩn hóa hàng loạt chọn nhà cung cấp theo `STANDARDIZATION_LLM_PROVIDER` (mặc định `anthropic`), nên cần khóa đúng loại đó.

**Chọn mô hình.** OpenRouter chặn một số mô hình theo khu vực. Ngày 26/12/2026, từ mạng Việt Nam đã thử, các mô hình OpenAI, Anthropic và Google đều bị từ chối, gồm cả hai mô hình mặc định. Đổi bằng `QUIZ_AI_MODEL` (giải bài) và `QUIZ_AI_CHECK_MODEL` (đối chiếu). Nên chọn hai hãng khác nhau. Cặp đã thử tốt: `deepseek/deepseek-v4.1-flash` và `mistralai/mistral-5-flash`. Chọn mô hình cũng là chọn nơi nhận nội dung đề, nên người quản trị quyết định.

**Cách kiểm đáp án.** Câu đã có đáp án: mô hình thứ nhất tự giải mà không thấy đáp án. Khớp thì dừng. Lệch thì mô hình thứ hai xét. Đáp án chỉ được thay khi cả hai cùng ra một đáp án mới và đề không có lỗi khác. Câu thiếu đáp án: AI đề xuất rồi giải lại một lượt độc lập. Mọi thay đổi có trong nhật ký, và giáo viên phải xác nhận toàn đề trước khi giao.

**Kết quả đo ngày 26/12/2026** với cặp trên: 37 câu đủ 9 dạng chấm máy (Toán, Tin, Tiếng Anh, 2 câu có hình), 5 câu đề lỗi.

| Tình huống | Kết quả |
|---|---|
| Đáp án đúng | 37/37 giữ nguyên |
| Đáp án sai | 37/37 báo sai (trước khi sửa: 0/37, đều báo “chưa rõ”) |
| Tự thay đáp án sai | 35/37 thay đúng, 0 thay sai (trước khi sửa: 15/37) |
| Thiếu đáp án | 37/37 điền đúng |
| Đáp án đúng nhưng lượt giải đầu sai | 37/37 giữ đáp án của giáo viên |
| Đề lỗi (thiếu dữ kiện, hai đáp án đúng, thiếu bài nghe) | 4/4 báo cần xem lại |
| Đề 23 câu trên giao diện | khoảng 33 giây, chạy 3 câu một lúc |

Bộ câu này nhỏ và do người viết phần mềm soạn, nên không suy ra tỉ lệ đúng cho mọi đề. Giáo viên vẫn phải xem lại. AI chưa nghe được âm thanh và chưa tự soạn câu mới theo chủ đề.

**Chi phí.** Khoảng 0,0003 đến 0,0006 USD mỗi câu với cặp trên. `QUIZ_AI_USD_PER_DAY` (mặc định 5) là trần cho cả hệ thống trong 24 giờ. `QUIZ_AI_SLOTS` (mặc định 6) là số câu AI xử lý cùng lúc, không chiếm chỗ của việc dựng LaTeX. Số câu chạy thật cùng lúc còn phụ thuộc số tiến trình của `green-celery`.

## Giới hạn đã biết

- Quiz kiểu cũ bật "Ẩn kết quả" vẫn hiện điểm trong sổ điểm.
- Trong Excel của sổ điểm, người chưa làm vẫn là 0.
- Chưa thử trên iPhone thật và chưa đo tải nhiều người nộp ảnh cùng lúc.
- Ngừng giao ở bài học làm đề ẩn khỏi bài học: học sinh không xem được kết quả và điểm không tính vào sổ cho tới khi mở lại. Muốn dừng nhận bài mà giữ điểm, đặt giờ đóng ở mục Sửa.
