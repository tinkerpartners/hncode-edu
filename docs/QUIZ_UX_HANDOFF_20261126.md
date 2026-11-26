# Định hướng Quiz từ bản bàn giao ac95eae

Ngày 26/11/2026. Nền mã: ai2-quiz-study, nhánh codex/mrtee-hncode-quiz-ux. Không lấy bản Quiz cũ làm nền mới và không xóa worktree/dữ liệu cũ.

## Tổ chức chức năng

1. Kho đề là nơi bắt đầu: tìm, lọc vòng đời, nhập/soạn/sao chép, giao và theo dõi.
2. Soạn đề dùng trình soạn hai khung đã có; Câu/Phần/Cả đề/LaTeX là các cách sửa cùng dữ liệu. Duyệt là bước kiểm nội dung và đáp án trước khi giao.
3. Giao bài dùng Lesson/Contest/Luyện tập hiện có. Phiên bản, review theo lần giao, gia hạn riêng, điểm quy đổi và chấm lại tiếp tục dùng engine hiện tại.
4. Học sinh làm theo một đồng hồ, tự lưu, tiếp tục khi tải lại; kết quả theo thời điểm công bố.
5. Giáo viên theo dõi và chấm tại nguồn; thống kê câu, chấm lại và nhật ký hỗ trợ xử lý đáp án sai.

Không xây thêm hệ thống điểm, bài nộp hoặc ngân hàng song song.

## Các sửa đổi lần này

- Kho đề có các tab vòng đời kèm số lượng: Tất cả, Bản nháp, Sẵn sàng, Đã giao, Lưu trữ. Số đếm theo cùng quyền, tìm kiếm, lĩnh vực và loại đề; không lọt thông tin đề ngoài quyền.
- Tìm kiếm giữ trạng thái, sắp xếp mới nhất/cũ nhất/tên A–Z và phân trang giữ các tham số. Server chỉ chấp nhận danh sách trường sắp xếp cố định.
- Hiện mã đề dưới tên để dễ tìm và phân biệt các bản gần giống nhau; có tổng số kết quả và khoảng dòng đang hiển thị.
- Đề lưu trữ ghi đúng Lưu trữ thay vì Đã giao/Sẵn sàng. Thao tác chính quay về sửa thay vì dẫn giao bài.
- Có lượt đang làm nhưng chưa nộp vẫn phải ẩn Xóa. Tách việc đã có lượt làm khỏi đã có lượt nộp để hiển thị tác vụ đúng ngữ cảnh.
- Menu từng dòng mở trong dòng, không bị cắt bởi vùng cuộn cuối bảng. Các nút lọc hỗ trợ mobile và cả ba theme.
- Trang nhập có ba bước rõ ràng: chọn tệp/nội dung → rà câu/đáp án → hoàn thiện/giao. Các bộ đọc Word/Markdown/LaTeX sẵn có được giữ.

## Bản preview

Docker Desktop đã mở và 8003 khởi động lại. Web và worker preview được cấu hình dùng trực tiếp worktree ai2-quiz-study. Container trước giữ lại để rollback; không xóa container hay volume.

Cấu hình preview riêng tại `.local/qa/quiz8003-settings.py`, gồm static source mới và fallback asset chung đã biên dịch. STATIC_ROOT riêng `/tmp/hncode-quiz8003-collected` được collectstatic để phục vụ cả catalog dịch JS. Không ghi đè static hoặc cài đặt của bản 8001. Khi tạo lại container cần collectstatic trước dùng.

Bản preview tiếp tục dùng DB local chung đã có. Không chạy migration của thư viện đề lên DB chung trong lần này. migrate --plan còn bốn node ExamGroup/seed/merge từ main; cần đối soát khi chuẩn bị tích hợp chính thức. Các migration Quiz hiện có đã cho phép kiểm thử những chức năng đang chạy, nhưng đây không phải xác nhận deployment production sẵn sàng.

## Kiểm thử

- 376 test Quiz chạy trên source study: **qua** (gồm 4 hồi quy mới cho catalog, các luồng lifecycle, nhập, soạn, điểm, nền, quyền, gia hạn/chấm lại và câu hỏi).
- Log: `D:/AI-Code/Build_HNCode/.local/qa/quiz-ux-20261126-regression.log`.
- Hook định dạng Python/template và lint: qua.
- Trình duyệt: học sinh làm đủ 10 dạng câu trên 8003, nhảy câu bằng bảng số mới; giáo viên chấm tự luận và nhận xét; kết quả hoàn tất 10/10. Dữ liệu giữ lại ở đề `qa_v02_types10`. JSON kết quả: `.local/qa/quiz-v02/ux26-all-types-results.json`.
- Ma trận 36 lượt trang: 6 trang × light/dark/pink × Chromium desktop/WebKit 390px đều qua; không tràn ngang, không lỗi JavaScript. Kiểm tra menu dòng hiển thị được trên cả hai kích thước.
- Script và ảnh browser: `.local/qa/quiz-ux26-browser.cjs`, `.local/qa/ux26-*.png`.
- Báo cáo trước phát hành ngày 25/11 mô tả các vấn đề trước các commit 7667963, 89f46a2, ac95eae; phải đọc cùng lịch sử code. Không khẳng định mọi lỗi cũ còn tồn tại hoặc đã hết chỉ dựa trên văn bản đó.

## Giới hạn

Đây là vòng cải tiến quản lý và kiểm chứng nền, không phải tuyên bố thiết kế lại xong mọi màn Quiz. Những bước cần tiếp tục nghiệm thu: project thực tế của giáo viên, nghe trên iPhone thật, tải nhiều thí sinh, worker restart giữa tác vụ TeX và AI thật. Chưa gọi OpenRouter, chưa tiêu credit AI trong yêu cầu này. Các kiểm thử tự động sử dụng mock cho provider/tác vụ nặng khi cần.

Mục tiếp theo theo mức ưu tiên: kiểm chứng bộ đề thật từ nhập đến chấm; chỉnh bố cục nơi giao và trang kết quả theo góp ý; xác định phạm vi song ngữ; sau đó mới tách PR và đối soát migration với main.
