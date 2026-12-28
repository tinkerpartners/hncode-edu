from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from bs4 import BeautifulSoup
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from io import BytesIO
from zipfile import ZipFile

from PIL import Image

from judge.models import (
    Contest,
    ContestParticipation,
    ContestProblem,
    Course,
    CourseLesson,
    CourseRole,
    BestQuizAttempt,
    Quiz,
    QuizAttempt,
    QuizPaperAsset,
    QuizPaperBankItem,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperJob,
    QuizPaperSession,
    QuizQuestion,
    Profile,
)
from judge.tests.strict_helpers import make_language
from judge.utils.contest_quizzes import quiz_listing
from judge.utils.quiz_paper import (
    PaperError,
    make_layout,
    normalize_paper,
    questions,
    score,
)
from judge.utils.quiz_paper_examples import (
    SAMPLE_KEY,
    SAMPLE_MD,
    SIMPLE_KEY,
    SIMPLE_MD,
    word_document,
)
from judge.utils.quiz_paper_import import apply_key, parse_markdown, read_source
from judge.utils.quiz_latex_import import shrink_image
from judge.utils.contest import maybe_trigger_contest_rescore
from judge.utils.quiz_paper_sessions import close_due_soon, finalize_due_sessions
from judge.views.quiz_paper import (
    JOBS,
    _ordinary_group,
    _pack,
    _save_image,
    run_job,
)


