"""Teacher templates are executable examples, not decorative downloads."""

from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from judge.models import Quiz
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_latex_import import read_latex
from judge.utils.quiz_paper import KINDS, normalize_paper, questions
from judge.utils.quiz_paper_import import (
    apply_key,
    parse_markdown,
    read_docx,
    read_source,
)
from judge.utils.quiz_samples import (
    KEYS,
    QUESTIONS,
    SAMPLES,
    sample_file,
    sample_paper,
)
from judge.utils.quiz_templates import PROFILES, template_file


class QuizTemplateTest(SimpleTestCase):
    def test_all_formats_have_equivalent_questions_groups_and_scores(self):
        for profile in PROFILES:
            digests = []
            for kind in ("md", "docx", "tex", "zip"):
                with self.subTest(profile=profile, kind=kind):
                    raw, name, _ = template_file(profile, kind)
                    if kind in {"tex", "zip"}:
                        parsed, warnings = read_latex(name, raw, self.fail)
                    else:
                        source, warnings = read_source(name, raw, self.fail)
                        parsed = parse_markdown(source)
                    data, count, total = normalize_paper(parsed)
                    digest = [
                        [
                            (q["kind"], q.get("key"), q["points"])
                            for q in group["questions"]
                        ]
                        for section in data["sections"]
                        for group in section["groups"]
                    ]
                    digests.append((len(data["sections"]), count, total, digest))
                    self.assertEqual(total, Decimal("4"))
                    self.assertFalse(
                        any(q.get("import_issues") for _, _, q in questions(data))
                    )
                    if kind == "docx":
                        with ZipFile(BytesIO(raw)) as archive:
                            self.assertIn(
                                'w:styleId="Title"',
                                archive.read("word/styles.xml").decode(),
                            )
            self.assertTrue(
                all(d == digests[0] for d in digests), profile + repr(digests)
            )

    def test_overleaf_project_has_readme_and_a_unique_main(self):
        for profile in PROFILES:
            raw, _, _ = template_file(profile, "zip")
            with ZipFile(BytesIO(raw)) as archive:
                self.assertEqual(
                    set(archive.namelist()),
                    {"main.tex", "questions.tex", "README.md", "images/README.txt"},
                )
                self.assertIn(r"\input{questions}", archive.read("main.tex").decode())
                self.assertIn("pdfLaTeX", archive.read("README.md").decode())


class QuizImportWorkflowTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        self.client.force_login(self.author)

    def test_download_profiles_and_reject_unknowns(self):
        for profile in PROFILES:
            for kind in ("docx", "md", "tex", "zip", "guide"):
                response = self.client.get(
                    reverse("paper_sample", args=[kind]), {"profile": profile}
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(
            self.client.get(
                reverse("paper_sample", args=["tex"]), {"profile": "unknown"}
            ).status_code,
            404,
        )
        self.client.force_login(self.student)
        self.assertEqual(
            self.client.get(
                reverse("paper_sample", args=["tex"]), {"profile": "independent"}
            ).status_code,
            403,
        )

    def test_whole_paper_upload_and_review_each_profile(self):
        for profile in PROFILES:
            raw, name, _ = template_file(profile, "zip")
            response = self.client.post(
                reverse("paper_upload"),
                {"source": SimpleUploadedFile(name, raw), "title": "Mẫu " + profile},
            )
            quiz = Quiz.objects.get(title="Mẫu " + profile)
            self.assertRedirects(
                response, reverse("paper_import_review", args=[quiz.code])
            )
            page = self.client.get(reverse("paper_import_review", args=[quiz.code]))
            self.assertContains(page, "Tiếp tục giao bài")
            totals = page.context_data["totals"]
            self.assertEqual(totals["questions"], 4 if profile == "passage" else 3)
            self.assertEqual(
                totals["parts"],
                {"independent": 1, "sections": 3, "passage": 2}[profile],
            )
            if profile == "passage":
                self.assertEqual(totals["passages"], 2)

    def test_ambiguous_project_does_not_choose_a_main_silently(self):
        raw, _, _ = template_file("independent", "tex")
        zipped = BytesIO()
        with ZipFile(zipped, "w") as archive:
            archive.writestr("one.tex", raw)
            archive.writestr("two.tex", raw)
        response = self.client.post(
            reverse("paper_project_manifest"),
            {"source": SimpleUploadedFile("project.zip", zipped.getvalue())},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["candidates"], ["one.tex", "two.tex"])
        self.assertIsNone(response.json()["selected"])

    def test_bank_only_author_can_inspect_a_project_but_students_cannot(self):
        raw, name, _ = template_file("independent", "tex")
        self.client.force_login(self.student)
        url = reverse("paper_project_manifest")
        self.assertEqual(
            self.client.post(
                url, {"source": SimpleUploadedFile(name, raw)}
            ).status_code,
            403,
        )
        self.student.user_permissions.add(
            Permission.objects.get(codename="add_quizquestion")
        )
        response = self.client.post(url, {"source": SimpleUploadedFile(name, raw)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["selected"], name)

    def test_rejects_two_sources_without_creating_an_empty_paper(self):
        before = Quiz.objects.count()
        raw, name, _ = template_file("independent", "md")
        response = self.client.post(
            reverse("paper_upload"),
            {"source": SimpleUploadedFile(name, raw), "markdown": "Câu 1. Khác"},
        )
        self.assertContains(response, "Chỉ chọn tệp hoặc dán nội dung")
        self.assertEqual(Quiz.objects.count(), before)

    def test_bulk_points_only_changes_the_selected_draft_section(self):
        self.publish()
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        version = self.quiz.paper_versions.first()
        before = deepcopy(version.data)
        url = reverse("paper_import_review", args=[self.quiz.code])
        response = self.client.post(
            url,
            {
                "action": "points",
                "revision": draft.revision,
                "part": "A",
                "points": "3,5",
            },
        )
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(
            next(q for qid, _, q in questions(draft.data) if qid == "A/A01")["points"],
            "3.50",
        )
        self.assertEqual(
            next(q for qid, _, q in questions(draft.data) if qid == "B/B01")["points"],
            "5",
        )
        version.refresh_from_db()
        self.assertEqual(version.data, before)
        self.client.post(
            url, {"action": "points", "revision": draft.revision - 1, "points": "1"}
        )
        draft.refresh_from_db()
        self.assertEqual(
            next(q for qid, _, q in questions(draft.data) if qid == "A/A01")["points"],
            "3.50",
        )


class QuizSampleTest(TestCase):
    """The samples teachers read on the page, paste and download."""

    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)

    def setUp(self):
        self.client.force_login(self.author)
        self.url = reverse("paper_samples")

    @staticmethod
    def items(data):
        return [
            (q["kind"], q.get("key"), q["body"])
            for s in data["sections"]
            for g in s["groups"]
            for q in g["questions"]
        ]

    def test_each_question_sample_makes_its_kind(self):
        self.assertEqual(set(QUESTIONS), set(KINDS))
        for kind in KINDS:
            with self.subTest(kind=kind):
                paper = sample_paper("question-" + kind.lower())
                self.assertEqual([q[0] for q in self.items(paper)], [kind])
        self.assertEqual(
            [q[0] for q in self.items(sample_paper("all-kinds"))], list(QUESTIONS)
        )

    def test_word_and_text_say_the_same(self):
        for slug, sample in SAMPLES.items():
            if "docx" not in dict(sample["files"]) or sample["group"] == KEYS:
                continue
            with self.subTest(slug=slug):
                text, warnings = read_docx(sample_file(slug, "docx")[0], None)
                plain = parse_markdown(sample_file(slug, "md")[0].decode())
                self.assertEqual(warnings, [])
                self.assertEqual(self.items(parse_markdown(text)), self.items(plain))
                self.assertFalse(
                    [
                        q
                        for s in plain["sections"]
                        for g in s["groups"]
                        for q in g["questions"]
                        if q.get("import_issues")
                    ]
                )

    def test_key_samples_fill_their_paper(self):
        for slug, count in (("key-list", 2), ("key-parts", 8)):
            source = SAMPLES[SAMPLES[slug]["pair"]]["source"]
            word = read_docx(sample_file(slug, "docx")[0], None)[0]
            read = []
            for key in (SAMPLES[slug]["source"], word):
                paper = parse_markdown(source)
                for section in paper["sections"]:
                    for group in section["groups"]:
                        for question in group["questions"]:
                            question.pop("key", None)
                self.assertEqual(len(apply_key(paper, key)), count)
                normalize_paper(paper)
                read.append(self.items(paper))
            self.assertEqual(*read)

    def test_every_sample_opens_and_downloads(self):
        for slug, sample in SAMPLES.items():
            with self.subTest(slug=slug):
                shown = self.client.get(self.url, {"sample": slug, "part": 1})
                self.assertContains(shown, f'data-sample="{slug}"')
                self.assertNotContains(shown, "<html")
                self.assertContains(
                    shown, "data-sample-link", len(SAMPLES) + bool(sample.get("pair"))
                )
                pasted = sample["source"] and sample["group"] != KEYS
                self.assertEqual(
                    "data-sample-use" in shown.content.decode(), bool(pasted)
                )
                for kind, _ in sample["files"]:
                    link = reverse("paper_sample", args=[kind]) + "?sample=" + slug
                    self.assertContains(shown, link)
                    reply = self.client.get(link)
                    self.assertEqual(reply.status_code, 200)
                    self.assertIn("attachment", reply["Content-Disposition"])
                    self.assertTrue(reply.content)
        self.assertContains(self.client.get(self.url), "<html")

    def test_unknown_sample_and_student(self):
        for url in (
            self.url + "?sample=none",
            reverse("paper_sample", args=["docx"]) + "?sample=none",
            reverse("paper_sample", args=["tex"]) + "?sample=question-mc",
        ):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_import_page_links_and_takes_a_sample(self):
        page = self.client.get(reverse("paper_upload"), {"sample": "question-tg"})
        self.assertContains(page, '?sample=independent" data-quiz-samples')
        self.assertContains(page, '?sample=key-parts" data-quiz-samples')
        self.assertContains(page, "Loại: Cụm đúng/sai")
        for slug in ("key-parts", "none"):
            page = self.client.get(reverse("paper_upload"), {"sample": slug})
            self.assertContains(page, "></textarea>")
