import io
import json
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from judge.models import Quiz, QuizPaperDraft
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_latex_examples import LATEX_MAIN, latex_project
from judge.utils.quiz_latex_import import LatexProject, project_files, read_latex
from judge.utils.quiz_paper import PaperError, make_layout, normalize_paper, score


def archive(files):
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as zipped:
        for name, value in files.items():
            zipped.writestr(name, value)
    return output.getvalue()


class LatexImportTests(SimpleTestCase):
    def test_picture_centered_in_display_math_is_an_image_not_katex(self):
        source = r"\begin{problem}{01}Picture $$\includegraphics[height=3cm]{images/a.png}$$ and $x+1$.\end{problem}"
        project = LatexProject(
            {"main.tex": source},
            None,
            {"images/a.png": "asset:11111111-1111-1111-1111-111111111111"},
        )
        question = project.parse()["sections"][0]["groups"][0]["questions"][0]
        self.assertIn("![Hình minh họa](asset:", question["body"])
        self.assertIn("$x+1$", question["body"])
        self.assertNotIn(r"\includegraphics", question["body"])
        self.assertNotIn("$$", question["body"])
        mixed = LatexProject(
            {
                "main.tex": source.replace(
                    r"$$\includegraphics", r"$$x+\includegraphics"
                )
            },
            None,
        ).parse()
        self.assertTrue(
            any(
                "lẫn trong công thức" in issue
                for issue in mixed["sections"][0]["groups"][0]["questions"][0][
                    "import_issues"
                ]
            )
        )

    def test_enumitem_labels_and_unstructured_answer_prose_are_retained_separately(
        self,
    ):
        source = r"""\begin{problem}{01}
First question.
\begin{enumerate} [label=\bf (\alph*)]
\item Part one. \begin{itemize}\item Nested fact.\end{itemize}
\item Part two.
\end{enumerate}
\end{problem}
(a) The expected answer is 10.
(b) The expected answer is 537 minutes.
\newpage
\begin{problem}{02}Second question.\end{problem}
"""
        paper, _ = read_latex("main.tex", source.encode(), self.fail)
        one, two = [g["questions"][0] for g in paper["sections"][0]["groups"]]
        self.assertIn("**(a)** Part one", one["body"])
        self.assertIn("**(b)** Part two", one["body"])
        self.assertNotIn(r"\alph", one["body"])
        self.assertNotIn("537", one["body"])
        self.assertIn("537 minutes", one["explanation"])
        self.assertIn("answer is 10", one["explanation"])
        self.assertIsNone(one["key"])
        self.assertTrue(one["import_issues"])
        self.assertEqual(two["explanation"], "")
        malformed = source.replace(r"label=\bf (\alph*)", "start=" + "9" * 5000)
        bounded, _ = read_latex("main.tex", malformed.encode(), self.fail)
        self.assertTrue(
            any(
                "Số bắt đầu" in issue
                for issue in bounded["sections"][0]["groups"][0]["questions"][0][
                    "import_issues"
                ]
            )
        )

    def test_finder_sidecars_are_not_parsed_as_tex_or_images(self):
        files = {
            "main.tex": LATEX_MAIN,
            "__MACOSX/._main.tex": b"\x00\x05\xff\xfe",
            "__MACOSX/images/._plot.png": b"not an image",
            "images/._plot.png": b"metadata",
            "images/.DS_Store": b"metadata",
        }
        for name in ("bundle.zip", "nested.zip"):
            with self.subTest(name=name):
                packed = (
                    files
                    if name == "bundle.zip"
                    else {"project/" + k: v for k, v in files.items()}
                )
                readable, sources = project_files(name, archive(packed))
                expected = "main.tex" if name == "bundle.zip" else "project/main.tex"
                self.assertEqual(set(readable), {expected})
                self.assertEqual(set(sources), {expected})
                paper, _ = read_latex(name, archive(packed), self.fail)
                self.assertEqual(normalize_paper(paper)[1], 4)

    def test_sidecar_filter_does_not_bypass_zip_path_and_link_checks(self):
        for name in ("__MACOSX/../../main.tex", "../._main.tex"):
            with self.subTest(name=name), self.assertRaises(PaperError):
                project_files(
                    "bundle.zip", archive({"main.tex": LATEX_MAIN, name: b"metadata"})
                )
        linked = ZipInfo("__MACOSX/._main.tex")
        linked.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(PaperError):
            project_files(
                "bundle.zip", archive({"main.tex": LATEX_MAIN, linked: b"main.tex"})
            )

    def test_sample_and_multifile_project_have_identical_scoring(self):
        results = []
        for filename, raw in (
            ("main.tex", LATEX_MAIN.encode()),
            ("project.zip", latex_project()),
        ):
            paper, warnings = read_latex(filename, raw, self.fail)
            normalized, count, total = normalize_paper(paper)
            self.assertFalse(warnings)
            self.assertEqual(count, 4)
            self.assertEqual(total, 10)
            self.assertEqual(len(normalized["sections"][1]["groups"]), 1)
            self.assertIn("Lan goes", normalized["sections"][1]["groups"][0]["prompt"])
            question = normalized["sections"][0]["groups"][0]["questions"][0]
            self.assertIn(r"$\frac{1}{2}", question["body"])
            self.assertEqual(score(question, ["b"]), 2)
            self.assertEqual(score(question, ["a"]), 0)
            self.assertEqual(make_layout(normalized, 42), make_layout(normalized, 42))
            results.append(normalized)
            source = paper["sections"][0]["groups"][0]["questions"][0]["source"]
            self.assertEqual(
                source["file"],
                "main.tex" if filename.endswith(".tex") else "questions.tex",
            )
            self.assertGreater(source["line"], 0)
        self.assertEqual(results[0], results[1])

    def test_ex_test_choices_and_short_answers(self):
        source = r"""\begin{ex}
Choose $x$.
\choice{$0$}{\True $1$}{$2$}{$3$}
\loigiai{Use $x=1$.}
\end{ex}
\begin{ex}
Evaluate each statement.
\choiceTF{\True One is odd.}{Two is odd.}{\True Three is odd.}{Four is odd.}
\end{ex}
\begin{ex}
Name the capital.
\shortans{Hanoi}
\end{ex}"""
        paper, _ = read_latex("test.tex", source.encode(), self.fail)
        normalized, count, _ = normalize_paper(paper)
        self.assertEqual(count, 3)
        questions = [
            group["questions"][0] for group in normalized["sections"][0]["groups"]
        ]
        self.assertEqual(questions[0]["key"], ["b"])
        self.assertEqual(questions[1]["kind"], "TG")
        self.assertEqual(
            questions[1]["key"], {"a": True, "b": False, "c": True, "d": False}
        )
        self.assertEqual(questions[2]["key"], [["Hanoi"]])

    def test_project_rejects_unsafe_duplicate_symlink_and_large_entries(self):
        for files in (
            {"../main.tex": LATEX_MAIN},
            {"/main.tex": LATEX_MAIN},
            {"C:/main.tex": LATEX_MAIN},
            {"main.tex": "x" * (400001)},
        ):
            with self.subTest(names=list(files)), self.assertRaises(PaperError):
                project_files("p.zip", archive(files))
        entry = ZipInfo("linked.tex")
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(PaperError):
            project_files("p.zip", archive({entry: "main.tex"}))
        with self.assertRaises(PaperError):
            project_files("p.zip", b"invalid zip")

    def test_simple_macros_are_expanded_without_running_tex(self):
        source = r"""\documentclass{exam}
\newcommand{\R}{\mathbb{R}}
\newcommand{\twice}[1]{2#1}
\begin{document}
\question Is $x\in\R$ and $\twice{x}$ defined?
\begin{choices}\CorrectChoice Yes\choice No\end{choices}
\end{document}"""
        paper, _ = read_latex("p.tex", source.encode(), self.fail)
        normalized, _, _ = normalize_paper(paper)
        body = normalized["sections"][0]["groups"][0]["questions"][0]["body"]
        self.assertIn(r"\mathbb{R}", body)
        self.assertIn("$2x$", body)

    def test_recursive_macro_is_rejected(self):
        source = r"\newcommand{\cycle}{\cycle}\question $\cycle$"
        with self.assertRaises(PaperError):
            read_latex("p.tex", source.encode(), self.fail)

    def test_include_and_macro_expansion_have_size_limits(self):
        files = {
            f"q{i}.tex": r"\input{q" + str(i + 1) + r"}\input{q" + str(i + 1) + "}"
            for i in range(12)
        }
        files["q12.tex"] = r"\question " + "x" * 1000
        with self.assertRaises(PaperError):
            read_latex("p.zip", archive(files), self.fail, main="q0.tex")
        macro = (
            r"\newcommand{\many}[1]{"
            + "#1" * 1000
            + r"}\question \many{"
            + "x" * 1000
            + "}"
        )
        with self.assertRaises(PaperError):
            read_latex("p.tex", macro.encode(), self.fail)

    def test_graphicspath_resolves_root_relative_images(self):
        source = r"\graphicspath{{images/}}\begin{document}\question See \includegraphics{chart}\end{document}"
        project = LatexProject(
            {"main.tex": source},
            "main.tex",
            {"images/chart.png": "asset:12345678-1234-1234-1234-123456789012"},
        )
        paper = project.parse()
        self.assertNotIn(
            "import_issues", paper["sections"][0]["groups"][0]["questions"][0]
        )

    def test_include_cycle_and_missing_file_fail_explicitly(self):
        for source in (
            r"\input{missing}",
            r"\input{main}",
            r"\input{../../outside}",
        ):
            with self.subTest(source=source), self.assertRaises(PaperError):
                read_latex("main.tex", source.encode(), self.fail)

    def test_multiple_mains_require_explicit_selection(self):
        raw = archive({"one.tex": LATEX_MAIN, "two.tex": LATEX_MAIN})
        with self.assertRaises(PaperError):
            read_latex("p.zip", raw, self.fail)
        paper, _ = read_latex("p.zip", raw, self.fail, main="two.tex")
        self.assertEqual(paper["_source"]["main"], "two.tex")

    def test_comments_do_not_supply_questions_or_answers(self):
        paper, _ = read_latex(
            "p.tex",
            (
                r"% \question hidden"
                + "\n"
                + r"\question 50\% of one? \begin{choices}\choice A\CorrectChoice B\end{choices}"
            ).encode(),
            self.fail,
        )
        normalized, count, _ = normalize_paper(paper)
        self.assertEqual(count, 1)
        self.assertIn(
            "50%", normalized["sections"][0]["groups"][0]["questions"][0]["body"]
        )

    def test_unknown_commands_are_preserved_and_require_review(self):
        paper, _ = read_latex("p.tex", rb"\question \custom{Content}", self.fail)
        q = paper["sections"][0]["groups"][0]["questions"][0]
        self.assertIn(r"\custom", q["body"])
        self.assertTrue(q["import_issues"])
        with self.assertRaises(PaperError):
            normalize_paper(paper)

    def test_images_follow_the_included_file_location(self):
        raw = archive(
            {
                "main.tex": r"\documentclass{exam}\begin{document}\input{parts/q}\end{document}",
                "parts/q.tex": r"\question Look. \includegraphics{figure}\begin{choices}\choice A\CorrectChoice B\end{choices}",
                "parts/figure.png": b"image bytes",
            }
        )
        saved = []

        def save(content):
            saved.append(content)
            return "asset:12345678-1234-1234-1234-123456789012"

        paper, _ = read_latex("p.zip", raw, save)
        normalized, _, _ = normalize_paper(paper)
        self.assertEqual(saved, [b"image bytes"])
        self.assertIn(
            "asset:", normalized["sections"][0]["groups"][0]["questions"][0]["body"]
        )


