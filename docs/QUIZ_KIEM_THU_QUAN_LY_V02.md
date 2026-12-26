# Rà soát luồng và bảng quản lý Quiz v0.2

Ngày kiểm tra: 24/11/2026. Phạm vi: mã nguồn HNCode và bản local tại http://localhost:8001. Chưa push Git, chưa tạo PR, chưa triển khai production trong đợt này.

## 1. Kết quả và các thay đổi chính

| Luồng | Vấn đề đã xử lý | Cách vận hành sau sửa |
| --- | --- | --- |
| Nhập đề | Bảng rà chưa hiển thị đáp án; phải chuyển trang để sửa nội dung | Có cột đáp án. Hộp sửa gồm nội dung Markdown/LaTeX, nội dung lựa chọn/mục ghép, dạng, điểm, đáp án và lời giải |
| Rà đề dài | Mất bộ lọc sau khi lưu một câu | Giữ tìm kiếm, phần, trạng thái và đưa về dòng vừa sửa; không lưu nội dung câu/đáp án vào browser storage |
| Nhập project vào ngân hàng | Chọn file chính nhưng bộ đọc chưa nhận lựa chọn ở đường nhập ngân hàng | Dùng đúng `main_file` người dùng chọn, tương tự nhập đề |
| Cảnh báo nhập liệu | Cần phân biệt cảnh báo đã đối chiếu với nội dung đủ cấu trúc | Chỉ bỏ cảnh báo khi người dùng xác nhận; vẫn kiểm tra cấu trúc/đáp án sau xác nhận |
| Giao vào nơi đã có đề | Báo trùng hoặc giữ cấu hình cũ mà giáo viên khó nhận ra | Cập nhật cùng lần giao khi chưa có lượt làm; giữ định danh nguồn và thứ tự |
| Đề đã được làm | Có thể gây nhầm giữa nháp, phiên bản và cấu hình nguồn | Bảo vệ phiên bản, thời lượng, điểm quy đổi, số lượt và cấu hình ẩn ở luồng giao; sao chép để giao lần mới |
| Bắt đầu làm đồng thời lúc sửa cấu hình | Request có thể giữ cấu hình đọc từ trước | Bắt đầu làm dùng cùng khóa giao dịch với thao tác giao/phát hành và đọc lại cấu hình trước tạo lượt |
| Quản lý nơi giao | Thiếu tổng hợp phiên bản, số lượt và đường dẫn kết quả | Bảng nơi giao: nguồn, phiên bản, thời lượng/số lượt, số lượt làm, theo dõi, sửa hoặc sao chép |
| Chọn nơi giao | Danh sách tĩnh giới hạn 100 nguồn, khó tìm | Dùng Select2 sẵn có, tìm phía server theo quyền; tìm Lesson theo tên khóa học/bài học và Contest theo tên/mã |
| Chuyển theme | Thanh điều hướng Quiz nhận sticky/z-index toàn cục, che nút theme | Giới hạn CSS thanh Quiz về luồng trang, giữ menu chung hoạt động đúng |
| Quản lý đề/câu/chấm/lịch sử | Danh sách thiếu tiêu đề cột, thông tin và thao tác thiếu đồng bộ | Dùng bảng semantic chung, có STT, bộ lọc, trạng thái, căn điểm số, thao tác tại dòng và phân trang |
| Theo dõi chấm | Khó phân biệt lượt luyện tập, Lesson, Contest | Bộ lọc nguồn/nơi giao; hiển thị phiên bản; quyền chấm vẫn dựa trên nguồn được quản lý |
| Báo cáo Contest | Cần thống nhất giao diện và tránh truy vấn phiên bản từng dòng | Bảng chung, STT, phiên bản, điểm từng phần, tổng, trạng thái, nút chấm; nạp phiên bản cùng truy vấn |

Quy tắc giữ cấu hình ở trên áp dụng tại luồng **giao Quiz**. Quản lý nguồn vẫn sử dụng trang Lesson/Contest hiện có, gồm công bố kết quả theo quyền và thời điểm. Đây không phải khóa bất biến mọi trường của Lesson/Contest trên toàn hệ thống.

## 2. Tận dụng kiến trúc hiện có

