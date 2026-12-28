# Nhập đề ThinkMath và bố cục trang tải đề

Ngày 26/11/2026. Môi trường: local `localhost:8003`. Chưa đưa lên GitHub/VPS.

## Giao diện

- Tên đề, Lĩnh vực, Kiến thức và Thẻ luôn hiển thị trong form tải đề; bỏ dòng
  tiêu đề thu gọn “Tên đề và phân loại”.
- “Cách viết và tệp mẫu” chuyển sang cột trái, phía trên “Tải mẫu đề”.
- Điện thoại: form tải và thông tin đề ở trên, hướng dẫn và tải mẫu ở dưới;
  không có tràn ngang trong kiểm tra WebKit 390 px.
- Nhập/xem đề không chạy AI. AI vẫn chỉ chạy khi người dùng bấm nút yêu cầu.

## Tệp đã nghiên cứu

`E:/Google Drive/Google Drive/__HNCode__/WEB_ThinkMath/contest-latex.zip`:

- 85 tệp `.tex`, một style `thinkmath-contest.sty`, cùng metadata và công cụ
  xuất đề. Đây là tập hợp nhiều đề độc lập.
- 83 tệp có câu hỏi, tổng cộng **2.177 câu**; hai tệp không có câu hỏi:
  `test-m1-kv-mien-nam.tex`, `trai-he-mien-nam-buoi-1.tex`.
- ZIP **không có tệp ảnh**. Có đường dẫn tới ảnh bên ngoài, có chỗ nguồn đã
  ghi thiếu ảnh. Không thể kết luận đề đầy đủ chỉ vì đã đọc đủ câu.

Bộ đọc cũ không nhận các môi trường `tmquestion`, `tmchoices`, `tmfillprompt`,
`tmanswer` của bộ xuất này. Đã thêm bộ đọc dữ liệu ThinkMath, không dùng AI.

## Cách nhập ZIP nhiều đề

1. Tải nguyên ZIP ở trang **Nhập đề**.
2. Chọn **File chính LaTeX** tương ứng với đề cần nhập. Danh sách nhận đủ 85
   tệp; không tự coi cả ZIP là một đề.
3. Điền tên/phân loại hoặc giữ tên lấy từ tệp, chọn **Đọc và kiểm tra**.
4. Xem/sửa bản nháp; dùng AI chỉ khi cần.

Danh sách tệp được kiểm kê trong giới hạn ZIP hiện có. Khi đọc đề, chỉ giữ
tệp chính đã chọn, các tệp `input/include` cần thiết, style và tài nguyên.
Giới hạn nguồn **400.000 ký tự/đề** và giới hạn giải nén/đường dẫn vẫn được
giữ; không tăng giới hạn nguồn để nhét tất cả đề vào một bản nháp.

## Những gì được giữ khi chuyển đổi

- Từng bộ câu `tmproblemset` thành phần riêng; số câu có thể bắt đầu lại giữa
  các phần, không ghi đè nhau.
- Giữ điểm gốc từng câu, thứ tự phương án, đáp án chọn lựa và các ô điền.
- `tmfrac` chứa hai ô được chuyển thành dạng `(ô tử)/(ô mẫu)`; đáp án vẫn là
  hai nhóm riêng, không ép thành một chuỗi hay dùng một đáp án cho hai ô.
- `tmnote`, `tmsolution` và `tmanswer` được tách khỏi nội dung đề. Nội dung
  hướng dẫn giải vào trường lời giải; đáp án chấm vào key. Nếu chưa đọc được
  key, vẫn giữ đáp án nguồn trong lời giải riêng để rà, không lộ ra đề.
- Giữ công thức, vị trí nguồn và toàn bộ source/style để chỉnh tiếp. TikZ
  dùng cơ chế dựng hình hiện có; không tạo dịch vụ vẽ hoặc hệ thống đề mới.
- Một câu có ngoặc LaTeX lỗi không làm mất các câu sau; câu đó được giữ lại,
  đánh dấu cần rà và tách riêng đáp án.
- Thiếu ảnh phải hiện rõ vị trí thiếu và giữ link nguồn nếu đọc được. Không
  tự tải ảnh ngoài bằng máy chủ. Chưa cho phát hành khi còn dấu thiếu ảnh.

Trọng số từng bộ đề, lịch thi, thời lượng và số lượt làm của hệ thống nguồn
**chưa tự áp dụng** sang HNCode. Metadata này được giữ trong nguồn và có
cảnh báo; kiểm tra **Thiết lập/lần giao** trước khi dùng. Ví dụ `fraction.tex`
có 99 câu, tổng điểm gốc là 396, không đồng nghĩa điểm tổng có trọng số của
contest cũ cũng là 396.