class PaperFormatTest(SimpleTestCase):
    def test_point_labels_with_vietnamese_units_are_numeric(self):
        for label in ("1,5 điểm", "1,5", "1.5 points"):
            paper = parse_markdown(
                "Phần II. Tự luận\nCâu 1. Tính\nĐiểm: " + label + "\na) 2 + 3\nb) 5 - 1"
            )
            q = paper["sections"][0]["groups"][0]["questions"][0]
            self.assertEqual(Decimal(q["points"]), Decimal("1.5"))
            normalized, count, total = normalize_paper(paper)
            self.assertEqual(total, Decimal("1.50"))

    def test_essay_subtasks_are_not_multiple_choice_options(self):
        paper = parse_markdown("Phần II. Tự luận\nCâu 1. Tính\na) 2 + 3\nb) 5 - 1")
        q = paper["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["kind"], "ES")
        self.assertIn("a) 2 + 3", q["body"])
        self.assertIn("b) 5 - 1", q["body"])
        self.assertFalse(q.get("options"))

    def test_explicit_choice_type_overrides_essay_section_default(self):
        paper = parse_markdown(
            "Phần II. Tự luận\nCâu 1. Chọn\nLoại: Chọn một\nA. 2\nB. 3\nĐáp án: A"
        )
        q = paper["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["kind"], "MC")
        self.assertEqual(q["key"], ["a"])
        self.assertEqual(len(q["options"]), 2)

    def test_short_answer_keeps_each_subtask_in_body(self):
        paper = parse_markdown("Câu 1. Tính\nLoại: Trả lời ngắn\na) 2 + 3\nb) 5 - 1")
        q = paper["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["kind"], "SA")
        self.assertIn("a) 2 + 3", q["body"])
        self.assertIn("b) 5 - 1", q["body"])
        self.assertFalse(q.get("options"))

    def test_short_answer_exam_section_is_not_forced_to_manual_essay(self):
        paper = parse_markdown(
            "Phần III. Trắc nghiệm trả lời ngắn - tự luận\nCâu 1. Tính 2 + 3"
        )
        q = paper["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["kind"], "SA")

    def test_plain_text_for_other_structured_question_types(self):
        source = """Câu 1. Hai là số chẵn.
Loại: Đúng / Sai
Đáp án: Đúng

Câu 2. Đánh giá bốn mệnh đề.
Loại: Cụm đúng/sai
A. Một là số lẻ.
B. Hai là số lẻ.
C. Ba là số lẻ.
D. Bốn là số lẻ.
Đáp án: a=Đúng, b=Sai, c=Đ, d=S

Câu 3. Ghép từ.
Loại: Ghép cặp
A. Một
B. Hai
Đích X: One
Đích Y: Two
Đáp án: a=x, b=y

Câu 4. Sắp xếp từ nhỏ đến lớn.
Loại: Sắp xếp
A. Hai
B. Một
Đáp án: B, A

Câu 5. Thủ đô [[1]], loài vật [[2]].
Loại: Điền khuyết
Đáp án: Hà Nội / Hanoi ; mèo / cat

Câu 6. Tên thủ đô Việt Nam?
Loại: Trả lời ngắn
Đáp án: Hà Nội / Hanoi
"""
        paper, count, total = normalize_paper(parse_markdown(source))
        self.assertEqual((count, total), (6, Decimal("6")))
        self.assertEqual(
            [q["key"] for _, _, q in questions(paper)],
            [
                ["true"],
                {"a": True, "b": False, "c": True, "d": False},
                {"a": "x", "b": "y"},
                ["b", "a"],
                [["Hà Nội", "Hanoi"], ["mèo", "cat"]],
                [["Hà Nội", "Hanoi"]],
            ],
        )

    def test_plain_word_and_markdown_with_numbered_key_and_tags(self):
        source = "\n".join(
            line for line in SIMPLE_MD.splitlines() if not line.startswith("Đáp án:")
        )
        word_text, warnings = read_source(
            "sample.docx", word_document(source), self.fail
        )
        self.assertFalse(warnings)
        for content in (source, word_text):
            paper = parse_markdown(content)
            apply_key(paper, SIMPLE_KEY)
            normalized, count, total = normalize_paper(paper)
            self.assertEqual(count, 4)
            self.assertEqual(total, Decimal("5.00"))
            items = [q for _, _, q in questions(normalized)]
            self.assertEqual([q["kind"] for q in items], ["MC", "MA", "NU", "ES"])
            self.assertEqual(items[1]["key"], ["a", "c"])
            self.assertEqual(items[0]["topic"], "Phân số")
            self.assertEqual(items[2]["key"], "0.25")

    def test_plain_group_and_reused_numbers_require_the_part_in_key(self):
        source = "Phần I. Đọc hiểu\nNgữ liệu: Một đoạn đọc\nCâu 1. Chọn.\nA. Một\nB. Hai\nHết ngữ liệu\nPhần II. Đúng sai\nCâu 1. Một phát biểu\nLoại: Đúng/Sai\nĐáp án: Đúng"
        paper = parse_markdown(source)
        with self.assertRaisesRegex(PaperError, "nhiều phần"):
            apply_key(paper, "1 | A")
        apply_key(paper, "I/1 | A")
        normalized, _, _ = normalize_paper(paper)
        self.assertEqual(
            normalized["sections"][0]["groups"][0]["prompt"], "Một đoạn đọc"
        )

    def test_word_and_markdown_use_the_same_structure_and_separate_key(self):
        content, warnings = read_source(
            "demo.docx", word_document(SAMPLE_MD), self.fail
        )
        self.assertFalse(warnings)
        self.assertEqual(
            normalize_paper(parse_markdown(content)),
            normalize_paper(parse_markdown(SAMPLE_MD)),
        )
        draft = parse_markdown(
            "\n".join(
                line
                for line in SAMPLE_MD.splitlines()
                if not line.startswith("@answer")
            )
        )
        with self.assertRaises(PaperError):
            normalize_paper(draft)
        apply_key(draft, SAMPLE_KEY)
        self.assertEqual(normalize_paper(draft)[2], Decimal("10.00"))
        with self.assertRaisesRegex(PaperError, "bị trùng"):
            apply_key(draft, SAMPLE_KEY + "A/A01 | b\n")

    def test_all_scoring_types_and_unanswered_false(self):
        data = parse_markdown("""@section I | Phần I
@question tg | TG | 1
Mệnh đề đúng/sai
@option a | Mệnh đề a
@option b | Mệnh đề b
@option c | Mệnh đề c
@option d | Mệnh đề d
@answer a=Đ,b=S,c=Đ,d=S
@question multi | MA | 2
Chọn tất cả
@option a | Một
@option b | Hai
@option c | Ba
@answer a,c
@question blank | FB | 2
Điền [[1]] và [[2]]
@answer Hà Nội / HN ; Hải Phòng
@question short | SA | 1
Địa danh?
@answer Hồ Gươm
@question tf | TF | 1
Hà Nội là thủ đô.
@answer Đ
@question ordering | OR | 1
Sắp xếp
@option a | Một
@option b | Hai
@option c | Ba
@answer a,b,c
@question matching | MT | 1
Ghép cặp
@option a | Một
@option b | Hai
@target x | One
@target y | Two
@answer a=x,b=y
@question es | ES | 1
Nêu lý do.
""")
        paper = normalize_paper(data)[0]
        items = {qid.split("/")[1]: q for qid, _, q in questions(paper)}
        tg = items["tg"]
        self.assertEqual(score(tg, {}), Decimal("0"))
        for n, expected in enumerate(("0", ".10", ".25", ".50", "1")):
            self.assertEqual(
                score(tg, dict(list(tg["key"].items())[:n])), Decimal(expected)
            )
        self.assertEqual(score(items["multi"], ["a", "c"]), Decimal("2"))
        self.assertEqual(score(items["multi"], ["a", "b", "c"]), Decimal("0"))
        self.assertEqual(score(items["blank"], ["HN", ""]), Decimal("1"))
        self.assertEqual(score(items["short"], " HỒ  GƯƠM "), Decimal("1"))
        self.assertEqual(score(items["tf"], ["true"]), Decimal("1"))
        self.assertEqual(score(items["ordering"], ["a", "b", "c"]), Decimal("1"))
        self.assertEqual(score(items["ordering"], ["b", "a", "c"]), Decimal("0"))
        self.assertEqual(score(items["matching"], {"a": "x"}), Decimal(".50"))
        self.assertIsNone(score(items["es"], "Bài viết"))
        self.assertEqual(score(items["es"], "Bài viết", Decimal(".75")), Decimal(".75"))
        self.assertEqual(make_layout(paper, 1234), make_layout(paper, 1234))


class PaperContestTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        language = make_language()
        cls.author = User.objects.create_superuser("paperadmin", password="local")
        cls.student = User.objects.create_user(
            "paperstudent", first_name="Đỗ Ánh", password="local"
        )
        cls.outside = User.objects.create_user("paperoutside", password="local")
        for user in (cls.author, cls.student, cls.outside):
            Profile.objects.get_or_create(user=user, defaults={"language": language})
        cls.quiz = Quiz.objects.create(
            code="paper_test", title="Đề Toán và tiếng Anh", is_sectioned=True
        )
        cls.quiz.authors.add(cls.author.profile)
        QuizPaperDraft.objects.create(quiz=cls.quiz, data={"sections": []})
        now = timezone.now()
        cls.contest = Contest.objects.create(
            key="paper_contest_test",
            name="Ca kiểm tra",
            description="Hạn chung",
            start_time=now + timezone.timedelta(minutes=20),
            end_time=now + timezone.timedelta(minutes=40),
            is_visible=True,
        )
        cls.contest.authors.add(cls.author.profile)

    def setUp(self):
        self.client.force_login(self.author)

    def route(self, name, *args):
        return reverse("paper_" + name, args=(self.quiz.code, *args))

    def post_json(self, name, body, *args):
        return self.client.post(
            self.route(name, *args), body, content_type="application/json"
        )

    def publish(self, draft=None):
        response = self.post_json(
            "save",
            {
                "title": self.quiz.title,
                "description": "Làm mọi phần.",
                "action": "publish",
                "paper": draft or parse_markdown(SAMPLE_MD),
                "revision": 0,
                "settings": {"answers": True},
            },
        )
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response

    def activate(self):
        self.contest.start_time = timezone.now() - timezone.timedelta(minutes=1)
        self.contest.save(update_fields=["start_time"])
        participation = ContestParticipation.objects.create(
            contest=self.contest, user=self.student.profile
        )
        profile = self.student.profile
        profile.current_contest = participation
        profile.save(update_fields=["current_contest"])
        return participation

    def start(self, draft=None):
        self.publish(draft)
        response = self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        self.assertEqual(response.status_code, 302)
        self.activate()
        self.client.force_login(self.student)
        self.assertContains(self.client.get(self.route("intro")), "Bắt đầu làm bài")
        response = self.client.post(self.route("begin"))
        self.assertEqual(response.status_code, 302)
        return QuizPaperSession.objects.get()

    def test_teacher_editor_upload_and_bank_permissions(self):
        self.assertContains(self.client.get(self.route("edit")), "Nhập tệp")
        response = self.client.post(
            self.route("import"),
            {
                "source": SimpleUploadedFile("sample.docx", word_document(SAMPLE_MD)),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["paper"]["sections"]), 2)
        group = response.json()["paper"]["sections"][0]["groups"][0]
        item = self.post_json(
            "bank",
            {
                "action": "store",
                "title": "Đọc hiểu",
                "group": group,
                "subject": "Tiếng Anh",
            },
        )
        self.assertEqual(item.status_code, 200, item.content[:300])
        self.assertEqual(
            self.client.get(self.route("bank"), {"q": "Đọc hiểu"}).json()["items"][0][
                "title"
            ],
            "Đọc hiểu",
        )
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(self.route("edit")).status_code, 403)
        self.assertEqual(self.client.get(self.route("bank")).status_code, 403)
        self.assertEqual(self.client.post(self.route("begin")).status_code, 404)

    def test_fraction_inputs_save_resume_and_grade_in_original_order(self):
        draft = parse_markdown(
            "@section A | Phân số\n@question f | FB | 2\n"
            "A = ([[1]])/([[2]]) kg\n@answer 7 ; 12"
        )
        session = self.start(draft)
        page = self.client.get(self.route("take", session.pk))
        self.assertContains(page, 'class="paper-answer-fraction"')
        self.assertContains(page, 'aria-label="Tử số, ô 1"')
        self.assertNotContains(page, "@answer")
        response = self.post_json(
            "work", {"revision": 0, "answers": {"A/f": ["7", "12"]}}, session.pk
        )
        self.assertEqual(response.status_code, 200)
        resumed = BeautifulSoup(
            self.client.get(self.route("take", session.pk)).content, "html.parser"
        )
        self.assertEqual(
            [
                control["value"]
                for control in resumed.select("input.paper-blank-inline")
            ],
            ["7", "12"],
        )
        with self.captureOnCommitCallbacks(execute=True):
            submitted = self.post_json(
                "work", {"revision": 1, "submit": True}, session.pk
            )
        self.assertEqual(submitted.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.attempt.score, Decimal("2.00"))

    def test_editor_render_is_sanitized_and_limited_to_editors(self):
        body = {
            "action": "render",
            "texts": ["**Đậm** $x^2$ <script>alert(1)</script>"],
        }
        revision = self.quiz.paper_draft.revision
        response = self.post_json("save", body)
        self.assertEqual(response.status_code, 200)
        (html,) = response.json()["html"]
        self.assertIn("<strong>Đậm</strong>", html)
        self.assertIn("arithmatex", html)
        self.assertNotIn("<script>", html)
        self.assertEqual(
            self.post_json("save", {"action": "render", "texts": "x"}).status_code, 400
        )
        self.quiz.paper_draft.refresh_from_db()
        self.assertEqual(self.quiz.paper_draft.revision, revision)
        self.client.force_login(self.outside)
        self.assertEqual(self.post_json("save", body).status_code, 403)

    def test_library_import_creates_an_unpublished_draft_and_generates_a_code(self):
        source = "\n".join(
            line for line in SAMPLE_MD.splitlines() if not line.startswith("@answer")
        )
        url = reverse("paper_library")
        response = self.client.post(
            url,
            {
                "action": "import",
                "source": SimpleUploadedFile("Đề kiểm tra.docx", word_document(source)),
                "key": SimpleUploadedFile("dap_an.md", SAMPLE_KEY.encode("utf-8")),
            },
        )
        draft = Quiz.objects.get(title="Đề kiểm tra")
        self.assertRegex(draft.code, r"^de_kiem_tra_[0-9a-f]{6}$")
        self.assertRedirects(response, reverse("paper_edit", args=[draft.code]))
        self.assertEqual(normalize_paper(draft.paper_draft.data)[2], Decimal("10.00"))
        self.assertFalse(draft.paper_versions.exists())
        self.assertFalse(draft.is_public)
        response = self.client.post(
            url, {"action": "import", "title": "Lỗi", "markdown": "Thiếu cấu trúc"}
        )
        kept = Quiz.objects.get(title="Lỗi").paper_draft.data["_intake"]
        self.assertEqual(kept["text"], "Thiếu cấu trúc")

    def test_saved_groups_visible_and_editable_only_to_the_owner(self):
        group = parse_markdown(SAMPLE_MD)["sections"][0]["groups"][0]
        response = self.post_json(
            "bank", {"action": "store", "title": "Đoạn đọc QA", "group": group}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        bank = reverse("question_bank_list")
        self.assertContains(self.client.get(bank, {"kind": "groups"}), "Đoạn đọc QA")
        item = self.author.profile.paper_bank.get(title="Đoạn đọc QA")
        detail = reverse("paper_saved_group", args=[item.pk])
        renamed = self.client.post(
            reverse("paper_bank_save", args=[item.pk]),
            {
                "action": "store",
                "title": "Đoạn đọc lớp 9",
                "labels": {"subject": "Anh"},
                "revision": item.updated_at.isoformat(),
                "paper": item.data,
            },
            content_type="application/json",
        )
        self.assertEqual(renamed.status_code, 200, renamed.content[:300])
        self.assertContains(
            self.client.get(bank, {"kind": "groups", "search": "Anh"}), "Đoạn đọc lớp 9"
        )
        self.client.force_login(self.outside)
        self.assertNotContains(
            self.client.get(bank, {"kind": "groups"}), "Đoạn đọc lớp 9"
        )
        self.assertEqual(
            self.client.post(detail, {"action": "delete"}).status_code, 404
        )
        self.assertTrue(self.author.profile.paper_bank.filter(pk=item.pk).exists())

    def test_question_import_previews_then_saves_only_selected_valid_items(self):
        url = reverse("paper_bank_import")
        content = SIMPLE_MD + "\n\nCâu 5. Câu còn thiếu đáp án."
        result = self.client.post(
            url,
            {
                "markdown": content,
                "subject": "Toán",
                "topic": "Số học",
                "tags": "QA, qa, lớp 6",
            },
        )
        self.assertContains(result, "4 / 5 mục đủ thông tin")
        self.assertContains(result, "Chưa có đáp án")
        self.assertEqual(self.author.profile.paper_bank.count(), 0)
        batch = self.client.session["quiz_bank_import_preview"]["id"]
        body = {"action": "apply", "batch": batch, "selected": ["0", "2", "4"]}
        self.assertEqual(self.client.post(url, body).status_code, 302)
        self.assertEqual(self.author.profile.paper_bank.count(), 2)
        self.assertEqual(self.author.profile.paper_bank.get(kind="MC").topic, "Phân số")
        self.assertEqual(
            self.author.profile.paper_bank.get(kind="NU").tags, "QA, lớp 6"
        )
        self.assertContains(
            self.client.get(
                reverse("question_bank_list"),
                {"kind": "groups", "subject": "Toán", "search": "lớp 6"},
            ),
            "Viết phân số",
        )
        self.client.post(url, body)
        self.assertEqual(self.author.profile.paper_bank.count(), 2)
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_classified_quiz_is_searchable_without_exposing_drafts(self):
        url = reverse("paper_library")
        result = self.client.post(
            url,
            {
                "action": "import",
                "title": "Demo phân số",
                "markdown": SIMPLE_MD,
                "subject": "Toán",
                "topic": "Số học",
                "tags": "Lớp 6, lớp 6",
            },
        )
        self.assertEqual(result.status_code, 302)
        draft = Quiz.objects.get(title="Demo phân số")
        self.assertEqual(draft.tags, "Lớp 6")
        self.assertFalse(draft.paper_versions.exists())
        self.assertContains(
            self.client.get(url, {"subject": "Toán", "q": "Số học"}), draft.title
        )
        self.client.force_login(self.outside)
        self.assertNotContains(
            self.client.get(url, {"subject": "Toán", "q": "Số học"}), draft.title
        )

    def test_dedicated_upload_table_fixes_question_and_protects_draft_revision(self):
        url = reverse("paper_upload")
        self.assertContains(self.client.get(url), "Đọc đề")
        source = (
            "Câu 1. Một nửa?\nA. 0,5\nB. 2\nCâu 2. Giải thích.\nLoại: Tự luận\nĐiểm: 0"
        )
        response = self.client.post(url, {"title": "Bảng rà QA", "markdown": source})
        quiz = Quiz.objects.get(title="Bảng rà QA")
        review = reverse("paper_import_review", args=[quiz.code])
        self.assertRedirects(response, review)
        response = self.client.get(review)
        self.assertContains(response, 'class="quiz-import-table"')
        self.assertContains(response, "1 / 2 mục đủ thông tin")
        self.assertContains(response, "Chưa có đáp án")
        self.assertFalse(quiz.paper_versions.exists())
        edits = {
            "reference": "0.0.0",
            "kind": "MC",
            "answer": "A",
            "points": "3",
            "revision": 0,
        }
        self.assertRedirects(self.client.post(review, edits), review)
        self.assertContains(self.client.get(review), "2 / 2 mục đủ thông tin")
        self.assertRedirects(self.client.post(review, {**edits, "answer": "B"}), review)
        draft = QuizPaperDraft.objects.get(quiz=quiz)
        self.assertEqual(draft.revision, 1)
        question = draft.data["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(question["key"], ["a"])
        self.assertEqual(question["points"], "3")
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(review).status_code, 403)

    def test_bank_review_can_apply_answer_file_before_saving_selected_items(self):
        url = reverse("paper_bank_import")
        response = self.client.post(url, {"markdown": "Câu 1. Chọn.\nA. Một\nB. Hai"})
        self.assertContains(response, "0 / 1 mục đủ thông tin")
        batch = self.client.session["quiz_bank_import_preview"]["id"]
        keys = {
            "action": "keys",
            "batch": batch,
            "revision": 0,
            "key": SimpleUploadedFile("dap-an.md", b"1 | B\n"),
        }
        self.assertRedirects(self.client.post(url, keys), url)
        self.assertContains(self.client.get(url), "1 / 1 mục đủ thông tin")
        self.assertEqual(self.author.profile.paper_bank.count(), 0)
        result = self.client.post(
            url, {"action": "apply", "batch": batch, "revision": 1, "selected": ["0"]}
        )
        self.assertEqual(result.status_code, 302)
        item = self.author.profile.paper_bank.get()
        self.assertEqual(next(questions(item.data))[2]["key"], ["b"])

    def test_admin_distinguishes_versioned_records_and_hides_legacy_inline(self):
        self.publish()
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        change = reverse("admin:judge_quiz_change", args=[self.quiz.pk])
        response = self.client.get(change)
        self.assertContains(response, self.route("import_review"))
        self.assertEqual(response.context["inline_admin_formsets"], [])
        self.assertContains(response, 'id="id_subject"')
        old = Quiz.objects.create(code="admin_legacy", title="Bản ghi cũ")
        original = self.client.get(reverse("admin:judge_quiz_change", args=[old.pk]))
        self.assertTrue(original.context["inline_admin_formsets"])
        question = QuizQuestion.objects.create(
            title="Câu Admin",
            content="QA",
            question_type="MC",
            subject="Toán",
            topic="Phân số",
        )
        self.assertContains(
            self.client.get(
                reverse("admin:judge_quizquestion_change", args=[question.pk])
            ),
            'id="id_grading_strategy"',
        )
        self.assertContains(
            self.client.get(reverse("admin:judge_quiz_changelist")),
            reverse("paper_upload"),
        )
        self.assertContains(
            self.client.get(reverse("admin:judge_quizpaperversion_changelist")),
            self.quiz.title,
        )
        self.assertContains(
            self.client.get(reverse("admin:judge_quizpaperdelivery_changelist")),
            self.contest.name,
        )
        group = QuizPaperBankItem.objects.create(
            owner=self.author.profile,
            title="Câu riêng của giáo viên",
            data=parse_markdown(SAMPLE_MD),
        )
        url = reverse("admin:judge_quizpaperbankitem_change", args=[group.pk])
        self.assertContains(self.client.get(url), "Câu riêng của giáo viên")
        self.outside.is_staff = True
        self.outside.save(update_fields=["is_staff"])
        self.outside.user_permissions.add(
            Permission.objects.get(codename="view_quizpaperbankitem")
        )
        self.client.force_login(self.outside)
        self.assertNotContains(
            self.client.get(reverse("admin:judge_quizpaperbankitem_changelist")),
            group.title,
        )

    def test_full_attempt_keeps_order_and_reports_scores_and_only_one_attempt(self):
        session = self.start()
        self.assertEqual(session.deadline, self.contest.end_time)
        self.client.post(self.route("begin"))
        self.assertEqual(QuizPaperSession.objects.count(), 1)
        page = self.client.get(self.route("take", session.pk))
        self.assertContains(page, "Lan takes the bus")
        self.assertContains(page, "Phần B")
        self.assertNotContains(page, "Đáp án a")
        saved = {"revision": 0, "answers": {"A/A01": ["a"]}}
        self.assertEqual(
            self.post_json("work", saved, session.pk).json()["revision"], 1
        )
        self.assertEqual(
            self.post_json("work", saved, session.pk).json()["revision"], 1
        )
        self.assertEqual(
            self.post_json(
                "work", {"revision": 0, "answers": {"A/A01": ["b"]}}, session.pk
            ).status_code,
            409,
        )
        with self.captureOnCommitCallbacks(execute=True):
            result = self.post_json(
                "work",
                {"revision": 1, "answers": {"B/B01": "0.5"}, "submit": True},
                session.pk,
            )
        session.refresh_from_db()
        self.assertEqual(session.attempt.score, Decimal("10.00"))
        self.assertEqual(session.results["sections"], {"A": "5.00", "B": "5.00"})
        self.assertNotContains(
            self.client.get(result.json()["result"]), "10,00 / 10,00"
        )
        self.assertEqual(
            self.client.get(self.route("report", self.contest.pk)).status_code, 403
        )
        self.client.force_login(self.author)
        self.assertContains(
            self.client.get(self.route("report", self.contest.pk)), "Đỗ Ánh"
        )
        exported = self.client.get(
            self.route("report", self.contest.pk), {"format": "xlsx"}
        )
        workbook = load_workbook(BytesIO(exported.content), read_only=True)
        rows = list(workbook.active.values)
        self.assertEqual(rows[0][-1], "Tổng điểm")
        self.assertEqual(rows[1][-1], 10)
        self.assertIn("Đỗ Ánh", rows[1])
        self.contest.end_time = timezone.now() - timezone.timedelta(seconds=1)
        self.contest.save(update_fields=["end_time"])
        self.client.post(self.route("report", self.contest.pk), {"visible": "1"})
        self.client.force_login(self.student)
        self.assertContains(self.client.get(result.json()["result"]), "10,00 / 10,00")
        self.assertContains(self.client.get(result.json()["result"]), "Đáp án")

    def test_answers_on_the_way_at_the_bell_are_kept_for_a_few_seconds(self):
        session = self.start()
        self.post_json("work", {"revision": 0, "answers": {"A/A01": ["b"]}}, session.pk)

        def late(seconds, body):
            QuizPaperSession.objects.filter(pk=session.pk).update(
                deadline=timezone.now() - timezone.timedelta(seconds=seconds),
                finished_at=None,
            )
            response = self.post_json("work", body, session.pk)
            self.assertTrue(response.json()["expired"])
            session.refresh_from_db()

        body = {
            "revision": 1,
            "answers": {"A/A01": ["a"], "B/B01": "0,5"},
            "base": {"A/A01": None, "B/B01": None},
        }
        late(2, body)
        self.assertEqual(session.answers["B/B01"], "0,5")
        # The saved answer differs from what this tab started from.
        self.assertEqual(session.answers["A/A01"], ["b"])
        late(2, {**body, "answers": {"A/A01": ["zzz"], "X/1": "1", "B/B01": "7"}})
        self.assertEqual(session.answers, {"A/A01": ["b"], "B/B01": "0,5"})
        late(11, {**body, "base": {"A/A01": ["b"], "B/B01": "0,5"}})
        self.assertEqual(session.answers["A/A01"], ["b"])
        self.assertEqual(session.finished_at, session.deadline)
        QuizPaperSession.objects.filter(pk=session.pk).update(
            deadline=timezone.now() - timezone.timedelta(seconds=2), finished_at=None
        )
        self.assertEqual(finalize_due_sessions(), 0)
        ContestParticipation.objects.update(is_disqualified=True)
        late(2, {**body, "base": {"A/A01": ["b"], "B/B01": "0,5"}})
        self.assertEqual(session.answers["A/A01"], ["b"])

    def test_reloading_just_after_the_bell_does_not_close_the_paper(self):
        session = self.start()

        def reload(seconds):
            end = timezone.now() - timezone.timedelta(seconds=seconds)
            QuizPaperSession.objects.update(deadline=end)
            Contest.objects.filter(pk=self.contest.pk).update(end_time=end)
            return self.client.get(self.route("take", session.pk))

        self.assertEqual(reload(2).status_code, 200)
        body = {"revision": 0, "answers": {"A/A01": ["a"]}, "base": {"A/A01": None}}
        self.assertTrue(self.post_json("work", body, session.pk).json()["expired"])
        session.refresh_from_db()
        self.assertEqual(session.answers, {"A/A01": ["a"]})
        QuizPaperSession.objects.update(finished_at=None)
        self.assertEqual(reload(30).status_code, 302)

    def test_a_result_too_large_to_store_ends_the_job(self):
        job = QuizPaperJob.objects.create(
            owner=self.author.profile, quiz=self.quiz, action="big", payload=_pack({})
        )
        with patch.dict(JOBS, {"big": lambda *_: {"pdf": "x" * 99}}), patch(
            "judge.views.quiz_paper.MAX_JOB_RESULT", 10
        ), self.assertLogs("judge.views.quiz_paper", "ERROR"):
            run_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.state, "error")

    def test_bank_questions_keep_how_they_are_marked(self):
        def taken(kind, strategy, key):
            question = QuizQuestion(
                pk=1, question_type=kind, content="?", grading_strategy=strategy
            )
            question.choices = [{"id": c, "text": c} for c in "abc"]
            question.correct_answers = key
            return _ordinary_group(question)["questions"][0]

        many = {"answers": ["a", "b"]}
        self.assertEqual(taken("MA", "partial_credit", many)["rule"], "partial_credit")
        self.assertNotIn("rule", taken("MA", "all_or_nothing", many))
        blanks = {"blanks": [{"answers": ["x"]}, {"answers": ["y"]}]}
        self.assertFalse(taken("FB", "all_or_nothing", blanks)["partial"])
        self.assertTrue(taken("FB", "partial_credit", blanks)["partial"])

    def test_one_bad_picture_does_not_stop_a_word_import(self):
        raw, drawing = BytesIO(), (
            '<w:p><w:r><w:drawing><a:blip r:embed="rId9"/></w:drawing></w:r></w:p>'
        )
        ns = (
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r='
            '"http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        )
        rel = "http://schemas.openxmlformats.org/package/2006/relationships"
        with ZipFile(raw, "w") as archive:
            archive.writestr(
                "word/document.xml",
                f"<w:document {ns}><w:body><w:p><w:r><w:t>Câu 1. Xem hình</w:t>"
                f"</w:r></w:p>{drawing}</w:body></w:document>",
            )
            archive.writestr(
                "word/_rels/document.xml.rels",
                f'<Relationships xmlns="{rel}"><Relationship Id="rId9" '
                'Type="image" Target="media/image1.emf"/></Relationships>',
            )
            archive.writestr("word/media/image1.emf", b"not a picture")
        source, warnings = read_source(
            "de.docx", raw.getvalue(), lambda data: _save_image(self.quiz, data)
        )
        self.assertIn("Xem hình", source)
        self.assertIn("[ẢNH WORD CẦN SỬA]", source)
        self.assertTrue(any("chèn lại" in w for w in warnings))

    def test_a_large_phone_photo_is_turned_before_it_shrinks(self):
        raw, exif = BytesIO(), Image.Exif()
        exif[0x0112] = 6
        Image.effect_noise((3000, 2000), 90).convert("RGB").save(
            raw, "JPEG", quality=95, exif=exif
        )
        with Image.open(BytesIO(shrink_image(raw.getvalue()))) as picture:
            self.assertGreater(picture.height, picture.width)

    def _change_end(self, minutes):
        """Save a new end as the contest edit page and the admin site do."""
        self.contest.end_time = timezone.now() + timezone.timedelta(minutes=minutes)
        self.contest.save(update_fields=["end_time"])
        form = SimpleNamespace(changed_data=["end_time"])
        maybe_trigger_contest_rescore(form, self.contest)

    def test_papers_in_progress_follow_a_changed_contest_end(self):
        session = self.start()
        self._change_end(90)
        session.refresh_from_db()
        self.assertEqual(session.deadline, self.contest.end_time)
        response = self.post_json(
            "work", {"revision": 0, "answers": {"A/A01": ["a"]}}, session.pk
        )
        self.assertGreater(response.json()["seconds"], 80 * 60)
        self._change_end(5)
        session.refresh_from_db()
        self.assertEqual(session.deadline, self.contest.end_time)
        self.assertEqual(session.answers, {"A/A01": ["a"]})
        # The paper's own time limit still ends it first.
        limit = QuizPaperDelivery.objects.filter(contest__contest=self.contest)
        limit.update(time_limit=3)
        self._change_end(90)
        session.refresh_from_db()
        self.assertEqual(
            session.deadline,
            session.attempt.start_time + timezone.timedelta(minutes=3),
        )
        # A paper already handed in is left alone.
        QuizPaperSession.objects.update(finished_at=timezone.now())
        limit.update(time_limit=0)
        self._change_end(120)
        self.assertEqual(QuizPaperSession.objects.get().deadline, session.deadline)

    def test_scores_come_without_celery_beat(self):
        session = self.start()
        self.post_json("work", {"revision": 0, "answers": {"A/A01": ["a"]}}, session.pk)
        past = timezone.now() - timezone.timedelta(minutes=1)

        def expire():
            QuizPaperSession.objects.update(deadline=past, finished_at=None)
            cache.delete("quiz-paper-close-due")

        expire()
        self.client.force_login(self.author)
        response = self.client.get(self.route("report", self.contest.pk))
        self.assertNotContains(response, "Đang làm")
        session.refresh_from_db()
        self.assertEqual(session.finished_at, session.deadline)
        # Pages open to everybody only ask a worker, and not all at once.
        task = "judge.tasks.quiz_paper.close_expired_quiz_papers.delay"
        with patch(task) as queued:
            close_due_soon()
            queued.assert_not_called()
            expire()
            close_due_soon()
            close_due_soon()
            queued.assert_called_once_with()
        cache.delete("quiz-paper-close-due")
        with patch(task, side_effect=OSError), self.assertLogs(
            "judge.utils.quiz_paper_sessions", "ERROR"
        ):
            close_due_soon()

    def test_server_discards_late_payload_and_closes_abandoned_tabs(self):
        session = self.start()
        self.post_json("work", {"revision": 0, "answers": {"A/A01": ["a"]}}, session.pk)
        QuizPaperSession.objects.filter(pk=session.pk).update(
            deadline=timezone.now() - timezone.timedelta(seconds=15)
        )
        response = self.post_json(
            "work",
            {"revision": 1, "answers": {"B/B01": "0,5"}, "submit": True},
            session.pk,
        )
        self.assertTrue(response.json()["expired"])
        session.refresh_from_db()
        self.assertEqual(session.attempt.score, Decimal("5"))
        self.assertNotIn("B/B01", session.answers)
        self.assertEqual(finalize_due_sessions(), 0)
        QuizPaperSession.objects.filter(pk=session.pk).update(finished_at=None)
        self.assertEqual(finalize_due_sessions(), 1)
        session.refresh_from_db()
        self.assertIsNotNone(session.finished_at)

    def test_grading_dashboard_routes_pending_sectioned_attempt_to_contest_editor(self):
        draft = parse_markdown(
            "@section I | Tự luận\n@question E01 | ES | 10\nNêu cách giải."
        )
        session = self.start(draft)
        response = self.post_json(
            "work",
            {"revision": 0, "answers": {"I/E01": "Bài viết"}, "submit": True},
            session.pk,
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        session.refresh_from_db()
        self.assertTrue(session.pending)
        manual_url = self.route("manual", session.pk)
        legacy_url = reverse("attempt_grade", args=[session.attempt_id])
        dashboard_url = reverse("grading_dashboard")
        self.client.force_login(self.author)
        self.assertContains(
            self.client.get(dashboard_url, {"status": "needs_grading"}), manual_url
        )
        self.assertRedirects(self.client.get(legacy_url), manual_url)
        self.assertEqual(self.client.post(legacy_url).status_code, 404)
        self.quiz.authors.add(self.outside.profile)
        self.client.force_login(self.outside)
        self.assertNotContains(self.client.get(dashboard_url), manual_url)
        self.assertEqual(self.client.get(manual_url).status_code, 403)

    def test_manual_grading_merges_separate_saves_and_preserves_zero(self):
        draft = parse_markdown(
            "@section I | Tự luận\n@question a | ES | 5\nCâu A\n@question b | ES | 5\nCâu B"
        )
        session = self.start(draft)
        self.post_json(
            "work",
            {"revision": 0, "answers": {"I/a": "A", "I/b": "B"}, "submit": True},
            session.pk,
        )
        self.client.force_login(self.author)
        url = self.route("manual", session.pk)
        session.refresh_from_db()
        self.assertEqual(
            self.client.post(
                url, {"I/a": "0", "revision": session.revision}
            ).status_code,
            302,
        )
        session.refresh_from_db()
        self.assertTrue(session.pending)
        self.assertEqual(
            self.client.post(
                url, {"I/b": "4", "revision": session.revision}
            ).status_code,
            302,
        )
        session.refresh_from_db()
        self.assertFalse(session.pending)
        self.assertEqual(session.results["questions"], {"I/a": "0.00", "I/b": "4.00"})
        self.assertEqual(session.attempt.score, Decimal("4.00"))

    def test_practice_and_lesson_use_the_same_attempt_engine(self):
        course = Course.objects.create(
            slug="qa_shared_quiz", name="Lớp mẫu", about="QA"
        )
        lesson = CourseLesson.objects.create(
            course=course, title="Bài học mẫu", content="QA", points=10
        )
        CourseRole.objects.create(course=course, user=self.student.profile)
        self.publish()
        assign = self.route("assign")
        self.assertEqual(
            self.client.post(assign, {"target": "practice"}).status_code, 302
        )
        self.assertEqual(
            self.client.post(
                assign,
                {
                    "target": "lesson",
                    "lesson": lesson.pk,
                    "time_limit": 3,
                    "hide_results": "1",
                },
            ).status_code,
            302,
        )
        lesson_delivery = QuizPaperDelivery.objects.get(lesson__lesson=lesson)
        practice_delivery = QuizPaperDelivery.objects.get(practice=self.quiz)
        self.assertEqual(lesson_delivery.version_id, practice_delivery.version_id)
        self.assertContains(self.client.get(self.route("edit")), "Giao vào bài học")
        self.client.force_login(self.outside)
        self.assertEqual(
            self.client.get(self.route("delivery", lesson_delivery.pk)).status_code, 404
        )
        self.client.force_login(self.student)
        lesson_detail = reverse(
            "lesson_quiz_detail", args=[course.slug, lesson.pk, self.quiz.code]
        )
        self.assertRedirects(
            self.client.get(lesson_detail), self.route("delivery", lesson_delivery.pk)
        )
        self.assertContains(self.client.get(reverse("quiz_list")), self.quiz.code)
        answer = {
            "revision": 0,
            "answers": {"A/A01": ["a"], "B/B01": "0,5"},
            "submit": True,
        }
        for delivery in (practice_delivery, lesson_delivery):
            response = self.client.post(self.route("delivery_begin", delivery.pk))
            self.assertEqual(response.status_code, 302)
            session = QuizPaperSession.objects.get(delivery=delivery)
            self.assertEqual(session.deadline is None, delivery == practice_delivery)
            self.assertContains(self.client.get(response.url), 'id="paper-take"')
            self.assertEqual(
                self.client.post(self.route("delivery_begin", delivery.pk)).url,
                response.url,
            )
            with self.captureOnCommitCallbacks(execute=True):
                result = self.post_json("work", answer, session.pk).json()["result"]
            if delivery == lesson_delivery:
                self.assertNotContains(self.client.get(result), "10,00 / 10,00")
                lesson_url = reverse(
                    "course_lesson_detail", args=[course.slug, lesson.pk]
                )
                self.assertContains(self.client.get(lesson_url), "Chưa công bố")
                self.assertEqual(
                    BestQuizAttempt.objects.get(attempt=session.attempt).score,
                    Decimal("10"),
                )
                self.client.force_login(self.author)
                self.assertContains(
                    self.client.get(self.route("manual", session.pk)),
                    "Chấm và theo dõi",
                )
            else:
                self.assertContains(self.client.get(result), "10,00 / 10,00")

    def test_one_part_quiz_starts_in_the_same_editor_and_keeps_navigation_simple(self):
        response = self.client.post(
            reverse("paper_library"), {"title": "Một phần", "code": "one_part"}
        )
        self.assertRedirects(response, reverse("paper_edit", args=["one_part"]))
        new_quiz = Quiz.objects.get(code="one_part")
        self.assertEqual(len(new_quiz.paper_draft.data["sections"]), 1)
        draft = parse_markdown(
            "@section A | Phần 1\n@question a | TF | 1\nHôm nay là một ngày.\n@answer Đ"
        )
        self.publish(draft)
        self.client.post(self.route("assign"), {"target": "practice"})
        self.client.force_login(self.student)
        attempt = self.client.post(self.route("begin"))
        take = self.client.get(attempt.url)
        self.assertContains(take, 'id="paper-take"')
        self.assertNotContains(take, 'id="paper-stage-select"')
        self.assertNotContains(take, 'id="paper-timer"')

    def test_new_contest_retains_the_version_assigned_before_republishing(self):
        self.publish()
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        original = QuizPaperDelivery.objects.get(
            contest__contest=self.contest
        ).version_id
        response = self.post_json(
            "save",
            {
                "title": "Phiên bản 2",
                "action": "publish",
                "revision": 1,
                "paper": parse_markdown(SAMPLE_MD),
                "settings": {"answers": True},
            },
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.activate()
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(self.route("begin")).status_code, 302)
        self.assertEqual(QuizPaperSession.objects.get().version_id, original)

    def test_published_quiz_explanation_image_is_visible_only_to_its_owner(self):
        token = uuid4()
        QuizPaperAsset.objects.create(
            quiz=self.quiz, token=token, mime="image/png", content=b"image"
        )
        draft = parse_markdown(SAMPLE_MD)
        draft["sections"][0]["groups"][0]["questions"][0][
            "explanation"
        ] = f"![Lời giải](asset:{token})"
        session = self.start(draft)
        self.assertEqual(
            self.client.get(
                reverse("paper_asset", args=[self.quiz.code, token])
            ).status_code,
            404,
        )
        self.post_json(
            "work", {"revision": 0, "answers": {}, "submit": True}, session.pk
        )
        image_url = (
            reverse("paper_asset", args=[self.quiz.code, token])
            + f"?review={session.pk}"
        )
        self.assertEqual(self.client.get(image_url).status_code, 404)
        self.contest.end_time = timezone.now() - timezone.timedelta(seconds=1)
        self.contest.save(update_fields=["end_time"])
        ContestProblem.objects.filter(contest=self.contest, quiz=self.quiz).update(
            is_result_hidden=False
        )
        Profile.objects.filter(pk=self.student.profile.pk).update(current_contest=None)
        self.assertContains(
            self.client.get(self.route("result", session.pk)), image_url
        )
        self.assertEqual(self.client.get(image_url).content, b"image")
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(image_url).status_code, 404)

    def test_strict_gate_blocks_direct_start_when_unarmed(self):
        self.publish()
        self.client.post(self.route("attach"), {"contest": self.contest.pk})
        self.activate()
        self.contest.is_strict = True
        self.contest.save(update_fields=["is_strict"])
        self.client.force_login(self.student)
        response = self.client.post(self.route("begin"))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(QuizPaperSession.objects.exists())

    def test_stale_draft_is_rejected_and_active_delivery_keeps_its_version(self):
        self.publish()
        self.client.post(self.route("attach"), {"contest": self.contest.pk})
        self.activate()
        response = self.post_json(
            "save",
            {
                "revision": 0,
                "action": "save",
                "title": "New",
                "paper": parse_markdown(SAMPLE_MD),
            },
        )
        self.assertEqual(response.status_code, 409)
        response = self.post_json(
            "save",
            {
                "revision": 1,
                "action": "publish",
                "title": "New",
                "paper": parse_markdown(SAMPLE_MD),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.quiz.paper_versions.first().data["title"], "New")
        self.assertEqual(
            QuizPaperDelivery.objects.get(contest__contest=self.contest).version.number,
            1,
        )

    def test_retry_is_read_only_and_other_tab_edits_are_checked_per_question(self):
        session = self.start()
        first = {"revision": 0, "answers": {"A/A01": ["a"]}, "base": {"A/A01": None}}
        self.assertEqual(
            self.post_json("work", first, session.pk).json()["revision"], 1
        )
        with CaptureQueriesContext(connection) as captured:
            retry = self.post_json("work", first, session.pk)
        self.assertEqual(retry.json()["revision"], 1)
        self.assertFalse(
            any(
                row["sql"].lstrip().startswith("UPDATE")
                and "quizpapersession" in row["sql"]
                for row in captured
            )
        )

        disjoint = {"revision": 0, "answers": {"B/B01": "0,5"}, "base": {"B/B01": None}}
        merge = self.post_json("work", disjoint, session.pk).json()
        self.assertEqual(merge["answers"], {"A/A01": ["a"], "B/B01": "0,5"})
        self.assertEqual(merge["revision"], 2)
        for starting_revision in (0, 2):
            conflict = self.post_json(
                "work",
                {
                    "revision": starting_revision,
                    "answers": {"A/A01": ["b"]},
                    "base": {"A/A01": None},
                },
                session.pk,
            )
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["conflicts"], ["A/A01"])
            self.assertEqual(conflict.json()["answers"]["A/A01"], ["a"])
        stale_submit = self.post_json(
            "work", {"revision": 1, "submit": True}, session.pk
        )
        self.assertEqual(stale_submit.status_code, 409)
        session.refresh_from_db()
        self.assertIsNone(session.finished_at)

    def test_contest_entry_links_follow_the_participants_own_session(self):
        session = self.start()
        contest = reverse("contest_view", args=[self.contest.key])
        page = self.client.get(contest)
        self.assertContains(page, self.route("take", session.pk))
        self.assertContains(page, "Tiếp tục làm")
        self.assertContains(
            self.client.get(reverse("contest_problems", args=[self.contest.key])),
            "Tiếp tục làm",
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.post_json("work", {"revision": 0, "submit": True}, session.pk)
        self.assertContains(self.client.get(contest), self.route("result", session.pk))
        self.client.force_login(self.outside)
        page = self.client.get(contest)
        self.assertContains(page, "Tham gia kỳ thi để làm bài")
        self.assertNotContains(page, self.route("result", session.pk))
        self.assertNotContains(page, self.route("take", session.pk))

    def test_contest_listing_batches_legacy_attempts_and_keeps_scores(self):
        participation = self.activate()
        request = SimpleNamespace(
            user=self.student,
            profile=self.student.profile,
            participation=participation,
            in_contest=True,
        )
        quizzes = []
        for i in range(4):
            quiz = Quiz.objects.create(code=f"oldpaper{i}", title=f"Old {i}")
            quizzes.append(quiz)
            ContestProblem.objects.create(
                contest=self.contest, quiz=quiz, points=30, order=i
            )
            for earned in (10, 15, 8):
                QuizAttempt.objects.create(
                    quiz=quiz,
                    user=self.student.profile,
                    contest_participation=participation,
                    is_submitted=True,
                    score=earned,
                    max_score=20,
                )
        with self.assertNumQueries(2):
            data = quiz_listing(request, self.contest)
        self.assertEqual(len(data["contest_quizzes"]), 4)
        self.assertEqual(data["quiz_user_data"][quizzes[-1].pk]["attempt_count"], 3)
        self.assertEqual(data["quiz_user_data"][quizzes[-1].pk]["best_score"], 22.5)
