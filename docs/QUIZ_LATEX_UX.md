# Quiz: nhập một đề, sửa nguồn và rà soát gọn

## Mục tiêu và phạm vi

Mỗi lần nhập xử lý **một đề**. ZIP có nhiều đề thì chọn đúng một tệp `.tex` chính; các tệp phụ thuộc, style và ảnh thuộc project vẫn được dùng. Không tạo hàng loạt đề từ ZIP.

Luồng sử dụng: **Nhập đề → Xem/sửa toàn đề → Xem như học sinh → Giao bài**. AI chỉ chạy khi giáo viên bấm nút AI; việc đọc nguồn, cập nhật câu và dựng TikZ không gọi AI.

Bản chạy thử: [Kho đề Quiz](http://localhost:8003/quiz/papers/). Các đề QA bên dưới là bản nháp riêng tư, chưa giao cho học sinh. Bản localhost:8001 giữ cấu hình hiện có.

## Những thay đổi đã triển khai

### 1. TikZ

- Dùng lại kết quả dựng thành công của cùng đề và cùng bộ yêu cầu; không tạo thêm bản ghi ảnh khi đọc lại đúng kết quả còn tồn tại.
- Khóa cache bao gồm toàn bộ ngữ cảnh biên dịch: nguồn, vị trí hình, mã hình, tên hình, style/ảnh đưa vào và dịch vụ dựng. Không dùng riêng mã TikZ để suy đoán hình giống nhau.
- Cache tối đa 30 ngày; cache bị thu hồi hoặc ảnh đã xoá thì dựng lại. Lỗi biên dịch không được cache như kết quả thành công.
- Ngăn yêu cầu dựng trùng khi đang xử lý; không gắn kết quả cũ vào đề nếu người dùng đã đổi nguồn/mã hình trong lúc chờ.
- Thay package, macro, ảnh hoặc ngữ cảnh TeX có thể ảnh hưởng nhiều hình: hệ thống chủ động đưa hình liên quan về trạng thái chờ dựng lại. Chỉnh văn bản thuần trong ngữ cảnh an toàn có thể giữ hình cũ. Chính sách này ưu tiên đúng hình.
- Dựng TeX tiếp tục sử dụng dịch vụ cách ly có sẵn, không chạy lệnh do tệp ZIP cung cấp trên máy host.

### 2. Ô trả lời

- Dạng `([[1]])/([[2]])` hiển thị thành hai ô tử số/mẫu số với gạch phân số, thay vì hai ô nối bằng dấu `/`.
- Khung giáo viên dùng các ô xem trước; giao diện học sinh dùng ô nhập thật, có nhãn “Tử số, ô 1”, “Mẫu số, ô 2”.
- Giữ vị trí trong câu, đơn vị, chỉ số ô và thứ tự chấm. Khi lưu rồi mở lại, đáp án vẫn vào đúng ô.
- Các ô thông thường giữ cách nhập hiện có. Nếu marker thiếu hoặc trùng, dùng cơ chế ô trả lời dự phòng hiện có; không tự đoán thứ tự đáp án.
- Đây là cải tiến hiển thị, không thay thuật toán chấm, quy tắc điểm thành phần hay tự suy ra phân số tương đương.

### 3. Sửa nguồn, cập nhật phần thay đổi

Đối chiếu ba bản: **nguồn đã đọc lần trước**, **nguồn mới**, **đề đã sửa trong giao diện**.

- Câu giữ nguyên nội dung không bị thay bằng bản nhập mới mất chỉnh sửa tay.
- Cập nhật theo trường: ví dụ đổi nội dung từ nguồn nhưng giữ điểm và tag đã chỉnh trong giao diện.
- Kind, phương án, đáp án và đích nối được xử lý cùng một nhóm để tránh tạo cấu trúc đáp án không khớp.
- Khi cùng một trường bị sửa ở cả hai nơi và nội dung khác nhau, hiện xung đột. Mặc định giữ phần sửa tay; giáo viên có thể chọn nhận nguồn mới. Các trường khác không xung đột vẫn được cập nhật.
- Giữ câu bổ sung thủ công, kể cả trong phần riêng; xử lý mã trùng nội bộ mà không bỏ câu.
- Giữ việc xoá câu trong trình soạn. Nếu nguồn cũng sửa câu đã xoá, yêu cầu xem thay đổi trước khi nhận lại.
- Thêm/bỏ câu từ nguồn được báo rõ. Bỏ câu hoặc cảnh báo chuyển đổi tăng lên thì không tự áp dụng im lặng.
- Có thể hoàn tác một lần cập nhật được xác nhận thủ công. Tải lại trang khi chưa đồng bộ xong vẫn giữ bản nguồn cũ để tiếp tục đối chiếu khi mở Nguồn LaTeX.
- Thay đổi nội dung làm mất xác nhận rà soát toàn đề trước đó; việc lưu/giao vẫn qua kiểm tra hiện có.

Dữ liệu đề vẫn lưu trong JSON nháp hiện có; không tạo hệ thống câu hỏi, tiến độ hay điểm mới. “Chỉ cập nhật câu thay đổi” là giữ nội dung và chỉnh sửa của các câu không đổi, không phải tách thành các bản ghi DB độc lập.

### 4. Giao diện

- Nút **Gọn** ở khung xem trước: câu đang chọn hiển thị đầy đủ, các câu còn lại hiển thị dòng tóm tắt, dạng câu, điểm và thao tác. Bấm câu hoặc Sửa để mở; bỏ chọn Gọn để xem toàn văn.
- Ghi nhớ lựa chọn Gọn trên trình duyệt. Công thức trong dòng tóm tắt vẫn được render.
- Kho đề giảm chiều cao dòng, đưa số câu và điểm cùng dòng trên desktop; tên dài có dấu `…` và tooltip. Giữ cỡ chữ dễ đọc, lọc/tìm kiếm và menu thao tác có sẵn.
- Dùng biến màu của hệ thống, hỗ trợ light/dark/pink và bố cục điện thoại.

### 5. ZIP có thư mục bao ngoài

Khi biên dịch project, dùng thư mục chứa tệp chính làm gốc tương đối của bộ tệp gửi sang dịch vụ. Vì vậy `exam/main.tex` có thể dùng `local.sty` trong cùng thư mục. Không nhân đôi nội dung ảnh để giải quyết đường dẫn. Vị trí lỗi và liên kết về nguồn được ánh xạ lại đường dẫn gốc trong trình soạn. Trùng tên tệp khác nội dung được báo lỗi, không ghi đè.

## Đề demo để kiểm tra

| Đề | Mục đích | Liên kết |
|---|---|---|
| QA · Ô trả lời phân số | Hai câu từ fraction.tex, kiểm tra khung giáo viên/học sinh | [Mở đề](http://localhost:8003/quiz/paper/qa_latex_ux_fraction/edit/) |
| QA · Cập nhật câu thay đổi | 100 câu; câu đầu 9 điểm và tag sửa tay, có câu thêm thủ công; thử sửa nguồn | [Mở đề](http://localhost:8003/quiz/paper/qa_latex_ux_source/edit/) |
| QA · TikZ dùng lại hình | 20 câu từ đề Python, 10 hình TikZ | [Mở đề](http://localhost:8003/quiz/paper/qa_latex_ux_tikz/edit/) |

Thử cập nhật: mở **Soạn nâng cao → Nguồn LaTeX**, sửa câu đầu rồi đợi đồng bộ/lưu. Nếu có xung đột hoặc bỏ câu, bấm **Xem thay đổi câu hỏi**. Đừng mở đồng thời nhiều cửa sổ sửa cùng đề; kiểm tra phiên bản nháp vẫn ngăn ghi đè thay đổi từ cửa sổ khác.

## Kiểm thử và bằng chứng

- Bộ tổng Quiz + Lesson Quiz: **458 kiểm thử backend đạt**. Bao gồm kiểm tra nhập Markdown/Word/LaTeX, quyền truy cập, giao/nộp/chấm, và luồng mới nhập tử số/mẫu số → lưu → mở lại → chấm đúng thứ tự.
- Sau bổ sung xử lý thư mục project: **25 kiểm thử Project/TikZ đạt**, gồm ca mới kiểm tra style và ánh xạ vị trí nguồn.
- JavaScript: **18 kiểm thử đạt** về hợp nhất nguồn, giữ sửa tay, thêm/bỏ/sắp xếp câu, bảo toàn cấu trúc đáp án, giữ câu đã xoá và ngữ cảnh dựng hình.
- Chrome desktop 1440px; light/dark/pink; WebKit 390px. Không lỗi JavaScript hoặc tràn ngang trong các trang đã kiểm tra. WebKit là kiểm tra mô phỏng, chưa thay thế thử trên iPhone thật.
- Demo 100 câu: đổi đúng 1 câu, 99 câu còn lại bằng dữ liệu cũ; giữ điểm/tag và câu thêm tay.
- Demo 10 TikZ: không lỗi; lượt đầu khoảng 2,97 giây, lượt lặp khoảng 0,73 giây, dùng lại đủ 10 hình. Thời gian phụ thuộc máy và hàng đợi.
- Dựng thực tế một câu LaTeX trong ZIP có thư mục bao ngoài: 1 trang PDF, không lỗi, tìm đúng `thinkmath-contest.sty`.
- Không gọi AI trong lượt kiểm thử giao diện, không tốn API.

Nhật ký, ảnh và báo cáo máy đọc được: `D:/AI-Code/Build_HNCode/.local/qa/quiz-latex-ux/` (`full-tests.log`, `final-project-tests.log`, `browser-results.json`, các ảnh PNG). Các tệp runtime/session không đưa vào Git.

## Giới hạn và bàn giao

- Không tự bổ sung dữ liệu gốc còn thiếu: ảnh ngoài ZIP, đáp án bị thiếu hoặc đề chưa rõ vẫn cần bổ sung dữ liệu.
- Không tự chạy AI khi nhập, không tự giao đề và không sửa đề đã giao thành phiên bản mới.
- Không cần migration DB. Khi triển khai, cập nhật code, collectstatic và khởi động lại cả web lẫn worker Quiz. Cache là tối ưu có thể mất; mất cache chỉ làm dựng lại.
- Mốc code trước thay đổi: `a2272e8` trên nhánh `codex/mrtee-hncode-quiz-v2-20261126`; có thể dùng Git để so sánh hoặc phục hồi code. Dữ liệu demo độc lập với dữ liệu gốc.
- Chỉ triển khai local, chưa push hoặc tạo PR cho đợt này.
