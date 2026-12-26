import io
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image
from pypdf import PdfWriter

from judge.tests import test_quiz_paper as paper_tests
from judge.tests.test_quiz_ai import Fake
from judge.utils import quiz_ai
from judge.utils.quiz_pdf_import import read_pdf
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_import import parse_plain
from judge.models import Quiz


def pdf(count=1, password=None):
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(595, 842)
    if password:
        writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class PDFReadTest(SimpleTestCase):
    def test_ai_fill_answers_split_semicolons_with_or_without_spaces(self):
        for answer in (
            "Friday; student card",
            "Friday ; student card",
            "Friday;student card",
        ):
            paper = parse_plain(
                "Câu 5. Meeting [[1]], bring [[2]].\nLoại: Điền khuyết\nĐáp án: "
                + answer
            )
            question = paper["sections"][0]["groups"][0]["questions"][0]
            self.assertEqual(question["key"], [["Friday"], ["student card"]])

    def test_scanned_or_blank_pages_are_private_source_not_student_assets(self):
        pictures = []

        def save(raw):
            Image.open(io.BytesIO(raw)).verify()
            pictures.append(raw)
            return "asset:00000000-0000-0000-0000-000000000001"

        data, warnings = read_pdf(pdf(), save)
        self.assertTrue(data["_pdf"])
        self.assertEqual(len(data["pdf_pages"]), 1)
        self.assertEqual(len(pictures), 1)
        self.assertNotIn("asset:", data["text"])
        self.assertTrue(warnings)

    def test_rejects_unreadable_password_and_page_limit_before_saving(self):
        for raw in (b"bad PDF", pdf(password="secret"), pdf(13)):
            with patch("builtins.print"):
                with self.assertRaises(PaperError):
                    read_pdf(raw, lambda _: self.fail("Unexpected asset"))


class PDFUploadTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    setUp = paper_tests.PaperContestTest.setUp

    def test_upload_stays_unpublished_intake_and_keeps_source_pages(self):
        response = self.client.post(
            reverse("paper_upload"),
            {
                "title": "PDF QA",
                "source": SimpleUploadedFile("source.pdf", pdf()),
            },
        )
        self.assertEqual(response.status_code, 302)
        quiz = Quiz.objects.get(title="PDF QA")
        self.assertTrue(quiz.paper_draft.data["_intake"]["pdf_pages"])
        self.assertFalse(quiz.is_public)
        self.assertFalse(quiz.paper_versions.exists())

    def test_format_sees_private_page_images_without_rewriting_source_links(self):
        source = "Câu 1. 2 + 3?\nA. 4\nB. 5"
        fake = Fake({"text": source, "notes": []})
        out = io.BytesIO()
        Image.new("RGB", (8, 8)).save(out, "PNG")
        pages = [
            {
                "page": 1,
                "text": source,
                "image": "asset:00000000-0000-0000-0000-000000000001",
            }
        ]
        with patch.object(
            quiz_ai, "ask", return_value=({"text": source, "notes": []}, 0)
        ) as ask:
            result = quiz_ai.mend(
                source, source_pages=pages, load=lambda _: out.getvalue()
            )
        self.assertEqual(result["text"], source)
        user = ask.call_args.args[2]
        self.assertEqual(user[1]["type"], "image_url")
        self.assertIn("Không đưa ảnh toàn trang", user[0]["text"])

    def test_missing_source_picture_never_reaches_the_paid_provider(self):
        with patch.object(quiz_ai, "ask") as ask:
            with self.assertRaises(PaperError):
                quiz_ai.mend(
                    "Câu 1. Hình?",
                    source_pages=[
                        {
                            "page": 1,
                            "text": "",
                            "image": "asset:00000000-0000-0000-0000-000000000001",
                        }
                    ],
                    load=lambda _: None,
                )
        ask.assert_not_called()
