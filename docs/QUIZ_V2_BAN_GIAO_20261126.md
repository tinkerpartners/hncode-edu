# Quiz v2 — bản local sau rà soát toàn diện

Ngày: 26/11/2026. Nhánh: `codex/mrtee-hncode-quiz-v2-20261126`.

Bản v2 tiếp tục trên worktree study đã được lựa chọn, nền `c75ac39`. Tập trung sửa tính đúng đắn và hoàn thiện công việc nhập–soạn–giao–chấm; tiếp tục dùng QuizAttempt, bản phát, lần giao, Course/Lesson, Contest, Grades và Celery hiện có. Không thêm bảng DB hoặc migration cho đợt này.

## 1. Sao lưu và phạm vi triển khai

| Thành phần | Giá trị |
|---|---|
| Worktree | `D:\AI-Code\Build_HNCode\.local\worktrees\ai2-quiz-study` |
| Nhánh v2 | `codex/mrtee-hncode-quiz-v2-20261126` |
| Nhánh backup | `codex/mrtee-hncode-quiz-backup-20261126-151201` |
| Commit backup | `c75ac39781d4ab978663391ed954b10f1c0c9ff9` |
| Thư mục backup | `D:\AI-Code\Build_HNCode\.local\backups\quiz-before-v2-20261126-151201` |
| Bản xem trước | [Kho đề 8003](http://localhost:8003/quiz/papers/) |
| Web / worker | `hncode-ai2-quiz-preview` / `hncode-ai2-quiz-worker`, queue `quiz8003` |

Backup có `source.zip`, `database.sql.gz`, `media.tar.gz`, cấu hình 8003, manifest SHA-256 và hướng dẫn phục hồi. Đã đọc kiểm tra archive nguồn, luồng gzip và danh sách file media. Chưa thử restore DB vào một DB độc lập. DB local được dùng chung với 8001 nên phục hồi dữ liệu phải đối soát riêng; không ghi đè DB đang có dữ liệu mới.

Mã chạy 8001 không được thay trong công việc này. Thay đổi dữ liệu mới giới hạn ở các đề, mục ngân hàng, lần giao và lượt làm QA phục vụ nghiệm thu. Không chạy AI trả phí, không sửa production, chưa push hoặc tạo PR.

## 2. Thay đổi logic

### Chấm lại

- Đối chiếu cả nội dung câu, mã và chữ của phương án/mục ghép, hướng dẫn phần, ngữ liệu, tiêu đề cụm và âm thanh. Không tự đưa đáp án mới vào bản cũ khi nội dung không tương thích.
- Ví dụ: bản cũ A=2/B=3, bản nháp A=3/B=2; đổi đáp án sang B không được làm câu `1+1` ở bản cũ nhận `3` là đúng.
- Việc cho điểm mọi bài ở câu lỗi vẫn là lựa chọn riêng, có lý do và lịch sử.
- Kiểm tra revision bản nháp và phạm vi quản lý trong transaction; worker kiểm tra lại quyền và phiên bản khi thực thi.
- Trên 500 lượt nộp, thao tác áp dụng chấm lại chuyển sang worker hiện có. Có trạng thái chờ/đang xử lý/kết quả; ngưỡng cấu hình bằng `QUIZ_REGRADE_SYNC_LIMIT`. Bước xem trước vẫn xử lý đồng bộ và cần đo tải nếu triển khai quy mô lớn.

### Thống kê

- Chỉ thống kê một phiên bản được chọn; có bộ lọc phiên bản trong phạm vi các lần giao được phép xem.
- Không trộn câu 1 điểm của bản cũ với câu 2 điểm của bản mới.
- Tổng lượt, số học sinh, điểm trung bình/cao nhất/thấp nhất và thống kê câu dùng cùng phạm vi.
- Chỉ số tổng dùng aggregate DB; dữ liệu câu duyệt theo chunk. Tỷ lệ được ghi rõ tính theo lượt nộp, vì một học sinh có thể làm nhiều lượt.

### Gia hạn

- Mặc định **Cấp thêm vào mức hiện có**: cộng phút/lượt/lượt nghe, giữ các quyền đã cấp nếu nhập 0.
- Có **Điều chỉnh tổng mức gia hạn**, điền từ dòng hiện tại bằng nút Điều chỉnh; bỏ toàn bộ bằng Bỏ gia hạn có xác nhận.
- Snapshot có chữ ký giúp phát hiện form cũ, cấp trùng và ghi đè cấu hình đã thay đổi.
- Điều chỉnh giảm gia hạn không cắt hạn đã cấp cho bài đang làm. Giới hạn và thời gian Contest vẫn theo Contest; trong Contest chỉ cấp thêm lượt nghe.
- Các request cũ không khai báo mode tiếp tục dùng quy tắc thay thế cũ để tương thích. Form mới luôn khai báo mode và snapshot.

### Chấm tự luận và quyền

- Form chấm mang revision của lượt làm; chặn form cũ khi điểm đã được người khác hoặc chấm lại thay đổi.
- Chấm lại cũng tăng revision để vô hiệu hóa form chấm đang mở từ trước.
- Người quản lý Course/Contest được chỉnh quy tắc và xem thống kê trong phạm vi lần giao, không cần quyền sửa nội dung đề nguồn. Không được dùng quyền đó để chuyển sang bản phát khác.
- Giữ kiểm tra quyền phía máy chủ; ẩn menu không thay cho kiểm tra quyền.

## 3. Thay đổi giao diện và công việc

| Khu vực | Hành vi mới |
|---|---|
| Nhập đề | Một nút Đọc và kiểm tra; đề nhận diện được mở bảng rà; nguồn chưa rõ vẫn được giữ ở màn xử lý văn bản gốc |
| Bảng rà | Tìm/lọc theo trạng thái, phần; sửa nội dung, phương án hiện có, đáp án, điểm và lời giải; phân biệt kiểm tra cấu trúc với đúng về học thuật |
| Trình soạn | Ba thẻ Câu hỏi, Thiết lập, Các lần giao; sửa theo câu là mặc định, chế độ phần/cả đề/LaTeX/duyệt gom trong Soạn nâng cao |
| Ngân hàng | Mở mục đã lưu để sửa nội dung trực tiếp bằng bảng rà dùng chung; có kiểm tra bản cũ; đề đã sao chép giữ bản riêng |
| Phân loại | Gợi ý lĩnh vực/kiến thức/thẻ từ dữ liệu được phép dùng; chuẩn hóa khoảng trắng và thẻ trùng |
| Cách chấm | Mô tả ngắn quy tắc theo dạng; câu trả lời ngắn/đáp số có Thử cách chấm, không tạo bài nộp |
| Trước khi làm | Tóm tắt đồng hồ chung, lượt làm, chính sách xem lại, bài nghe và việc bắt đầu tính giờ |
| Menu | Học sinh tập trung Luyện tập/Bài đã làm; công cụ quản lý hiển thị theo quyền và ngữ cảnh |
| Màn chấm | Thêm đề/nơi giao/bản phát/thời điểm; toàn bài trong khối mở rộng; Lưu và bài tiếp theo trong cùng phạm vi |
| Vòng đời | Lần giao có trạng thái lịch mở/đóng; thông báo lưu trữ chỉ ẩn khỏi kho, không ngừng các lần giao |
| Admin | Link trực tiếp tới trình soạn, bảng rà, lần giao, chấm, thống kê và lịch sử chấm lại; tiếp tục bảo vệ bản ghi phát hành |
| Ngôn ngữ | Bổ sung catalog EN cho nhãn trọng tâm của các trang Quiz, menu, bảng, thẻ và loại câu; đồng nhất loại câu cũ/mới |
| Điện thoại/theme | Dùng token light/dark/pink, tăng kích thước điều khiển; thu gọn chế độ nâng cao; sửa thời điểm kích hoạt render công thức |

Ngân hàng hiện cho sửa trực tiếp các trường của câu/cụm đã có. Thay đổi sâu cấu trúc cụm, thêm/bớt phương án hoặc tổ chức lại ngữ liệu vẫn nên thực hiện trong trình soạn đầy đủ. Chưa thay cả hai mô hình câu cũ/mới bằng một migration dữ liệu lớn.

## 4. Dữ liệu để kiểm tra trên local

Các tài khoản QA hiện có: `qa_quiz_v02_teacher`, `qa_quiz_v02_student`. Dùng file tài khoản local đã bàn giao; không đưa mật khẩu/session/API key vào Git.

| Dữ liệu | Đường dẫn |
|---|---|
| Kho đề | [Danh sách đề](http://localhost:8003/quiz/papers/) |
| Đề nhập từ Word, đã sửa và giao Lesson | [Mở trình soạn](http://localhost:8003/quiz/paper/qa_v2_nhap_wo_67d2cc/edit/) |
| Lần giao Lesson mới | [Quy tắc và gia hạn](http://localhost:8003/quiz/paper/qa_v2_nhap_wo_67d2cc/delivery/21/rules/) |
| Học sinh vào đề Word | [Trang trước khi làm](http://localhost:8003/quiz/paper/qa_v2_nhap_wo_67d2cc/delivery/21/) |
| Mục ngân hàng đã sửa trực tiếp | [Mục QA v2](http://localhost:8003/quiz/questions/groups/5/) |
| Đủ 10 dạng câu | [Làm bài](http://localhost:8003/quiz/paper/qa_v02_types10/) |
| Kết quả 10/10 Chrome | [Lượt 35](http://localhost:8003/quiz/paper/qa_v02_types10/result/35/) |
| Kết quả 10/10 WebKit điện thoại | [Lượt 36](http://localhost:8003/quiz/paper/qa_v02_types10/result/36/) |
| Demo worker chấm lại từ 0/10 lên 10/10 | [Kết quả lượt 37](http://localhost:8003/quiz/paper/qa_v2_worker_regrade/result/37/) |
| Nhật ký hiệu chỉnh qua worker | [Chấm lại QA v2](http://localhost:8003/quiz/paper/qa_v2_worker_regrade/regrade/) |
| Chấm bài | [Dashboard](http://localhost:8003/grading/dashboard/) |

Đề Word gắn bài học QA số 25 bằng cơ chế Lesson hiện có; học sinh QA được cấp thêm tổng 8 phút qua hai thao tác 5+3. Các lượt kết quả chỉ mở cho tài khoản có quyền tương ứng.

## 5. Kiểm thử

### Tự động

- **386 test Quiz và Lesson Quiz popup: PASS**, lượt cuối 97,403 giây; gồm 10 test mới trong phần regression v2.
- Bộ test mới bao phủ đổi nội dung phương án/ngữ liệu khi chấm lại; endpoint không đổi điểm sai; thống kê tách phiên bản; cộng gia hạn và chặn cấp lặp; snapshot không hợp lệ; form chấm cũ; sửa ngân hàng có chống ghi đè; quản lý lớp không được sửa nguồn; thử cách chấm không tạo lượt; chấm lại qua worker và đồng bộ điểm.
- Kiểm thử lại riêng luồng nhập, giữ nguồn chưa nhận diện và LaTeX sau thay đổi điều hướng nhập đề.
- Black, Ruff, djhtml; kiểm tra cú pháp JavaScript, compile catalog dịch và kiểm tra diff.

### Trình duyệt local

- 6 trang × 3 theme × Chromium desktop/WebKit 390px: 36 tổ hợp; không tràn ngang hoặc lỗi JavaScript được ghi nhận.
- Nhập Word mẫu thật → bảng rà → sửa câu → mở trình soạn → giao Lesson → học sinh xem quy tắc.
- Lưu và sửa mục ngân hàng; cộng gia hạn hai lần; từ chối học sinh sửa quy tắc; kiểm tra nhãn EN và loại câu.
- Cả Chromium và WebKit kích thước điện thoại: trả lời đủ 10 dạng, gồm ghép cặp, sắp xếp, cụm đúng/sai, điền khuyết; nộp, chờ tự luận, giáo viên chấm/nhận xét, kết quả 10/10.
- Worker Celery thật nhận job, đổi một lượt Lesson từ 0/10 lên 10/10; kết quả học sinh và lịch sử hiệu chỉnh khớp nhau.
- WebKit 390px: mở menu soạn nâng cao không ra ngoài viewport, chuyển chế độ và tab lần giao, mở hộp sửa câu ngân hàng, nạp đúng mức gia hạn hiện tại để điều chỉnh.

Hồ sơ chạy nằm tại `D:\AI-Code\Build_HNCode\.local\qa\quiz-v2`, gồm JSON kết quả, script và ảnh. Log regression cuối tại `D:\AI-Code\Build_HNCode\.local\qa\quiz-v2-final-20261126.log`.

WebKit mô phỏng không thay thế Safari trên iPhone thật. Chưa kiểm tải thi đồng thời, chất lượng AI thật, mọi mẫu Word/LaTeX ngoài thực tế hoặc restore DB. Một số thông báo chuyên sâu của bộ nhập/TeX/AI vẫn dùng tiếng Việt. Các điểm này cần được nghiệm thu riêng trước production.

## 6. Đối chiếu với báo cáo đánh giá

| Mã | Trạng thái v2 |
|---|---|
| Q01–Q03 | Đã sửa logic; có regression test |
| Q04 | Sửa trực tiếp nội dung ngân hàng; thay đổi cấu trúc sâu vẫn dùng trình soạn |
| Q05 | Một nút và luồng nhập chính; giữ đường sửa nguồn chưa nhận diện |
| Q06–Q10 | Đã bổ sung quy tắc vào đề, tinh gọn chấm/soạn, chống ghi đè, làm rõ trạng thái và menu |
| Q11 | Tách quyền quản lý lần giao khỏi sửa nguồn; bảo vệ đổi phiên bản và phạm vi thống kê |
| Q12 | Gợi ý dữ liệu phân loại và chuẩn hóa; chưa xây taxonomy lớn |
| Q13 | Đã bổ sung nhãn trọng tâm EN; còn thông báo chuyên sâu chưa dịch hết |
| Q14 | Bổ sung đường vào nghiệp vụ từ admin |
| Q15 | Chấm lại lớn chạy worker, tổng hợp điểm bằng DB; preview còn đồng bộ, chưa benchmark production |
| Q16 | Đã kiểm browser WebKit ở kích thước điện thoại; còn nghiệm thu thiết bị thật |
| Q17 | Quy tắc chấm theo dạng và thử đáp án SA/NU |
| Q18 | Chưa triển khai ngân hàng tổ bộ môn, ma trận và rút câu; là giai đoạn mở rộng sau |

## 7. Bàn giao và quay về bản cũ

Mọi thay đổi ứng dụng ở nhánh v2; không đưa backup, DB, media, file session, cấu hình riêng hoặc log lớn vào PR. Chưa push/PR trong lượt này. Khi chuẩn bị PR cần đối chiếu base Git mới nhất, chạy kiểm tra trên base đó và để dev lead review trước merge/VPS.

Nếu cần quay lại:

1. Bảo đảm bản v2 đã được commit và thư mục sạch; dừng web/worker 8003.
2. Chuyển worktree study sang nhánh backup ở bảng đầu.
3. Biên dịch lại catalog, collectstatic của nhánh cũ và khởi động lại web/worker 8003.
4. Kiểm tra kho đề, vào đề và quyền xem kết quả.

Quay về mã cũ không yêu cầu restore DB vì v2 không thêm schema. Các dữ liệu QA tạo mới có thể vẫn xuất hiện; chỉ khôi phục DB/media khi có kế hoạch đối soát riêng.
