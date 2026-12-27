from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    Course,
    CourseLesson,
    CourseLessonQuiz,
    CourseRole,
    Profile,
    Quiz,
    QuizAnswer,
    QuizAttempt,
    QuizQuestion,
    QuizQuestionAssignment,
)
from judge.tests.strict_helpers import make_language


class QuizWorkspaceRegressionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        language = make_language()
        cls.student = User.objects.create_user("workspace_student", password="local")
        cls.owner = User.objects.create_user("workspace_owner", password="local")
        for account in (cls.student, cls.owner):
            Profile.objects.get_or_create(user=account, defaults={"language": language})
        cls.quiz = Quiz.objects.create(
            code="workspace_old",
            title="Legacy workspace item",
            is_public=True,
            is_shown_answer=True,
            time_limit=1,
        )
        cls.quiz.authors.add(cls.owner.profile)
        cls.foreign = QuizQuestion.objects.create(
            question_type="MC",
            title="Foreign question",
            content="Not assigned",
            choices=[{"id": "a", "text": "Private choice"}],
            correct_answers={"answers": "a"},
        )
        cls.foreign.authors.add(cls.owner.profile)
        cls.question = QuizQuestion.objects.create(
            question_type="MC",
            title="Assigned question",
            content="Read the options.",
            is_public=True,
            shuffle_choices=True,
            choices=[{"id": c, "text": f"Choice {c}"} for c in "abcd"],
            correct_answers={"answers": "b"},
        )
        QuizQuestionAssignment.objects.create(
            quiz=cls.quiz, question=cls.question, points=2
        )
        course = Course.objects.create(
            name="Workspace course",
            slug="workspace_course",
            about="Test",
            is_public=True,
            is_open=True,
        )
        CourseRole.objects.create(course=course, user=cls.student.profile)
        lesson = CourseLesson.objects.create(
            course=course, title="Worksheet", content="Intro", order=1, points=10
        )
        cls.lesson_slot = CourseLessonQuiz.objects.create(lesson=lesson, quiz=cls.quiz)
        cls.lesson_args = (course.slug, lesson.pk, cls.quiz.code)

    def setUp(self):
        self.client.force_login(self.student)

    def attempt(self, lesson=False, **extra):
        return QuizAttempt.objects.create(
            quiz=self.quiz,
            user=self.student.profile,
            time_limit_minutes=1,
            lesson_quiz=self.lesson_slot if lesson else None,
            **extra,
        )

    def test_regular_and_lesson_results_do_not_expose_ongoing_answers(self):
        for lesson in (False, True):
            attempt = self.attempt(lesson=lesson)
            QuizAnswer.objects.create(
                attempt=attempt, question=self.question, answer="a"
            )
            args = (
                (*self.lesson_args, attempt.pk)
                if lesson
                else (self.quiz.code, attempt.pk)
            )
            result_name = "lesson_quiz_result" if lesson else "quiz_result"
            take_name = "lesson_quiz_take" if lesson else "quiz_take"
            self.assertRedirects(
                self.client.get(reverse(result_name, args=args)),
                reverse(take_name, args=args),
                fetch_redirect_response=False,
            )

    def test_lesson_finalization_ignores_foreign_questions_and_late_payload(self):
        attempt = self.attempt(lesson=True)
        url = reverse("lesson_quiz_submit", args=[*self.lesson_args, attempt.pk])
        response = self.client.post(
            url, {f"q_{self.foreign.pk}": "a", f"q_{self.question.pk}": "b"}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(attempt.answers.values_list("question_id", flat=True)),
            [self.question.pk],
        )
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, Decimal("2.00"))

        expired = self.attempt(lesson=True)
        QuizAttempt.objects.filter(pk=expired.pk).update(
            start_time=timezone.now() - timedelta(minutes=5)
        )
        QuizAnswer.objects.create(attempt=expired, question=self.question, answer="a")
        self.client.post(
            reverse("lesson_quiz_submit", args=[*self.lesson_args, expired.pk]),
            {f"q_{self.question.pk}": "b"},
        )
        self.assertEqual(expired.answers.get(question=self.question).answer, "a")
        expired.refresh_from_db()
        self.assertEqual(expired.score, Decimal("0.00"))

    def test_form_sent_at_the_bell_is_kept_for_a_few_seconds(self):
        for lesson in (False, True):
            for late, kept in ((2, "b"), (30, "")):
                with self.subTest(lesson=lesson, late=late):
                    attempt = self.attempt(lesson=lesson)
                    QuizAttempt.objects.filter(pk=attempt.pk).update(
                        start_time=timezone.now() - timedelta(seconds=60 + late)
                    )
                    url = (
                        reverse(
                            "lesson_quiz_submit", args=[*self.lesson_args, attempt.pk]
                        )
                        if lesson
                        else reverse("quiz_submit", args=[self.quiz.code, attempt.pk])
                    )
                    self.client.post(url, {f"q_{self.question.pk}": "b"})
                    attempt.refresh_from_db()
                    self.assertTrue(attempt.is_submitted)
                    self.assertEqual(attempt.answers.get().answer, kept)

    def test_regular_autosave_accepts_the_string_id_used_by_browser_retry(self):
        attempt = self.attempt()
        response = self.client.post(
            reverse("quiz_save_answer", args=(self.quiz.code, attempt.pk)),
            {"question_id": str(self.question.pk), "answer": "b"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(attempt.answers.get().answer, "b")

    def test_history_lists_both_contexts_and_masks_hidden_lesson_score(self):
        self.attempt(
            is_submitted=True, score=Decimal("2.00"), max_score=Decimal("2.00")
        )
        submission = self.attempt(
            lesson=True,
            is_submitted=True,
            score=Decimal("1.25"),
            max_score=Decimal("2.00"),
        )
        CourseLessonQuiz.objects.filter(pk=self.lesson_slot.pk).update(
            is_result_hidden=True
        )
        response = self.client.get(reverse("quiz_my_attempts"))
        self.assertContains(response, "Workspace course / Worksheet")
        self.assertContains(
            response,
            reverse("lesson_quiz_result", args=[*self.lesson_args, submission.pk]),
        )
        self.assertNotContains(response, "1.25 / 2.00")
        self.assertContains(response, "2,00 / 2,00")

    def test_import_rejects_private_question_ids_from_other_teachers(self):
        self.student.user_permissions.add(
            Permission.objects.get(codename="use_ai_features")
        )
        url = reverse("quiz_import_create_quiz")
        body = {"code": "import_restricted", "title": "Import test", "is_public": True}
        bad = self.client.post(
            url,
            {**body, "question_ids": [self.foreign.pk]},
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(Quiz.objects.filter(code=body["code"]).exists())
        good = self.client.post(
            url,
            {**body, "question_ids": [self.question.pk]},
            content_type="application/json",
        )
        self.assertEqual(good.status_code, 200, good.content[:300])
        self.assertFalse(Quiz.objects.get(code=body["code"]).is_public)
