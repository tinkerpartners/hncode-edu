"""Course page: viewers may list lessons and contests last-first.

The flip happens in the browser and is remembered per course in localStorage,
so the server keeps sending the teachers' order and numbering.
"""

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    Contest,
    Course,
    CourseContest,
    CourseLesson,
    CourseRole,
    Language,
    Profile,
)


class CourseOrderFlipTest(TestCase):
    fixtures = ["language_small"]

    @classmethod
    def setUpTestData(cls):
        user = User.objects.create_user("flipper", password="pw")
        cls.profile = Profile.objects.get_or_create(
            user=user, defaults={"language": Language.objects.first()}
        )[0]
        cls.course = Course.objects.create(
            name="Flip", slug="flip", about="a", is_public=True, is_open=True
        )
        CourseRole.objects.create(course=cls.course, user=cls.profile, role="ST")
        for order, title in ((1, "Mở đầu"), (2, "Vòng lặp"), (3, "Mảng")):
            CourseLesson.objects.create(
                course=cls.course, title=title, content="c", order=order, points=10
            )
        now = timezone.now()
        contest = Contest.objects.create(
            key="flipc",
            name="Kiểm tra 1",
            description="d",
            start_time=now - timezone.timedelta(days=2),
            end_time=now - timezone.timedelta(days=1),
            is_visible=True,
        )
        CourseContest.objects.create(
            course=cls.course, contest=contest, order=1, points=10
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.profile.user)

    def page(self):
        response = self.client.get(reverse("course_detail", args=[self.course.slug]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_both_lists_get_a_reverse_button(self):
        html = self.page()
        self.assertIn('data-order-flip="lessons"', html)
        self.assertIn('data-order-list="lessons"', html)
        self.assertIn('data-order-flip="contests"', html)
        self.assertIn('data-order-list="contests"', html)

    def test_choice_is_kept_per_course_in_the_browser(self):
        self.assertIn(f"hncode:course-order:{self.course.id}:", self.page())

    def test_server_keeps_the_teachers_order_and_numbers(self):
        html = self.page()
        first, second, third = (html.index(t) for t in ("Mở đầu", "Vòng lặp", "Mảng"))
        self.assertLess(first, second)
        self.assertLess(second, third)
        self.assertIn('aria-label="STT">1.</span>', html)