## Năm đề đã nhập trên local

Tất cả là bản nháp riêng tư, chưa giao, chưa tạo phiên bản công bố. Admin và
tài khoản QA giáo viên là tác giả có thể xem.

| Đề | Số câu | Câu có key | Tình trạng cần rà |
|---|---:|---:|---|
| [Phân số](http://localhost:8003/quiz/paper/qa_thinkmath_881c38/edit/) | 99 | 96 | 52 câu có cảnh báo chuyển đổi/nguồn; gồm 3 câu chưa có key |
| [Python và TikZ](http://localhost:8003/quiz/paper/qa_thinkmath_bd6812/edit/) | 20 | 20 | Đã dựng và lưu đủ 10 hình, không còn cảnh báo chuyển đổi |
| [Chung kết M1 Hà Nội](http://localhost:8003/quiz/paper/qa_thinkmath_6674fe/edit/) | 20 | 20 | 15 câu cần rà; 13 câu có ảnh ngoài chưa nằm trong ZIP |
| [Trắc nghiệm và ảnh](http://localhost:8003/quiz/paper/qa_thinkmath_0b46f4/edit/) | 4 | 3 | 3 câu cần rà; có phương án dùng ảnh và câu chưa có key |
| [IMC Grade 3](http://localhost:8003/quiz/paper/qa_thinkmath_1923fb/edit/) | 36 | 35 | 11 câu cần rà; ảnh ngoài thiếu, một câu chưa có key |

Các con số “cần rà” là số câu có cảnh báo nguồn, không phải số đáp án đã bị
chứng minh sai. Không đánh giá tính đúng toán học của toàn bộ 179 đáp án bằng
AI trong lần thử này; đọc key nguồn không đồng nghĩa xác minh key đúng.

## Kiểm thử

- Quét toàn bộ ZIP: đọc đủ số câu của **83/83 tệp có câu hỏi**; tổng 2.177.
  Hai tệp rỗng được báo không có câu hỏi, không tạo bài giả.
- Đã nhập thật năm đề qua giao diện từ **nguyên ZIP**, chọn từng file chính;
  tổng **179 câu**. Không cần tự giải nén từng đề để nhập.
- Chrome 1440 px/WebKit 390 px: form thông tin luôn thấy, hướng dẫn nằm trên
  mẫu ở cột trái desktop, các trang đã nhập mở được, không tràn ngang, không
  ghi nhận lỗi JavaScript trong các ca thử. Không gửi yêu cầu AI.
- Kiểm sau khi render hoàn tất: đề phân số có 605 phần tử công thức KaTeX;
  IMC có 54; không ghi nhận `.katex-error` trong các trang mẫu. Số này gồm
  các nút con và không được coi là số công thức độc lập.
- Đề Python: dựng đủ **10 hình TikZ**, đã lưu vào bản nháp; tải lại vẫn còn
  ảnh, không còn mốc `[HÌNH TIKZ ...]` trong nội dung.
- Hai ca chấm bằng đáp án nguồn: phân số điền đúng 7/12 đạt 4/4, sai một ô
  còn 2/4; câu Python gồm sáu ô đạt 5/5, sai một ô còn 4,17/5 theo chế độ
  điểm từng ô. Student preview của đề Python trả 200, có ảnh và ô nhập; vẫn
  chưa công bố hoặc tạo phiên bản giao bài.
- **451/451** kiểm thử hồi quy Quiz đạt; có các ca mới về đọc mẫu ThinkMath,
  không lộ đáp án, lệch số ô/đáp án, nguồn lỗi ngoặc, phân phần, ZIP nhiều đề
  và giới hạn kích thước. Black, Ruff và kiểm khoảng trắng Git đạt.

Hồ sơ JSON, ảnh và log:
`D:/AI-Code/Build_HNCode/.local/qa/quiz-thinkmath-20261126/`.

## Kết luận sử dụng

Đã đọc và hiển thị được cấu trúc của mẫu xuất này. **Chưa thể coi toàn bộ ZIP
là đề sẵn sàng giao**: cần bổ sung ảnh, xử lý câu có nguồn lỗi/thiếu đáp án
và kiểm tra cách quy đổi điểm/lần giao. Đề Python là mẫu thuận tiện để xem
định dạng đầy đủ gồm công thức, nhiều ô trả lời và hình đã dựng.

Các tệp chính sửa: `quiz_thinkmath_import.py`, nhánh nhận diện trong
`quiz_latex_import.py`, kiểm kê/chọn nguồn ở view, template trang nhập và CSS.
Không cần migration. Sau deploy cần collectstatic và khởi động lại web/worker.
