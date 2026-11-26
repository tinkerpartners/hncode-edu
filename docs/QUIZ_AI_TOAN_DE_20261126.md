# Quiz: AI tự chỉnh bản nháp, giáo viên xem lại toàn đề

Ngày 26/11/2026. Bản local: `http://localhost:8003/`.

Tài liệu này thay thế quy trình **nhận gợi ý và duyệt từng câu** trong
`QUIZ_AI_RA_SOAT_20261126.md`. Các kiểm tra dữ liệu, prompt và đối chiếu đáp án
của bản đó vẫn được tận dụng.

## Quy trình người dùng

1. Nhập cả đề từ Word `.docx`, Markdown, LaTeX hoặc ZIP project như hiện có.
2. Chọn **Xem và sửa đề**, đọc đề và đáp án, chỉnh trực tiếp nếu cần. **AI là
   tùy chọn**: tải tệp, mở đề và xem trước không chạy AI, không tốn API. Đề đủ
   dữ liệu có thể dùng theo quy trình hiện có mà không cần chạy AI.
3. Khi cần hỗ trợ, bấm **AI rà soát** trên thanh công cụ một lần. Hệ thống
   mở phần rà soát và xử lý lần lượt toàn bộ câu,
   tự cập nhật **bản nháp đã lưu trên máy chủ**, không yêu cầu nhận từng câu.
4. Nếu đã chạy AI, xem **AI đã chỉnh**, **Cần xem lại**, **Nhật ký sửa đổi** hoặc **Xem toàn đề
   và đáp án**. Có thể mở và sửa trực tiếp câu cần sửa như trình soạn thường.
5. Sau lượt AI và khi đã kiểm tra, tích xác nhận và bấm **Xác nhận đã xem lại toàn đề** một
   lần. Sau đó giao bài theo quy trình hiện có.

Đây là **xác nhận của giáo viên**, không phải AI tự công bố đề đã đúng 100%.
Hệ thống kiểm dữ liệu bắt buộc trước khi xác nhận/giao; câu cần chấm máy phải
có đáp án hợp lệ, các ảnh/công thức còn thiếu vẫn phải được bổ sung.

Mục **Soạn nâng cao → Rà soát và nhật ký** chỉ mở không gian xem kết quả;
không tự gọi AI. Tại đó có nút **AI rà soát toàn đề** để chủ động chạy khi cần.

Kiểm tra cập nhật luồng tùy chọn: 57 test liên quan đạt; trình duyệt Chrome
và WebKit tải thật cả ba loại tệp, mở đề, xem trước đều không gửi yêu cầu AI.
Chỉ sau thao tác bấm **AI rà soát** mới có yêu cầu AI. Ca bấm nút dùng phản
hồi thử để không phát sinh chi phí API; hồ sơ ở
`D:/AI-Code/Build_HNCode/.local/qa/quiz-ai-optin-20261126/`.

## AI tự sửa những gì

- Điền đáp án thiếu theo đúng kiểu lưu dữ liệu HNCode.
- Điều chỉnh đáp án khi kết quả mới qua kiểm tra độc lập; đáp án cũ được giữ
  trong nhật ký, không biến mất không dấu vết.
- Câu SA/NU có nhiều ý hoặc nhiều đáp số độc lập có thể chuyển thành FB.
  Hệ thống **giữ nguyên toàn bộ phần đề**, thêm các ô trả lời được gắn nhãn
  theo từng ý; giữ số câu, vị trí, điểm, ảnh và ngữ liệu.
- Câu đã là FB giữ nguyên các ô; không thêm lặp các ô khi chạy lại.
- Câu chưa đủ căn cứ, hình thiếu, âm thanh chưa đọc được, dữ kiện mâu thuẫn
  được giữ nguyên và đưa vào danh sách lưu ý. Không tự thay số liệu trong
  đề để làm cho một đáp án trở thành đúng.

Ví dụ:

