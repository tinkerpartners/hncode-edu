import io
from zipfile import ZipFile

from django.test import SimpleTestCase

from judge.utils.quiz_latex_import import read_latex, project_files, MAX_SOURCE
from judge.utils.quiz_paper import PaperError, normalize_paper


def source(content):
    return (
        r"\documentclass{article}\usepackage{thinkmath-contest}\begin{document}"
        + content
        + r"\end{document}"
    )


def question(body, answer, number="1", kind="fill blank", points="5"):
    return (
        r"\begin{tmquestion}{"
        + number
        + "}{level 5, "
        + kind
        + ", "
        + points
        + " pt}"
        + body
        + r"\begin{tmanswer}"
        + answer
        + r"\end{tmanswer}\end{tmquestion}"
    )


def parse(text):
    data, _ = read_latex(
        "main.tex",
        source(text).encode(),
        lambda _: "asset:11111111-1111-1111-1111-111111111111",
    )
    return data


class ThinkMathImportTest(SimpleTestCase):
    def test_fill_slots_keep_order_points_and_answers_private(self):
        data = parse(
            question(
                r"Tính $1/3+1/4$.\begin{tmfillprompt}A=\tmfrac{\tmblank{}}{\tmblank{}}\end{tmfillprompt}",
                r"A=\tmfrac{\tmblank{7}}{\tmblank{12}}",
            )
        )
        q = data["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["key"], [["7"], ["12"]])
        self.assertEqual(q["kind"], "FB")
        self.assertEqual(q["points"], "5")
        self.assertIn("([[1]])/([[2]])", q["body"])
        self.assertNotIn("12", q["body"])
        self.assertEqual(normalize_paper(data)[1], 1)

    def test_choices_and_solutions_are_separated(self):
        data = parse(
            question(
                r"Choose.\begin{tmnote}NOTE_SECRET\end{tmnote}\begin{tmsolution}SOLUTION_SECRET\end{tmsolution}\begin{tmchoices}\tmchoice{A}First\tmchoice{B}Second\end{tmchoices}",
                "B",
                kind="multiple choice",
            )
        )
        q = data["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(q["key"], ["b"])
        self.assertEqual(
            q["options"], [{"id": "a", "text": "First"}, {"id": "b", "text": "Second"}]
        )
        self.assertNotIn("SECRET", q["body"])
        self.assertIn("NOTE_SECRET", q["explanation"])
        self.assertIn("SOLUTION_SECRET", q["explanation"])

    def test_missing_images_are_explicit_and_block_release(self):
        data = parse(
            question(
                r"See \tmimage{images/a.png}{0.42}{\tmsrc{https://example.com/image (2).png}}\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                r"\tmblank{13}",
            )
        )
        q = data["sections"][0]["groups"][0]["questions"][0]
        self.assertIn("[Cần bổ sung ảnh images/a.png]", q["body"])
        self.assertIn("image%20%282%29.png", q["body"])
        self.assertTrue(q.pop("import_issues"))
        with self.assertRaises(PaperError):
            normalize_paper(data)

    def test_inline_missing_image_placeholder_is_flagged(self):
        data = parse(
            question(
                r"\tmmissingimage{1}\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                r"\tmblank{12}",
            )
        )
        self.assertTrue(
            data["sections"][0]["groups"][0]["questions"][0]["import_issues"]
        )

    def test_answer_count_mismatch_does_not_invent_values(self):
        data = parse(
            question(
                r"Tính.\begin{tmfillprompt}\tmblank{} và \tmblank{}\end{tmfillprompt}",
                r"\tmblank{99}",
            )
        )
        q = data["sections"][0]["groups"][0]["questions"][0]
        self.assertIsNone(q["key"])
        self.assertNotIn("99", q["body"])
        self.assertIn("99", q["explanation"])
        self.assertTrue(q["import_issues"])

    def test_bad_braces_in_one_question_do_not_drop_following_question_or_leak_key(
        self,
    ):
        data = parse(
            question(
                r"Broken \tmfrac{a} \begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                r"\tmblank{SECRET}",
            )
            + question(
                r"Next\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                r"\tmblank{7}",
                number="2",
            )
        )
        q1, q2 = [g["questions"][0] for g in data["sections"][0]["groups"]]
        self.assertNotIn("SECRET", q1["body"])
        self.assertIn("SECRET", q1["explanation"])
        self.assertIsNone(q1["key"])
        self.assertEqual(q2["key"], [["7"]])

    def test_different_problemsets_keep_repeated_question_numbers(self):
        data = parse(
            r"\tmproblemset{First}{Meta}"
            + question(
                r"One\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}", r"\tmblank{1}"
            )
            + r"\tmproblemset{Second}{Meta}"
            + question(
                r"Two\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}", r"\tmblank{2}"
            )
        )
        self.assertEqual(len(data["sections"]), 2)
        self.assertEqual(normalize_paper(data)[1], 2)

    def test_collection_inventory_and_selected_project_keep_existing_size_guard(self):
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            for name in ("a.tex", "b.tex"):
                z.writestr(
                    name,
                    source(
                        question(
                            r"Text\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                            r"\tmblank{7}",
                        )
                    )
                    + "\n%"
                    + "x" * (MAX_SOURCE // 2),
                )
            z.writestr("thinkmath-contest.sty", "% local style")
            z.writestr("build.sh", "must never run")
        raw = out.getvalue()
        with self.assertRaises(PaperError):
            project_files("collection.zip", raw)
        self.assertEqual(
            len(project_files("collection.zip", raw, inventory=True)[1]), 2
        )
        files, sources = project_files("collection.zip", raw, main="a.tex")
        self.assertEqual(set(sources), {"a.tex"})
        self.assertNotIn("build.sh", files)
        self.assertIn("thinkmath-contest.sty", files)
        data, _ = read_latex("collection.zip", raw, self.fail, main="a.tex")
        self.assertEqual(normalize_paper(data)[1], 1)

    def test_selected_project_retains_its_included_files_and_missing_main_errors(self):
        out = io.BytesIO()
        with ZipFile(out, "w") as z:
            z.writestr("main.tex", source(r"\input{questions}"))
            z.writestr(
                "questions.tex",
                question(
                    r"Text\begin{tmfillprompt}\tmblank{}\end{tmfillprompt}",
                    r"\tmblank{3}",
                ),
            )
            z.writestr("other.tex", source("other"))
        raw = out.getvalue()
        self.assertEqual(
            set(project_files("x.zip", raw, main="main.tex")[1]),
            {"main.tex", "questions.tex"},
        )
        with self.assertRaises(PaperError):
            project_files("x.zip", raw, main="missing.tex")
