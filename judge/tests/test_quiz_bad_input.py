"""Damaged files and refused settings leave nothing half done."""

import struct
import zlib
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from judge.models import (
    BestQuizAttempt,
    CourseLesson,
    Quiz,
    QuizPaperDelivery,
    QuizPaperDraft,
)
from judge.tests import test_quiz_after_assign as after_tests
from judge.tests.test_quiz_after_assign import AfterAssignCase
from judge.tests.test_quiz_text import png
from judge.utils.quiz_latex_import import project_entries
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_examples import SAMPLE_MD, word_document
from judge.utils.quiz_paper_import import read_docx


def swollen_png():
    """A readable header, then a text block Pillow refuses to unpack."""
    body = b"note\0\0" + zlib.compress(b"x" * 2_000_000)
    chunk = b"zTXt" + body
    raw = png()
    after_header = 8 + 25
    return (
        raw[:after_header]
        + struct.pack(">I", len(body))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + raw[after_header:]
    )


def spoil(raw, name):
    """Keep the ZIP directory but break the packed bytes of one file."""
    with ZipFile(BytesIO(raw)) as archive:
        entry = archive.getinfo(name)
    start = entry.header_offset + 30 + len(name.encode())
    return raw[:start] + b"\xff" * 12 + raw[start + 12 :]


def with_file(raw, name, text):
    out = BytesIO(raw)
    with ZipFile(out, "a") as archive:
        archive.writestr(name, text)
    return out.getvalue()


class DamagedFileTest(SimpleTestCase):
    def test_word_file_with_impossible_numbering(self):
        numbering = (
            '<w:numbering xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:abstractNum w:abstractNumId="1">'
            '<w:lvl w:ilvl="0"><w:start w:val="một"/></w:lvl>'
            "</w:abstractNum></w:numbering>"
        )
        raw = with_file(word_document(SAMPLE_MD), "word/numbering.xml", numbering)
        with self.assertRaisesMessage(PaperError, "Không đọc được tệp .docx"):
            read_docx(raw, None)

    def test_own_message_about_a_word_file_is_kept(self):
        raw = with_file(
            word_document(SAMPLE_MD), "word/numbering.xml", "<!DOCTYPE x><x/>"
        )
        with self.assertRaisesMessage(PaperError, "Tài liệu Word không hợp lệ."):
            read_docx(raw, None)

    def test_archives_with_broken_data(self):
        raw = spoil(word_document(SAMPLE_MD), "word/document.xml")
        with self.assertRaisesMessage(PaperError, "Không đọc được tệp .docx"):
            read_docx(raw, None)
        out = BytesIO()
        with ZipFile(out, "w", 8) as archive:
            archive.writestr("main.tex", "x" * 500)
        with self.assertRaisesMessage(PaperError, "Không đọc được ZIP project"):
            project_entries(spoil(out.getvalue(), "main.tex"))


class RefusedRequestTest(AfterAssignCase):
    regrade = after_tests.AfterAssignTest.regrade

    def test_damaged_picture_is_refused(self):
        response = self.client.post(
            self.route("import"),
            {"image": SimpleUploadedFile("a.png", swollen_png(), "image/png")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Không đọc được ảnh", response.json()["error"])

    def test_wrong_picture_type_keeps_its_own_message(self):
        from PIL import Image

        out = BytesIO()
        Image.new("RGB", (2, 2)).save(out, "BMP")
        response = self.client.post(
            self.route("import"),
            {"image": SimpleUploadedFile("a.png", out.getvalue(), "image/png")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Chọn ảnh PNG", response.json()["error"])

    def test_refused_contest_rules_add_nothing_to_the_contest(self):
        body = {"contest": self.contest.pk, "points": 10, "review_what": "answers"}
        self.client.post(self.route("attach"), {**body, "review_when": "date"})
        self.assertFalse(self.contest.contest_problems.exists())
        self.client.post(self.route("attach"), {**body, "review_when": "submit"})
        self.assertEqual(self.contest.contest_problems.count(), 1)
        self.assertTrue(QuizPaperDelivery.objects.filter(contest__isnull=False))

    def test_paper_with_an_empty_block_can_be_listed(self):
        other = Quiz.objects.create(code="gaps", title="Đề hở", is_sectioned=True)
        other.authors.add(self.author.profile)
        question = {"id": "1", "kind": "SA", "body": "Một cộng một"}
        QuizPaperDraft.objects.create(
            quiz=other,
            data={
                "sections": [
                    {
                        "id": "A",
                        "title": "Phần",
                        "groups": [
                            {"id": "g1", "questions": []},
                            {"id": "g2", "questions": [question]},
                        ],
                    }
                ]
            },
        )
        shown = self.client.get(
            self.route("bank"), {"from": "papers", "paper": "gaps"}
        ).json()["groups"]
        self.assertEqual([(g["label"], g["at"]) for g in shown], [("Câu 1", [0, 1])])

    def test_one_failing_score_update_does_not_stop_the_others(self):
        first = self.finish(self.start(self.assign()), {"A/A01": ["b"]})
        self.lesson = CourseLesson.objects.create(
            course=self.course, title="Bài hai", content="", points=10
        )
        second = self.finish(self.start(self.assign()), {"A/A01": ["b"]})
        self.set_key("A/A01", key=["b"])
        update, seen = BestQuizAttempt.update_from_attempt, []

        def flaky(attempt):
            seen.append(attempt.pk)
            if len(seen) == 1:
                raise RuntimeError("busy")
            return update(attempt)

        with (
            patch.object(BestQuizAttempt, "update_from_attempt", side_effect=flaky),
            self.assertLogs("django.test", "ERROR"),
        ):
            self.regrade(**{"A/A01": "new"})
        self.assertCountEqual(seen, [first.attempt_id, second.attempt_id])