- Dùng `Quiz` và ngân hàng hiện có; đề cũ tiếp tục hoạt động.
- Đề nhiều phần dùng `QuizPaperDraft` → `QuizPaperVersion` → `QuizPaperDelivery`; không tạo hệ thống đề hoặc tiến độ mới.
- Điểm/lượt làm dùng `QuizAttempt`, `QuizPaperSession`, `BestQuizAttempt` và đồng bộ điểm Course/Contest hiện có.
- Dùng quyền tác giả/biên tập Quiz, quyền quản lý Course/Lesson và Contest hiện có. Quyền sửa nội dung đề không tự cấp quyền giao/chấm ở nguồn của người khác.
- Dùng bảng điểm, công bố/ẩn kết quả và xuất Excel hiện có.
- Dùng Select2, renderer Markdown/LaTeX và light/dark/pink hiện có.
- Đợt rà soát này không thêm model hoặc migration mới. Tính năng Quiz v0.2 tổng thể vẫn có các migration từ các đợt triển khai trước.

## 3. Quy trình giáo viên

1. Mở Kho đề, chọn Nhập đề hoặc Soạn đề/Sao chép.
2. Nhập Word, Markdown, LaTeX hoặc ZIP project. Với project có nhiều file, chọn file chính.
3. Rà bảng theo phần, dạng, đáp án, điểm và trạng thái. Mở từng mục để sửa ngay; dùng trình soạn để thay bố cục, thêm/xóa lựa chọn, câu hoặc phần.
4. Xem trước bằng renderer học sinh. Bản nháp chưa đủ dữ liệu không được giao.
5. Chọn Luyện tập, Lesson hoặc Contest sắp tới. Hệ thống lưu/chốt phiên bản khi giao, tránh yêu cầu phát hành riêng.
6. Bảng nơi giao cho biết cấu hình và lượt làm. Nơi chưa có lượt được sửa tại chỗ; nơi đã có lượt được bảo vệ và có đường dẫn sao chép.
7. Mở Theo dõi/Chấm bài để lọc đúng nguồn, chấm tự luận và ghi nhận xét. Contest công bố kết quả theo chính sách nguồn hiện có.

## 4. Quy trình học sinh và tính điểm

- Mở đề từ đúng nơi giao. Lượt làm dùng phiên bản đã cấp, không chạy theo bản nháp mới.
- Các phần dùng một đồng hồ. Đáp án tự lưu trên server; tải lại tiếp tục lượt cũ.
- Nộp bài cần xác nhận. Hết giờ dùng luồng khóa/nộp trên server hiện có.
- Câu tự động được chấm theo loại; tự luận chuyển chờ chấm. Điểm chưa được công bố không lộ trong lịch sử/kết quả.
- Điểm gốc được quy đổi sang điểm Lesson/Contest theo engine hiện có. Ví dụ kiểm thử: 10/10 → 60 điểm Contest.
- Sau chấm tay, nhận xét/điểm được đồng bộ; giữ nhật ký chấm trong kết quả phiên làm bài.

## 5. Thiết kế bảng

| Màn hình | Cột chính | Thao tác |
| --- | --- | --- |
| Kho đề | STT, đề/mã, phân loại, câu/điểm bản chốt, trạng thái/phiên bản/nơi giao, ngày tạo | Sửa, giao, chấm/xem, sao chép |
| Ngân hàng | STT, câu/cụm, phân loại, dạng, hiển thị | Xem/sửa/quản lý theo quyền |
| Rà đề nhập | Chọn nếu nhập ngân hàng, STT, nội dung, phần, dạng, điểm, đáp án, rà soát | Tìm/lọc, chọn mục, sửa trong hộp, lưu mục đã chọn |
| Nơi giao | Nguồn, phiên bản, thời lượng/lượt, số lượt đã tạo | Theo dõi, sửa cấu hình hoặc sao chép |
| Chấm bài | STT, người làm, đề/nguồn/phiên bản, lúc nộp, điểm, trạng thái | Lọc nguồn/người/đề/trạng thái, chấm/xem |
| Bài đã làm | STT, đề/nguồn, lúc bắt đầu, điểm nếu được công bố, trạng thái | Tiếp tục hoặc xem kết quả |
| Báo cáo Contest | STT, học sinh/phiên bản, trạng thái, điểm từng phần, tổng | Chấm, công bố sau thi, Excel |

Desktop dùng bảng có tiêu đề cột. Điện thoại chuyển các bảng quản lý sang thẻ với cùng nội dung/thao tác; bảng rà nhập thu gọn các cột phụ. Phần chữ phụ dùng màu đủ tương phản theo theme, không ẩn thao tác chỉ vì màn hình hẹp.

## 6. Kiểm thử và bằng chứng

### Tự động

Bộ nghiệm thu cuối gồm 321 ca thuộc các module Quiz, nhập liệu, kiểm tra đáp án, chuẩn hóa câu trả lời, điền khuyết, giới hạn truy vấn/phân trang, quyền truy cập, Lesson popup, chọn Course, thư viện đề và Strict Contest.

