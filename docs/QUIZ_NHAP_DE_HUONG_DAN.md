# Nhập và bổ sung đề Quiz HNCode

1. Chọn tệp Word (`.docx`), PDF, Markdown (`.md`), LaTeX (`.tex`) hoặc ZIP Overleaf, hoặc dán nội dung.
2. Thêm tệp đáp án rời nếu đề chưa ghi đáp án.
3. Bấm **Đọc đề**, rồi rà số câu, phần, ngữ liệu, đáp án và điểm.
4. Sửa các câu được đánh dấu, xem trước như học sinh rồi giao bài.

## Chọn mẫu nào?

| Mẫu | Dùng cho |
|---|---|
| Câu độc lập | Bài tập hằng ngày, mỗi câu sửa riêng được |
| Đề chia phần | Đề có nhiều dạng câu, đặt điểm và cách tráo theo phần |
| Đề ba phần, đáp án rời | Đề theo cấu trúc tốt nghiệp, số câu đếm lại từ 1 ở mỗi phần |
| Ngữ liệu và bài nghe | Đọc hiểu, nghe hiểu: nhiều câu dùng chung một bài |

Các mẫu dùng được cho mọi môn. Số câu và điểm trong mẫu chỉ là ví dụ.

## Word và Markdown

Viết `Câu 1.`, `A.`, `Đáp án: B` và `Điểm: 1` ở các dòng riêng:

```text
Phần I. Trắc nghiệm
Câu 1. Tính $\frac{1}{2}+\frac{1}{2}$.
A. 0
B. 1
Đáp án: B
Điểm: 1
Lời giải: Hai nửa bằng một.
```

- `Phần I.` mở một phần mới.
- `Ngữ liệu:` và `Hết ngữ liệu` bao các câu dùng chung một bài.
- Trong Word, dùng Equation cho công thức. Tệp `.doc` cũ cần lưu lại thành `.docx`.
- Công thức hoặc ảnh không đọc được sẽ được đánh dấu để bạn sửa.

| Dạng câu | Dòng Loại | Cách ghi đáp án |
|---|---|---|
| Chọn một đáp án | Không cần | `B` |
| Chọn nhiều đáp án | `Chọn nhiều` | `A, C` |
| Đúng / Sai | `Đúng/sai` | `Đúng` hoặc `Sai` |
| Đúng / Sai theo cụm | `Cụm đúng/sai` | `a=Đ, b=S, c=Đ, d=S` |
| Trả lời ngắn | `Trả lời ngắn` | `Hà Nội / Hanoi`, các cách viết được chấp nhận |
| Đáp số | `Đáp số` | `0,5` |
| Điền khuyết | `Điền khuyết` | `goes ; walked`, theo thứ tự ô `[[1]]`, `[[2]]` |
| Ghép cặp | `Ghép cặp` | `a=x, b=y`, cột phải viết `Đích X:`, `Đích Y:` |
| Sắp xếp | `Sắp xếp` | `B, A, C`, theo thứ tự đúng |
| Tự luận | `Tự luận` | Không cần, giáo viên chấm tay |

## Tệp đáp án rời

- Số câu không lặp lại trong đề: dùng bảng hai cột **Câu** và **Đáp án**.
- Mỗi phần đếm câu lại từ 1: chia đáp án theo `PHẦN I`, `PHẦN II`, `PHẦN III` như trong đề.

Cả hai cách đều có mẫu Word ở mục Tệp mẫu.

## LaTeX và Overleaf

Trong ZIP mẫu, `main.tex` là tệp chính và `questions.tex` chứa câu hỏi.

1. Trên Overleaf, chọn **New Project > Upload Project** rồi chọn ZIP mẫu.
2. Sửa `questions.tex` và biên dịch bằng pdfLaTeX để kiểm tra.
3. Tải mã nguồn về dạng ZIP rồi nhập nguyên ZIP vào HNCode.

| Lệnh | Ý nghĩa |
|---|---|
| `\question[1]` | Mở một câu 1 điểm |
| `\choice`, `\CorrectChoice` | Phương án sai, phương án đúng |
| `checkboxes` | Câu chọn nhiều đáp án |
| `\choiceTF`, `\True` | Cụm đúng/sai, ý đúng |
| `\shortans{0,5}` | Trả lời ngắn |
| `\quizpassage{...}`, `\quizendpassage` | Mở và kết thúc ngữ liệu |

- Câu không có phương án và đáp án được đọc là tự luận.
- Đặt ảnh trong `images/` và chèn bằng `\includegraphics{images/hinh.png}`.
- Project có nhiều tệp chính: chọn đúng tệp khi nhập.
- Lệnh tự tạo chưa đọc được sẽ được báo để bạn đối chiếu. Các dạng câu khác thêm bằng trình soạn hoặc Markdown.

## Bài nghe

Mẫu có cụm Listening nhưng chưa kèm âm thanh. Sau khi nhập, mở cụm đó, gắn tệp MP3 hoặc M4A (tối đa 7 MB) và chọn số lượt nghe.

Đặt lời thoại ở dòng `Lời giải:` của câu. Học sinh thấy phần ngữ liệu ngay khi làm bài, vì vậy không đặt lời thoại ở đó.

## Thêm vào đề đang có

Trong trình soạn, chọn **Thêm câu > Nhập tệp hoặc dán đề**, xem trước rồi chọn vị trí chèn. Câu cũ được giữ nguyên. Thay toàn bộ đề phải chọn riêng và xác nhận.

Sửa bản nháp không làm đổi bài đã giao. Khi cần sửa đáp án của bài học sinh đã làm, dùng **Sửa đáp án và chấm lại**.
