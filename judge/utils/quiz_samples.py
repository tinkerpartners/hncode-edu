"""Samples teachers can read on the page or download: papers, questions, keys."""

from judge.utils.quiz_paper import KINDS, PaperError, normalize_paper
from judge.utils.quiz_paper_examples import word_document
from judge.utils.quiz_paper_import import apply_key, parse_markdown
from judge.utils.quiz_templates import MARKDOWN, PROFILES, template_file

WORD_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# kind: (how to write it, the question without its number)
QUESTIONS = {
    "MC": (
        "Viết các phương án A., B., C., D. rồi ghi một chữ cái ở dòng Đáp án.",
        """Số nào bằng một nửa?
A. 0,25
B. 0,5
C. 2
D. 5
Đáp án: B
Điểm: 1
Lời giải: $\\frac{1}{2} = 0{,}5$.""",
    ),
    "MA": (
        "Thêm dòng Loại: Chọn nhiều. Các chữ cái đúng cách nhau bằng dấu phẩy.",
        """Chọn tất cả các số nguyên tố.
Loại: Chọn nhiều
A. 2
B. 9
C. 11
D. 15
Đáp án: A, C
Điểm: 1""",
    ),
    "TF": (
        "Một mệnh đề, đáp án là Đúng hoặc Sai. Không cần viết phương án.",
        """Số 0 là số tự nhiên.
Loại: Đúng/sai
Đáp án: Đúng
Điểm: 1""",
    ),
    "TG": (
        "Mỗi ý a), b), c), d) một dòng. Đáp án ghi đủ Đ hoặc S cho từng ý.",
        """Cho hàm số $y = x^2 - 4x + 3$.
Loại: Cụm đúng/sai
a) Đồ thị cắt trục tung tại điểm $(0; 3)$.
b) Hàm số nghịch biến trên khoảng $(2; +\\infty)$.
c) Giá trị nhỏ nhất của hàm số bằng $-1$.
d) Đồ thị cắt trục hoành tại hai điểm phân biệt.
Đáp án: a=Đ, b=S, c=Đ, d=Đ
Điểm: 1""",
    ),
    "SA": (
        "Các cách viết được chấp nhận cách nhau bằng dấu gạch chéo.",
        """Thủ đô của Việt Nam là thành phố nào?
Loại: Trả lời ngắn
Đáp án: Hà Nội / Hanoi
Điểm: 1""",
    ),
    "NU": (
        "Đáp án là một số. Dùng dấu phẩy cho phần thập phân.",
        """Tính diện tích hình chữ nhật có hai cạnh 2,5 cm và 4 cm (đơn vị cm²).
Loại: Đáp số
Đáp án: 10
Điểm: 1""",
    ),
    "FB": (
        "Đặt [[1]], [[2]] vào chỗ cần điền. Đáp án các ô cách nhau bằng dấu chấm phẩy.",
        """Lan [[1]] to school by bus every day. Yesterday she [[2]] with her friend.
Loại: Điền khuyết
Đáp án: goes ; walked
Điểm: 1""",
    ),
    "MT": (
        "Cột trái viết A., B., C.; cột phải viết Đích X:, Đích Y:, Đích Z:.",
        """Ghép mỗi nước với thủ đô.
Loại: Ghép cặp
A. Lào
B. Thái Lan
C. Nhật Bản
Đích X: Tokyo
Đích Y: Viêng Chăn
Đích Z: Bangkok
Đáp án: a=y, b=z, c=x
Điểm: 1""",
    ),
    "OR": (
        "Viết các mục theo thứ tự bất kỳ. Đáp án ghi các chữ cái theo thứ tự đúng.",
        """Sắp xếp các số theo thứ tự tăng dần.
Loại: Sắp xếp
A. 0,5
B. 0,05
C. 5
Đáp án: B, A, C
Điểm: 1""",
    ),
    "ES": (
        "Không cần đáp án, giáo viên chấm tay. Hướng dẫn chấm viết ở dòng Lời giải.",
        """Giải thích vì sao tổng của hai số lẻ là một số chẵn.
Loại: Tự luận
Điểm: 2
Lời giải: $(2a+1)+(2b+1) = 2(a+b+1)$ chia hết cho 2.""",
    ),
}

ALL_KINDS = "Tên đề: Mẫu đủ 10 dạng câu\nPhần I. Câu hỏi\n\n" + "\n\n".join(
    f"Câu {n}. {body}" for n, (_, body) in enumerate(QUESTIONS.values(), 1)
)

THREE_PARTS = """Tên đề: Mẫu đề Toán ba phần

Phần I. Câu trắc nghiệm nhiều phương án lựa chọn

Câu 1. Nghiệm của phương trình $2^x = 8$ là
A. $x = 2$
B. $x = 3$
C. $x = 4$
D. $x = 8$
Điểm: 0,25

Câu 2. Đạo hàm của hàm số $y = x^3$ là
A. $y' = 3x^2$
B. $y' = x^2$
C. $y' = 3x$
D. $y' = \\frac{x^4}{4}$
Điểm: 0,25

Câu 3. Cấp số cộng có $u_1 = 2$ và công sai $d = 3$. Giá trị của $u_5$ là
A. 11
B. 12
C. 14
D. 17
Điểm: 0,25

Câu 4. Thể tích của khối lập phương cạnh 3 là
A. 9
B. 18
C. 24
D. 27
Điểm: 0,25

Phần II. Câu trắc nghiệm đúng sai

Câu 1. Cho hàm số $y = x^2 - 4x + 3$.
Loại: Cụm đúng/sai
a) Đồ thị cắt trục tung tại điểm $(0; 3)$.
b) Hàm số nghịch biến trên khoảng $(2; +\\infty)$.
c) Giá trị nhỏ nhất của hàm số bằng $-1$.
d) Đồ thị cắt trục hoành tại hai điểm phân biệt.
Điểm: 1

Câu 2. Gieo một con xúc xắc cân đối một lần.
Loại: Cụm đúng/sai
a) Không gian mẫu có 6 phần tử.
b) Xác suất ra mặt chẵn bằng $\\frac{1}{2}$.
c) Xác suất ra mặt lớn hơn 4 bằng $\\frac{1}{2}$.
d) Xác suất ra mặt 7 chấm bằng 0.
Điểm: 1

Phần III. Câu trắc nghiệm trả lời ngắn

Câu 1. Hình chữ nhật có chu vi 20 cm thì diện tích lớn nhất bằng bao nhiêu cm²?
Loại: Trả lời ngắn
Điểm: 0,5

Câu 2. Tính $\\int_0^2 3x^2\\,dx$.
Loại: Trả lời ngắn
Điểm: 0,5
"""

