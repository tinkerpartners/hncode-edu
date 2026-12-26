"""Handing in photos of handwritten work and grading essays by question."""

import io
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    BestQuizAttempt,
    ContestParticipation,
    CourseRole,
    QuizPaperAnswerFile,
    QuizPaperDelivery,
    QuizPaperSession,
)
from judge.tests.test_quiz_after_assign import AfterAssignCase
from judge.utils.quiz_delivery import strict_without_files
from judge.utils.quiz_paper import PaperError, normalize_question, score
from judge.utils.quiz_paper_sessions import start_session, takes_files

ESSAY = "B/B01"


def photo(name="bai.jpg", kind="JPEG"):
    raw = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(raw, kind)
    return SimpleUploadedFile(name, raw.getvalue(), "image/jpeg")


class EssayCase(AfterAssignCase):
    def setUp(self):
        super().setUp()
        self.essay(files=True)
        CourseRole.objects.create(
            course=self.course, user=self.outside.profile, role="ST"
        )
        self.delivery = self.assign()
        self.session = self.start(self.delivery)
        self.client.force_login(self.student)

    def essay(self, **extra):
        draft = self.set_key(ESSAY, kind="ES", key=None, **extra)
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Đề tự luận",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)

    def send(self, session=None, **data):
        session = session or self.session
        return self.client.post(
            self.route("answer_files", session.pk), {"question": ESSAY, **data}
        )

    def submit(self, session=None, person=None, answers=None):
        session = session or self.session
        self.client.force_login(person or self.student)
        session.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post_json(
                "work",
                {
                    "revision": session.revision,
                    "answers": answers or {},
                    "submit": True,
                },
                session.pk,
            )
        self.assertEqual(response.status_code, 200, response.content)
        session.refresh_from_db()
        return session


