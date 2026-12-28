"""My Courses: hiding a course, the member's own order, and small cards."""

from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from judge.models import Course, CourseRole, CourseTag, Profile
from judge.models.course import CourseVisit, RoleInCourse
from judge.tests.strict_helpers import make_language


class MyCoursesBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        language = make_language()
        cls.profiles = {}
        for name in ("student", "other"):
            user = User.objects.create_user(name, password="pass")
            cls.profiles[name], _ = Profile.objects.get_or_create(
                user=user, defaults={"language": language}
            )
        cls.student, cls.other = cls.profiles["student"], cls.profiles["other"]
        cls.courses = [cls.add_course(f"c{number}") for number in range(1, 5)]

    @classmethod
    def add_course(cls, slug, members=("student", "other")):
        course = Course.objects.create(
            name=f"Course {slug}", slug=slug, about="", is_public=True, is_open=True
        )
        for name in members:
            CourseRole.objects.create(
                course=course, user=cls.profiles[name], role=RoleInCourse.STUDENT
            )
        return course

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.cookies["django_language"] = "en"
        self.client.force_login(self.student.user)

    def list(self, **params):
        response = self.client.get(reverse("course_list"), {"tab": "my", **params})
        self.assertEqual(response.status_code, 200)
        return response

    def slugs(self, **params):
        return [course.slug for course in self.list(**params).context["courses"]]

    def set_hidden(self, slug, action="hide", **extra):
        return self.client.post(
            reverse("course_my_list", args=[slug]), {"action": action, **extra}
        )

    def save_order(self, *slugs, **extra):
        ids = dict(Course.objects.values_list("slug", "pk"))
        return self.client.post(
            reverse("course_my_order"),
            {"course": [ids[slug] for slug in slugs], **extra},
        )


