# Nhập đề 2026-CK-M1 và 2026-CK-M2 — 26/11/2026

## Nguyên nhân

Cả hai ZIP có nguồn `main.tex` hợp lệ, ảnh và bản PDF. ZIP do macOS tạo còn có
tệp AppleDouble `__MACOSX/._main.tex`. Bộ nhập cũ thấy đuôi `.tex`, đọc metadata
nhị phân như LaTeX và báo:

```text
__MACOSX/._main.tex cần dùng mã hóa UTF-8.
```

Đây là lỗi của bộ nhập, không cần chuyển mã hoặc sửa file `main.tex` gốc.

## Sửa mã nguồn

1. Bỏ qua `__MACOSX`, `.DS_Store`, tệp `._*` trước khi đọc nội dung. Giữ kiểm tra
   đường dẫn, symlink, mã hóa ZIP, số tệp và dung lượng; không nới giới hạn bảo vệ.
2. Chuyển ảnh đứng riêng trong `$$...$$` hoặc dấu ngoặc toán tương đương thành
   ảnh Markdown/asset. Ảnh lẫn với công thức vẫn đánh dấu cần rà.
3. Đọc thiết lập enumitem cơ bản, giữ nhãn (a), (b),… của câu nhiều ý và danh
   sách lồng; không để chuỗi `label=...` xuất hiện trong đề.
4. Nội dung tự do sau `end{problem}` được giữ riêng trong lời giải bản nháp,
   đánh dấu cần rà; không bỏ mất và không đưa vào thân đề học sinh.
5. Màn hình chọn ZIP hiển thị lỗi thực của bộ đọc nguồn; không che mọi lỗi ZIP
   bằng thông báo chung “sẽ được kiểm tra khi đọc đề”.

Không tự đoán đáp án từ các câu văn hoặc tự chia một câu nhiều ý thành nhiều
câu riêng. Không thay đổi nội dung hai tệp ZIP gốc và không gọi AI mất phí.

## Kết quả nhập thử trên local

| ZIP | Câu | Ảnh | Đáp án gốc giữ riêng | Bản nháp |
|---|---:|---:|---:|---|
| 2026-CK-M1.zip | 20 | 11 | 20 câu | http://localhost:8003/quiz/paper/2026_ck_m1_f7e996/edit/ |
| 2026-CK-M2.zip | 20 | 5 | 20 câu | http://localhost:8003/quiz/paper/2026_ck_m2_2395a0/edit/ |

M1 nhập bằng Chromium desktop, M2 bằng WebKit 390 px. Đọc đúng `main.tex`,
giữ nguồn chính, ảnh tải được; không có lỗi JavaScript trong kịch bản.

**Hai đề chưa sẵn sàng giao/chấm tự động.** Đáp án trong nguồn hiện là văn bản
đặt ngoài khối câu hỏi, nhiều câu có nhiều ý, chưa có khóa đáp án theo định dạng
chấm. Cần chọn đúng dạng (ví dụ điền nhiều ô hoặc tự luận), điền đáp án và điểm
cho từng phần cần chấm, đối chiếu hình/công thức trước khi xác nhận mục đã rà.

Bảng rà:

- http://localhost:8003/quiz/paper/2026_ck_m1_f7e996/import-review/
- http://localhost:8003/quiz/paper/2026_ck_m2_2395a0/import-review/

Các đề giữ riêng tư, chưa có phiên bản phát hành/lần giao. Người nhập là tài
khoản QA giáo viên; tài khoản quản trị có quyền có thể mở để kiểm tra.

## Kiểm thử

- 4 test hồi quy mới: ZIP Finder/nested ZIP; vẫn chặn đường dẫn/symlink xấu
  trong metadata; ảnh trong dấu toán; nhãn enumitem và giữ đáp án riêng.
- 64 test trọng tâm LaTeX/nhập/TikZ/Quiz: PASS.
- **404 test toàn Quiz: PASS**, 128,299 giây, trên DB test riêng; kết quả tại
  `D:\AI-Code\Build_HNCode\.local\qa\quiz-upload-ck\full-regression.log`.
- Ảnh trình duyệt, kết quả nhập và script tại
  `D:\AI-Code\Build_HNCode\.local\qa\quiz-upload-ck`.

Không có migration mới; sửa ở bản 8003. Chưa push/PR trong lượt này.
