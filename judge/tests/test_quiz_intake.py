"""Checking exam text before import: exact blocks, separate answers, no loss."""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from judge.models import Quiz
from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_intake as intake
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_import import MARKED, parse_markdown

EXAM = """SỞ GIÁO DỤC

Phần I. Trắc nghiệm
Câu 1. 2 + 3 = ?
A. 4   *B. 5   C. 6   D. 7

Câu 2. Chọn số chẵn
A. 1
B. 2

Phần II. Trả lời ngắn
Câu 1. Tính 5 : 2
Đáp án: 2,5
Lời giải
Chia.
"""


def found(text):
    data = parse_markdown(text)
    return [q for s in data["sections"] for g in s["groups"] for q in g["questions"]]


class QuizIntakeTextTest(SimpleTestCase):
    def test_blocks_join_back_to_the_exact_text(self):
        for text in (
            EXAM,
            "",
            "\n\n",
            "không có câu nào\nbài 1",
            EXAM + "\nHẾT\n1. B\n2. B\n",
            "# Phần I. A\n**Câu 1.** x\n```\nCâu 2. mã\n```\nCâu 3. y",
            "@section A | B\n@question 1 | MC | 1\nCâu 1. x",
        ):
            self.assertEqual(intake.join_blocks(intake.split_blocks(text)), text)
        kinds = [b["kind"] for b in intake.split_blocks(EXAM)]
        self.assertEqual(
            kinds, ["head", "part", "question", "question", "part", "question"]
        )

    def test_report_points_at_the_question(self):
        report = intake.inspect(EXAM)
        rows = [b for b in report["blocks"] if b["kind"] == "question"]
        self.assertEqual([bool(b["issue"]) for b in rows], [False, True, False])
        self.assertEqual(rows[0]["question"]["key"], "b")
        self.assertEqual(rows[2]["question"]["explanation"], "Chia.")
        twice = EXAM.replace("Câu 2. Chọn", "Câu 1. Chọn")
        report = intake.inspect(twice)
        rows = [b for b in report["blocks"] if b["kind"] == "question"]
        self.assertIn("bị trùng", rows[1]["issue"])
        self.assertIn("question", rows[0])
        report = intake.inspect("Bài 1 hỏi gì đó")
        self.assertIn("Không tìm thấy", report["error"])

    def test_tail_table_and_separate_key_reach_their_questions(self):
        tail = EXAM.replace("*B", "B").replace("Phần II. Trả lời ngắn\nCâu 1", "Câu 3")
        rows = intake.inspect(tail + "HẾT\n1. B\n2. B\n")["blocks"]
        keys = [b["question"]["key"] for b in rows if b["kind"] == "question"]
        self.assertEqual(keys[:2], ["b", "b"])
        rows = intake.inspect(tail, "Câu 2. B")["blocks"]
        keys = [b["question"]["key"] for b in rows if b["kind"] == "question"]
        self.assertEqual(keys[1], "b")

    def test_english_passage_is_its_own_block(self):
        text = (
            "Question 1. x\nA. a\nB. b\nRead the following passage and answer the "
            "questions from 2 to 3.\nLong text\nQuestion 2. y\nA. a\nB. b"
        )
        kinds = [b["kind"] for b in intake.split_blocks(text)]
        self.assertEqual(kinds, ["question", "passage", "question"])

    def test_answer_is_written_without_touching_the_question(self):
        one = "Câu 1. 2 + 3 = ?\nA. 4   *B. 5   C. 6\nLời giải\n*A. giữ nguyên\n"
        text = intake.set_answer(one, "C")
        q = found(text)[0]
        self.assertEqual((q["key"], q["body"]), (["c"], "2 + 3 = ?"))
        self.assertIn("*A. giữ nguyên", text)
        self.assertEqual(intake.set_answer(text, "C"), text)
        self.assertIsNone(found(intake.set_answer(text, ""))[0].get("key"))
        tg = "Câu 1. Xét\n*a) x\nb) y\n*c) z\nd) t"
        key = found(intake.set_answer(tg, "a=S, b=Đ, c=S, d=Đ"))[0]["key"]
        self.assertEqual(key, {"a": False, "b": True, "c": False, "d": True})
        self.assertEqual(
            found(intake.set_answer("Câu 1. Tính\nĐáp án: 2", "2,5"))[0]["key"],
            [["2,5"]],
        )
        blank = "Câu 1. Thủ đô [[Huế]] và [[Đà Nẵng]]"
        self.assertIn("[[Hà Nội]]", intake.set_answer(blank, "Hà Nội ; Sài Gòn"))
        with self.assertRaises(PaperError):
            intake.set_answer(blank, "Hà Nội")

    def test_part_answers(self):
        self.assertEqual(
            intake.read_answers("1A 2.B\nCâu 3: 12,5\n| 4 | a=Đ, b=S |"),
            {"1": "A", "2": "B", "3": "12,5", "4": "a=Đ, b=S"},
        )
        self.assertEqual(
            intake.read_answers("| 1 | 2 |\n|---|---|\n| A | B |"), {"1": "A", "2": "B"}
        )
        self.assertEqual(
            intake.read_answers("Câu | Đáp án\n1 | 12\n2 | B"), {"1": "12", "2": "B"}
        )
        part = EXAM.split("Phần II")[0]
        keys = [q["key"] for q in found(intake.set_answers(part, {"1": "A", "2": "B"}))]
        self.assertEqual(keys, [["a"], ["b"]])
        for text, answers in ((part, {"9": "A"}), (EXAM, {"1": "A"})):
            with self.assertRaises(PaperError):
                intake.set_answers(text, answers)
        for raw in ("", "linh tinh"):
            with self.assertRaises(PaperError):
                intake.read_answers(raw)

    def test_underlined_word_answers_become_stars(self):
        self.assertEqual(intake.clean_source(f"{MARKED}B. x\r\n{MARKED}y"), "*B. x\ny")


class QuizIntakeViewTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def setUp(self):
        self.client.force_login(self.author)

    def upload(self, title, **extra):
        self.client.post(reverse("paper_upload"), {"title": title, **extra})
        return Quiz.objects.get(title=title).paper_draft.data

    def test_unreadable_exam_is_kept_for_repair(self):
        data = self.upload("Đề thô", markdown="Bài 1 hỏi gì\nabc")
        self.assertEqual(data["_intake"]["text"], "Bài 1 hỏi gì\nabc")
        self.assertEqual(data["sections"][0]["groups"], [])
        file = SimpleUploadedFile("de.tex", b"\\documentclass{article}cau hoi")
        self.assertIn(
            "documentclass", self.upload("TeX", source=file)["_intake"]["text"]
        )

    def test_clean_exam_goes_straight_in_unless_asked(self):
        clean = EXAM.replace("B. 2", "*B. 2")
        self.assertNotIn("_intake", self.upload("Sạch", markdown=clean))
        data = self.upload("Rà", markdown=clean, review="1")
        self.assertEqual(data["_intake"]["text"], clean)
        key = SimpleUploadedFile("k.md", b"2 | A\n")
        data = self.upload("Khóa", markdown="Câu 1. x\nA. 1\nB. 2", key=key)
        self.assertEqual(data["_intake"]["key"].strip(), "2 | A")

    def test_unified_upload_exposes_one_source_form_and_one_sample_picker(self):
        response = self.client.get(reverse("paper_upload"))
        self.assertContains(response, 'name="source"', count=1)
        self.assertContains(response, 'name="markdown"', count=1)
        self.assertContains(response, "data-template-profile", count=1)
        self.assertNotContains(response, 'name="review"')

    def test_authoring_flow_routes_automatically_from_one_form(self):
        for title, source, staged in (
            ("Nhập nhanh", "Câu 1. Tính 2+3\nĐáp án: 5", False),
            ("Thiếu đáp án", "Câu 1. Tính 2+3\nA. 3\nB. 5", False),
            ("Nguồn thô", "Bài tập toán chưa định dạng", True),
        ):
            with self.subTest(title=title):
                response = self.client.post(
                    reverse("paper_upload"),
                    {
                        "title": title,
                        "markdown": source,
                        "flow": "editor",
                    },
                )
                quiz = Quiz.objects.get(title=title)
                edit = reverse("paper_edit", args=[quiz.code])
                self.assertRedirects(
                    response,
                    edit if staged else edit + "?imported=1",
                    fetch_redirect_response=False,
                )
                self.assertEqual("_intake" in quiz.paper_draft.data, staged)
                self.assertFalse(quiz.paper_versions.exists())

    def test_intake_distinguishes_missing_answer_from_broken_structure(self):
        source = "Phần I. Bài tập\nCâu 1. Tính 2+3\nA. 3\nB. 5\nCâu 2.\nA. 3"
        response = self.post_json(
            "save", {"action": "intake", "step": "inspect", "text": source}
        )
        rows = [row for row in response.json()["blocks"] if row["kind"] == "question"]
        self.assertEqual(rows[0]["issue_type"], "answer")
        self.assertTrue(rows[1]["issue"])
        self.assertNotIn("issue_type", rows[1])

    def test_steps_and_permission(self):
        body = {"action": "intake", "step": "inspect", "text": EXAM, "key": ""}
        self.assertEqual(self.post_json("save", body).json()["count"], 3)
        taken = self.post_json("save", {**body, "step": "take"}).json()
        self.assertEqual(len(taken["paper"]["sections"]), 2)
        one = {**body, "step": "answer", "text": "Câu 1. x\nA. 1\nB. 2", "value": "B"}
        self.assertIn("Đáp án: B", self.post_json("save", one).json()["text"])
        for bad in ({**body, "text": 1}, {**body, "text": "x" * 400001}):
            self.assertEqual(self.post_json("save", bad).status_code, 400)
        response = self.client.post(
            self.route("import"), {"intake": "1", "markdown": EXAM}
        )
        self.assertEqual(response.json()["text"], EXAM)
        self.client.force_login(self.student)
        self.assertEqual(self.post_json("save", body).status_code, 403)
