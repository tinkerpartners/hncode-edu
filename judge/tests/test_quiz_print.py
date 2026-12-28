"""Printing: what reaches the compiler, and that bad content stays contained."""

import base64
import io
import re
from unittest.mock import Mock, patch
from zipfile import ZipFile

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image

from judge.markdown import markdown
from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_tikz
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_print import document, escape, formula
from judge.views.quiz_paper import _save_image


def question(kind="MC", **extra):
    base = {
        "id": "1",
        "kind": kind,
        "points": "1",
        "body": "Chọn",
        "options": [{"id": x, "text": x * 3} for x in "abcd"],
        "key": ["b"],
    }
    return {**base, **extra}


def paper(*questions, prompt=""):
    group = {"id": "g", "title": "", "prompt": prompt, "questions": list(questions)}
    return {
        "sections": [
            {"id": "A", "title": "Phần I", "instructions": "", "groups": [group]}
        ]
    }


def write(data, **options):
    return document(data, "Đề thử", options, markdown, lambda token: None)


class PrintWriterTest(SimpleTestCase):
    def test_special_characters_are_text(self):
        self.assertEqual(escape("50% & #1_a"), r"50\% \& \#1\_a")
        tex = write(paper(question(body=r"Giá 5% \input{/etc/x} \end{document}")))[0]
        self.assertNotIn("\\input{", tex)
        self.assertEqual(tex.count("\\end{document}"), 1)

    def test_formula_is_kept_and_broken_one_is_contained(self):
        self.assertEqual(formula("x^2", False), r"\(x^2\)")
        self.assertIn("aligned", formula(r"\begin{align*}a&=b\end{align*}", True))
        for bad in (
            r"\frac{1",
            r"a}{b",
            r"\begin{cases}x",
            r"\left(x",
            r"\input{a}",
            r"\)x\(",
        ):
            self.assertTrue(formula(bad, False).startswith(r"\texttt{"), bad)
        self.assertEqual(
            formula("v = quãng đường", False), r"\(v = \text{quãng đường}\)"
        )

    def test_student_copy_never_shows_the_key(self):
        data = paper(
            question(),
            question("SA", id="2", key=[["BIMAT"]], options=[]),
            question("FB", id="3", body="Là [[1]].", key=[["BIMAT"]], options=[]),
            question("ES", id="4", key="BIMAT", explanation="BIMAT", options=[]),
        )
        tex = write(data, mode="paper", solutions=True)[0]
        self.assertNotIn("BIMAT", tex)
        self.assertIn("\\qgap{(1)}", tex)
        self.assertIn("BIMAT", write(data, mode="key", solutions=True)[0])

    def test_order_and_matching_do_not_print_in_answer_order(self):
        items = [{"id": f"i{n}", "text": f"muc{n}"} for n in range(5)]
        targets = [{"id": f"t{n}", "text": f"dich{n}"} for n in range(5)]
        data = paper(
            question("OR", options=items, key=[i["id"] for i in items]),
            question(
                "MT",
                id="2",
                options=items,
                targets=targets,
                key={f"i{n}": f"t{n}" for n in range(5)},
            ),
        )
        tex = write(data, mode="paper")[0]
        order = re.findall(r"muc(\d)", tex)[:5]
        self.assertNotEqual(order, sorted(order))
        places = re.findall(r"dich(\d)", tex)
        self.assertNotEqual(places, sorted(places))
        # The key speaks about the printed order.
        key = write(data, mode="key")[0]
        self.assertIn(" – ".join(str(order.index(str(n)) + 1) for n in range(5)), key)
        self.assertIn(
            ", ".join(f"{n + 1}–{'abcde'[places.index(str(n))]}" for n in range(5)), key
        )

    def test_missing_key_and_pending_drawing_are_reported(self):
        data = paper(question(key=[], body="[HÌNH TIKZ ab12-1]"))
        notes = " ".join(write(data, mode="both")[2])
        self.assertIn("Chưa có đáp án: câu 1", notes)
        self.assertIn("HÌNH TIKZ", notes)

    def test_marks_lead_back_to_the_question(self):
        tex, _, _, marks = write(paper(question(), question(id="2")))
        self.assertEqual([where for _, where in marks], ["0.0.0", "0.0.1"])
        self.assertTrue(tex.split("\n")[marks[1][0] - 1].startswith("%@0.0.1"))

    def test_table_and_underline(self):
        under = '<span style="text-decoration:underline">2</span>'
        prompt = f"| a | b |\n|---|---|\n| 1 | {under} |"
        tex = write(paper(question(), prompt=prompt))[0]
        self.assertIn("\\begin{tabular}{|c|c|}", tex)
        self.assertIn("\\uline{2}", tex)

    def test_choice_letters_are_not_smileys(self):
        self.assertIn("B) D:", markdown("A and B) D: x", emoticons=False))
        self.assertIn("big-emoji", markdown("A and B) x"))

    def test_empty_or_broken_paper(self):
        for bad in ({}, {"sections": []}, paper(), {"sections": [{"groups": 3}]}):
            with self.assertRaises(PaperError):
                write(bad)


@override_settings(QUIZ_TIKZ_URL="http://tex.invalid/")
@override_settings(QUIZ_JOBS_ASYNC=False)
class PrintViewTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def setUp(self):
        cache.clear()
        self.client.force_login(self.author)

    def send(self, data, want=""):
        reply = Mock(status_code=200)
        reply.json.return_value = {
            "pages": ["cA=="],
            "pdf": "cA==",
            "problems": [{"level": "error", "line": 10**6, "text": "x"}],
        }
        body = {
            "action": "print",
            "title": "Đề",
            "paper": data,
            "options": {},
            "want": want,
        }
        with patch.object(quiz_tikz.requests, "post", return_value=reply) as post:
            return self.post_json("save", body), post

    def picture(self, quiz):
        out = io.BytesIO()
        Image.new("RGBA", (40, 30)).save(out, "PNG")
        return _save_image(quiz, out.getvalue())

    def test_pdf_with_own_pictures_and_error_place(self):
        token = self.picture(self.quiz)
        response, post = self.send(paper(question(body=f"![]({token})")))
        self.assertEqual(response.status_code, 200, response.content[:300])
        sent = post.call_args.kwargs["json"]
        self.assertEqual((sent["engine"], sent["want"]), ("xelatex", "both"))
        self.assertEqual(len(sent["files"]), 2)
        raw = next(v for k, v in sent["files"].items() if k != "de-in.tex")
        picture = Image.open(io.BytesIO(base64.b64decode(raw)))
        self.assertEqual(picture.mode, "RGB")
        self.assertEqual(response.json()["problems"], [{"at": "0.0.0", "text": "x"}])

    def test_pictures_of_another_paper_are_not_printed(self):
        other = paper_tests.Quiz.objects.create(
            code="foreign", title="x", is_sectioned=True
        )
        token = self.picture(other)
        response, post = self.send(paper(question(body=f"![]({token})")))
        self.assertEqual(set(post.call_args.kwargs["json"]["files"]), {"de-in.tex"})
        self.assertIn("Có ảnh không còn trong đề.", response.json()["notes"])

    def test_source_download_needs_no_compiler(self):
        response, post = self.send(paper(question()), "tex")
        post.assert_not_called()
        archive = ZipFile(io.BytesIO(base64.b64decode(response.json()["zip"])))
        self.assertEqual(archive.namelist(), ["de-in.tex"])

    def test_only_editors(self):
        self.client.force_login(self.outside)
        response, post = self.send(paper(question()))
        self.assertEqual(response.status_code, 403)
        post.assert_not_called()