class HideCourseTests(MyCoursesBase):
    def test_hidden_course_moves_to_the_hidden_list_and_back(self):
        back = reverse("course_list") + "?tab=my"
        self.assertRedirects(self.set_hidden("c2", next=back), back)
        page = self.list()
        self.assertEqual([c.slug for c in page.context["courses"]], ["c4", "c3", "c1"])
        self.assertContains(page, "?tab=my&amp;hidden=1")
        self.assertEqual(page.context["hidden_count"], 1)
        self.assertEqual(self.slugs(hidden="1"), ["c2"])

        self.set_hidden("c2", "show")
        self.assertEqual(self.slugs(), ["c4", "c3", "c2", "c1"])
        self.assertEqual(self.slugs(hidden="1"), [])

    def test_only_my_courses_of_this_member_changes(self):
        self.set_hidden("c2")
        self.assertIn("c2", self.slugs(tab="all"))
        self.assertEqual(
            self.client.get(reverse("course_detail", args=["c2"])).status_code, 200
        )
        role = CourseRole.objects.get(course__slug="c2", user=self.student)
        self.assertEqual(role.role, RoleInCourse.STUDENT)
        self.client.force_login(self.other.user)
        self.assertIn("c2", self.slugs())

    def test_saving_a_course_does_not_hide_it(self):
        self.client.post(reverse("course_interest", args=["c2"]), {"action": "save"})
        self.assertIn("c2", self.slugs())
        self.set_hidden("c2")
        self.assertEqual(self.slugs(tab="interested"), ["c2"])

    def test_leaving_and_joining_again_shows_the_course(self):
        self.save_order("c1", "c2", "c3", "c4")
        self.set_hidden("c2")
        self.client.post(reverse("course_leave", args=["c2"]))
        roles = CourseRole.objects.filter(course__slug="c2", user=self.student)
        self.assertFalse(roles.exists())
        self.client.post(reverse("course_join", args=["c2"]))
        self.assertEqual(self.slugs(), ["c2", "c1", "c3", "c4"])

    def test_role_change_keeps_what_the_member_saves_meanwhile(self):
        role = CourseRole.objects.get(course__slug="c2", user=self.student)
        admin = User.objects.create_superuser("boss", password="pass")
        Profile.objects.get_or_create(
            user=admin, defaults={"language": self.student.language}
        )
        self.client.force_login(admin)

        def member_saves(view, new_role):
            CourseRole.objects.filter(pk=role.pk).update(
                is_hidden_in_list=True, list_position=7
            )
            return True

        with mock.patch(
            "judge.views.course.CourseUpdateMemberRole.user_can_assign_role",
            autospec=True,
            side_effect=member_saves,
        ):
            self.client.post(
                reverse("course_update_member_role", args=["c2"]),
                {"member_id": role.pk, "role": RoleInCourse.ASSISTANT},
            )
        role.refresh_from_db()
        self.assertEqual(role.role, RoleInCourse.ASSISTANT)
        self.assertTrue(role.is_hidden_in_list)
        self.assertEqual(role.list_position, 7)
        self.assertIn(self.student, role.course.get_assistants())

    def test_search_and_filters_stay_inside_the_hidden_list(self):
        self.set_hidden("c1")
        self.set_hidden("c2")
        page = self.list(hidden="1", search="c1", role_filter="student")
        self.assertEqual([c.slug for c in page.context["courses"]], ["c1"])
        self.assertContains(page, '<input type="hidden" name="hidden" value="1">')
        self.assertIn("hidden=1", page.context["page_prefix"])
        self.assertIn("hidden=1", page.context["tag_bar"]["all_exams_url"])
        self.assertContains(self.list(search="c1"), "Hidden courses are not searched")

    def test_no_match_in_the_hidden_list_is_not_an_empty_list(self):
        self.assertContains(self.list(hidden="1", search="c1"), "No hidden courses")
        self.set_hidden("c1")
        page = self.list(hidden="1", search="c2")
        self.assertContains(page, "No matching courses")
        self.assertNotContains(page, "No hidden courses")
        self.assertNotContains(page, "Hidden courses are not searched")

    def test_everything_hidden_says_so(self):
        for course in self.courses:
            self.set_hidden(course.slug)
        self.assertContains(self.list(), "All your courses are hidden")

    def test_refuses_outsiders_bad_actions_and_get(self):
        self.add_course("closed", members=("other",))
        self.assertEqual(self.set_hidden("closed").status_code, 404)
        self.assertEqual(self.set_hidden("c1", "archive").status_code, 400)
        url = reverse("course_my_list", args=["c1"])
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_login_leads_back_to_the_list(self):
        self.client.logout()
        urls = (
            reverse("course_my_list", args=["c1"]),
            reverse("course_my_order"),
        )
        course_list = reverse("course_list")
        for url in urls:
            for target, expected in (
                (course_list + "?tab=my&page=2", course_list + "?tab=my&page=2"),
                ("https://evil.example/", course_list),
                ("", course_list),
            ):
                with self.subTest(url=url, target=target):
                    response = self.client.post(url, {"next": target})
                    location = urlsplit(response["Location"])
                    self.assertIn("/accounts/login/", location.path)
                    self.assertEqual(parse_qs(location.query)["next"], [expected])

    def test_does_not_follow_an_outside_address(self):
        response = self.set_hidden("c1", next="https://evil.example/")
        self.assertEqual(response["Location"], reverse("course_list"))

    def test_hiding_does_not_count_as_a_visit(self):
        self.set_hidden("c1")
        self.assertFalse(CourseVisit.objects.exists())

    def test_hiding_the_last_card_of_a_page_shows_the_previous_page(self):
        for number in range(5, 11):
            self.add_course(f"c{number}")
        self.assertEqual(self.slugs(page="2"), ["c1"])
        self.set_hidden("c1")
        self.assertEqual(len(self.slugs(page="2")), 9)
        url = reverse("course_list")
        self.assertEqual(self.client.get(url, {"page": "0"}).status_code, 404)
        self.assertEqual(self.client.get(url, {"page": "x"}).status_code, 404)


