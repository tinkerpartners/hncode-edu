"""Small, equivalent whole-paper templates for teachers and import regression tests."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_examples import word_document

PROFILES = {
    "independent": "Câu độc lập",
    "sections": "Đề chia phần",
    "passage": "Ngữ liệu và bài nghe",
}

MARKDOWN = {
    "independent": """Tên đề: Mẫu câu độc lập
Phần I. Câu hỏi

Câu 1. Chọn số bằng một nửa.
A. 0,25
B. 0,5
C. 2
Đáp án: B
Điểm: 1
Lời giải: Một nửa bằng 0,5.

Câu 2. Chọn tất cả các số chẵn.
Loại: Chọn nhiều
A. 2
B. 3
C. 4
Đáp án: A, C
Điểm: 1

Câu 3. Giải thích vì sao 2 là số chẵn.
Loại: Tự luận
Điểm: 2
""",
    "sections": """Tên đề: Mẫu đề chia phần
Phần I. Chọn một đáp án

Câu 1. Chọn số bằng một nửa.
A. 0,25
B. 0,5
C. 2
Đáp án: B
Điểm: 1

Phần II. Đúng sai theo cụm

Câu 2. Đánh giá bốn mệnh đề.
Loại: Cụm đúng sai
A. Hai là số chẵn.
B. Ba là số chẵn.
C. Bốn là số chẵn.
D. Năm là số chẵn.
Đáp án: a=Đ, b=S, c=Đ, d=S
Điểm: 1

Phần III. Trả lời ngắn

Câu 3. Viết một nửa dưới dạng số thập phân.
Loại: Trả lời ngắn
Đáp án: 0,5
Điểm: 2
""",
    "passage": """Tên đề: Mẫu ngữ liệu và bài nghe
Phần I. Reading

Ngữ liệu: Lan goes to school by bus. She enjoys reading.
Câu 1. How does Lan go to school?
A. By bike
B. By bus
Đáp án: B
Điểm: 1

Câu 2. What does Lan enjoy?
Loại: Trả lời ngắn
Đáp án: reading
Điểm: 1
Hết ngữ liệu

Phần II. Listening

Ngữ liệu: Listen to the recording and answer the questions. Giáo viên gắn file nghe cho cụm này trước khi giao.
Câu 3. Which day is mentioned?
A. Monday
B. Friday
Đáp án: B
Điểm: 1

Câu 4. Write one sentence about what you heard.
Loại: Tự luận
Điểm: 1
Hết ngữ liệu
""",
}

CHOICE = r"""\question[1] Chọn số bằng một nửa.
\begin{choices}
\choice 0,25
\CorrectChoice 0,5
\choice 2
\end{choices}
"""
LATEX = {
    "independent": r"\section{Câu hỏi}"
    + "\n"
    + CHOICE
    + r"""
\question[1] Chọn tất cả các số chẵn.
\begin{checkboxes}
\CorrectChoice 2
\choice 3
\CorrectChoice 4
\end{checkboxes}
\question[2] Giải thích vì sao 2 là số chẵn.
""",
    "sections": r"\section{Chọn một đáp án}"
    + "\n"
    + CHOICE
    + r"""
\section{Đúng sai theo cụm}
\question[1] Đánh giá bốn mệnh đề.
\choiceTF{\True Hai là số chẵn.}{Ba là số chẵn.}{\True Bốn là số chẵn.}{Năm là số chẵn.}
\section{Trả lời ngắn}
\question[2] Viết một nửa dưới dạng số thập phân.
\shortans{0,5}
""",
    "passage": r"""\section{Reading}
