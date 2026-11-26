# Rà soát giao diện Quiz — 26/11/2026

## Kết quả và phạm vi

Đã rà và sửa giao diện trên bản local 8003, tiếp nối commit `384cd86` của nhánh
`codex/mrtee-hncode-quiz-v2-20261126`. Không có migration, thay đổi thuật toán
chấm, quyền truy cập hoặc chính sách thi. Chưa push/PR trong đợt này.

Phạm vi gồm kho đề, ngân hàng câu hỏi, nhập/rà đề, trình soạn, xem như học sinh,
các lần giao, quy tắc lần giao, trang chấm và thống kê; phía học sinh gồm danh
sách đề, lịch sử, trước khi làm, làm bài và xem kết quả.

## Những điểm đã sửa

| Vấn đề quan sát được | Thay đổi |
|---|---|
| Chữ quản lý 14 px, một số hướng dẫn khoảng 11–12 px | Cỡ chữ nền Quiz 16 px; chú thích cơ bản 14 px, giãn dòng rõ ràng |
| Nội dung đề và đáp án dùng thứ tự font khác nhau | Dùng chung font HNCode; nội dung đề khoảng 17 px, giữ font riêng của KaTeX và code |
| Chữ trong ô trả lời tự kế thừa độ đậm của label | Ô nhập và câu trả lời dùng độ đậm thường; nhãn vẫn phân biệt rõ |
| Tiêu đề bảng trong ngữ liệu trắng trên nền sáng | Đặt màu chữ/nền/viền bảng theo theme; bảng dài cuộn trong khối nội dung |
| Chữ A/B theme dark có tương phản khoảng 4,41:1 | Đổi chữ phương án chưa chọn sang màu nội dung; giữ trạng thái đã chọn riêng |
| Nút đánh dấu bị làm nhạt; một số nút soạn nhỏ | Tăng độ rõ và vùng bấm; điều khiển chạm chính tối thiểu 44 px, ô số cũng đủ rộng |
| Tên loại câu bị cắt sớm sau khi tăng cỡ chữ | Nới ô chọn, cho phép co giãn trên điện thoại |
| Thanh soạn và bộ lọc chiếm nhiều dòng trên điện thoại | Gộp hàng thao tác, thu gọn bộ lọc; thẻ trạng thái cuộn ngang |
| Bài đọc dài khiến học sinh phải cuộn nhiều | Nút Tới câu hỏi; Xem bài đọc vẫn hiện khi đang trả lời, kể cả còn vài dòng ngữ liệu trên màn hình |
| Nhóm đáp án/hộp nộp thiếu liên kết tên nội dung | Bổ sung aria-labelledby/aria-describedby; viền focus vẫn rõ |
| Lỗi phát âm thanh hiển thị thông báo kỹ thuật tiếng Anh | Thông báo tiếng Việt riêng cho trình duyệt chặn phát và tệp chưa giải mã được |

Font mã nguồn, trình soạn LaTeX và công thức toán không bị đổi sang font văn
bản. Các điều chỉnh CSS chỉ nằm trong phạm vi Quiz.

## Kiểm thử

- **394 test Quiz/Lesson Quiz popup: PASS**, 130,868 giây, trên DB test riêng.
- **60 tổ hợp giáo viên**: 10 trang × 3 theme × Chromium desktop/WebKit 390 px;
  kiểm tra thêm thẻ lần giao, hộp sửa câu và iframe xem như học sinh.
- **24 tổ hợp học sinh**: danh sách, lịch sử, kết quả, đề có ngữ liệu × 3 theme
  × 2 trình duyệt. Kiểm tra font, vùng bấm, tràn ngang, nộp/hủy và mở bài đọc.
- **12 bố cục bổ sung** ở 320, 768, 1024 px; menu soạn nằm trong viewport.
- Làm/nộp đủ 10 dạng câu trên cả Chromium và WebKit; giáo viên chấm tự luận,
  phản hồi và kết quả cuối **10/10** ở hai trình duyệt.
- Đối chiếu tương phản chữ đề, nhãn phương án, tiêu đề bảng, trạng thái lưu,
  nút nộp và đánh dấu. Nhóm được đo có mức thấp nhất: light 5,79:1,
  dark 6,13:1, pink 5,04:1. Đây không phải chứng nhận toàn bộ website.
- Kiểm tra lưu lựa chọn và khôi phục sau tải lại bằng tài khoản QA.
- Phát AAC/MP4 hoàn tất trên Chrome, trừ đúng một lượt; WebKit báo lỗi tiếng
  Việt và không trừ lượt khi tệp không phát được. Có đối chứng phát ngoài HNCode.
- Kiểm tra cú pháp JavaScript, djhtml và diff whitespace.

Log: `D:\AI-Code\Build_HNCode\.local\qa\quiz-visual-regression-20261126.log`.
Script, JSON và ảnh trước/sau: `D:\AI-Code\Build_HNCode\.local\qa\quiz-visual`.

## Dữ liệu để xem trên local

| Nội dung | Liên kết |
|---|---|
| Kho đề và các bảng quản lý | http://localhost:8003/quiz/papers/ |
| Đề QA: tiếng Việt, công thức, hình, bảng, code, ngữ liệu, nghe | http://localhost:8003/quiz/paper/qa_ui_quiz_20261126/ |
| Trình soạn đề QA | http://localhost:8003/quiz/paper/qa_ui_quiz_20261126/edit/ |
| Kết quả đủ 10 dạng trên Chrome | http://localhost:8003/quiz/paper/qa_v02_types10/result/38/ |
| Kết quả đủ 10 dạng trên WebKit | http://localhost:8003/quiz/paper/qa_v02_types10/result/40/ |

Các lượt kết quả chỉ xem được bằng tài khoản có quyền. Đề QA chứa dữ liệu
minh họa giao diện, âm thanh là tín hiệu thử, không dùng làm đề thi thực tế.

## Giới hạn còn phải nghiệm thu

WebKit chạy trên Windows không thay thế Safari trên iPhone/iPad thật. Môi
trường WebKit này trả `NotSupportedError`, mã media 4 khi phát tệp mẫu; thử độc
lập ngoài HNCode cũng gặp lỗi. Chrome phát tệp AAC/MP4 mẫu được. Giao diện báo
lỗi tiếng Việt và không trừ lượt khi không phát được. Chưa thể kết luận chất
lượng phát trên Safari thật từ giới hạn này; cần nghiệm thu trên thiết bị đó.

Chưa kiểm tải nhiều học sinh đồng thời và mọi nội dung Word/LaTeX ngoài thực
tế. Không có thay đổi mã nguồn/cấu hình của bản 8001 hoặc production.

## Kiểm tra lại trước phát hành

1. Dùng tài khoản giáo viên xem kho đề, ngân hàng, trình soạn và các lần giao;
   thử tên đề dài, nhiều câu, bảng nhiều cột, cả ba theme.
2. Dùng tài khoản học sinh mới vào đề QA; chọn đáp án, đánh dấu xem lại, tải
   lại, chuyển phần, mở bài đọc, nghe, mở/hủy hộp nộp rồi nộp bài.
3. Trên iPhone/iPad thật, kiểm tra zoom khi nhập, bàn phím che ô trả lời, vùng
   cuộn, âm thanh và chính sách số lượt nghe. Chỉ dùng đề QA để nghiệm thu.
4. Đối chiếu base Git mới nhất trước PR; collectstatic và restart web khi triển
   khai để lấy đúng CSS/JS và template mới.
