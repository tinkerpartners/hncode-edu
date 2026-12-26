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
