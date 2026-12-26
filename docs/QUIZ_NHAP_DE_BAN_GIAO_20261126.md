# Quiz — nhập đề, bổ sung câu và mẫu LaTeX

Ngày: 26/11/2026. Bản local: **http://localhost:8003/quiz/papers/**.

## 1. Phạm vi và nguyên tắc

Tiếp tục trên nhánh `codex/mrtee-hncode-quiz-v2-20261126`, từ commit `2288349`.
Đã tạo nhánh dự phòng `codex/mrtee-hncode-quiz-before-import-20261126` trước khi sửa.
Không thay schema, không tạo hệ thống chấm hoặc quản lý tiến độ thứ hai. Giữ cấu
trúc Quiz hiện có: đề → phần → cụm/ngữ liệu → câu; dùng lại ngân hàng, phiên bản,
Lesson, Contest, lần giao, đồng hồ, chấm tự động và chấm tự luận hiện có.

Mã nguồn và tài nguyên chạy thử nằm trên ổ D. Không sửa cấu hình hay mã nguồn
bản 8001; các đề và lượt QA vẫn nằm trong cơ sở dữ liệu local đang dùng chung.
Không chỉnh production, không gọi AI mất phí. Chưa push hoặc tạo PR cho đợt này.

## 2. Thay đổi cho giáo viên

### Nhập cả đề

Một màn hình chọn **Tải tệp** hoặc **Dán nội dung**, không gửi đồng thời hai nguồn.
Hỗ trợ Word `.docx`, Markdown `.md/.txt`, LaTeX `.tex`, ZIP nguồn Overleaf.
Đáp án rời hiển thị rõ là tùy chọn. Tên đề và phân loại là nhóm mở rộng.
Giới hạn giữ nguyên: tệp 10 MB, ZIP 30 MB, đề tối đa 200 câu/24 phần.

Khung tải mẫu có ba cấu trúc, độc lập với môn học:

| Mẫu | Nội dung minh họa |
|---|---|
| Câu độc lập | Chọn một, chọn nhiều, tự luận |
| Đề chia phần | Chọn một, cụm đúng/sai, trả lời ngắn |
| Ngữ liệu và bài nghe | Hai phần, hai cụm, bốn câu; giáo viên bổ sung âm thanh thật |

Mỗi cấu trúc có **Word, Markdown, LaTeX và ZIP Overleaf**: tổng cộng 12 tệp.
Các định dạng có cùng dạng câu, đáp án, cách nhóm và tổng điểm 4 trong từng mẫu.
Không dùng tổng điểm hoặc số câu trong mẫu làm quy định của kỳ thi thật.

### Rà và sửa

Bảng rà nhóm theo phần, đánh số câu liên tục, giữ mã nguồn làm thông tin phụ.
Có tổng số câu/phần/ngữ liệu/file nghe, tìm kiếm và lọc phần/trạng thái.
Có danh sách mục lỗi, sửa từng câu, Mục trước/Mục tiếp, Lưu và mục tiếp.
Đổi bộ lọc ẩn cả tiêu đề phần không có kết quả. Rời mục đã sửa mà chưa lưu
có xác nhận. Có đặt điểm hàng loạt toàn đề hoặc một phần, có kiểm tra revision.

“Đủ cấu trúc” chỉ xác nhận định dạng; không xác nhận tính đúng về chuyên môn.
Nút Tiếp tục giao bài dẫn sang thẻ Giao bài của trình soạn hiện có.

### Bổ sung vào đề đang có

Menu Thêm câu cho phép soạn câu lẻ, thêm cụm ngữ liệu/bài nghe, lấy câu có sẵn
hoặc đọc tệp khác. Khi đọc tệp, hiển thị số câu hiện tại, số câu thêm và kết quả
sau nhập. Mặc định giữ câu cũ, chọn giữ các phần từ tệp hoặc chèn vào một phần
hiện có, sau một cụm/câu đã chọn. Giữ nguyên câu cũ và mã của chúng; chỉ đổi mã
nội dung mới khi bị trùng. Không tách câu con khỏi ngữ liệu dùng chung.

Thay toàn bộ đề là lựa chọn riêng và phải tích xác nhận. Hủy hoặc Quay lại chưa
thay đổi nội dung đề. Chỉ sửa bản nháp; phiên bản đã giao được giữ nguyên.
Nguồn có hướng dẫn riêng theo phần không được gộp âm thầm làm mất lời dẫn.
Luồng cập nhật đáp án rời giữ nội dung và số câu đang có.

## 3. LaTeX và Overleaf

- ZIP mẫu có `main.tex`, `questions.tex`, hướng dẫn và thư mục ảnh. Có thể đưa
  thẳng ZIP vào Overleaf, dùng pdfLaTeX, sửa câu rồi xuất ZIP nguồn để nhập lại.
- Tự chọn file chính khi chỉ có một ứng viên; project nhiều file chính cần chọn
  rõ, không tự đoán. Hiện trạng đọc project và dung lượng tệp được hiển thị.
- Dùng lại trình soạn LaTeX, PDF, cập nhật câu hỏi và worker biên dịch hiện có.
- Nhập thêm project không ghi đè nguồn chính. Nguồn bổ sung được giữ trong bản
  nháp, có hộp đọc và tải file nguồn; giới hạn 8 nguồn bổ sung.