\quizpassage{Lan goes to school by bus. She enjoys reading.}
\question[1] How does Lan go to school?
\begin{choices}
\choice By bike
\CorrectChoice By bus
\end{choices}
\question[1] What does Lan enjoy?
\shortans{reading}
\quizendpassage
\section{Listening}
\quizpassage{Listen to the recording and answer the questions. Giáo viên gắn file nghe cho cụm này trước khi giao.}
\question[1] Which day is mentioned?
\begin{choices}
\choice Monday
\CorrectChoice Friday
\end{choices}
\question[1] Write one sentence about what you heard.
\quizendpassage
""",
}

PREAMBLE = r"""% HNCode: compile with pdfLaTeX. Upload this .tex or the whole ZIP.
\documentclass[12pt]{exam}
\usepackage[utf8]{inputenc}
\usepackage[T5]{fontenc}
\usepackage{amsmath,graphicx}
\newcommand{\shortans}[1]{\par\textbf{Đáp án: }#1\par}
\newcommand{\quizpassage}[1]{\fullwidth{\parbox{\linewidth}{#1}}}
\newcommand{\quizendpassage}{\par\medskip}
\newcommand{\True}{\textbf{Đúng: }}
\newcommand{\choiceTF}[4]{\begin{enumerate}\item #1\item #2\item #3\item #4\end{enumerate}}
\begin{document}
\begin{questions}
"""
END = "\n" + r"\end{questions}" + "\n" + r"\end{document}" + "\n"

GUIDE = r"""# Nhập và bổ sung đề Quiz HNCode

1. Chọn Word (.docx), Markdown (.md), LaTeX (.tex) hoặc ZIP nguồn Overleaf.
2. Tệp đáp án rời là tùy chọn. Đề đã có đáp án thì không cần tải lại đáp án.
3. Bấm Đọc và kiểm tra. Rà số câu, phần, ngữ liệu, đáp án và điểm.
4. Sửa mục được đánh dấu, Xem như học sinh rồi giao vào Lesson/Contest/Luyện tập.

## Chọn mẫu nào?

| Cấu trúc | Dùng cho | Ghi chú |
|---|---|---|
| Câu độc lập | Toán tư duy, bài tập hằng ngày | Mỗi câu một mục; thêm, sửa riêng được |
| Đề chia phần | Đề kiểm tra nhiều dạng, đề tương tự THPT | Thiết lập điểm, tráo câu và phương án theo phần |
| Ngữ liệu và bài nghe | Tiếng Anh, đọc hiểu, nghe hiểu | Một cụm có lời dẫn/file nghe và nhiều câu con |

Cùng một hệ thống; các mẫu không giới hạn theo môn học. Cả đề dùng chung
đồng hồ của lần giao/Contest. Không cần tách thành nhiều đề theo từng phần.

## Word và Markdown
Viết Câu 1., A., B., Đáp án: B và Điểm: 1 ở các dòng riêng.
Dùng Phần I. để chia phần; Ngữ liệu: và Hết ngữ liệu để nhóm câu.
Số câu có thể lặp ở phần khác; đáp án rời khi đó cần mã phần/câu.
Mẫu chia phần chỉ minh họa cấu trúc, không cố định số câu hoặc thang điểm kỳ thi.

Ví dụ đơn giản, có thể dán trực tiếp:

```text
Phần I. Trắc nghiệm
Câu 1. Tính $\frac{1}{2}+\frac{1}{2}$.
A. 0
B. 1
Đáp án: B
Điểm: 1
Giải thích: Hai nửa bằng một.
```

Trong Word nên dùng Equation cho công thức. Công thức và ảnh không nhận diện
được sẽ được đánh dấu cần sửa; không tự suy đoán đáp án. Word cũ .doc cần
lưu lại thành .docx. PDF/ảnh chụp không thay thế tệp nguồn ở luồng này.

| Dạng câu | Dòng Loại | Cách ghi đáp án |
|---|---|---|
| Chọn một | Chọn một | B |
| Chọn nhiều | Chọn nhiều | A, C |
| Đúng/sai đơn | Đúng/sai | Đúng hoặc Sai |
| Cụm đúng/sai | Cụm đúng/sai | a=Đúng, b=Sai, c=Đúng, d=Sai |
| Trả lời ngắn | Trả lời ngắn | Hà Nội / Hanoi (các cách viết được chấp nhận) |
| Đáp số | Đáp số | 0,5 |
| Điền khuyết | Điền khuyết | Hà Nội / Hanoi ; 2026 (theo thứ tự ô) |
| Ghép cặp | Ghép cặp | a=x, b=y; bên phải viết Đích X: ... |
| Sắp xếp | Sắp xếp | B, A, C (thứ tự đúng theo mã phương án) |
| Tự luận | Tự luận | Không bắt buộc đáp án; giáo viên chấm tay |

Điền khuyết đặt [[1]], [[2]] ở vị trí cần điền. Điểm và giải thích đặt
trên dòng riêng. Đề thiếu đáp án không nên giao trước khi rà và bổ sung.

## LaTeX và Overleaf
Mẫu ZIP: main.tex là file chính, questions.tex chứa câu hỏi.
Tải ZIP mẫu từ khung Tải mẫu đề; trên Overleaf chọn New Project > Upload
Project và chọn ZIP. Sửa questions.tex, biên dịch để kiểm tra hình thức,
rồi Download as ZIP (mã nguồn) để nhập về HNCode.
Trên Overleaf chọn main.tex, compiler pdfLaTeX; có thể dùng font và compiler
khác phù hợp project của bạn. Không cần tải PDF đã biên dịch lên.
Xuất ZIP mã nguồn rồi tải nguyên ZIP vào HNCode. Ảnh đặt trong images/,
dùng đường dẫn tương đối trong includegraphics. Hệ thống giữ nguồn để sửa.
question[1] mở câu 1 điểm; CorrectChoice đánh dấu phương án đúng;
checkboxes là chọn nhiều; choiceTF và True là cụm đúng/sai;
shortans là trả lời ngắn; câu không có lựa chọn/đáp án là tự luận.
quizpassage{...} mở ngữ liệu; quizendpassage kết thúc cụm.
Giữ dấu gạch chéo của lệnh: \question[1], \CorrectChoice, \shortans{0,5}.
Dùng $...$ cho công thức trong dòng, \[...\] cho công thức đứng riêng.
Chèn ảnh bằng \includegraphics{images/hinh.png}; không dùng đường dẫn
tuyệt đối trên máy tính. Ảnh nằm cùng ZIP; không chỉ tải main.tex nếu còn
phụ thuộc questions.tex, ảnh hoặc các tệp .sty/.cls riêng.
Không đổi các lệnh này thành ảnh hoặc đặt cả đề vào PDF.
Project nhiều file chính: chọn đúng file khi nhập. Lệnh tùy biến chưa hỗ trợ
sẽ được báo để đối chiếu. Không tự giả định mọi project đều chuyển đổi hết.
ZIP tạo trên macOS có thể chứa __MACOSX, .DS_Store và tệp ._ đi kèm.
Bộ nhập bỏ qua các tệp phụ này, không cần xóa thủ công hoặc đổi mã hóa main.tex.
Ảnh đặt riêng trong $$...$$ được chuyển thành ảnh, không coi là công thức.
Với dạng problem, đáp án viết tự do sau end{problem} được giữ riêng trong
lời giải để giáo viên đối chiếu, không tự suy thành đáp án chấm. Bổ sung đáp
án trong bảng rà hoặc dùng khối solution theo mẫu; câu nhiều ý cần đặt đúng
dạng và đáp án cho từng ô trước khi giao.
Đối chiếu nội dung, đáp án và hình sau khi nhập; xem PDF trong trình soạn
không có nghĩa cấu trúc câu hỏi đã đúng.
Mẫu LaTeX minh họa chọn một, chọn nhiều, cụm đúng/sai, trả lời ngắn và tự
luận. Các dạng khác có thể thêm bằng form/Markdown; không phải mọi macro
LaTeX của các gói bên ngoài đều chuyển được thành câu tương tác.

Trong trình soạn: Soạn nâng cao > Nguồn LaTeX để sửa file, đặt file chính
và xem PDF. Ctrl+Enter biên dịch. Cập nhật câu hỏi để đối chiếu phần đọc
lại từ nguồn với câu đã sửa tay; không coi PDF là dữ liệu chấm tự động.

## Bài nghe
Mẫu có cụm Listening nhưng chưa kèm âm thanh. Sau khi nhập, chọn cụm đó,
gắn MP3/M4A (tối đa 7 MB) và chọn lượt nghe. Đối chiếu đáp án với file thật.
Đặt transcript trong Giải thích / lời giải của câu để công bố theo chính
sách xem lại. Không đặt transcript vào ngữ liệu: học sinh thấy ngữ liệu
ngay khi làm bài. Chưa có trường transcript riêng cho cả cụm.

## Thêm vào đề đang có
Dùng Thêm câu > Từ tệp, đọc và xem trước rồi chọn vị trí chèn.
Mặc định thêm nội dung, giữ nguyên câu cũ. Thay toàn bộ đề cần chọn rõ
và xác nhận; chỉ đổi bản nháp, không đổi bản học sinh đang làm.
Với LaTeX đang có nguồn, bổ sung file không được âm thầm ghi đè nguồn cũ.
Nguồn bổ sung được giữ riêng và tải về được. Hình TikZ được dựng theo
đúng project nguồn. Nếu hai project trùng mã hình, hệ thống yêu cầu nhập
riêng, dựng hình, rồi lấy câu qua Từ đề của tôi để tránh nhầm hình.

## Rà, giao và sửa về sau

Bảng rà có tìm kiếm, lọc theo phần/trạng thái, điểm nhiều câu và nút
Xem & sửa. Dùng Mục trước/Mục tiếp hoặc Lưu và mục tiếp khi rà liên tục.
Đủ cấu trúc không có nghĩa đáp án đã được xác minh về chuyên môn.
Trong trình soạn dùng Thêm câu để soạn câu lẻ, thêm cụm, lấy từ ngân hàng
hoặc đọc tệp khác. Xem như học sinh rồi chuyển sang thẻ Giao bài.
Chọn Lesson, Contest hoặc Luyện tập bằng cơ chế có sẵn; kiểm tra thời
gian, số lượt, cách tráo và chính sách trả kết quả trước khi giao.
Sửa bản nháp không đổi phiên bản đã giao. Khi cần sửa đáp án cho các bài
đã làm, dùng quy trình Sửa đáp án và chấm lại, có xem trước và nhật ký.
"""


def template_file(profile, kind):
    if profile not in PROFILES:
        raise PaperError("Chọn một mẫu đề hợp lệ.")
    prefix = "hncode-" + profile
    if kind == "md":
        return (
            MARKDOWN[profile].encode(),
            prefix + ".md",
            "text/markdown; charset=utf-8",
        )
    if kind == "docx":
        return (
            word_document(MARKDOWN[profile]),
            prefix + ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if kind == "tex":
        return (
            (PREAMBLE + LATEX[profile] + END).encode(),
            prefix + ".tex",
            "text/x-tex; charset=utf-8",
        )
    if kind == "zip":
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as archive:
            archive.writestr("main.tex", PREAMBLE + "\\input{questions}\n" + END)
            archive.writestr("questions.tex", LATEX[profile])
            archive.writestr("README.md", GUIDE)
            archive.writestr(
                "images/README.txt",
                "Đặt ảnh PNG/JPG tại đây và dùng đường dẫn tương đối.\n",
            )
        return result.getvalue(), prefix + "-overleaf.zip", "application/zip"
    if kind == "guide":
        return (
            GUIDE.encode(),
            "HUONG_DAN_NHAP_DE_HNCODE.md",
            "text/markdown; charset=utf-8",
        )
    raise PaperError("Chọn Word, Markdown, LaTeX hoặc ZIP Overleaf.")
