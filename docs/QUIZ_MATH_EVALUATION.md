# Đánh giá nhập và tạo đáp án Quiz Toán

## Kết luận

**Chưa đáp ứng đầy đủ để nhập đề Toán Word/PDF bất kỳ rồi tự giao bài không cần rà.** Các câu công thức, số liệu và lựa chọn được đọc đủ có kết quả tốt trong mẫu. Điểm nghẽn lớn là bảo toàn hình/bảng, câu nhiều ý và đối chiếu ý nghĩa với nguồn. Tăng model hoặc chỉ sửa prompt chưa giải quyết toàn bộ.

Đã gọi API thật, tạo bản nháp riêng tư trên 8003. Không công khai, giao bài hoặc sửa production.

## Mẫu thử và kết quả

| Mẫu | Phạm vi và kết quả | Demo |
|---|---|---|
| Toán 6 Nguyễn Bỉnh Khiêm, Đồng Nai | Toàn PDF scan 2 trang: 18 câu. 10/12 trắc nghiệm có đáp án được kiểm tra chấp nhận; 2 câu thiếu hình. 6 tự luận đã nhận đúng loại ES, giáo viên chấm | [Mở đề](http://localhost:8003/quiz/paper/qa_math6_scan/edit/) |
| Toán 12 Bình Chiểu, TP HCM | Chọn riêng 5 trang mã 1211 trong tệp nhiều mã đề: 22 câu. 17 câu có đáp án được chấp nhận; 5 câu chưa đủ hình/bảng. Trong 17 câu, 16 khớp đáp án công bố, 1 lệch một ý đúng/sai cần xác minh | [Mở đề](http://localhost:8003/quiz/paper/qa_math12_pdf/edit/) |
| Word SACE Calculations, Time and Ratio | Phần 1–2. **Chưa đạt nhập đề**: chỉ nhận 6 câu, chưa giữ được đầy đủ bảng phép tính. 4 câu dự kiến chấm máy chưa tạo được key; 2 câu giải thích là tự luận | [Mở bản thử](http://localhost:8003/quiz/paper/qa_math_word/edit/) |
| Word SACE Geometry Constructions | Toàn tệp: 5 nhiệm vụ dựng hình, nhận dạng tự luận. Không phải 5 câu trắc nghiệm để AI tạo key; cần đánh giá sản phẩm dựng hình | [Mở bản thử](http://localhost:8003/quiz/paper/qa_math_geometry/edit/) |

Nguồn:

- [Trang đề Toán 6](https://thcs.toanmath.com/2025/11/de-giua-hoc-ky-1-toan-6-nam-2025-2026-truong-thcs-nguyen-binh-khiem-dong-nai.html).
- [PDF Toán 12 và đáp án](https://file.giaitoan.edu.vn/file-pdf/de-hoc-ky-1-toan-12-nam-2025-2026-truong-thpt-binh-chieu-tp-hcm.pdf). Đáp án cuối tệp không gửi vào luồng tự giải.
- [Tài liệu Word gốc từ cơ quan SACE](https://www.sace.sa.edu.au/web/essential-mathematics/resources): Topic 1 Calculations, Time and Ratio; Topic 3 Geometry Constructions. Đây là tài liệu Toán thực tế công khai bằng tiếng Anh, không phải đề chương trình Việt Nam.

Đã thử thêm Word SACE ở chế độ chỉ đọc, xuất trang 2 bằng Word có sẵn trên máy. [Bản đối chiếu](http://localhost:8003/quiz/paper/qa_math_word_pdf/edit/) giữ ở màn nguồn: AI bị trùng số câu trong bảng, chưa nhận thành đề hợp lệ. Đây là chẩn đoán, **chưa phải dịch vụ chuyển Word sang PDF trong HNCode**.

Đã chạy các câu dự kiến chấm máy trong các phần đề được chọn, không chỉ ba câu đầu. Kết quả đồng thuận của AI không mặc nhiên chứng minh tuyệt đối đúng. Các bản Word thử không được xem là đã nhập đủ nội dung gốc.

## Ca cần chú ý

### Lệch đáp án công bố

Toán 12 mã 1211, phần II câu 3(b): đề ghi độ dài `AB − AC` bằng căn 42, với `A(1;3;0), B(2;0;0), C(1;−4;5)`.

Tính độc lập: `AB=(1;−3;0)`, `AC=(0;−7;5)`, nên `AB−AC=(1;4;−5)`. Bình phương độ dài là `1+16+25=42`. Hệ thống kết luận **Đúng**, bảng đáp án công bố đánh **Sai**. Đã xem ảnh cả đề và đáp án. Cần giáo viên xác minh khả năng bảng đáp án bị nhầm; không sửa key theo bảng một cách máy móc.

### Chuyển đổi làm đổi ý câu hỏi

Toán 6 câu 18(a) yêu cầu tìm các độ dài có thể cắt được. Bản chuyển đổi thêm ý “nhỏ nhất”, làm đổi bài toán. Đây là lỗi bảo toàn nguồn, không chỉ thiếu đáp án. Đã phục hồi câu chữ trong demo và giữ cảnh báo. Hai model đồng thuận khi giải vẫn có thể cùng giải một đề đã bị chuyển sai.

## Tiếng Anh đã chạy tiếp đến đâu

Các đề trước còn câu trống do: chưa chạy hết các câu; hướng dẫn chung bị đặt sai vị trí; hoặc thật sự thiếu căn cứ/mơ hồ. Sau chạy tiếp và sửa ngữ cảnh:

| Đề | Kết quả hiện có |
|---|---|
| [Word đọc hiểu](http://localhost:8003/quiz/paper/qa_ai_word_read/edit/) | 4/5 được chấp nhận; đoạn email thiếu căn cứ kiểm tra độc lập ngày/vật cần mang, giữ key gốc |
| [HPU2 trang 1](http://localhost:8003/quiz/paper/qa_ai_pdf_hpu2/edit/) | 10/10 có đáp án, đối chiếu với đáp án công bố khớp |
| [B2 Grammar](http://localhost:8003/quiz/paper/qa_ai_pdf_b2/edit/) | 19/20 được chấp nhận; câu 17 còn tranh luận giữa hai cách dùng thì |

Tổng 33/35 trên **những phần đề này**, không phải đã chạy mọi câu của các PDF tiếng Anh dài hoặc xác lập tỷ lệ chính xác chung. Không bỏ kiểm tra an toàn để tăng số câu được tự động chấp nhận.

## Những sửa đổi đã triển khai

- Prompt gắn nguyên văn yêu cầu chung vào từng câu phát âm/trọng âm/đúng sai, tránh câu chỉ có phương án mà thiếu yêu cầu. Tăng version prompt phía server.
- Parser giữ a), b) trong tự luận/câu trả lời mở, không biến thành phương án MC.
- Nhận đúng phần tự luận; loại khai báo rõ được ưu tiên. Phần “Trắc nghiệm trả lời ngắn - tự luận” không bị ép thành ES.
- Đọc điểm có đơn vị: `1,5 điểm`, `1,5`, `1.5 points`.
- Sửa tên đề dài làm tràn ngang màn điện thoại.
- Cập nhật lại bản nháp QA; giữ key đã kiểm tra khi nội dung và dạng câu còn tương ứng.

## Cần nâng cấp tiếp, theo thứ tự

1. **Bảo toàn tài liệu trước khi giải:** Word có shape/EMF/MathType/bảng cần render trong dịch vụ cách ly và đối chiếu. Xuất Word thành PDF có ích nhưng chưa đủ: chia câu trong bảng vẫn có thể sai.
2. **Ánh xạ nguồn vào từng câu:** lưu trang/vùng nguồn, cắt hình/bảng riêng đúng vị trí. Không chèn cả trang có thể chứa đáp án vào câu học sinh.
3. **Kiểm tra trung thành với nguồn độc lập:** so số câu, ý con, phủ định, tất cả/nhỏ nhất/lớn nhất, đơn vị, điều kiện và công thức. Có lệch thì sửa hoặc giữ riêng trước khi tạo key.
4. **Phân loại trạng thái rõ:** chưa chạy AI; thiếu hình/bảng; chưa đọc đủ đề; mơ hồ; lệch đáp án nguồn; tự luận giáo viên chấm. Không gom tất cả thành “chưa có đáp án”. Xem lại toàn đề một lần, chỉ đưa ca còn vấn đề thực chất vào danh sách xử lý.
5. Sau đó mới đo trên tập lớn có chuẩn đáp án độc lập và cân nhắc chạy hàng loạt. Tăng model không phục hồi chắc chắn dữ liệu đã mất nếu không gửi lại nguồn.

## Kiểm thử và bằng chứng

- Bộ tổng Quiz: 469 kiểm thử đạt trước sửa đọc đơn vị điểm cuối cùng; sau sửa đó chạy lại Paper/AI/Intake: 71 kiểm thử đạt.
- Regression test cho ý con tự luận, ưu tiên loại khai báo, phần trả lời ngắn và điểm kèm đơn vị.
- Kiểm tra lại Chrome desktop và WebKit 390px: các đề giữ đúng số câu/loại; tên dài không còn gây tràn ngang, không có lỗi JavaScript hoặc gọi AI tự động khi mở trang.
- Bằng chứng: `D:/AI-Code/Build_HNCode/.local/qa/quiz-ai-math/`, gồm `math-final.json`, `final-evaluation.json`, `english-final.json`, `english-fixed.json`, `math-reparsed.json`, bản chuyển đổi, ảnh gốc/đáp án, log và ảnh giao diện.
- Các demo đều riêng tư, chưa có phiên bản đã giao. Chỉ cập nhật local 8003; chưa push Git/PR hoặc deploy VPS.
