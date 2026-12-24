"""The "Continue learning" button: which lesson it opens and who is offered it."""

from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from judge.models import (
    BestSubmission,
    Course,
    CourseLesson,
    CourseLessonPrerequisite,
    CourseLessonProblem,
    CourseRole,
    Language,
    Problem,
    ProblemGroup,
    Profile,
    Submission,
)
from judge.models.course import CourseVisit
from judge.utils.course_resume import pick_resume_lesson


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
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)
        response = self.client.get(self.course_url)
        self.assertIsNone(response.context["resume"])
        self.assertNotContains(response, "course-resume")

    def test_everyone_else_goes_to_the_course_page(self):
        self.client.force_login(self.teacher.user)
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)
        self.assertNotContains(self.client.get(self.course_url), "course-resume")
        self.client.force_login(self.make_member("resume_stranger", None).user)
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)
        self.client.logout()  # Clears the cookies as well.
        self.assertRedirects(self.client.get(self.continue_url), self.course_url)

    def test_two_students_do_not_share_the_last_lesson(self):
        self.client.get(self.lesson_url(2))
        self.client.force_login(self.make_member("resume_other", "ST").user)
        self.assert_continues_at(0)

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
