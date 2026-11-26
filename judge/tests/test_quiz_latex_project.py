"""The LaTeX workspace: what is sent to the compiler and what comes back."""

import base64
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image

from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_tikz
from judge.utils.quiz_latex_import import LatexProject, read_latex, tidy_preamble
from judge.views.quiz_paper import _save_image

MAIN = r"""\documentclass{article}
\begin{document}
\begin{problem}{01}{One $x$}\end{problem}
\begin{solution}{01}{{{1}}}\end{solution}
\begin{problem}{02}{Two \begin{tikzpicture}\draw (0,0);\end{tikzpicture}}\end{problem}
\begin{solution}{02}{{{2}}}\end{solution}
\end{document}
"""


def picture(kind="PNG"):
    out = BytesIO()
    Image.new("RGB", (6, 6)).save(out, kind)
    return out.getvalue()


class ProjectImportTest(SimpleTestCase):
    def test_styles_and_bibliography_stay_with_the_project(self):
        out = BytesIO()
        with ZipFile(out, "w") as archive:
            archive.writestr("main.tex", MAIN)
            archive.writestr("my.sty", "% style")
            archive.writestr("refs.bib", "@book{a}")
            archive.writestr("notes.exe", "x")
        data, _ = read_latex("p.zip", out.getvalue(), None)
        self.assertEqual(
            set(data["_source"]["files"]), {"main.tex", "my.sty", "refs.bib"}
        )
        self.assertEqual(data["_source"]["main"], "main.tex")

    def test_drawing_keeps_its_name_when_other_text_changes(self):
        first = LatexProject({"main.tex": MAIN}, None).parse()["_tikz"]
        second = LatexProject({"main.tex": MAIN.replace("One", "Uno")}, None).parse()
        self.assertEqual(list(first), list(second["_tikz"]))
        third = LatexProject({"main.tex": MAIN.replace("(0,0)", "(1,1)")}, None).parse()
        self.assertNotEqual(list(first), list(third["_tikz"]))


class AnswerSheetTest(SimpleTestCase):
    def test_option_clash_is_repaired_without_moving_lines(self):
        source = (
            "\\documentclass{article}\n\\usepackage{tcolorbox}\n"
            "\\usepackage[most]{tcolorbox}\n\\usepackage[table]{xcolor}\n"
            "\\begin{document}\\end{document}"
        )
        tidy = tidy_preamble(source)
        self.assertEqual(tidy.count("\n"), source.count("\n"))
        self.assertIn("\\PassOptionsToPackage{most}{tcolorbox}", tidy)
        self.assertIn("\\PassOptionsToPackage{table}{xcolor}", tidy)
        self.assertEqual(tidy_preamble(tidy), tidy)

    def read(self, stem, solution):
        source = MAIN.replace("One $x$", stem).replace("{{{1}}}", solution)
        data = LatexProject({"main.tex": source}, None).parse()
        return data["sections"][0]["groups"][0]["questions"][0]

    def test_every_answer_box_is_graded(self):
        q = self.read("Dates", r"Day {{{14}}} Month {{{9}}}")
        self.assertEqual((q["kind"], q["key"]), ("FB", [["14"], ["9"]]))
        self.assertTrue(q["body"].endswith("Day [[1]] Month [[2]]"))

    def test_one_box_stays_a_plain_answer(self):
        q = self.read("Height", "{{{17}}} cm")
        self.assertEqual((q["kind"], q["key"]), ("NU", "17"))

    def test_ruled_table_becomes_a_table(self):
        q = self.read(
            r"T \renewcommand{\arraystretch}{1.3}\begin{tabular}{|c|c|}\hline"
            r"\textbf{A} & $|x|$ \\ \hline 1 & 2 \\ \hline\end{tabular}",
            "{{{1}}}",
        )
        self.assertIn(r"| **A** | $\vert x\vert $ |", q["body"])
        self.assertIn("| 1 | 2 |", q["body"])
        self.assertNotIn("import_issues", q)

    def test_letters_follow_the_drawing(self):
        drawing = "".join(r"\node {%s};" % x for x in "ABCDEFGH")
        q = self.read(r"\begin{tikzpicture}%s\end{tikzpicture}" % drawing, "{{{G}}}")
        self.assertEqual(len(q["options"]), 8)


