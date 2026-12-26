import io
from zipfile import ZipFile

from django.test import SimpleTestCase

from judge.utils.quiz_paper import PaperError, normalize_question, score
from judge.utils.quiz_paper_import import apply_key, parse_markdown, read_source


def one(source):
    data = parse_markdown(source)
    return [q for s in data["sections"] for g in s["groups"] for q in g["questions"]]


def docx(body, numbering=""):
    ns = (
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
    )
    out = io.BytesIO()
    with ZipFile(out, "w") as archive:
        archive.writestr(
            "word/document.xml",
            f"<w:document {ns}><w:body>{body}</w:body></w:document>",
        )
        if numbering:
            archive.writestr(
                "word/numbering.xml", f"<w:numbering {ns}>{numbering}</w:numbering>"
            )
    return out.getvalue()


def p(*runs, props=""):
    return "<w:p>" + props + "".join(runs) + "</w:p>"


def r(text, props=""):
    return f"<w:r><w:rPr>{props}</w:rPr><w:t xml:space='preserve'>{text}</w:t></w:r>"


UNDERLINE = '<w:u w:val="single"/>'


class TeacherExamImportTest(SimpleTestCase):
    """Ways Vietnamese teachers already write exams must survive the import."""

    def test_score_next_to_number_keeps_the_question(self):
        for head in ("Câu 1 (0,25 điểm).", "Câu 1. (0,25 điểm)", "Câu 1 (0,25 đ)"):
            (q,) = one(f"{head} Số nào?\nA. 1\nB. 2\nĐáp án: B")
            self.assertEqual((q["body"], q["points"]), ("Số nào?", "0.25"))
            self.assertEqual(q["key"], ["b"])

    def test_level_note_becomes_a_tag(self):
        (q,) = one("Câu 1 [NB]: Số nào?\nA.1\nB.2\nĐáp án: B")
        self.assertEqual((q["body"], q["tags"]), ("Số nào?", "NB"))
        self.assertEqual([o["text"] for o in q["options"]], ["1", "2"])

    def test_options_on_one_or_two_lines(self):
        for layout in ("A. 1   B. 2   C. 3   D. 4", "A. 1   B. 2\nC. 3   D. 4"):
            (q,) = one(f"Câu 1. Số?\n{layout}\nĐáp án: D")
            self.assertEqual([o["text"] for o in q["options"]], ["1", "2", "3", "4"])
        (q,) = one("Câu 1. Điểm $A. B. C$ nào?\nA. $x B. y$\nB. 2\nĐáp án: A")
        self.assertEqual(len(q["options"]), 2)

    def test_end_line_and_answer_table(self):
        data = parse_markdown(
            "SỞ GIÁO DỤC\nCâu 1. Một?\nA. 1\nB. 2\nCâu 2. Hai?\nA. 1\nB. 2\n"
            "----- HẾT -----\nBẢNG ĐÁP ÁN\n| Câu | 1 | 2 |\n|---|---|---|\n| Đáp án | B | A |\nGhi chú"
        )
        qs = [q for g in data["sections"][0]["groups"] for q in g["questions"]]
        self.assertEqual([q["key"] for q in qs], [["b"], ["a"]])
        self.assertEqual(qs[1]["options"][-1]["text"], "2")
        self.assertIn("SỞ GIÁO DỤC", data["_warnings"][0])
        self.assertIn("Ghi chú", data["_warnings"][0])

    def exam_with_key(self, *key):
        data = parse_markdown(
            "PHẦN I. Trắc nghiệm\nCâu 1. ?\nA. 1\nB. 2\nCâu 2. ?\nA. 1\nB. 2\n"
            "PHẦN II. Câu trắc nghiệm đúng sai\n"
            "Câu 1. Xét\na) A\nb) B\nc) C\nd) D\nCâu 2. Xét\na) A\nb) B\nc) C\nd) D\n"
            "PHẦN III. Câu trắc nghiệm trả lời ngắn\nCâu 1. Số?\nCâu 2. Số?\n"
            "HẾT\nĐÁP ÁN\n" + "\n".join(key)
        )
        keys = [
            [q.get("key") for g in s["groups"] for q in g["questions"]]
            for s in data["sections"]
        ]
        for i, group in enumerate(keys[1]):
            if group:
                keys[1][i] = "".join("Đ" if x else "S" for x in group.values())
        return keys, " ".join(data.get("_warnings", []))

    def test_key_of_every_part_of_the_graduation_exam(self):
        first = ["PHẦN I", "1.A 2.B"]
        second = (
            ["Câu 1: a) Đ b) Đ c) S d) Đ", "Câu 2: a) S b) Đ c) S d) S"],
            ["1. ĐĐSĐ", "2. SĐSS"],
            ["Câu 1. a-Đ, b-Đ, c-S, d-Đ; Câu 2. Sai, Đúng, Sai, Sai"],
            ["| Câu | 1 | 2 |", "|---|---|---|", "| Đáp án | ĐĐSĐ | SĐSS |"],
            [
                "| Câu | Câu 1 | Câu 2 |",
                "| a) | Đ | S |",
                "| b) | Đ | Đ |",
                "| c) | S | S |",
                "| d) | Đ | S |",
            ],
            [
                "| Câu | a | b | c | d |",
                "| 1 | Đ | Đ | S | Đ |",
                "| 2 | S | Đ | S | S |",
            ],
        )
        third = (
            ["Câu 1: -3", "Câu 2: 0,3"],
            ["1. -3", "2. 0,3"],
            ["Câu 1: -3; Câu 2: 0,3"],
            ["| Câu | 1 | 2 |", "| Đáp án | -3 | 0,3 |"],
            ["| Câu | Đáp án |", "|---|---|", "| 1 | -3 |", "| 2 | 0,3 |"],
        )
        for tf in second:
            for short in third:
                with self.subTest(tf=tf, short=short):
                    keys, _ = self.exam_with_key(
                        *first, "PHẦN II", *tf, "PHẦN III", *short
                    )
                    self.assertEqual(
                        keys,
                        [[["a"], ["b"]], ["ĐĐSĐ", "SĐSS"], [[["-3"]], [["0,3"]]]],
                    )

    def test_whole_numbers_in_a_table_are_answers(self):
        keys, _ = self.exam_with_key(
            "PHẦN III", "| Câu | 1 | 2 |", "| Đáp án | 3 | 5 |"
        )
        self.assertEqual(keys[2], [[["3"]], [["5"]]])

    def test_unsure_answers_are_reported_instead_of_guessed(self):
        for line in ("1. -3 2. 0,3", "Câu 1 - 3", "1.5"):
            keys, warnings = self.exam_with_key("PHẦN III", line)
            self.assertEqual(keys[2], [None, None], line)
            self.assertIn(line, warnings)
        for line in ("Câu 1: ĐĐS", "Câu 1: b) Đ a) Đ c) S d) S"):
            keys, warnings = self.exam_with_key("PHẦN II", line)
            self.assertEqual(keys[1], [None, None], line)
            self.assertIn(line, warnings)

    def test_conflicting_key_asks_for_review(self):
        (q,) = one("Câu 1. Một?\n*A. 1\nB. 2\nHẾT\n1.B")
        self.assertTrue(q["import_issues"])

    def test_ambiguous_number_is_reported(self):
        data = parse_markdown(
            "Phần I. Một\nCâu 1. ?\nA. 1\nB. 2\nPhần II. Hai\nCâu 1. ?\nA. 1\nB. 2\nHẾT\n1.A"
        )
        self.assertIn("1A", data["_warnings"][0])

    def test_solution_block_and_choice(self):
        (q,) = one("Câu 1. Số?\nA. 1\nB. 2\nLời giải\nVì vậy.\nChọn B")
        self.assertEqual(q["key"], ["b"])
        self.assertEqual(q["explanation"].strip(), "Vì vậy.")
        self.assertEqual(q["options"][1]["text"], "2")

    def test_true_false_group(self):
        for answer in ("ĐSĐS", "Đ, S, Đ, S", "a) Đúng b) Sai c) Đúng d) Sai"):
            (q,) = one(f"Câu 1. Xét\na) A\nb) B\nc) C\nd) D\nĐáp án: {answer}")
            self.assertEqual(q["kind"], "TG")
            self.assertEqual(list(q["key"].values()), [True, False, True, False])

    def test_lowercase_choices_with_letter_key_stay_multiple_choice(self):
        (q,) = one("Câu 1. Xét\na) A\nb) B\nc) C\nd) D\nĐáp án: c")
        self.assertEqual((q["kind"], q["key"]), ("MC", ["c"]))

    def test_unlabelled_passage_covers_its_range(self):
        data = parse_markdown(
            "Read the following passage and answer questions 1 to 2.\nText.\n"
            "Câu 1. ?\nA. 1\nB. 2\nCâu 2. ?\nA. 1\nB. 2\nCâu 3. ?\nA. 1\nB. 2"
        )
        groups = data["sections"][0]["groups"]
        self.assertEqual([len(g["questions"]) for g in groups], [2, 1])
        self.assertIn("Text.", groups[0]["prompt"])

    def test_decimal_mark_does_not_change_a_short_answer(self):
        (q,) = one("Câu 1. Số?\nĐáp án: 2,5")
        item = normalize_question(q)
        for given in ("2.5", "2,5", " 2,5 "):
            self.assertEqual(score(item, given), 1)
        self.assertEqual(score(item, "25"), 0)

    def test_word_underline_superscript_and_numbering(self):
        num = (
            '<w:pPr><w:numPr><w:ilvl w:val="{}"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        )
        numbering = (
            '<w:abstractNum w:abstractNumId="0">'
            '<w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="Câu %1."/></w:lvl>'
            '<w:lvl w:ilvl="1"><w:numFmt w:val="upperLetter"/><w:lvlText w:val="%2."/></w:lvl>'
            '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        )
        body = (
            p(
                r("Tính x"),
                r("2", '<w:vertAlign w:val="superscript"/>'),
                props=num.format(0),
            )
            + p(r("một"), props=num.format(1))
            + p(r("hai"), props=num.format(1))
            + p(r("Tìm số"), props=num.format(0))
            + p(r("A", UNDERLINE), r(". 3   "), r("B. 4"))
        )
        source, warnings = read_source("de.docx", docx(body, numbering), None)
        self.assertEqual(warnings, [])
        first, second = one(source)
        self.assertEqual(first["body"], "Tính x$^{2}$")
        self.assertEqual([o["text"] for o in first["options"]], ["một", "hai"])
        self.assertEqual(second["key"], ["a"])
        self.assertNotIn("", str(second))

    def test_word_fences_and_sums(self):
        math = (
            "<m:oMath><m:nary><m:naryPr><m:chr m:val='∑'/></m:naryPr><m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
            "<m:sup><m:r><m:t>n</m:t></m:r></m:sup><m:e><m:d><m:e><m:r><m:t>x</m:t></m:r></m:e></m:d></m:e>"
            "</m:nary></m:oMath>"
        )
        source, warnings = read_source("de.docx", docx("<w:p>" + math + "</w:p>"), None)
        self.assertEqual(source, r"$\sum_{i}^{n} \left( x \right)$")
        self.assertEqual(warnings, [])


class AnswerSheetTest(SimpleTestCase):
    """A separate answer sheet, numbered again in each part as schools do."""

    EXAM = """PHẦN I. Trắc nghiệm nhiều lựa chọn
Câu 1. Một
A. 1
B. 2
C. 3
D. 4
Câu 2. Hai
A. 1
B. 2
C. 3
D. 4
PHẦN II. Trắc nghiệm đúng sai
Câu 1. Xét các ý
a) một
b) hai
c) ba
d) bốn
PHẦN III. Trả lời ngắn
Câu 1. Tính
Loại: Đáp số
Câu 2. Tính tiếp
Loại: Trả lời ngắn
"""
    SHEET = """**SỞ GIÁO DỤC VÀ ĐÀO TẠO**
ĐÁP ÁN ĐỀ THI THỬ
**PHẦN I.** Mỗi câu 0,25 điểm
| Câu | 1 | 2 |
| --- | --- | --- |
| Đáp án | B | D |
PHẦN II
| Câu | 1 |
| --- | --- |
| Đáp án | a) Đ, b) S, c) Đ, d) S |
PHẦN III (1,0 điểm)
| Câu | 1 | 2 |
| --- | --- | --- |
| Đáp án | -2,5 | 12 |
"""

    def exam(self):
        return parse_markdown(self.EXAM)

    def keys(self, data):
        return [
            q.get("key")
            for s in data["sections"]
            for g in s["groups"]
            for q in g["questions"]
        ]

    def test_letters_groups_and_numbers_by_part(self):
        data = self.exam()
        apply_key(data, self.SHEET)
        letters = self.keys(data)
        self.assertEqual(letters[:2], [["b"], ["d"]])
        self.assertEqual(letters[2], {"a": True, "b": False, "c": True, "d": False})
        self.assertEqual(letters[3:], ["-2,5", [["12"]]])

    def test_the_same_table_at_the_end_of_the_exam(self):
        data = parse_markdown(self.EXAM + "ĐÁP ÁN\n" + self.SHEET.split("THỬ\n")[1])
        self.assertEqual(self.keys(data)[3:], ["-2,5", [["12"]]])

    def test_codes_and_choices_made_in_the_editor(self):
        data = self.exam()
        for at, section in enumerate(data["sections"]):
            section["id"] = f"s{at}x"
            for group in section["groups"]:
                for q in group["questions"]:
                    q["id"] = "q" + q["id"]
        first = data["sections"][0]["groups"][0]["questions"][0]
        first["options"].reverse()
        apply_key(data, self.SHEET)
        first = data["sections"][0]["groups"][0]["questions"][0]
        # B is the second choice on paper, whatever its code.
        self.assertEqual((first["id"], first["key"]), ("q1", ["c"]))
        self.assertEqual(self.keys(data)[4], [["12"]])

    def test_a_sheet_replaces_keys_and_reads_several_choices(self):
        data = parse_markdown(
            "Câu 1. Một\n*A. 1\nB. 2\nCâu 2. Hai\nLoại: Chọn nhiều\n"
            "*A. 1\n*B. 2\nC. 3\nCâu 3. Ba\n*A. 1\nB. 2"
        )
        apply_key(data, "1. B   3. B\nCâu 2: A, C")
        self.assertEqual(self.keys(data), [["b"], ["a", "c"], ["b"]])

    def test_parts_beyond_eight(self):
        names = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI")
        data = parse_markdown(
            "\n".join(f"PHẦN {n}. Trắc nghiệm\nCâu 1. Hỏi\n*A. 1\nB. 2" for n in names)
        )
        self.assertEqual(len(data["sections"]), 11)
        apply_key(
            data,
            "PHẦN IX\n| Câu | 1 |\n| --- | --- |\n| Đáp án | B |\n"
            "PHẦN X\n| Câu | 1 |\n| --- | --- |\n| Đáp án | B |",
        )
        self.assertEqual(self.keys(data), [["a"]] * 8 + [["b"], ["b"], ["a"]])
        with self.assertRaisesRegex(PaperError, "không có phần này"):
            apply_key(data, "PHẦN XII\n| Câu | 1 |\n| --- | --- |\n| Đáp án | B |")

    def test_a_cell_that_cannot_be_read_is_never_skipped(self):
        for old, new, message in (
            ("| B | D |", "| B | Đ |", "Câu 2: Đ"),
            ("| B | D |", "| B | A, C |", "Câu 2: A, C"),
            ("| -2,5 | 12 |", "| âm hai | 12 |", "Câu 1: âm hai"),
        ):
            with self.subTest(new=new):
                data = self.exam()
                data["sections"][0]["groups"][1]["questions"][0]["key"] = ["a"]
                before = str(data)
                with self.assertRaisesRegex(PaperError, message):
                    apply_key(data, self.SHEET.replace(old, new))
                self.assertEqual(str(data), before)

    def test_one_table_for_every_kind_of_question(self):
        data = self.exam()
        questions = [
            q for s in data["sections"] for g in s["groups"] for q in g["questions"]
        ]
        for at, q in enumerate(questions, 1):
            q["id"] = str(at)
        questions[1]["kind"] = "MA"
        covered = apply_key(
            data,
            "| Câu | 1 | 2 | 3 | 4 | 5 | 6 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
            "| Điểm | 0,25 | 0,25 | 1 | 0,5 | 0,5 | |\n"
            "| Đáp án | B | A, C | ĐSĐS | -2,5 | - | |",
        )
        keys = self.keys(data)
        self.assertEqual(keys[:2], [["b"], ["a", "c"]])
        self.assertEqual(keys[2], {"a": True, "b": False, "c": True, "d": False})
        self.assertEqual(keys[3], "-2,5")
        # A blank or a dash is no answer; the caller is told what is missing.
        self.assertEqual({q for _, q in covered}, {"1", "2", "3", "4"})

    def test_capitals_codes_and_answers_that_look_like_letters(self):
        data = parse_markdown("Câu 1. Một\n*A. 1\nB. 2\nCâu 2. Hai\n*A. 1\nB. 2")
        for section in data["sections"]:
            for group in section["groups"]:
                for q in group["questions"]:
                    # As a paper saved in the editor, not one just read.
                    q.pop("_plain", None)
                    q.pop("_infer_choice", None)
        apply_key(data, "| Câu | Đáp án |\n| --- | --- |\n| 1 | B |\n| 2 | B |")
        self.assertEqual(self.keys(data), [["b"], ["b"]])
        data = parse_markdown("Câu 1. Một\nLoại: Trả lời ngắn\nĐáp án: x")
        part = data["sections"][0]["id"]
        apply_key(data, f"{part}/1 | 10A, 11B")
        self.assertEqual(self.keys(data), [[["10A, 11B"]]])

    def test_statements_and_questions_with_codes_of_their_own(self):
        data = self.exam()
        data["sections"][0]["groups"][1]["questions"][0]["id"] = "q7"
        group = data["sections"][1]["groups"][0]["questions"][0]
        for at, option in enumerate(group["options"], 1):
            option["id"] = f"o{at}"
        apply_key(data, self.SHEET)
        second = data["sections"][0]["groups"][1]["questions"][0]
        self.assertEqual((second["id"], second["key"]), ("q7", ["d"]))
        self.assertEqual(
            self.keys(data)[2], {"o1": True, "o2": False, "o3": True, "o4": False}
        )

    def test_a_doubtful_sheet_changes_nothing(self):
        for sheet, message in (
            (self.SHEET + "PHẦN IV\nCâu 1. A", "không có phần này"),
            (self.SHEET.replace("| B | D |", "| B | H |"), "2H"),
            ("PHẦN I\n1.A 2.B\n1.C 2.B", "hai lần khác nhau"),
            ("PHẦN I\nCâu 1: xem hướng dẫn", "Chưa đọc được"),
            ("PHẦN I\nKhông có gì", "chưa có câu nào"),
            ("| Câu | 101 | 102 | 103 |\n| 1 | A | B | C |", "Tệp đáp án"),
        ):
            with self.subTest(message=message):
                data = self.exam()
                before = str(data)
                with self.assertRaisesRegex(PaperError, message):
                    apply_key(data, sheet)
                self.assertEqual(str(data), before)
