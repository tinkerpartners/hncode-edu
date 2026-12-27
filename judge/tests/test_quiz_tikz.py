import base64
from io import BytesIO
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.core.cache import cache
from PIL import Image

from judge.models import QuizPaperAsset
from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_tikz
from judge.utils.quiz_latex_import import LatexProject
from judge.utils.quiz_paper import normalize_question

TEX = r"""\documentclass{article}
\usepackage{tikz}
\newtcolorbox{problem}[2][]{title={Problem #2}}
\begin{document}
\newcommand{\Cube}[1]{\begin{tikzpicture}\draw (0,0) -- (#1,1);\end{tikzpicture}}
\begin{problem}{01}{Look \Cube{2} and \tikz[scale=2]{\draw (0,0);} and \tikz \draw (0,0) -- (1,1);}\end{problem}
\begin{proof}See \begin{tikzpicture}\begin{tikzpicture}\end{tikzpicture}\end{tikzpicture}\end{proof}
\begin{solution}{01}{{{4}}}\end{solution}
\begin{problem}{02}{Pick \\
\begin{tikzpicture}\node {A};\end{tikzpicture}}\end{problem}
\begin{solution}{02}{{{A}}}\end{solution}
\end{document}
"""


def png():
    out = BytesIO()
    Image.new("RGB", (4, 4)).save(out, "PNG")
    return out.getvalue()


def project():
    return LatexProject({"main.tex": TEX}, None)


class DrawingScanTest(SimpleTestCase):
    def test_every_drawing_becomes_one_mark(self):
        data = project().parse()
        one, two = [
            q for s in data["sections"] for g in s["groups"] for q in g["questions"]
        ]
        self.assertEqual(len(data["_tikz"]), 5)
        self.assertEqual(len(quiz_tikz.MARK.findall(one["body"])), 3)
        self.assertEqual(len(quiz_tikz.MARK.findall(one["explanation"])), 1)
        self.assertEqual(len(quiz_tikz.MARK.findall(two["body"])), 1)
        self.assertNotIn("newcommand", one["body"])
        self.assertEqual(list(data["_tikz"].values())[0], r"\Cube{2}")

    def test_missing_solution_drawing_does_not_stop_the_exam(self):
        item = normalize_question(
            {
                "id": "1",
                "kind": "NU",
                "body": "x",
                "key": "1",
                "explanation": "[HÌNH TIKZ abcd-1]",
            }
        )
        self.assertEqual(item["explanation"], "[Hình trong lời giải chưa dựng]")

    def test_document_wraps_only_the_wanted_drawing(self):
        source, drawings, _ = project().expanded()
        tex, ranges, order = quiz_tikz.document(source, drawings, {1: r"\tikz{X}"})
        self.assertEqual((order, list(ranges)), ([1], [1]))
        self.assertEqual(tex.count(r"\begin{quizdraw}"), 1)
        self.assertIn(r"\begin{quizdraw}\tikz{X}\end{quizdraw}", tex)
        self.assertIn(r"\newcommand{\Cube}", tex)
        self.assertNotIn("\x01", tex)

    def test_errors_belong_to_their_drawing(self):
        source, drawings, _ = project().expanded()
        codes = {0: "good", 1: "bad"}
        _, ranges, _ = quiz_tikz.document(source, drawings, codes)
        errors = [{"line": ranges[1][0], "text": "Undefined control sequence."}]
        outcomes = (
            [([b"a", b"b"], errors, False)],
            # A run that stops early is repeated without the broken drawing.
            [([], errors, False), ([b"a"], [], False)],
        )
        for outcome in outcomes:
            with patch.object(quiz_tikz, "compile_pages", side_effect=outcome):
                images, problems = quiz_tikz.render(source, drawings, dict(codes))
            self.assertEqual((images, list(problems)), ({0: b"a"}, [1]))


