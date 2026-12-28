import json
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from PIL import Image

from judge.models import QuizPaperDelivery, QuizPaperSession
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_paper import PaperError, normalize_paper
from judge.utils.quiz_paper_examples import SAMPLE_MD
from judge.utils.quiz_paper_import import parse_markdown, read_source
from judge.utils.quiz_paper_text import KEEP, read_text, write_text

ALL_KINDS = """Phần I. Một
Điểm mỗi câu: 0,5

Câu 1. Chọn một
A. 1
*B. 2

Câu 2. Chọn nhiều
*A. 1
*B. 2
C. 3

Câu 3. Xét
*a) A
b) B
c) C
*d) D

Câu 4. Hà Nội là [[thủ đô / thu do]] của [[Việt Nam]].

Câu 5. Số
Đáp án: 3,14 ± 0,01

Câu 6 (2 điểm). Ghép
Loại: Ghép cặp
Một = One
Hai = Two

Câu 7. Xếp
Loại: Sắp xếp
1. Nhỏ
2. Lớn

Câu 8. Viết
Loại: Tự luận

Câu 9. Trong hình
Phương án trong hình: A-D
Đáp án: C

Ngữ liệu: Read the passage.
Second line.

Câu 10. Why?
Đáp án: Hà Nội / Hanoi

Câu 11. Đúng không?
Đáp án: Đúng

Hết ngữ liệu
"""


def flat(sections):
    return [q for s in sections for g in s["groups"] for q in g["questions"]]


def png():
    out = BytesIO()
    Image.new("RGB", (2, 2)).save(out, "PNG")
    return out.getvalue()


class DraftTextTest(SimpleTestCase):
    def sections(self):
        data = parse_markdown(ALL_KINDS)
        normalize_paper(data)
        for q in flat(data["sections"]):
            q["tags"] = "giữ"
        return data["sections"]

    def test_every_kind_survives_a_round_trip_without_being_locked(self):
        old = self.sections()
        self.assertEqual(
            [q["kind"] for q in flat(old)],
            ["MC", "MA", "TG", "FB", "NU", "MT", "OR", "ES", "MC", "SA", "TF"],
        )
        source = write_text(old)
        self.assertNotIn(KEEP, source)
        result = read_text(source, old)
        self.assertEqual(flat(result["sections"]), flat(old))
        self.assertEqual((result["removed"], result["added"]), ([], 0))

    def test_one_edit_changes_one_question_and_keeps_hidden_settings(self):
        old = parse_markdown(SAMPLE_MD)["sections"]
        old[0]["shuffle_choices"] = True
        old[0]["groups"][0]["questions"][0]["options"][0]["id"] = "o77"
        old[0]["groups"][0]["questions"][0]["key"] = ["o77"]
        source = write_text(old).replace("By bike", "By bicycle")
        result = read_text(source, old)
        first, second = flat(result["sections"])
        self.assertEqual(first["options"][1]["text"], "By bicycle")
        self.assertEqual(first["key"], ["o77"])
        self.assertEqual(second, flat(old)[1])
        self.assertEqual(second["decimals"], 1)
        self.assertTrue(result["sections"][0]["shuffle_choices"])

    def test_removed_and_added_questions_are_reported(self):
        old = self.sections()
        source = write_text(old)
        start = source.index("Câu 2.")
        cut = source[:start] + source[source.index("Câu 3.") :]
        result = read_text(cut + "\nCâu 20. Mới?\n*A. 1\nB. 2\n", old)
        self.assertEqual((result["removed"], result["added"]), (["I/2"], 1))

    def test_stray_text_and_duplicates_are_refused(self):
        old = self.sections()
        for broken in ("lạc\n" + write_text(old), write_text(old) + "\nCâu 1. Trùng"):
            with self.assertRaises(PaperError):
                read_text(broken, old)

    def test_content_that_looks_like_structure_is_escaped(self):
        old = self.sections()
        flat(old)[0]["body"] = "Cho\nA. không phải phương án\nCâu 5. cũng không"
        flat(old)[0]["explanation"] = "Đáp án: B\nHẾT"
        result = read_text(write_text(old), old)
        self.assertEqual(flat(result["sections"]), flat(old))

    def test_text_that_cannot_be_expressed_is_kept(self):
        old = self.sections()
        odd = flat(old)[6]
        odd["options"][0]["text"] = "hai\n\ndòng"
        source = write_text(old)
        self.assertIn(f"Câu 7. {KEEP}", source)
        self.assertEqual(flat(read_text(source, old)["sections"]), flat(old))

    def test_incomplete_draft_can_still_be_opened(self):
        old = self.sections()
        flat(old)[0].update(key=None, body="")
        self.assertEqual(flat(read_text(write_text(old), old)["sections"]), flat(old))

    def test_group_settings_stay(self):
        old = self.sections()
        group = old[0]["groups"][-1]
        group.update(audio={"asset": "asset:" + "0" * 36, "plays": 2}, fixed=True)
        result = read_text(write_text(old).replace("Second", "Other"), old)
        saved = result["sections"][0]["groups"][-1]
        self.assertEqual(saved["audio"], group["audio"])
        self.assertTrue(saved["fixed"])
        self.assertIn("Other line.", saved["prompt"])