@override_settings(QUIZ_TIKZ_URL="http://tex.invalid/")
@override_settings(QUIZ_JOBS_ASYNC=False)
class ProjectCompileTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def setUp(self):
        cache.clear()
        self.client.force_login(self.author)

    def body(self, **source):
        return {
            "action": "compile",
            "paper": {
                "_source": {
                    "main": "main.tex",
                    "files": {"main.tex": MAIN},
                    "images": {},
                    **source,
                }
            },
        }

    def send(self, body, **answer):
        reply = Mock(status_code=200)
        reply.json.return_value = {
            "pages": [base64.b64encode(picture()).decode()],
            "problems": [],
            "boxes": [],
            "files": ["main.tex"],
            "sizes": [[595, 842]],
            **answer,
        }
        with patch.object(quiz_tikz.requests, "post", return_value=reply) as post:
            return self.post_json("save", body), post

    def test_sends_files_and_own_pictures_in_the_promised_format(self):
        token = _save_image(self.quiz, picture("WEBP"))
        response, post = self.send(
            self.body(
                files={"main.tex": MAIN, "my.sty": "% s"},
                images={"images/a.png": token, "b.jpg": token},
            )
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        sent = post.call_args.kwargs["json"]
        self.assertEqual(
            set(sent["files"]), {"main.tex", "my.sty", "images/a.png", "b.jpg"}
        )
        for name, kind in (("images/a.png", "PNG"), ("b.jpg", "JPEG")):
            raw = base64.b64decode(sent["files"][name])
            self.assertEqual(Image.open(BytesIO(raw)).format, kind)
        self.assertEqual((sent["main"], sent["engine"]), ("main.tex", "pdflatex"))
        self.assertEqual(set(sent), {"mode", "main", "engine", "want", "files"})

    def test_unicode_packages_choose_xelatex(self):
        source = MAIN.replace(
            "\\begin{document}", "\\usepackage{fontspec}\\begin{document}", 1
        )
        response, _ = self.send(self.body(files={"main.tex": source}))
        self.assertEqual(response.json()["engine"], "xelatex")

    def test_enclosing_zip_folder_resolves_styles_and_maps_source_locations(self):
        response, post = self.send(
            self.body(
                main="exam/main.tex",
                files={"exam/main.tex": MAIN, "exam/local.sty": "% style"},
            ),
            files=["main.tex"],
            problems=[
                {"file": "main.tex", "line": 3, "text": "Issue", "level": "error"}
            ],
        )
        self.assertEqual(response.status_code, 200)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["main"], "main.tex")
        self.assertEqual(set(sent["files"]), {"main.tex", "local.sty"})
        self.assertEqual(response.json()["files"], ["exam/main.tex"])
        self.assertEqual(response.json()["problems"][0]["file"], "exam/main.tex")

    def test_pictures_of_another_paper_are_not_sent(self):
        other = paper_tests.Quiz.objects.create(
            code="foreign", title="x", is_sectioned=True
        )
        token = _save_image(other, picture())
        _, post = self.send(self.body(images={"a.png": token}))
        self.assertEqual(set(post.call_args.kwargs["json"]["files"]), {"main.tex"})

    def test_unsafe_projects_are_refused_before_the_service(self):
        bad = (
            {"files": {}},
            {"files": {"../main.tex": MAIN}},
            {"files": {"/main.tex": MAIN}},
            {"files": {".hidden.tex": MAIN}},
            {"files": {"a/.x/main.tex": MAIN}},
            {"files": {"main.tex": MAIN, "run.sh": "x"}},
            {"files": {"main.tex": "x" * 400001}},
            {"files": {"only.sty": "x"}},
            {"images": {"../a.png": "asset:" + "a" * 36}},
            {"images": {"a.png": "file:///etc/passwd"}},
        )
        for source in bad:
            response, post = self.send(self.body(**source))
            self.assertEqual(response.status_code, 400, source)
            post.assert_not_called()

    def test_only_editors_and_one_run_at_a_time(self):
        cache.add(f"quiz-tikz:{self.author.pk}", 1, 60)
        response, post = self.send(self.body())
        self.assertEqual(response.status_code, 400)
        post.assert_not_called()
        cache.clear()
        self.client.force_login(self.outside)
        response, post = self.send(self.body())
        self.assertEqual(response.status_code, 403)
        post.assert_not_called()

    def test_failed_service_gives_a_plain_message(self):
        reply = Mock(status_code=400)
        reply.json.return_value = {"error": "ValueError"}
        with patch.object(quiz_tikz.requests, "post", return_value=reply):
            response = self.post_json("save", self.body())
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("ValueError", response.json()["error"])
        # The lock is released, so the next run is not blocked.
        self.assertEqual(self.send(self.body())[0].status_code, 200)