```text
Đề gốc:
(a) Tính 2+3.
(b) Tính 3+4.

Phần được thêm ở cuối, đề gốc vẫn còn nguyên:
Trả lời từng ý:
- (a) Kết quả: [[1]]
- (b) Kết quả: [[2]]

Đáp án lưu: [["5"], ["7"]]
```

Không thay đổi phiên bản đã giao, bài học sinh đang làm, bài nộp hoặc điểm
học sinh. Nguồn Word/Markdown/LaTeX ban đầu và các dữ liệu gốc trước sửa được
giữ lại; bản này không ghi ngược các chỉnh sửa vào file Word/LaTeX gốc.

## Kiểm chứng và chi phí

Lượt chuẩn bị đọc đề, đáp án/lời giải có sẵn và tạo dữ liệu có cấu trúc. Máy
chủ kiểm JSON, kiểu câu, số ô và kiểu đáp án. Kết quả được kiểm lại bằng luồng
tự giải độc lập đã có; lượt tự giải không thấy đáp án/lời giải nguồn. Bất đồng
có thể được chuyển sang mô hình đối chiếu mạnh hơn.

Chỉ kết quả đạt kiểm tra mới được tự áp dụng. Độ tự tin cao của mô hình không
đủ để thay thế kiểm tra máy và đối chiếu độc lập. Các kết quả không chắc chắn
vẫn được lưu thành lưu ý để giáo viên xem khi kiểm toàn đề.

Chạy lại dùng kết quả cũ khi câu, đáp án, ngữ liệu/hướng dẫn, âm thanh và cấu
hình mô hình không đổi. Có nút **AI thử lại các câu còn lưu ý** khi cần yêu
cầu kiểm lại. Giới hạn API và sổ usage hiện có vẫn áp dụng; không có vòng lặp
gọi mô hình vô hạn.

## Nhật ký sửa đổi

Nhật ký được ghi **trên máy chủ**, cùng giao dịch với thay đổi bản nháp:

- Người chạy, thời gian, đợt chạy, phần/câu và revision của bản nháp.
- Trường thay đổi, giá trị **trước/sau**, toàn bộ câu trước/sau.
- Lý do, nhận xét, mô hình kiểm tra và mô hình chuẩn bị, chi phí phản hồi.
- Các trường hợp không sửa được hoặc lỗi API cũng có bản ghi. Chi phí API
  lỗi chưa xác định được ghi là chưa xác định; xem sổ usage, không ghi giả 0.
- Một bản ghi riêng khi giáo viên xác nhận toàn đề, gồm các cảnh báo chuyển
  đổi đã được người đó xác nhận xem xét.

Giao diện cho mở từng bản ghi, xem trước/sau và đọc các trang nhật ký cũ.
Tải lại trang không mất lịch sử. Chỉ người có quyền sửa đề được xem nhật ký;
chạy AI còn cần quyền AI như hệ thống hiện có. Khóa API không có trong log.

## Đồng thời, dừng và giao bài

- Dùng hàng đợi `QuizPaperJob` và worker hiện có, mỗi câu là một việc hữu hạn.
  Trình duyệt điều phối toàn đề theo thứ tự; đóng trang không gửi các câu sau,
  câu đang ở worker có thể hoàn tất và được lưu.
- **Dừng sau câu này** không hủy phần đã lưu. Chạy tiếp dùng kết quả còn hợp
  lệ; không phải bắt đầu lại từ đầu.
- Trong lúc chạy khóa thao tác sửa tại cùng màn hình. Nếu cửa sổ/người khác
  sửa đề, kiểm revision và snapshot sẽ chặn AI ghi đè bản mới.
- Lỗi mạng/hạn mức/xung đột làm dừng lượt hiện tại; các câu đã lưu còn nguyên.
- Xác nhận toàn đề gắn với nội dung thực tế trên máy chủ. Sửa nội dung sau
  xác nhận làm xác nhận mất hiệu lực. Với bản nháp đã chạy AI tự chỉnh, không
  thể bỏ qua bước này bằng cách gửi cờ xác nhận từ trình duyệt.