@override_settings(QUIZ_JOBS_ASYNC=False)
class DrawingViewTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)

    def setUp(self):
        cache.clear()
        paper_tests.PaperContestTest.setUp(self)

    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def body(self, ids=None):
        data = project().parse()
        return {
            "action": "tikz",
            "ids": ids or list(data["_tikz"]),
            "paper": {"_source": data["_source"], "_tikz": data["_tikz"]},
        }

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_repeat_reuses_assets_but_changed_context_recompiles(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "pages": [base64.b64encode(png()).decode()] * 5,
            "errors": [],
        }
        with patch.object(quiz_tikz.requests, "post", return_value=response) as post:
            first = self.post_json("save", self.body()).json()
            count = QuizPaperAsset.objects.count()
            second = self.post_json("save", self.body()).json()
            self.assertEqual(second["images"], first["images"])
            self.assertEqual(second["cached"], 5)
            self.assertEqual(QuizPaperAsset.objects.count(), count)
            self.assertEqual(post.call_count, 1)
            body = self.body()
            source = body["paper"]["_source"]
            source["files"][source["main"]] = source["files"][source["main"]].replace(
                "{article}", "{article}\n\\def\\scale{2}"
            )
            changed = self.post_json("save", body)
            self.assertEqual(changed.status_code, 200, changed.content[:300])
            self.assertEqual(changed.json()["cached"], 0)
            self.assertEqual(post.call_count, 2)

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_deleted_cached_picture_is_rebuilt(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "pages": [base64.b64encode(png()).decode()] * 5,
            "errors": [],
        }
        with patch.object(quiz_tikz.requests, "post", return_value=response) as post:
            first = self.post_json("save", self.body()).json()
            token = next(iter(first["images"].values())).removeprefix("asset:")
            QuizPaperAsset.objects.filter(token=token).delete()
            second = self.post_json("save", self.body())
            self.assertEqual(second.status_code, 200)
            self.assertEqual(second.json()["cached"], 0)
            self.assertEqual(post.call_count, 2)

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_failure_is_not_cached(self):
        bad = Mock(status_code=503)
        good = Mock(status_code=200)
        good.json.return_value = {
            "pages": [base64.b64encode(png()).decode()] * 5,
            "errors": [],
        }
        with patch.object(quiz_tikz.requests, "post", side_effect=[bad, good]) as post:
            first = self.post_json("save", self.body())
            self.assertEqual(first.status_code, 400)
            self.assertIn("error", first.json())
            second = self.post_json("save", self.body())
            self.assertEqual(len(second.json()["images"]), 5)
            self.assertEqual(post.call_count, 2)

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_rendered_drawings_become_private_pictures(self):
        page = base64.b64encode(png()).decode()
        answer = Mock(status_code=200)
        answer.json.return_value = {"pages": [page] * 5, "errors": []}
        before = QuizPaperAsset.objects.count()
        with patch.object(quiz_tikz.requests, "post", return_value=answer) as post:
            response = self.post_json("save", self.body())
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(len(response.json()["images"]), 5)
        self.assertEqual(QuizPaperAsset.objects.count(), before + 5)
        self.assertEqual(set(post.call_args.kwargs["json"]), {"tex", "files"})

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_refuses_other_sources_and_other_people(self):
        with patch.object(quiz_tikz.requests, "post") as post:
            for ids in (["zzzz-1"], ["x"], "x"):
                response = self.post_json("save", self.body(ids))
                self.assertEqual(response.status_code, 400)
            self.client.force_login(self.outside)
            self.assertEqual(self.post_json("save", self.body()).status_code, 403)
        post.assert_not_called()

    @override_settings(QUIZ_TIKZ_URL="")
    def test_without_the_service_the_teacher_is_told(self):
        with patch.dict(quiz_tikz.os.environ, {"QUIZ_TIKZ_URL": ""}):
            response = self.post_json("save", self.body())
            self.assertEqual(response.status_code, 400)
            self.assertIn("dán", response.json()["error"])
            self.assertNotContains(self.client.get(self.route("edit")), "data-draw=")

    @override_settings(QUIZ_TIKZ_URL="http://tikz.invalid/")
    def test_own_drawing_needs_no_project(self):
        page = base64.b64encode(png()).decode()
        answer = Mock(status_code=200)
        answer.json.return_value = {"pages": [page], "errors": []}
        code = r"\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}"
        body = {
            "action": "tikz",
            "ids": ["ve00-1"],
            "paper": {"_tikz": {"ve00-1": code}},
        }
        with patch.object(quiz_tikz.requests, "post", return_value=answer) as post:
            response = self.post_json("save", body)
            self.assertEqual(response.status_code, 200, response.content[:300])
            self.assertEqual(list(response.json()["images"]), ["ve00-1"])
            sent = post.call_args.kwargs["json"]
            self.assertIn(code, sent["tex"])
            self.assertIn("tkz-tab", sent["tex"])
            self.assertEqual(sent["files"], {})
            post.reset_mock()
            mixed = {**body, "ids": ["ve00-1", "abcd-1"]}
            empty = {**body, "paper": {"_tikz": {"ve00-1": " "}}}
            for bad in (mixed, empty, {**body, "ids": [1]}, {**body, "paper": []}):
                self.assertEqual(self.post_json("save", bad).status_code, 400)
            self.client.force_login(self.outside)
            self.assertEqual(self.post_json("save", body).status_code, 403)
            post.assert_not_called()