class AnswerFileTest(EssayCase):
    def test_photos_alone_are_an_answer_waiting_to_be_marked(self):
        take = self.client.get(self.route("take", self.session.pk))
        self.assertContains(take, "data-file-pick")
        sent = self.send(file=photo("trang 1.jpg"))
        self.assertEqual(sent.status_code, 200)
        self.assertTrue(sent.json()["image"])
        self.assertContains(
            self.client.get(self.route("take", self.session.pk)), sent.json()["token"]
        )
        self.submit()
        self.assertTrue(self.session.pending)
        self.assertIsNone(self.session.results["questions"][ESSAY])
        self.client.force_login(self.author)
        manual = self.client.get(self.route("manual", self.session.pk))
        self.assertContains(manual, sent.json()["token"])
        self.assertContains(manual, f'name="{ESSAY}"')

    def test_removing_the_only_photo_leaves_the_question_blank(self):
        token = self.send(file=photo()).json()["token"]
        self.assertEqual(self.send(remove=token).json(), {"removed": token})
        self.submit()
        self.assertFalse(self.session.pending)
        self.assertEqual(Decimal(self.session.results["questions"][ESSAY]), 0)

    def test_only_the_student_and_the_graders_open_a_photo(self):
        url = self.send(file=photo("Đỗ.jpg")).json()["url"]
        own = self.client.get(url)
        self.assertEqual((own.status_code, own["Content-Type"]), (200, "image/jpeg"))
        self.assertIn("no-store", own["Cache-Control"])
        self.assertEqual(own["X-Content-Type-Options"], "nosniff")
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.send(file=photo()).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.author)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_work_handed_in_elsewhere_stays_closed_during_a_contest(self):
        url = self.send(file=photo()).json()["url"]
        self.submit()
        result = self.route("result", self.session.pk)
        self.assertContains(self.client.get(result), "Đang chờ chấm")
        self.contest.start_time = timezone.now() - timedelta(minutes=5)
        self.contest.save(update_fields=["start_time"])
        entry, _ = ContestParticipation.objects.get_or_create(
            contest=self.contest,
            user=self.student.profile,
            virtual=0,
            defaults={"real_start": timezone.now()},
        )
        profile = self.student.profile
        profile.current_contest = entry
        profile.save(update_fields=["current_contest"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(result), "Đang chờ chấm")
        profile.current_contest = None
        profile.save(update_fields=["current_contest"])
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_stranger_s_file_is_never_looked_at(self):
        with patch("judge.views.quiz_paper_essay._file_kind") as look:
            self.client.force_login(self.outside)
            self.assertEqual(self.send(file=photo()).status_code, 404)
            self.client.force_login(self.student)
            self.send(file=photo(), question="A/A01")
            self.submit()
            self.assertTrue(self.send(file=photo()).json()["expired"])
        look.assert_not_called()

    def test_a_pdf_opens_cut_off_from_the_site(self):
        pdf = SimpleUploadedFile("bai.pdf", b"%PDF-1.4 x", "application/pdf")
        opened = self.client.get(self.send(file=pdf).json()["url"])
        self.assertIn("sandbox", opened["Content-Security-Policy"])
        self.assertNotIn("allow-scripts", opened["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", opened["Content-Security-Policy"])

    def test_what_is_refused(self):
        page = SimpleUploadedFile("x.jpg", b"<html><script>", "image/jpeg")
        self.assertEqual(self.send(file=page).status_code, 400)
        self.assertEqual(self.send(file=photo("a.gif", "GIF")).status_code, 400)
        self.assertEqual(self.send().status_code, 400)
        self.assertEqual(self.send(file=photo(), question="A/A01").status_code, 400)
        with patch("judge.views.quiz_paper_essay.MAX_FILE", 10):
            self.assertContains(self.send(file=photo()), "7 MB", status_code=400)
        pdf = SimpleUploadedFile("bai.pdf", b"%PDF-1.4 x", "application/pdf")
        self.assertFalse(self.send(file=pdf).json()["image"])
        with patch("judge.views.quiz_paper_essay.MAX_PER_QUESTION", 1):
            self.assertIn("tối đa 1 tệp", self.send(file=photo()).json()["error"])
        self.assertEqual(QuizPaperAnswerFile.objects.count(), 1)

    def test_nothing_is_added_or_removed_after_the_end(self):
        token = self.send(file=photo()).json()["token"]
        now = timezone.now()
        # Just after the bell a photo on its way still counts.
        QuizPaperSession.objects.update(deadline=now - timedelta(seconds=2))
        self.assertIn("token", self.send(file=photo()).json())
        QuizPaperSession.objects.update(deadline=now - timedelta(minutes=2))
        self.assertTrue(self.send(file=photo()).json()["expired"])
        self.assertTrue(self.send(remove=token).json()["expired"])
        self.assertEqual(QuizPaperAnswerFile.objects.count(), 2)
        self.session.refresh_from_db()
        self.assertTrue(self.session.pending)

    def test_a_question_takes_files_only_when_the_teacher_says_so(self):
        draft = self.set_key(ESSAY)
        for section in draft.data["sections"]:
            for group in section["groups"]:
                for q in group["questions"]:
                    q.pop("files", None)
                    self.assertNotIn("files", normalize_question(q))
        self.assertNotIn(
            "files",
            normalize_question(
                {"id": "1", "kind": "SA", "body": "x", "key": [["a"]], "files": True}
            ),
        )


class ByQuestionTest(EssayCase):
    def setUp(self):
        super().setUp()
        self.submit(answers={ESSAY: "Bài của Ánh"})
        self.other = self.start(self.delivery, self.outside)
        self.submit(self.other, self.outside, {ESSAY: "Bài của bạn"})
        self.url = self.route("essays", self.delivery.pk)
        self.client.force_login(self.author)

    def fields(self, session, mark="", comment=""):
        session.refresh_from_db()
        return {
            f"mark_{session.pk}": mark,
            f"comment_{session.pk}": comment,
            f"revision_{session.pk}": session.revision,
        }

    def save(self, data):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url + f"?q={ESSAY}", data, follow=True)

    def test_the_class_is_graded_on_one_page(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Bài của Ánh")
        self.assertContains(page, "Bài của bạn")
        self.assertContains(page, "còn 2 bài chờ chấm")
        page = self.save(
            {**self.fields(self.session, "0.5", "Tốt"), **self.fields(self.other)}
        )
        self.assertContains(page, "Đã lưu 1 bài.")
        self.assertNotContains(page, "Bài của Ánh")
        self.assertContains(page, "còn 1 bài chờ chấm")
        self.session.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.session.results["comments"][ESSAY], "Tốt")
        self.assertEqual(len(self.session.results["grading_log"]), 1)
        self.assertFalse(self.session.pending)
        self.assertTrue(self.other.pending)
        self.assertTrue(
            BestQuizAttempt.objects.filter(user=self.student.profile).exists()
        )

    def test_a_new_comment_does_not_leave_the_question(self):
        self.save(self.fields(self.session, "0.5"))
        url = self.url + f"?q={ESSAY}&show=all&page=1"
        # One paper still waits; only the comment of a marked one changes.
        page = self.client.post(url, self.fields(self.session, "0.5", "Rõ ràng"))
        self.assertIn("show=all", page["Location"])
        self.assertIn("page=1", page["Location"])
        page = self.client.post(url, self.fields(self.other, "1"))
        self.assertEqual(page["Location"], self.url)

    def test_a_question_left_blank_by_all_still_shows_its_text(self):
        for session in (self.session, self.other):
            session.refresh_from_db()
            session.answers = {}
            session.save(update_fields=["answers"])
        page = self.client.get(self.url)
        self.assertTrue(page.context["body"])
        self.assertContains(page, "0 bài có trả lời")

    def test_one_refused_mark_keeps_what_was_typed_and_saves_the_rest(self):
        page = self.save(
            {
                **self.fields(self.session, "999", "Xem lại"),
                **self.fields(self.other, "0"),
            }
        )
        self.assertContains(page, "Điểm vượt mức tối đa")
        self.assertContains(page, "Xem lại")
        self.assertContains(page, "Đã lưu 1 bài.")
        self.session.refresh_from_db()
        self.assertTrue(self.session.pending)

    def test_a_mark_saved_elsewhere_is_not_overwritten(self):
        stale = self.fields(self.session, "0")
        self.save(self.fields(self.session, "0.5"))
        page = self.save(stale)
        self.assertContains(page, "ở một cửa sổ khác")
        self.session.refresh_from_db()
        self.assertEqual(
            Decimal(self.session.results["questions"][ESSAY]), Decimal("0.5")
        )

    def test_the_page_is_linked_and_closed_to_students(self):
        self.assertContains(
            self.client.get(reverse("grading_dashboard") + f"?quiz={self.quiz.code}"),
            self.url,
        )
        self.assertContains(
            self.client.get(self.route("manual", self.session.pk)), self.url
        )
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_a_teacher_of_the_class_sees_the_pictures_of_the_paper(self):
        CourseRole.objects.filter(user=self.outside.profile).update(role="TE")
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        token = "00000000-0000-4000-8000-000000000001"
        url = self.route("asset", token)
        self.assertEqual(
            self.client.get(url + f"?grade={self.session.pk}").status_code, 404
        )


class MultipleRuleTest(AfterAssignCase):
    def question(self, **extra):
        return normalize_question(
            {
                "id": "1",
                "kind": "MA",
                "body": "Chọn",
                "points": "2",
                "options": [{"id": x, "text": x} for x in "abcde"],
                "key": ["a", "b"],
                **extra,
            }
        )

    def test_points_by_rule(self):
        usual = self.question()
        self.assertNotIn("rule", usual)
        expected = {
            #  chosen: whole set, by share, minus wrong, right ones only
            "ab": ("2", "2", "2", "2"),
            "a": ("0", "1", "1", "1"),
            "abc": ("0", "1.33", "1", "2"),
            "acd": ("0", "0", "0", "1"),
            "": ("0", "0", "0", "0"),
        }
        rules = ("", "partial_credit", "right_minus_wrong", "correct_only")
        for chosen, marks in expected.items():
            for rule, mark in zip(rules, marks):
                with self.subTest(chosen=chosen, rule=rule):
                    question = self.question(rule=rule)
                    self.assertEqual(score(question, list(chosen)), Decimal(mark))
        with self.assertRaises(PaperError):
            self.question(rule="khác")


class StrictContestTest(EssayCase):
    """Opening the file dialog would lock the student out of a strict contest."""

    def test_a_strict_contest_takes_typed_essays_only(self):
        self.client.force_login(self.author)
        self.contest.is_strict = True
        self.contest.save(update_fields=["is_strict"])
        page = self.client.post(
            self.route("attach"),
            {"contest": self.contest.pk, "points": 10},
            follow=True,
        )
        self.assertContains(page, "Kỳ thi nghiêm ngặt không nhận ảnh bài làm")
        self.contest.start_time = timezone.now() - timedelta(minutes=5)
        self.contest.save(update_fields=["start_time"])
        entry, _ = ContestParticipation.objects.get_or_create(
            contest=self.contest,
            user=self.student.profile,
            virtual=0,
            defaults={"real_start": timezone.now()},
        )
        place = QuizPaperDelivery.objects.get(contest__isnull=False)
        session = start_session(self.quiz, entry, delivery=place)
        self.client.force_login(self.student)
        with (
            patch("judge.views.quiz_paper._may_work", return_value=True),
            patch("judge.views.quiz_paper_essay._may_work", return_value=True),
        ):
            page = self.client.get(self.route("take", session.pk))
            self.assertContains(page, "Kỳ thi nghiêm ngặt không nhận ảnh hoặc PDF")
            self.assertNotContains(page, "data-file-pick")
            response = self.send(session, file=photo())
        self.assertEqual(response.status_code, 400)
        self.assertFalse(session.answer_files.exists())
        page = self.client.get(self.route("take", self.session.pk))
        self.assertContains(page, "data-file-pick")
        # A later run of the same contest is not watched, so photos are fine.
        self.assertFalse(takes_files(session))
        session.attempt.contest_participation.virtual = 1
        self.assertTrue(takes_files(session))
        self.assertTrue(strict_without_files(self.contest))
