# Quiz V2: các vấn đề về giao diện

Ngày ghi: 26/12/2026. Xem trên máy phát triển, bằng tài khoản giáo viên và học sinh mẫu.

Nguyên tắc khi sửa: giữ mọi chức năng, chỉ sắp xếp lại để người mới thấy việc chính trước.

## Tổng quan

Số nút và số ô đếm trên màn hình trước khi sửa, với một đề 2 câu đã giao 5 nơi.

| Trang | Số nút | Số ô nhập, ô chọn | Khó nhất ở đâu |
|---|---:|---:|---|
| Trang soạn | 40 | 15 | Quá nhiều nút cùng lúc |
| Giao bài | 30 | 6 | Phần giao bài nằm dưới bảng cũ |
| Kho đề | 17 | 6 | Bộ lọc luôn mở |
| Chấm bài | 8 | 7 | Bộ lọc luôn mở |

Các trang của học sinh dễ dùng, chỉ cần sửa cách báo bài tự luận chờ chấm (mục 5).

## 1. Giao bài: việc chính bị đẩy xuống dưới

**Vấn đề**

- Bảng các lần giao cũ nằm trên cùng, muốn giao bài phải cuộn qua bảng.
- Các ô ít dùng như điểm trong bài học và ẩn kết quả nằm ngang hàng với ô bắt buộc.
- Thẻ "Các lần giao" và nút "Giao bài" cùng mở một trang.

**Hướng sửa**

- Đưa phần giao bài lên đầu, bảng đã giao xuống dưới.
- Mặc định chỉ hỏi bài học, thời lượng và số lượt làm.
- Đưa giờ mở và đóng, điểm trong bài học, ẩn kết quả và xem lại bài vào "Tùy chọn thêm".
- Tự mở "Tùy chọn thêm" khi lần giao đang sửa có giá trị khác mặc định, hoặc khi có ô nhập sai bên trong.
- Đổi thẻ "Các lần giao" thành "Đã giao", chỉ hiện khi đề đã được giao.

## 2. Trang soạn: quá nhiều nút cùng lúc

**Vấn đề**

- "Thêm câu" có ở cả thanh trên và cuối khung xem trước.
- Câu nào trong khung xem trước cũng có nút "Sửa", dù bấm vào câu là sửa được.
- Nút "Lưu" luôn hiện, dù đề tự lưu.
- Tên "Soạn nâng cao", "Chia đôi" và nút "⋯" không cho biết bên trong có gì.

**Hướng sửa**

- Để lại bốn việc chính: sửa câu, thêm câu, xem như học sinh, giao bài.
- Gom phần còn lại vào menu "Công cụ", chia ba nhóm: cách soạn, màn hình, đề.
- Chỉ hiện nút lưu ở đầu trang khi lưu bị lỗi. Ctrl+S vẫn dùng được.
- Nút của từng câu trong khung xem trước chỉ hiện khi rê chuột hoặc dùng bàn phím. Trên màn hình cảm ứng vẫn luôn hiện.
- Khi đang ở cách soạn khác, có nút "Về soạn từng câu".

## 3. Bộ lọc: chiếm chỗ hơn danh sách

**Vấn đề**

- Kho đề có 6 ô lọc, Chấm bài có 7 ô.
- Các ô luôn hiện, kể cả khi chỉ có vài đề.

**Hướng sửa**

- Chỉ hiện ô tìm kiếm, bấm "Bộ lọc" mới mở phần còn lại.
- Khi đang lọc, hiện số điều kiện đang dùng và nút "Xóa lọc".
- Ở Chấm bài, đưa trạng thái ra thành ba thẻ: Tất cả, Chờ chấm, Đã chấm.

## 4. Từ ngữ: lẫn tiếng Anh và thuật ngữ nội bộ

| Đang dùng | Nên dùng |
|---|---|
| Contest, ca thi | Kỳ thi |
| điểm Lesson | điểm trong bài học |
| Add Quiz | Thêm đề Quiz |
| Grades của khoá | Sổ điểm của khóa |
| Đã chốt v1 | Sẵn sàng hoặc Đã giao |
| v2, Phiên bản 2 | bản 2, chỉ hiện khi đề có từ hai bản |
| phát hành đề | tránh dùng, nói "giao bài" |

## 5. Hướng dẫn: người mới không biết bắt đầu từ đâu

**Vấn đề**

- Kho đề trống không chỉ ra ba bước: nhập đề, rà lại, giao bài.
- Mục Quiz nằm trong menu Kỳ thi, trong khi giáo viên thường tìm ở Khóa học.
- Bài tự luận chờ chấm hiện "Phần đã chấm: 0 / 10,00 điểm". Học sinh dễ tưởng mình bị 0 điểm.

**Hướng sửa**

- Hiện ba bước kèm nút bấm khi giáo viên chưa có đề nào.
- Thêm lối giao Quiz ngay trong trang bài học, dành cho giáo viên.
- Ghi "Chờ chấm" khi chưa có phần nào được chấm. Nếu đã chấm một phần, ghi rõ điểm đã có và số điểm còn chờ.

## Tình trạng

| Mục | Tình trạng |
|---|---|
| 1. Giao bài | Đã sửa |
| 2. Trang soạn | Đã sửa |
| 3. Bộ lọc | Đã sửa ở Kho đề và Chấm bài |
| 4. Từ ngữ | Đã sửa; trang quản trị Django còn chữ "Grades của khoá" |
| 5. Hướng dẫn | Đã sửa |

- Rà soát ngày 26/12/2026 tìm ra bảy lỗi, đã sửa hết. Test nằm ở `TeacherScreensTest` trong `judge/tests/test_quiz_after_assign.py`.

## File liên quan

- Trang soạn và giao bài: `templates/quiz/paper/edit.html`, `resources/quiz_paper_edit.js`, `resources/quiz_paper.css`
- Kho đề: `templates/quiz/paper/library.html`
- Chấm bài: `templates/quiz/grading/dashboard.html`
- Bộ lọc dùng chung: `templates/quiz/catalog-filters.html`, `resources/quiz_workspace.css`
- Kết quả của học sinh: `templates/quiz/paper/result.html`
- Bài học: `templates/course/lesson.html`, `templates/course/edit_lesson_new_window.html`

## Kiểm tra sau khi sửa

- Đếm lại số nút và số ô trên bốn trang ở bảng đầu.
- Xem ở màn hình 1366 px và 375 px, giao diện sáng và tối.
- Mở từng mục trong "Công cụ" và "Tùy chọn thêm" để chắc rằng không mất chức năng nào.
- Chạy lại toàn bộ test Quiz, khóa học và kỳ thi.