class LatexWorkflowTests(TestCase):
    """Use the same fixtures and exercise new entry points through Django."""

    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    setUp = paper_tests.PaperContestTest.setUp
    route = paper_tests.PaperContestTest.route

    def test_upload_project_then_prepare_once_and_assign(self):
        response = self.client.post(
            reverse("paper_upload"),
            {
                "title": "LaTeX QA",
                "source": SimpleUploadedFile("project.zip", latex_project()),
            },
        )
        self.assertEqual(response.status_code, 302)
        quiz = Quiz.objects.get(title="LaTeX QA")
        draft = quiz.paper_draft
        self.assertIn("_source", draft.data)
        self.assertFalse(quiz.paper_versions.exists())
        response = self.client.get(reverse("paper_edit", args=[quiz.code]))
        self.assertContains(response, 'data-scope="l"')
        self.assertContains(response, "paper-preview-dialog")
        body = {
            "title": quiz.title,
            "description": "",
            "action": "prepare",
            "paper": draft.data,
            "revision": draft.revision,
            "settings": {},
        }
        response = self.client.post(
            reverse("paper_save", args=[quiz.code]),
            body,
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        version_id = response.json()["version_id"]
        body["revision"] = response.json()["revision"]
        again = self.client.post(
            reverse("paper_save", args=[quiz.code]),
            body,
            content_type="application/json",
        )
        self.assertEqual(again.json()["version_id"], version_id)
        self.assertEqual(quiz.paper_versions.count(), 1)
        published = quiz.paper_versions.get()
        self.assertNotIn("_source", published.data)
        self.client.post(
            reverse("paper_assign", args=[quiz.code]),
            {"target": "practice", "version_id": version_id},
        )
        self.assertEqual(quiz.practice_delivery.version_id, version_id)

    def test_manifest_and_source_reparse_are_private(self):
        response = self.client.post(
            reverse("paper_project_manifest"),
            {
                "source": SimpleUploadedFile("p.zip", latex_project()),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["candidates"], ["main.tex"])
        paper, _ = read_latex("p.tex", LATEX_MAIN.encode(), self.fail)
        source = paper["_source"]
        source["files"]["p.tex"] = source["files"]["p.tex"].replace(
            "by bus", "by train"
        )
        response = self.client.post(
            self.route("import"), {"latex_source": json.dumps(source)}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIn(
            "by train", response.json()["paper"]["sections"][1]["groups"][0]["prompt"]
        )
        self.assertEqual(
            QuizPaperDraft.objects.get(quiz=self.quiz).data, {"sections": []}
        )
        self.client.force_login(self.student)
        self.assertEqual(
            self.client.post(
                self.route("import"), {"latex_source": json.dumps(source)}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse("paper_project_manifest")).status_code, 403
        )

    def test_manual_feedback_uses_existing_attempt_and_result_permissions(self):
        from judge.models import QuizPaperSession
        from judge.utils.quiz_paper_import import parse_markdown

        body = {
            "title": self.quiz.title,
            "description": "",
            "action": "prepare",
            "paper": parse_markdown("Câu 1. Explain.\nLoại: Tự luận\nĐiểm: 1"),
            "revision": 0,
            "settings": {"correctness": True},
        }
        response = self.client.post(
            self.route("save"), body, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        self.client.post(self.route("assign"), {"target": "practice"})
        self.client.force_login(self.student)
        self.client.post(self.route("begin"))
        session = QuizPaperSession.objects.get(attempt__quiz=self.quiz)
        response = self.client.post(
            self.route("work", session.pk),
            {
                "revision": 0,
                "answers": {"I/1": "A reason."},
                "submit": True,
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.client.force_login(self.author)
        session.refresh_from_db()
        response = self.client.post(
            self.route("manual", session.pk),
            {
                "I/1": "1",
                "revision": session.revision,
                "comment_I/1": "Giải thích rõ ràng.",
            },
        )
        self.assertEqual(response.status_code, 302)
        session.refresh_from_db()
        self.assertEqual(session.results["comments"]["I/1"], "Giải thích rõ ràng.")
        self.assertEqual(session.results["grading_log"][0]["user"], self.author.pk)
        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(self.route("result", session.pk)), "Giải thích rõ ràng."
        )
        self.assertEqual(
            self.client.get(self.route("manual", session.pk)).status_code, 403
        )

    def test_active_legacy_contest_requires_a_pinned_version_before_republishing(self):
        from judge.models import ContestProblem
        from django.utils import timezone

        body = {
            "title": self.quiz.title,
            "description": "",
            "action": "prepare",
            "paper": read_latex("p.tex", LATEX_MAIN.encode(), self.fail)[0],
            "revision": 0,
            "settings": {},
        }
        response = self.client.post(
            self.route("save"), body, content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        ContestProblem.objects.create(
            contest=self.contest, quiz=self.quiz, points=10, order=1
        )
        self.contest.start_time = timezone.now() - timezone.timedelta(minutes=1)
        self.contest.save(update_fields=["start_time"])
        body.update(title="Changed", revision=response.json()["revision"])
        response = self.client.post(
            self.route("save"), body, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.quiz.paper_versions.count(), 1)