THREE_PARTS_KEY = """PHẦN I

| Câu | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| Đáp án | B | A | C | D |

PHẦN II

| Câu | 1 | 2 |
| --- | --- | --- |
| Đáp án | a) Đúng b) Sai c) Đúng d) Đúng | a) Đúng b) Đúng c) Sai d) Đúng |

PHẦN III

| Câu | 1 | 2 |
| --- | --- | --- |
| Đáp án | 25 | 8 |
"""

LIST_KEY = """| Câu | Đáp án |
| --- | --- |
| 1 | B |
| 2 | A, C |
"""

WORD_MD = (("docx", "Word"), ("md", "Markdown"))
WITH_LATEX = WORD_MD + (("tex", "LaTeX"), ("zip", "ZIP Overleaf"))


def _sample(group, title, note, source, files=WORD_MD, **more):
    return {
        "group": group,
        "title": title,
        "note": note,
        "source": source,
        "files": files,
        **more,
    }


PAPERS, SINGLE, KEYS, GUIDES = "Mẫu đề", "Mẫu câu", "Mẫu đáp án", "Hướng dẫn"

SAMPLES = {
    "independent": _sample(
        PAPERS,
        "Câu độc lập",
        "Bài tập hằng ngày: các câu nằm chung một phần, mỗi câu sửa riêng được.",
        MARKDOWN["independent"],
        WITH_LATEX,
    ),
    "sections": _sample(
        PAPERS,
        "Đề chia phần",
        "Mỗi phần một dạng câu, có thể đặt điểm và cách tráo riêng.",
        MARKDOWN["sections"],
        WITH_LATEX,
    ),
    "three-parts": _sample(
        PAPERS,
        "Đề ba phần, đáp án rời",
        "Theo cấu trúc đề tốt nghiệp: số câu đếm lại từ 1 ở mỗi phần, "
        "đáp án nằm ở tệp riêng.",
        THREE_PARTS,
        pair="key-parts",
    ),
    "passage": _sample(
        PAPERS,
        "Ngữ liệu và bài nghe",
        "Nhiều câu dùng chung một bài đọc hoặc bài nghe. Tệp nghe gắn sau khi nhập.",
        MARKDOWN["passage"],
        WITH_LATEX,
    ),
    "all-kinds": _sample(
        PAPERS,
        "Đủ 10 dạng câu",
        "Mỗi dạng một câu, tiện chép từng mẫu sang đề của bạn.",
        ALL_KINDS,
    ),
    **{
        "question-"
        + kind.lower(): _sample(SINGLE, KINDS[kind], note, "Câu 1. " + body + "\n")
        for kind, (note, body) in QUESTIONS.items()
    },
    "key-list": _sample(
        KEYS,
        "Bảng số câu và đáp án",
        "Dùng khi số câu không lặp lại trong đề. Câu tự luận bỏ qua.",
        LIST_KEY,
        pair="independent",
    ),
    "key-parts": _sample(
        KEYS,
        "Đáp án theo từng phần",
        "Dùng khi mỗi phần đếm câu lại từ 1. Tên phần phải khớp với đề.",
        THREE_PARTS_KEY,
        pair="three-parts",
    ),
    "guide": _sample(
        GUIDES,
        "Cách viết đầy đủ",
        "Word, Markdown, LaTeX, bài nghe và cách thêm vào đề đang có.",
        "",
        (("guide", "Tải về"),),
    ),
}


def grouped():
    """The menu: [(group, [(slug, title)])]."""
    menu = {}
    for slug, sample in SAMPLES.items():
        menu.setdefault(sample["group"], []).append((slug, sample["title"]))
    return list(menu.items())


def sample_file(slug, kind):
    """(content, file name, type) of a download; the kinds are those it lists."""
    sample = SAMPLES.get(slug)
    if sample is None or kind not in dict(sample["files"]):
        raise PaperError("Mẫu này không có định dạng đã chọn.")
    if slug in PROFILES or kind == "guide":
        return template_file("independent" if kind == "guide" else slug, kind)
    name = "hncode-" + slug
    if kind == "docx":
        return word_document(sample["source"]), name + ".docx", WORD_TYPE
    return sample["source"].encode(), name + ".md", "text/markdown; charset=utf-8"


def sample_paper(slug):
    """The paper a sample makes, with the answers of the key it comes with."""
    data = parse_markdown(SAMPLES[slug]["source"])
    if SAMPLES[slug].get("pair"):
        apply_key(data, SAMPLES[SAMPLES[slug]["pair"]]["source"])
    return normalize_paper(data)[0]