class ExamFormsTest(SimpleTestCase):
    def test_front_matter_points_and_part_heading(self):
        data = parse_markdown(
            "---\nTên đề: Đề A\nThời gian: 90 phút\n---\n# Phần I. Trắc nghiệm\n"
            "Điểm mỗi câu: 0,25\nCâu 1. ?\n*A. 1\nB. 2\nCâu 2 (1 điểm). ?\n*A. 1\nB. 2"
        )
        self.assertEqual(data["_meta"], {"title": "Đề A", "minutes": "90 phút"})
        self.assertEqual([q["points"] for q in flat(data["sections"])], ["0.25", "1"])
        self.assertNotIn("_warnings", data)

    def test_marked_true_statements(self):
        (q,) = flat(parse_markdown("Câu 1. Xét\n*a) A\nb) B\n*c) C\nd) D")["sections"])
        self.assertEqual(q["kind"], "TG")
        self.assertEqual(q["key"], {"a": True, "b": False, "c": True, "d": False})

    def test_hash_pins_instead_of_marking(self):
        (q,) = flat(parse_markdown("Câu 1. ?\n*A. 1\nB. 2\n#C. Cả hai")["sections"])
        self.assertEqual((q["key"], q["fixed"]), (["a"], True))

    def test_mark_and_answer_line_disagree(self):
        (q,) = flat(parse_markdown("Câu 1. ?\n*A. 1\nB. 2\nĐáp án: B")["sections"])
        self.assertTrue(q["import_issues"])

    def test_sentence_arrangement_and_numbered_blank(self):
        data = parse_markdown(
            "Read the text and choose the best option for blanks from 1 to 1.\n"
            "It is (1) ______.\nQuestion 1. *A. x   B. y\n"
            "Question 2. Arrange\na. One\nb. Two\n*A. a – b   B. b – a"
        )
        first, second = flat(data["sections"])
        self.assertEqual(first["body"], "Chỗ trống (1)")
        self.assertEqual(len(second["options"]), 2)
        self.assertIn("b. Two", second["body"])

    def test_solutions_after_the_exam_and_part_tables(self):
        data = parse_markdown(
            "Phần I. A\nCâu 1. ?\nA. 1\nB. 2\nPhần II. B\nCâu 1. ?\nA. 1\nB. 2\n"
            "HẾT\nBẢNG ĐÁP ÁN\nPhần I\n1.A\nPhần II\n1.B\nLỜI GIẢI\nPhần II\nCâu 1. Chọn B. 2\nVì vậy"
        )
        first, second = flat(data["sections"])
        self.assertEqual((first["key"], second["key"]), (["a"], ["b"]))
        self.assertIn("Vì vậy", second["explanation"])
        self.assertNotIn("_warnings", data)

    def test_markdown_zip_with_picture(self):
        out = BytesIO()
        with ZipFile(out, "w") as archive:
            archive.writestr("de.md", "Câu 1. ?\n![](img/a.png)\n![](b.png)\nĐáp án: 1")
            archive.writestr("img/a.png", png())
        source, warnings = read_source("de.zip", out.getvalue(), lambda raw: "asset:x")
        self.assertIn("![](asset:x)", source)
        self.assertIn("b.png", warnings[0])

    def test_boxed_latex_template(self):
        tex = r"""\documentclass{article}\begin{document}
Mỗi câu trả lời đúng được 20 điểm.
\begin{problem}{01}{How many?}\end{problem}
\begin{proof} \textbf{So} $1+1$ \begin{tikzpicture}\draw (0,0);\end{tikzpicture}\end{proof}
\begin{solution}{01} {{{12}}} cm \end{solution}
\begin{problem}{02}{Which?\begin{tikzpicture}\draw (0,0);\end{tikzpicture}}\end{problem}
\begin{solution}{02}{{{D}}}\end{solution}
\begin{problem}{03}{Pick \begin{center}A. 3 \qquad B. 4\end{center}}\end{problem}
\begin{solution}{03}{{{4}}}\end{solution}
\begin{problem}{04}{Broken \textbf{x}\end{problem}
\begin{solution}{04}{{{LOVE}}}\end{solution}
\end{document}"""
        data, _ = read_source("main.tex", tex.encode(), None)
        one, two, three, four = flat(data["sections"])
        self.assertEqual((one["kind"], one["key"], one["points"]), ("NU", "12", "20"))
        self.assertNotIn("import_issues", one)
        self.assertEqual((two["kind"], two["key"]), ("MC", ["d"]))
        self.assertRegex(two["body"], r"\[HÌNH TIKZ [a-z0-9]{4}-2\]")
        self.assertEqual(len(data["_tikz"]), 2)
        self.assertEqual((three["kind"], three["key"]), ("MC", ["b"]))
        self.assertEqual((four["kind"], four["key"]), ("SA", [["LOVE"]]))


class TextAndAudioViewTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    setUp = paper_tests.PaperContestTest.setUp
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def test_text_actions_need_the_editor_and_do_not_save(self):
        sections = parse_markdown(SAMPLE_MD)["sections"]
        revision = self.quiz.paper_draft.revision
        shown = self.post_json("save", {"action": "to_text", "sections": sections})
        self.assertEqual(shown.status_code, 200)
        body = {
            "action": "from_text",
            "sections": sections,
            "text": shown.json()["text"],
        }
        self.assertEqual(
            flat(self.post_json("save", body).json()["sections"]), flat(sections)
        )
        self.assertEqual(
            self.post_json("save", {**body, "text": "lạc"}).status_code, 400
        )
        self.assertEqual(
            self.post_json("save", {**body, "sections": "x"}).status_code, 400
        )
        self.quiz.paper_draft.refresh_from_db()
        self.assertEqual(self.quiz.paper_draft.revision, revision)
        self.client.force_login(self.outside)
        self.assertEqual(self.post_json("save", body).status_code, 403)

    def test_audio_upload_checks_content(self):
        for raw, status in ((b"ID3" + b"0" * 20, 200), (b"<html>", 400)):
            response = self.client.post(
                self.route("import"), {"audio": SimpleUploadedFile("a.mp3", raw)}
            )
            self.assertEqual(response.status_code, status)

    def test_limited_listening_is_counted_on_the_server(self):
        token = self.client.post(
            self.route("import"),
            {"audio": SimpleUploadedFile("a.mp3", b"ID3" + b"0" * 20)},
        ).json()["audio"]
        draft = parse_markdown(SAMPLE_MD)
        draft["sections"][0]["groups"][0]["audio"] = {"asset": token, "plays": 2}
        session = self.session_for(draft)
        key = "A/passage"
        page = self.client.get(self.take_url(session))
        self.assertContains(page, 'data-left="2"')
        url = page.content.decode().split('data-audio="')[1].split('"')[0]
        self.assertEqual(self.client.get(url.replace("&amp;", "&")).status_code, 200)
        for left in (1, 0):
            response = self.play(session, key)
            self.assertEqual(response.json()["left"], left)
        self.assertEqual(self.play(session, key).status_code, 403)
        self.assertEqual(self.play(session, "A/none").status_code, 400)
        self.assertContains(self.client.get(self.take_url(session)), 'data-left="0"')
        session.refresh_from_db()
        self.assertEqual(session.layout["*plays"], {key: 2})

    def take_url(self, session):
        return reverse("paper_take", args=[self.quiz.code, session.pk])

    def play(self, session, key):
        return self.client.post(
            reverse("paper_work", args=[self.quiz.code, session.pk]),
            json.dumps({"play": key}),
            content_type="application/json",
        )

    def session_for(self, draft):
        saved = self.post_json(
            "save",
            {
                "action": "prepare",
                "revision": self.quiz.paper_draft.revision,
                "title": self.quiz.title,
                "description": "",
                "settings": {},
                "paper": deepcopy(draft),
            },
        )
        self.assertEqual(saved.status_code, 200, saved.content[:300])
        response = self.client.post(
            reverse("paper_assign", args=[self.quiz.code]),
            {
                "target": "practice",
                "time_limit": 0,
                "version_id": saved.json()["version_id"],
            },
        )
        self.assertEqual(response.status_code, 302)
        delivery = QuizPaperDelivery.objects.get(practice=self.quiz)
        self.client.post(
            reverse("paper_delivery_begin", args=[self.quiz.code, delivery.pk])
        )
        return QuizPaperSession.objects.get()