- Giữ mã hình cũ. Hình TikZ bổ sung được dựng với đúng project bổ sung, không
  lấy preamble của project chính. Nếu hai nguồn trùng mã hình, chặn thêm và
  hướng dẫn nhập riêng, dựng hình rồi lấy câu từ đề đó; tránh nhầm hình/macro.
- Không giả định mọi macro từ project bên ngoài đều chuyển được. Mẫu LaTeX
  minh họa năm dạng câu; các dạng khác dùng form/Markdown khi cần. Câu chưa nhận
  diện, công thức/ảnh chưa chuyển được phải rà trước khi giao.

Hướng dẫn giáo viên: [Nhập đề và dùng LaTeX](QUIZ_NHAP_DE_HUONG_DAN.md).

## 4. Kiểm thử và nghiệm thu local

### Tự động

- **394 test regression Quiz và Lesson Quiz popup: PASS**, lượt cuối 127,033 giây,
  trên cơ sở dữ liệu test riêng, không chạy test lên DB demo. Kết quả lượt cuối tại
  `D:\AI-Code\Build_HNCode\.local\qa\quiz-import-final-full-20261126.log`.
- Thêm test round-trip 12 tệp: nhóm, dạng, đáp án, điểm; tải mẫu và quyền;
  nhập đủ ba cấu trúc; file chính mơ hồ; chặn hai nguồn; điểm hàng loạt chỉ đổi
  bản nháp, chống form cũ; quyền đọc project cho người quản lý ngân hàng.
- 6 test Node cho kế hoạch nhập: giữ mã câu cũ, chèn theo vị trí, thay có chủ
  đích, giới hạn số câu/phần, giữ lời dẫn và chặn trùng mã hình khác nguồn.
- Black, Ruff, djhtml, kiểm tra cú pháp bốn file JavaScript và diff whitespace.

### Trình duyệt và file thật

- Chromium 1440 px và WebKit 390 px: 6 trang × 3 theme = 36 tổ hợp, HTTP 200,
  không phát hiện tràn ngang hoặc lỗi JavaScript trong kịch bản kiểm tra.
- Nhập Word/Markdown/ZIP thật, tải các mẫu từ giao diện, mở/sửa/điều hướng bảng rà.
- Chèn câu vào phần đã có, lưu và tải lại: nội dung/mã câu cũ giữ nguyên.
- Thay toàn bộ chỉ thực hiện sau xác nhận; nguồn LaTeX được nhận đúng.
- Quay lại/hủy không đổi bản nháp. Nhập project thứ hai, lưu/tải lại: nguồn
  chính và các phần cũ giữ nguyên, nguồn bổ sung còn đầy đủ để xem/tải.
- Dựng hình TikZ thực tế qua Celery với project bổ sung; lưu ảnh vào đề thành công.
- Lọc phần, Lưu và mục tiếp, cập nhật chỉ đáp án không mất nội dung/câu.
- Biên dịch thực tế ba mẫu LaTeX thành PDF: PASS. Ba mẫu Word mở bằng Microsoft
  Word, xuất PDF và kiểm tra ảnh trang; không dùng LibreOffice vì máy chưa có.

Hồ sơ script, JSON, ảnh và log tại `D:\AI-Code\Build_HNCode\.local\qa\quiz-import`.
Bộ mẫu, hướng dẫn, PDF kiểm tra tại
`D:\AI-Code\Build_HNCode\outputs\quiz_templates_20261126`.

### Dữ liệu để xem

| Nội dung | Liên kết local |
|---|---|
| Nhập đề, tải mẫu và hướng dẫn | http://localhost:8003/quiz/papers/import/ |
| Đề nhiều phần, bảng rà | http://localhost:8003/quiz/paper/qa_nhap_moi_s_a23256/import-review/ |
| Đọc/nghe mẫu, chưa gắn âm thanh thật | http://localhost:8003/quiz/paper/qa_nhap_moi_p_21ac9e/import-review/ |
| Giữ nguồn chính, thêm project có TikZ | http://localhost:8003/quiz/paper/qa_nhap_moi_i_892a98/edit/ |

Cần đăng nhập tài khoản có quyền đối với đề. Mẫu Listening không phải đề nghe
hoàn chỉnh: cần gắn file nghe và đối chiếu đáp án trước khi giao.

## 5. Giới hạn và triển khai

WebKit mô phỏng không thay nghiệm thu Safari trên iPhone thật. Chưa benchmark
thi đồng thời hoặc kiểm mọi project LaTeX/Word ngoài thực tế. Nguồn LaTeX bổ sung
hiện mở để đọc và tải; sửa câu bằng form, hoặc sửa nguồn tải về bên ngoài.
Các thông báo chuyên sâu của công cụ nhập vẫn còn một số nhãn tiếng Việt.

Không có migration mới. Khi đưa lên môi trường khác, dùng quy trình triển khai
hiện có, collectstatic và restart web/worker; bảo đảm worker và dịch vụ TeX được
cấu hình cho các chức năng biên dịch. Trước push/PR cần đối chiếu base Git mới
nhất và để dev lead review. Bản hiện tại chỉ commit local để người dùng góp ý.