class ArrangeMyCoursesTests(MyCoursesBase):
    def test_member_arranges_only_their_own_list(self):
        page = self.list(sort="1")
        self.assertTrue(page.context["sorting"])
        self.assertContains(page, 'action="%s"' % reverse("course_my_order"))
        self.save_order("c1", "c3", "c4", "c2")
        self.assertEqual(self.slugs(), ["c1", "c3", "c4", "c2"])
        self.assertFalse(Course.objects.exclude(featured_order=0).exists())
        self.client.force_login(self.other.user)
        self.assertEqual(self.slugs(), ["c4", "c3", "c2", "c1"])

    def test_arrange_link_needs_two_courses(self):
        page = self.list()
        # In the Search box on wide screens, above the list on narrow ones.
        self.assertContains(page, "course-sort-start--wide")
        self.assertContains(page, "course-tool--narrow")
        for slug in ("c1", "c2", "c3"):
            self.set_hidden(slug)
        page = self.list()
        self.assertNotContains(page, "course-sort-start")
        self.assertNotContains(page, "course-tool--narrow")

    def test_shared_lists_still_need_the_permission(self):
        self.assertFalse(self.list(tab="all", sort="1").context["sorting"])
        ids = [course.pk for course in self.courses]
        response = self.client.post(reverse("course_list_order"), {"course": ids})
        self.assertEqual(response.status_code, 403)

    def test_a_new_course_comes_first(self):
        self.save_order("c1", "c3", "c4", "c2")
        self.add_course("c5")
        self.assertEqual(self.slugs(), ["c5", "c1", "c3", "c4", "c2"])

    def test_arranging_part_of_the_list_keeps_the_other_places(self):
        self.save_order("c1", "c2", "c3", "c4")
        self.set_hidden("c2")
        self.save_order("c4", "c3", "c1")
        self.set_hidden("c2", "show")
        self.assertEqual(self.slugs(), ["c4", "c2", "c3", "c1"])

    def test_arranging_a_filtered_list_keeps_the_other_places(self):
        tag = CourseTag.objects.create(
            name="Arrange exam", slug="arrange-exam", kind=CourseTag.Kind.EXAM
        )
        for course in self.courses[1:3]:
            course.tags.add(tag)
        self.courses[1].name = self.courses[2].name = "Algebra"
        for course in self.courses[1:3]:
            course.save()
        CourseRole.objects.filter(
            course__in=self.courses[1:3], user=self.student
        ).update(role=RoleInCourse.ASSISTANT)
        for params in (
            {"search": "algebra"},
            {"role_filter": "teaching"},
            {"tag": "arrange-exam"},
        ):
            with self.subTest(params=params):
                self.save_order("c1", "c2", "c3", "c4")
                self.assertEqual(self.slugs(sort="1", **params), ["c2", "c3"])
                self.save_order("c3", "c2")
                self.assertEqual(self.slugs(**params), ["c3", "c2"])
                self.assertEqual(self.slugs(), ["c1", "c3", "c2", "c4"])

    def test_arrange_page_has_move_buttons_and_a_reset_warning(self):
        page = self.list(sort="1")
        self.assertContains(page, 'aria-label="Move Course c1 up"')
        self.assertContains(page, 'aria-label="Move Course c1 down"')
        self.assertContains(page, "including hidden ones")

    def test_reset_returns_to_newest_first(self):
        self.save_order("c1", "c2", "c3", "c4")
        self.save_order("c2", "c1", action="reset")
        self.assertEqual(self.slugs(), ["c4", "c3", "c2", "c1"])

    def test_ignores_courses_of_others_and_bad_input(self):
        self.add_course("closed", members=("other",))
        self.save_order("closed", "c1", "c1", "c2", "c3", "c4")
        self.assertEqual(self.slugs(), ["c1", "c2", "c3", "c4"])
        url = reverse("course_my_order")
        self.assertEqual(self.client.post(url, {"course": ["x"]}).status_code, 400)
        self.assertEqual(self.client.post(url).status_code, 400)
        self.assertFalse(self.list(hidden="1", sort="1").context["sorting"])


class CompactListTests(MyCoursesBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for number in range(5, 31):
            cls.add_course(f"c{number}")

    def test_cookie_gives_small_cards_and_longer_pages(self):
        page = self.list()
        self.assertNotContains(page, "is-compact")
        self.assertEqual(len(page.context["courses"]), 9)
        self.client.cookies["course_list_compact"] = "1"
        for tab in ("my", "all", "joinable"):
            with self.subTest(tab=tab):
                self.assertEqual(self.list(tab=tab).context["compact"], True)
        page = self.list()
        self.assertContains(page, "course-list-page is-compact")
        self.assertEqual(len(page.context["courses"]), 24)

    def test_link_to_a_page_that_only_full_cards_have(self):
        self.client.cookies["course_list_compact"] = "1"
        self.assertEqual(len(self.slugs(page="4")), 6)

    def test_switching_reloads_only_when_the_pages_differ(self):
        self.assertEqual(self.list().context["compact_reload_url"], "?tab=my")
        self.assertEqual(self.list(search="c30").context["compact_reload_url"], "")
        self.assertEqual(self.list(sort="1").context["compact_reload_url"], "")
