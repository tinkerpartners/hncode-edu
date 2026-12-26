"""Removing, stopping and archiving papers that were already assigned."""

from decimal import Decimal
from io import BytesIO

from PIL import Image
from django.test import TestCase
from django.urls import reverse

from judge.models import (
    ContestProblem,
    Course,
    CourseLesson,
    CourseLessonQuiz,
    Quiz,
    QuizAttempt,
    QuizPaperAsset,
    QuizPaperDelivery,
    QuizPaperDraft,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_paper import score
from judge.utils.quiz_paper_sessions import start_session
from judge.views.quiz_paper import _save_image


class QuizLifecycleTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        self.client.force_login(self.author)
        self.publish()

    def lesson(self):
        course = Course.objects.create(name="Khóa", slug="lifecycle", is_open=True)
        return CourseLesson.objects.create(
            course=course, title="Bài", content="", order=1, points=10
        )

    def slot(self):
        return CourseLessonQuiz.objects.create(
            lesson=self.lesson(), quiz=self.quiz, points=10
        )

    def practice(self):
        self.client.post(self.route("assign"), {"target": "practice", "time_limit": 10})
        return QuizPaperDelivery.objects.get(practice=self.quiz)

    def library(self, action, code=None):
        return self.client.post(
            reverse("paper_library"),
            {"action": action, "code": code or self.quiz.code},
        )

    def test_every_place_of_an_assigned_paper_can_be_deleted(self):
        def slot():
            return self.slot()

        def contest():
            self.client.post(
                self.route("attach"), {"contest": self.contest.pk, "points": 10}
            )
            return ContestProblem.objects.get(quiz=self.quiz)

        targets = (
            (slot, lambda row: row),
            (slot, lambda row: row.lesson),
            (slot, lambda row: row.lesson.course),
            (contest, lambda row: row),
            (contest, lambda row: row.contest),
        )
        for make, pick in targets:
            with self.subTest(target=pick):
                row = make()
                start = row.paper_delivery
                start_session(
                    self.quiz, delivery=self.practice(), profile=self.student.profile
                )
                pick(row).delete()
                self.assertFalse(QuizPaperDelivery.objects.filter(pk=start.pk).exists())
                Course.objects.all().delete()

    def test_paper_with_attempts_can_be_deleted_by_the_existing_screen(self):
        start_session(self.quiz, delivery=self.practice(), profile=self.student.profile)
        pk = self.quiz.pk
        self.client.post(reverse("quiz_delete", args=[self.quiz.code]))
        self.assertFalse(Quiz.objects.filter(pk=pk).exists())
        self.assertFalse(QuizPaperDelivery.objects.exists())

    def test_lesson_slot_uses_the_duration_of_the_paper(self):
        draft = self.quiz.paper_draft
        for minutes, expected in ((90, 90), ("x", 0), (99999, 0), (None, 0)):
            draft.data["minutes"] = minutes
            draft.save()
            self.quiz.refresh_from_db()
            slot = self.slot()
            self.assertEqual(slot.paper_delivery.time_limit, expected)
            slot.lesson.course.delete()

    def test_library_delete_is_limited_to_unused_papers(self):
        picture = BytesIO()
        Image.new("RGB", (4, 4)).save(picture, "PNG")
        image = _save_image(self.quiz, picture.getvalue())
        delivery = self.practice()
        start_session(self.quiz, delivery=delivery, profile=self.student.profile)
        self.library("delete")
        self.assertTrue(Quiz.objects.filter(pk=self.quiz.pk).exists())
        QuizAttempt.objects.all().delete()
        self.client.force_login(self.outside)
        self.assertEqual(self.library("delete").status_code, 403)
        self.client.force_login(self.author)
        self.library("delete")
        self.assertFalse(Quiz.objects.filter(pk=self.quiz.pk).exists())
        self.assertFalse(QuizPaperAsset.objects.filter(token=image[6:]).exists())

    def test_archive_hides_and_restores(self):
        url = reverse("paper_library")
        self.library("archive")
        self.assertNotContains(self.client.get(url), self.quiz.title + "</a>")
        self.assertContains(
            self.client.get(url, {"status": "archived"}), self.quiz.title + "</a>"
        )
        self.library("restore")
        self.assertContains(self.client.get(url), self.quiz.title + "</a>")
        self.client.force_login(self.student)
        self.assertEqual(self.library("archive").status_code, 403)

    def test_stopping_a_place_closes_attempts_and_can_be_undone(self):
        delivery = self.practice()
        session = start_session(
            self.quiz, delivery=delivery, profile=self.student.profile
        )
        url = reverse("paper_delivery_state", args=[self.quiz.code, delivery.pk])
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(url, {"state": "stop"}).status_code, 403)
        self.client.force_login(self.author)
        self.client.post(url, {"state": "stop"})
        session.refresh_from_db()
        self.quiz.refresh_from_db()
        self.assertIsNotNone(session.finished_at)
        self.assertFalse(self.quiz.is_public)
        self.assertContains(self.client.get(self.route("edit")), "Đã ngừng")
        self.client.post(url, {"state": "open"})
        self.quiz.refresh_from_db()
        self.assertTrue(self.quiz.is_public)

    def test_stopping_a_lesson_needs_the_course(self):
        slot = self.slot()
        url = reverse(
            "paper_delivery_state", args=[self.quiz.code, slot.paper_delivery.pk]
        )
        self.quiz.curators.add(self.outside.profile)
        self.client.force_login(self.outside)
        self.assertEqual(self.client.post(url, {"state": "stop"}).status_code, 403)
        self.client.force_login(self.author)
        self.client.post(url, {"state": "stop"})
        slot.refresh_from_db()
        self.assertFalse(slot.is_visible)

    def test_contest_place_is_managed_in_the_contest(self):
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        row = ContestProblem.objects.get(quiz=self.quiz)
        url = reverse(
            "paper_delivery_state", args=[self.quiz.code, row.paper_delivery.pk]
        )
        self.assertEqual(self.client.post(url, {"state": "stop"}).status_code, 404)

    def test_draft_size_follows_every_save(self):
        draft = QuizPaperDraft.objects.get(quiz=self.quiz)
        self.assertEqual((draft.question_count, draft.total), (2, Decimal(10)))
        draft.data["sections"][0]["groups"][0]["questions"][0]["points"] = "x"
        draft.save(update_fields=["data"])
        draft.refresh_from_db()
        self.assertEqual((draft.question_count, draft.total), (2, Decimal(5)))
        draft.data = {"sections": "hỏng"}
        draft.save(update_fields=["data"])
        draft.refresh_from_db()
        self.assertEqual(draft.question_count, 0)

    def test_short_numbers_are_compared_by_value(self):
        def mark(key, answer, sensitive=False):
            q = {
                "kind": "SA",
                "points": "1",
                "key": [[key]],
                "case_sensitive": sensitive,
                "partial": False,
            }
            return score(q, answer)

        for key, answer, expected in (
            ("2,5", "2.50", 1),
            ("2,5", "+2,5", 1),
            ("0,5", ",5", 1),
            ("100", "1e2", 0),
            ("0", "-0", 1),
            ("007", "7", 0),
            ("2,5", "2,51", 0),
            ("Hà Nội", "hà  nội", 1),
        ):
            self.assertEqual(mark(key, answer), expected, (key, answer))
        self.assertEqual(mark("2,5", "2,50", True), 0)
        self.assertEqual(mark("2,5", "2.5", True), 1)


class QuizCatalogUXTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish
    setUp = QuizLifecycleTest.setUp
    practice = QuizLifecycleTest.practice
    library = QuizLifecycleTest.library

    def test_lifecycle_counts_follow_permission_and_search_scope(self):
        self.practice()
        url = reverse("paper_library")
        response = self.client.get(url)
        self.assertContains(response, 'aria-label="Trạng thái đề"')
        self.assertContains(response, self.quiz.code)
        self.assertContains(self.client.get(url, {"q": "no-such-paper"}), "0 đề")
        self.client.force_login(self.student)
        self.assertNotContains(self.client.get(url), self.quiz.title + "</a>")

    def test_archived_row_has_archived_label(self):
        self.library("archive")
        response = self.client.get(reverse("paper_library"), {"status": "archived"})
        self.assertContains(
            response, '<span class="paper-chip">Lưu trữ</span>', html=True
        )

    def test_sort_and_pagination_keep_filter(self):
        response = self.client.get(
            reverse("paper_library"), {"sort": "title", "status": "ready"}
        )
        self.assertContains(response, "&amp;sort=title")
        self.assertEqual(
            self.client.get(
                reverse("paper_library"), {"sort": "invalid-field"}
            ).status_code,
            200,
        )

    def test_in_progress_attempt_hides_delete_option(self):
        # An orphan/legacy attempt must also prevent a destructive action.
        QuizAttempt.objects.create(quiz=self.quiz, user=self.student.profile)
        response = self.client.get(reverse("paper_library"))
        self.assertNotContains(response, 'value="delete"')