Có 12 ca hồi quy quản lý mới, gồm cập nhật lần giao, bảo vệ lượt cũ, lặp yêu cầu, cấu hình đã đọc trước khi bắt đầu, giới hạn nguồn theo quyền, sửa câu nguyên tử, revision cũ, xác nhận cảnh báo, chọn file chính ngân hàng, trạng thái danh sách, lọc quyền chấm và lượt cũ chưa có phiên làm bài.

Log local: `D:/AI-Code/Build_HNCode/.local/qa/quiz-management-final-acceptance.log`.

### Trình duyệt và dữ liệu thật trên local

- Chromium: nhập project, rà/sửa nội dung/lựa chọn/lời giải, công thức, sửa nguồn, xem trước, lưu/giao Lesson, sửa cấu hình chưa có lượt, bảo vệ sau khi có lượt.
- Học sinh: vào Lesson, chọn đáp án, tự lưu, tải lại, chuyển phần, nộp đúng 10/10.
- Đủ 10 loại câu: chọn một/nhiều, đúng-sai, cụm đúng-sai, điền khuyết, ngắn, đáp số, nối, sắp xếp, tự luận. Chấm tay và nhận xét hoàn tất 10/10.
- Nhập ngân hàng: lọc danh sách, sửa trực tiếp, giữ bộ lọc/lựa chọn, lưu đúng mục đã chọn.
- Contest: giao/cập nhật cùng slot, vào thi, một đồng hồ, nộp, ẩn kết quả, rank, rời thi; giáo viên theo dõi, xuất Excel, công bố sau khi kết thúc; học sinh xem điểm sau công bố.
- Excel: đối chiếu tiêu đề tiếng Việt và điểm gốc; đối chiếu điểm quy đổi trong DB.
- Admin: mở danh sách Quiz, câu, phiên bản, nơi giao và lượt làm.
- Ma trận giao diện: Chromium 1440px và WebKit 390px; 8 trang × 3 theme × 2 kích thước/engine; kiểm tra tràn ngang và lỗi JavaScript.

Ảnh, script và JSON kết quả ở `D:/AI-Code/Build_HNCode/.local/qa/quiz-v02/`. Tài khoản/password demo được giữ trong file local riêng, không đưa vào Git.

### Giới hạn xác minh

- WebKit trên Windows là kiểm thử tương thích; chưa thay thế nghiệm thu trên iPhone thật.
- Đây là kiểm thử chức năng/hồi quy và kiểm tra truy vấn, chưa phải thử tải hàng nghìn thí sinh đồng thời.
- Bộ đọc LaTeX hỗ trợ các cấu trúc/macro nằm trong phạm vi v0.2; project dùng class/macro phức tạp, TikZ hoặc hình PDF cần đối chiếu thêm. Các câu không nhận diện đủ vẫn phải được rà trước khi giao.
- Không thay nội dung/dữ liệu production trong đợt kiểm tra này.

## 7. Đường dẫn nghiệm thu local

- Kho đề: http://localhost:8001/quiz/papers/
- Nhập đề: http://localhost:8001/quiz/papers/import/
- Ngân hàng: http://localhost:8001/quiz/questions/
- Chấm: http://localhost:8001/grading/dashboard/
- Lịch sử: http://localhost:8001/quiz/my-attempts/
- Soạn đề LaTeX mẫu: http://localhost:8001/quiz/paper/qa_v02_latex/edit/
- Đề đủ 10 dạng: http://localhost:8001/quiz/paper/qa_v02_types10/edit/
- Đề được nhập/giao trong đợt rà soát: http://localhost:8001/quiz/paper/qa_browser_qu_fb150d/edit/
- Lesson: http://localhost:8001/course/qa-quiz-v02/lesson/25
- Contest nghiệm thu đã hoàn tất/công bố: http://localhost:8001/contest/qa_quiz_management
- Kết quả Contest của học sinh demo: http://localhost:8001/quiz/paper/qa_browser_qu_fb150d/result/22/

Dữ liệu demo có nhãn QA. Các đề mẫu ban đầu vẫn có thể tiếp tục dùng để làm thử. Một số lượt nghiệm thu có giới hạn 1 lần được giữ nguyên để kiểm tra việc bảo vệ cấu hình.

## 8. Tiếp tục đưa lên Git/VPS

Mã nằm ở nhánh `codex/mrtee-hncode-quiz-v02`, worktree `D:/AI-Code/Build_HNCode/.local/worktrees/quiz-refinement-v02`. Bản local tích hợp dùng nguồn riêng; không commit toàn bộ thư mục runtime đang có những thay đổi của phần khác. Khi được duyệt, tách và push đúng phần Quiz, kèm migration/tài liệu của v0.2 tổng thể và kết quả kiểm thử. Chưa thực hiện push/PR trong yêu cầu này.
