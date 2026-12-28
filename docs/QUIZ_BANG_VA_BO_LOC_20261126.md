# Quiz — bảng danh sách, bộ lọc và menu thao tác

Ngày 26/11/2026. Bản thử: http://localhost:8003/quiz/.

## Thay đổi

- Luyện tập dùng bảng có STT, tên đề, lĩnh vực, số câu, thời gian, kết quả cá
  nhân và thao tác. Kế thừa dữ liệu, hành động và quy tắc che kết quả hiện có.
- Đồng bộ Kho đề, Ngân hàng, Bài đã làm, Chấm bài: tiêu đề bảng theo theme,
  cột số căn phải, thao tác thẳng hàng, hàng gọn hơn, chữ nội dung 15 px và
  thông tin phụ 14 px. Điện thoại tiếp tục dùng bố cục hàng có nhãn, vùng bấm
  tối thiểu 44 px. Không hiển thị mã đề trong bảng Kho đề.
- Bỏ đoạn giới thiệu lặp trên Kho đề; giữ các tab trạng thái và hành động chính.
- Sửa tỷ lệ cột Chấm bài để tên tài khoản không chiếm gần nửa bảng, làm tên đề
  bị xuống dòng quá nhiều. Đồng bộ chiều cao và lề ô nhập/chọn trong bộ lọc.
- Menu “…” trở thành menu nổi: không nằm trong luồng bố cục của hàng, không
  bị cắt ở khung bảng. Tự chọn vị trí trên/dưới theo chỗ trống; đóng khi nhấn
  Esc, bấm ngoài, cuộn trang hoặc đổi kích thước. Giữ nguyên quyền và URL hành
  động; mở menu không sửa dữ liệu.

## Bộ lọc và nguồn dữ liệu

| Trang | Bộ lọc |
|---|---|
| Luyện tập | Tên/kiến thức/thẻ, Lĩnh vực, Kiến thức, Kỳ thi, Bảng thi |
| Kho đề | Như Luyện tập; thêm trạng thái và sắp xếp |
| Bài đã làm | Như Luyện tập; thêm nguồn Luyện tập/Lesson/Contest |
| Chấm bài | Như Luyện tập; thêm đề cụ thể, trạng thái chấm, người làm và nguồn |
| Ngân hàng | Giữ tìm kiếm, dạng câu, quyền hiển thị; đưa Lĩnh vực ra hàng lọc chính |

Không tạo hệ phân loại thứ hai hoặc migration mới. Lĩnh vực/kiến thức/thẻ lấy
từ metadata Quiz hiện có. **Kỳ thi** là Contest được liên kết với Quiz mà người
xem được phép thấy. **Bảng thi** lấy từ ExamDivision của bộ đề đã công bố trong
Thư viện đề thi, có liên kết Lesson/Contest chứa Quiz; không suy từ tên đề/thẻ.
Với người không có quyền quản trị bộ đề, metadata cần bật **Công bố tên bộ đề
cho khách** (`list_metadata`) để không làm lộ phân loại của Lesson bị khóa hoặc
Contest chưa công bố nội dung. Người có quyền quản trị bộ đề thấy các phân loại
đã công bố trong phạm vi Quiz của mình.

Đề chưa gắn metadata thì không tự xuất hiện trong bộ lọc tương ứng. Quản trị
viên đặt Lĩnh vực/kiến thức trong trình soạn Quiz; Bảng thi quản lý ở bộ đề
Thư viện. Các mục ngân hàng cá nhân chưa có liên kết Contest riêng nên không
thêm bộ lọc Kỳ thi/Bảng thi giả cho các mục này.

Tất cả bộ lọc chạy trên phạm vi đã được cấp quyền. Danh sách lựa chọn không
đọc toàn bộ kỳ thi riêng tư. Ở Bài đã làm/Chấm bài, lọc Kỳ thi theo kỳ thi của
**lượt làm thực tế**, không lấy lượt luyện tập của một Quiz chỉ vì Quiz đó cũng
được đưa vào kỳ thi. Tham số sai trả danh sách rỗng, không mở rộng quyền.

Giữ bộ lọc khi phân trang và chuyển trạng thái Kho đề. Có Xóa lọc; trạng thái
Kho đề đang xem được giữ khi xóa điều kiện tìm kiếm.

## Kiểm thử

- **400 test Quiz + Lesson Quiz popup: PASS**, 135,034 giây, DB test riêng.
- 6 test mới: kết hợp bộ lọc, không trùng kết quả, không lộ Contest/Bảng riêng
  tư, không mở rộng phạm vi Quiz, lọc lượt theo Contest thực tế, trang danh
  sách/bỏ mã hiển thị, giữ tham số phân trang.
- **42 tổ hợp giao diện**: 5 trang giáo viên và 2 trang học sinh × 3 theme ×
  Chromium desktop/WebKit 390 px. HTTP 200, không phát hiện tràn ngang hoặc
  lỗi JavaScript trong kịch bản.
- Menu đầu/cuối bảng: chiều cao hàng và tọa độ không đổi khi mở; nằm trong
  viewport trên hai trình duyệt. Kiểm tra Esc, bấm ngoài và cuộn để đóng.
- Kết hợp Lĩnh vực Toán + Kiến thức Phân số + Contest QA + Bảng QA cho đúng
  một đề; gửi lại form giữ lựa chọn; Xóa lọc trả lại danh sách đầy đủ.
- Black, Ruff, djhtml, cú pháp JavaScript, catalog dịch và kiểm tra diff.

Log regression:
`D:\AI-Code\Build_HNCode\.local\qa\quiz-tables-full-20261126.log`.
Script, JSON và ảnh:
`D:\AI-Code\Build_HNCode\.local\qa\quiz-tables`.

Đây là kiểm thử chức năng và bố cục, chưa là benchmark production hoặc chứng
nhận Safari trên thiết bị thật. Không thay đổi thuật toán chấm, quyền quản trị
hoặc bản 8001. Chưa push/PR trong đợt này.

## Dữ liệu demo

Đã thêm bộ dữ liệu **QA Quiz — Bộ lọc và bảng thi**, có Contest `qa_quiz_catalog`,
Bảng **QA — Bảng A**, hai Quiz có metadata Toán/Phân số và Tiếng Anh/Reading.
Contest QA đặt ở tương lai, không phải kỳ thi thật.

- Luyện tập: http://localhost:8003/quiz/
- Lọc mẫu: http://localhost:8003/quiz/?subject=To%C3%A1n&topic=Ph%C3%A2n%20s%E1%BB%91&contest=35&division=5
- Kho đề: http://localhost:8003/quiz/papers/
- Bài đã làm: http://localhost:8003/quiz/my-attempts/
- Chấm bài: http://localhost:8003/grading/dashboard/

Các trang quản lý cần tài khoản có quyền tương ứng. Dữ liệu QA được giữ trên
local để người dùng đối chiếu; không đưa DB/session/cấu hình riêng vào Git.
