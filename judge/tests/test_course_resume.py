"""The "Continue learning" button: which lesson it opens and who is offered it."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.db import IntegrityError, connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    BestSubmission,
    Course,
    CourseLesson,
    CourseLessonPrerequisite,
    CourseLessonProblem,
    CourseLessonQuiz,
    CourseRole,
    Language,
    Problem,
    ProblemGroup,
    Profile,
    Quiz,
    QuizAttempt,
    QuizPaperDelivery,
    QuizPaperExtension,
    Submission,
)
from judge.models.course import CourseVisit
from judge.tests.test_quiz_after_assign import AfterAssignCase
from judge.utils.course_resume import pick_resume_lesson
from judge.utils.quiz_rules import settled_lesson_quizzes

NOTHING_LEFT = "There is no lesson for you to continue with right now."


class PickResumeLessonTests(SimpleTestCase):
    def pick(self, percentages, last=None, locked=()):
        """Lessons are numbered from 1; None is a lesson with nothing to grade."""
        lessons = [SimpleNamespace(id=i) for i in range(1, len(percentages) + 1)]
        progress = {
            i: {
                "achieved_points": value or 0,
                "total_points": 0 if value is None else 100,
                "percentage": value or 0,
            }
            for i, value in enumerate(percentages, start=1)
        }
        lesson = pick_resume_lesson(lessons, progress, {i: True for i in locked}, last)
        return lesson and lesson.id

    def test_choice(self):
        for name, expected, args in (
            ("new course", 1, ([0, 0, 0],)),
            ("new course opening with theory", 1, ([None, 0],)),
            ("opened last and unfinished", 2, ([0, 40, 0], 2)),
            ("opened last without any points", 3, ([100, 0, 0], 3)),
            ("opened last and finished", 3, ([100, 100, 0], 2)),
            ("next one is finished too", 4, ([100, 100, 100, 0], 2)),
            ("only a skipped lesson is left", 1, ([20, 100, 100], 3)),
            ("later lessons come before skipped ones", 4, ([0, 100, 100, 0], 3)),
            ("theory comes next", 2, ([100, None, 0], 1)),
            ("theory opened last", 2, ([100, None, 0], 2)),
            ("theory is not a skipped lesson", None, ([None, 100, 100], 3)),
            ("ends with theory not reached", 2, ([100, None], 1)),
            ("ends with theory already opened", None, ([100, None], 2)),
            ("nothing left", None, ([100, 100], 2)),
            ("rounding of the points", None, ([99.9999999, 100], 2)),
            ("no recorded visit", 2, ([100, 30, 0],)),
            ("no recorded visit, last one finished", 3, ([0, 100, 0],)),
            ("recorded lesson is hidden now", 2, ([100, 0], 99)),
            ("no lessons", None, ([],)),
        ):
            with self.subTest(name):
                self.assertEqual(self.pick(*args), expected)

    def test_locked_lessons_are_never_chosen(self):
        self.assertEqual(self.pick([100, 0, 0], 1, locked=[2]), 3)
        self.assertEqual(self.pick([50, 0, 0], 2, locked=[2, 3]), 1)
        self.assertIsNone(self.pick([100, 0], 1, locked=[2]))

    def test_used_up_quizzes_do_not_hold_the_student(self):
        lessons = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
        row = {"achieved_points": 80, "total_points": 100, "percentage": 80}
        progress = {1: {**row, "resume_percentage": 100}, 2: row}
        self.assertEqual(pick_resume_lesson(lessons, progress, {}, 1).id, 2)
        progress[2] = progress[1]
        self.assertIsNone(pick_resume_lesson(lessons, progress, {}, 1))


class CourseContinueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.language, _ = Language.objects.get_or_create(
            key="PY3",
            defaults={
                "name": "Python 3",
                "short_name": "PY3",
                "common_name": "Python",
                "ace": "python",
                "pygments": "python3",
                "template": "",
            },
        )
        cls.course = cls.make_course("resume")
        cls.student = cls.make_member("resume_student", "ST")
        cls.teacher = cls.make_member("resume_teacher", "TE")
        group = ProblemGroup.objects.create(name="resume", full_name="resume")
        cls.lessons, cls.problems = [], []
        for i in range(1, 4):
            lesson = CourseLesson.objects.create(
                course=cls.course, title=f"Lesson {i}", content="c", order=i, points=10
            )
            problem = Problem.objects.create(
                code=f"resume{i}",
                name=f"Resume {i}",
                group=group,
                time_limit=1,
                memory_limit=65536,
                points=1,
                is_public=True,
            )
            CourseLessonProblem.objects.create(
                lesson=lesson, problem=problem, order=1, score=10
            )
            cls.lessons.append(lesson)
            cls.problems.append(problem)

    @staticmethod
    def make_course(slug):
        return Course.objects.create(
            name=f"Course {slug}", slug=slug, about="x", is_public=True
        )

    @classmethod
    def make_member(cls, username, role):
        user = User.objects.create_user(username, f"{username}@x.com", "pw")
        profile, _ = Profile.objects.get_or_create(
            user=user, defaults={"language": cls.language}
        )
        if role:
            CourseRole.objects.create(course=cls.course, user=profile, role=role)
        return profile

    def setUp(self):
        # The labels are checked in English, compiled translations or not.
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        self.client.force_login(self.student.user)
        self.course_url = reverse("course_detail", args=[self.course.slug])
        self.continue_url = reverse("course_continue", args=[self.course.slug])

    def lesson_url(self, index):
        return reverse(
            "course_lesson_detail", args=[self.course.slug, self.lessons[index].id]
        )

    def solve(self, index, points=1):
        submission = Submission.objects.create(
            user=self.student,
            problem=self.problems[index],
            language=self.language,
            status="D",
            result="AC" if points == 1 else "WA",
            points=points,
            case_points=points,
            case_total=1,
        )
        BestSubmission.recalculate_for_user_problem(
            self.student.id, self.problems[index].id
        )
        return submission

    def last_lesson(self):
        return CourseVisit.objects.get(
            profile=self.student, course=self.course
        ).last_lesson

    def assert_continues_at(self, index):
        self.assertRedirects(
            self.client.get(self.continue_url),
            self.lesson_url(index),
            fetch_redirect_response=False,
        )
        resume = self.client.get(self.course_url).context["resume"]
        self.assertEqual(resume["lesson"], self.lessons[index])

    def test_new_student_starts_with_the_first_lesson(self):
        self.assert_continues_at(0)
        response = self.client.get(self.course_url)
        self.assertFalse(response.context["resume"]["is_started"])
        self.assertContains(response, "Start learning")

    def test_returns_to_the_lesson_opened_last(self):
        self.assertEqual(self.client.get(self.lesson_url(1)).status_code, 200)
        self.assertEqual(self.last_lesson(), self.lessons[1])
        # Other pages of the course do not move it.
        self.client.get(self.course_url)
        self.assertEqual(self.last_lesson(), self.lessons[1])
        self.assert_continues_at(1)
        self.assertContains(self.client.get(self.course_url), "Continue learning")

    def test_opening_a_lesson_problem_counts_as_opening_its_lesson(self):
        self.client.get(self.lesson_url(0))
        for index, name in (
            (2, "course_lesson_problem_detail"),
            (1, "course_lesson_problem_ide"),
        ):
            url = reverse(
                name,
                args=[
                    self.course.slug,
                    self.lessons[index].id,
                    self.problems[index].code,
                ],
            )
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.last_lesson(), self.lessons[index])

    def test_moves_on_once_the_lesson_is_solved(self):
        self.client.get(self.lesson_url(0))
        self.solve(0)
        self.assert_continues_at(1)

    def test_skips_a_locked_lesson_and_does_not_record_it(self):
        CourseLessonPrerequisite.objects.create(
            course=self.course, source_order=1, target_order=2, required_percentage=100
        )
        self.assertEqual(self.client.get(self.lesson_url(1)).status_code, 403)
        self.assertFalse(CourseVisit.objects.filter(last_lesson__isnull=False).exists())
        self.assert_continues_at(0)

    def test_a_newly_unlocked_lesson_is_offered_without_opening_the_course(self):
        CourseLessonPrerequisite.objects.create(
            course=self.course, source_order=1, target_order=2, required_percentage=100
        )
        self.client.get(self.lesson_url(0))
        self.solve(0)
        CourseRole.objects.update(needs_progress_recalculation=True)
        self.assertRedirects(
            self.client.get(self.continue_url),
            self.lesson_url(1),
            fetch_redirect_response=False,
        )

    def test_hidden_or_deleted_last_lesson(self):
        self.client.get(self.lesson_url(2))
        CourseLesson.objects.filter(pk=self.lessons[2].pk).update(is_visible=False)
        self.assert_continues_at(0)
        self.lessons[2].delete()
        self.assertIsNone(self.last_lesson())
        self.assert_continues_at(0)

    def test_finished_course_goes_to_the_course_page(self):
        for index in range(3):
            self.solve(index)
        response = self.client.get(self.continue_url, follow=True)
        self.assertRedirects(response, self.course_url)
        self.assertContains(response, NOTHING_LEFT)
        response = self.client.get(self.course_url)
        self.assertIsNone(response.context["resume"])
        self.assertNotContains(response, "course-resume")

    def test_everyone_else_goes_to_the_course_page(self):
        self.client.force_login(self.teacher.user)
        response = self.client.get(self.continue_url, follow=True)
        self.assertRedirects(response, self.course_url)
        self.assertNotContains(response, NOTHING_LEFT)
        self.assertNotContains(self.client.get(self.course_url), "course-resume")
        self.client.force_login(self.make_member("resume_stranger", None).user)
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)
        self.client.logout()  # Clears the cookies as well.
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)

    def test_two_students_do_not_share_the_last_lesson(self):
        self.client.get(self.lesson_url(2))
        self.client.force_login(self.make_member("resume_other", "ST").user)
        self.assert_continues_at(0)

    def test_a_lesson_locked_again_is_skipped(self):
        self.client.get(self.lesson_url(1))
        CourseLessonPrerequisite.objects.create(
            course=self.course, source_order=1, target_order=2, required_percentage=100
        )
        CourseRole.objects.update(needs_progress_recalculation=True)
        self.assertEqual(self.last_lesson(), self.lessons[1])
        self.assertRedirects(
            self.client.get(self.continue_url),
            self.lesson_url(2),
            fetch_redirect_response=False,
        )

    def test_a_lost_role_or_a_suspended_course_opens_no_lesson(self):
        self.client.get(self.lesson_url(1))
        Course.objects.filter(pk=self.course.pk).update(is_suspended=True)
        self.assertRedirects(
            self.client.get(self.continue_url),
            self.course_url,
            fetch_redirect_response=False,
        )
        Course.objects.filter(pk=self.course.pk).update(is_suspended=False)
        CourseRole.objects.get(course=self.course, user=self.student).delete()
        self.assertRedirects(
            self.client.get(self.continue_url),
            self.course_url,
            fetch_redirect_response=False,
        )

    def test_losing_the_race_of_two_first_visits_keeps_the_lesson(self):
        CourseVisit.objects.create(profile=self.student, course=self.course)
        with patch.object(
            CourseVisit.objects, "update_or_create", side_effect=IntegrityError
        ):
            CourseVisit.record(self.student.pk, self.course.pk, self.lessons[1].pk)
        self.assertEqual(self.last_lesson(), self.lessons[1])

    def test_a_lesson_deleted_while_its_page_renders(self):
        self.client.get(self.lesson_url(0))
        gone = self.lessons[2].pk
        self.lessons[2].delete()
        CourseVisit.record(self.student.pk, self.course.pk, gone)
        self.assertEqual(self.last_lesson(), self.lessons[0])

    def add_quiz(self, index, **fields):
        quiz = Quiz.objects.create(code=f"resumequiz{index}", title=f"Quiz {index}")
        return CourseLessonQuiz.objects.create(
            lesson=self.lessons[index], quiz=quiz, points=10, **fields
        )

    def attempt(self, slot, **fields):
        return QuizAttempt.objects.create(
            user=self.student,
            quiz=slot.quiz,
            lesson_quiz=slot,
            **{"is_submitted": True, "end_time": timezone.now(), **fields},
        )

    def test_quiz_without_attempts_left_does_not_hold_the_student(self):
        slot = self.add_quiz(0, max_attempts=2)
        self.client.get(self.lesson_url(0))
        self.attempt(slot, score=0)
        self.solve(0)
        self.assert_continues_at(0)  # One attempt is left.
        second = self.attempt(slot, is_submitted=False, end_time=None)
        self.assert_continues_at(0)  # The last one is in progress.
        QuizAttempt.objects.filter(pk=second.pk).update(is_submitted=True)
        self.assert_continues_at(1)

    def test_used_up_quiz_leaves_its_problems_to_solve(self):
        slot = self.add_quiz(0, max_attempts=1)
        self.client.get(self.lesson_url(0))
        self.attempt(slot, score=0)
        self.assert_continues_at(0)

    def test_opening_a_quiz_counts_as_opening_its_lesson(self):
        slot = self.add_quiz(1)
        url = reverse(
            "lesson_quiz_detail",
            args=[self.course.slug, self.lessons[1].id, slot.quiz.code],
        )
        prerequisite = CourseLessonPrerequisite.objects.create(
            course=self.course, source_order=1, target_order=2, required_percentage=100
        )
        self.client.get(self.lesson_url(0))
        self.client.get(url)
        self.assertEqual(self.last_lesson(), self.lessons[0])
        prerequisite.delete()
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.last_lesson(), self.lessons[1])

    def test_settled_quizzes_cost_the_same_however_many(self):
        self.add_quiz(0, max_attempts=1)

        def cost():
            slots = CourseLessonQuiz.objects.filter(
                lesson__course=self.course
            ).select_related("paper_delivery")
            with CaptureQueriesContext(connection) as queries:
                settled_lesson_quizzes(self.student, slots)
            return len(queries)

        first = cost()
        for index in (1, 2):
            self.add_quiz(index, max_attempts=1)
        self.assertEqual(cost(), first)

    def test_returning_from_another_course_keeps_the_lesson(self):
        other = self.make_course("resume-other")
        CourseRole.objects.create(course=other, user=self.student, role="ST")
        self.client.get(self.lesson_url(1))
        self.client.get(reverse("course_detail", args=[other.slug]))
        self.client.get(self.course_url)
        self.assertEqual(self.last_lesson(), self.lessons[1])

    def test_course_cards(self):
        def card():
            return self.client.get(reverse("course_list"), {"tab": "my"})

        self.assertContains(card(), f'href="{self.continue_url}"', count=1)
        self.assertContains(card(), "Start learning: Course resume")
        self.client.get(self.lesson_url(0))
        self.assertContains(card(), "Continue learning: Course resume")
        for index in range(3):
            self.solve(index)
        self.assertNotContains(card(), self.continue_url)
        self.client.force_login(self.teacher.user)
        self.assertNotContains(card(), self.continue_url)

    def test_cards_cost_one_query_however_many_courses(self):
        def visits():
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse("course_list"), {"tab": "my"})
            return sum("judge_coursevisit" in query["sql"] for query in queries)

        first = visits()
        for i in range(4):
            course = self.make_course(f"resume-many-{i}")
            CourseRole.objects.create(course=course, user=self.student, role="ST")
        self.assertEqual((first, visits()), (1, 1))


class PaperResumeTests(AfterAssignCase):
    """Lessons whose work is an exam paper (a sectioned Quiz)."""

    def setUp(self):
        super().setUp()
        self.next_lesson = CourseLesson.objects.create(
            course=self.course, title="Bài sau", content="", points=10, order=2
        )
        CourseLesson.objects.filter(pk=self.lesson.pk).update(order=1)

    def resume(self):
        self.client.force_login(self.student)
        return self.client.get(reverse("course_detail", args=[self.course.slug]))

    def assert_resumes_at(self, lesson):
        self.assertEqual(self.resume().context["resume"]["lesson"], lesson)

    def open_paper(self, delivery):
        self.client.force_login(self.student)
        return self.client.get(
            reverse("paper_delivery", args=[self.quiz.code, delivery.pk])
        )

    def test_opening_a_paper_counts_as_opening_its_lesson(self):
        delivery = self.assign()
        self.assertEqual(self.open_paper(delivery).status_code, 200)
        visit = CourseVisit.objects.get(profile=self.student.profile)
        self.assertEqual(visit.last_lesson, self.lesson)

    def test_hidden_result_shows_no_score_and_does_not_hold_the_student(self):
        delivery = self.assign(max_attempts=1, hide_results="1")
        self.open_paper(delivery)
        session = self.start(delivery)
        self.assert_resumes_at(self.lesson)
        self.finish(session, {"A/A01": ["a"], "B/B01": "0,5"})
        response = self.resume()
        row = response.context["lesson_progress"][self.lesson.pk]
        self.assertEqual((row["achieved_points"], row["percentage"]), (0, 0))
        self.assertEqual(response.context["total_progress"]["achieved_points"], 0)
        self.assertEqual(response.context["resume"]["lesson"], self.next_lesson)
        CourseLessonQuiz.objects.update(is_result_hidden=False)
        row = self.resume().context["lesson_progress"][self.lesson.pk]
        self.assertEqual(row["percentage"], 100)

    def test_hidden_full_marks_look_like_any_other_result(self):
        delivery = self.assign(max_attempts=2, hide_results="1")
        self.open_paper(delivery)
        # Moving on here would tell the student that the paper got full marks.
        self.finish(self.start(delivery), {"A/A01": ["a"], "B/B01": "0,5"})
        self.assert_resumes_at(self.lesson)

    def test_waiting_essay_does_not_hold_the_student(self):
        delivery = self.assign(max_attempts=1)
        self.open_paper(delivery)
        session = self.finish(self.start(delivery))
        QuizAttempt.objects.filter(pk=session.attempt_id).update(score=None)
        self.assert_resumes_at(self.next_lesson)

    def test_extra_attempts_and_a_later_end_reopen_the_lesson(self):
        delivery = self.assign(max_attempts=1)
        self.open_paper(delivery)
        self.finish(self.start(delivery))
        self.assert_resumes_at(self.next_lesson)
        extension = QuizPaperExtension.objects.create(
            delivery=delivery, user=self.student.profile, attempts=1
        )
        self.assert_resumes_at(self.lesson)
        now = timezone.now()
        QuizPaperDelivery.objects.update(close_at=now - timedelta(hours=1))
        self.assert_resumes_at(self.next_lesson)
        extension.close_at = now + timedelta(hours=1)
        extension.save()
        self.assert_resumes_at(self.lesson)