- Xác nhận không tự phát hành và không tự tạo lần giao.

## Kiểm thử và demo

Kết quả: 440 kiểm thử hồi quy Quiz đạt; sau khi thêm điều kiện xác nhận toàn
đề trước khi giao, chạy lại 63 kiểm thử liên quan (AI tự chỉnh, soạn/giao đề,
vòng đời đề) đều đạt. Sáu kiểm thử JavaScript ghép dữ liệu nhập đạt. Black,
Ruff, kiểm cú pháp JavaScript và kiểm khoảng trắng của Git đều đạt.

Chrome 1440 px và WebKit 390 px đã thử nút xử lý toàn đề qua hàng đợi thật,
tự lưu theo revision, không nhận từng câu, mở toàn bộ đề và đáp án, đọc nhật
ký trước/sau, xác nhận một lần, tải lại còn trạng thái xác nhận, cả light/dark/
pink. Không ghi nhận lỗi JavaScript hoặc tràn ngang trong các ca này. WebKit
mô phỏng chưa thay thế kiểm tra trực tiếp trên iPhone thật.

Lượt API thật đã chạy 12 câu trên ba đề nhập từ Markdown, Word và LaTeX:
mỗi đề có một câu thiếu đáp án, một câu nhiều ý, một cụm đúng/sai và một câu
trả lời ngắn. Cả ba đề đã tự điền đáp án thiếu, chuyển câu nhiều ý thành hai
ô đáp án 5/7, giữ điểm và đề gốc; 12 câu có nhật ký, không tạo phiên bản giao.
Chi phí riêng lượt 12 câu này: **0,003083 USD** theo usage của ứng dụng.

Các lượt kiểm giao diện có dùng endpoint/hàng đợi thật; các lần không đổi
nội dung dùng cache. Một số lần kiểm lại trong quá trình sửa phần cache có
gọi thêm API; số trên không bao gồm các lần thử giao diện đó.

Demo để xem trực tiếp:

- [Markdown](http://localhost:8003/quiz/paper/qa_auto_md_261126/edit/?review=1)
- [Word](http://localhost:8003/quiz/paper/qa_auto_docx_261126/edit/?review=1)
- [LaTeX](http://localhost:8003/quiz/paper/qa_auto_tex_261126/edit/?review=1)

Tất cả là đề QA riêng tư. Markdown được thao tác xác nhận trong kiểm thử tự
động; Word và LaTeX để giáo viên thử xem và xác nhận. Chưa giao các đề này.
Hai đề M1/M2 thật nhập ở công việc trước không bị chạy sửa hàng loạt trong
công việc này.

Hồ sơ tại `D:/AI-Code/Build_HNCode/.local/qa/quiz-ai-whole-20261126/`: kết quả
API, kịch bản, log kiểm thử và ảnh giao diện. Thử nghiệm nhỏ chưa đại diện cho
tỷ lệ đúng của mọi môn hoặc mọi đề; bài nghe chưa gửi âm thanh cho AI.

## Bàn giao code

- `judge/utils/quiz_ai_auto.py`: chuẩn bị dữ liệu, đối chiếu, cập nhật có kiểm
  revision, cache, nhật ký và xác nhận toàn đề.
- `judge/views/quiz_paper.py`: tận dụng endpoint và hàng đợi hiện có; kiểm
  quyền trước khi chạy; đọc log; xác nhận; chặn giao khi chưa xác nhận nội dung.
- `resources/quiz_paper_review.js`, `resources/quiz_paper_edit.js`: màn hình
  toàn đề, tiến độ, bộ lọc, nhật ký, tự lưu và xác nhận một lần.
- Nhật ký dùng `django_admin_log` sẵn có, phân biệt bằng sự kiện `quiz_ai`.
  Không tạo hệ thống đề/chấm bài mới, không cần migration trong thay đổi này.

Cập nhật mã, collectstatic và khởi động lại web/worker khi triển khai. Bản này
chỉ triển khai local; chưa push hoặc tạo PR trong công việc này.
