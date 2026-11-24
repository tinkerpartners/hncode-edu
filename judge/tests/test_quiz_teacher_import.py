import io
from zipfile import ZipFile

from django.test import SimpleTestCase

from judge.utils.quiz_paper import normalize_question, score
from judge.utils.quiz_paper_import import parse_markdown, read_source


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
