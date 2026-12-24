"""Course list: exam/division tag bar and the admins' arranged order."""

from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from judge.models import Course, CourseRole, CourseTag, CourseTagOrder, Profile
from judge.tests.strict_helpers import make_language
from judge.utils.course_order import save_course_order


def make_course(slug, name=None, **fields):
    fields.setdefault("about", "")
    return Course.objects.create(name=name or slug, slug=slug, is_public=True, **fields)


class CourseOrderBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.language = make_language()
        cls.hsg = CourseTag.objects.create(kind="exam", name="HSG", slug="exam-hsg")
        cls.tht = CourseTag.objects.create(kind="exam", name="THT", slug="exam-tht")
        cls.bang_a = CourseTag.objects.create(
            kind="group", name="Bảng A", slug="group-a"
        )
        cls.bang_b = CourseTag.objects.create(
            kind="group", name="Bảng B", slug="group-b"
        )
        cls.region = CourseTag.objects.create(
            kind="region", name="Hà Nội", slug="region-hn"
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def user(self, name, superuser=False):
        maker = User.objects.create_superuser if superuser else User.objects.create_user
        user = maker(name, password="pass")
        Profile.objects.get_or_create(user=user, defaults={"language": self.language})
        return user

    def slugs(self, **params):
        response = self.client.get(reverse("course_list"), params)
        return response, [course.slug for course in response.context["courses"]]


class TagBarTests(CourseOrderBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.a1 = make_course("hsg-a1", about="## Đề bài\nĐiểm $30$ mỗi câu")
        cls.a1.tags.add(cls.hsg, cls.bang_a, cls.region)
        make_course("hsg-a2").tags.add(cls.hsg, cls.bang_a)
        make_course("tht-b").tags.add(cls.tht, cls.bang_b)

    def test_exam_row_counts_courses_and_hides_other_kinds(self):
        response, _ = self.slugs(tab="all")
        bar = response.context["tag_bar"]
        counts = {item["tag"].slug: item["tag"].course_count for item in bar["exams"]}
        self.assertEqual(counts, {"exam-hsg": 2, "exam-tht": 1})
        self.assertNotContains(response, 'class="course-tag-filter"')
        self.assertContains(response, "chip-color-0")
        self.assertContains(response, "chip-color-1")

    def test_only_the_exam_row_shows_and_division_urls_still_filter(self):
        response, slugs = self.slugs(tab="all", tag="exam-hsg")
        self.assertEqual(sorted(slugs), ["hsg-a1", "hsg-a2"])
        self.assertNotIn("groups", response.context["tag_bar"])
        self.assertEqual(response.context["tag_bar"]["filters"], [])
        self.assertNotContains(response, "?tab=all&amp;tag=exam-hsg&amp;tag=group-a")
        _, slugs = self.slugs(tab="all", tag=["exam-tht", "group-b"])
        self.assertEqual(slugs, ["tht-b"])

    def test_a_division_filter_is_named_and_can_be_dropped(self):
        Course.objects.update(is_featured=True)
        response, slugs = self.slugs(tab="featured", tag="group-b")
        self.assertEqual(slugs, ["tht-b"])
        bar = response.context["tag_bar"]
        self.assertEqual(
            [(item["tag"].slug, item["remove_url"]) for item in bar["filters"]],
            [("group-b", "?tab=featured")],
        )
        self.assertContains(response, "data-filter-chip", count=1)
        # "All" is not lit while a division narrows the list, and the exam
        # autoplay would throw the division away, so it stays off.
        self.assertNotContains(response, "chip-all active")
        self.assertNotContains(response, "data-autoplay")
        response, _ = self.slugs(tab="featured", tag=["exam-tht", "group-b"])
        self.assertEqual(
            [item["remove_url"] for item in response.context["tag_bar"]["filters"]],
            ["?tab=featured&tag=exam-tht"],
        )
        response, _ = self.slugs(tab="featured")
        self.assertContains(response, "chip-all active")
        self.assertNotContains(response, "data-filter-chip")

    def test_an_exam_keeps_its_colour_on_every_tab(self):
        colours = {}
        for tab in ("all", "featured"):
            response, _ = self.slugs(tab=tab, tag="exam-tht")
            colours[tab] = {
                item["tag"].slug: item["color"]
                for item in response.context["tag_bar"]["exams"]
            }
        self.assertEqual(colours["all"]["exam-tht"], 1)
        self.assertEqual(colours["featured"]["exam-tht"], 1)

    def test_featured_walks_through_exams_only_when_none_is_chosen(self):
        Course.objects.update(is_featured=True)
        response, _ = self.slugs(tab="featured")
        self.assertEqual(response.context["tag_bar"]["autoplay_ms"], 5000)
        self.assertContains(response, 'data-autoplay="5000"')
        response, _ = self.slugs(tab="featured", tag="exam-hsg")
        self.assertNotContains(response, "data-autoplay")
        response, _ = self.slugs(tab="all")
        self.assertNotContains(response, "data-autoplay")
        self.assertContains(response, "data-course-results")

    def test_hidden_tags_leave_the_bar_but_still_filter(self):
        CourseTag.objects.filter(pk=self.tht.pk).update(is_listed=False)
        response, _ = self.slugs(tab="all")
        exams = [item["tag"].slug for item in response.context["tag_bar"]["exams"]]
        self.assertEqual(exams, ["exam-hsg"])
        _, slugs = self.slugs(tab="all", tag="exam-tht")
        self.assertEqual(slugs, ["tht-b"])

    def test_tag_order_sorts_the_chips(self):
        CourseTag.objects.filter(pk=self.tht.pk).update(order=1)
        CourseTag.objects.filter(pk=self.hsg.pk).update(order=2)
        response, _ = self.slugs(tab="all")
        exams = [item["tag"].slug for item in response.context["tag_bar"]["exams"]]
        self.assertEqual(exams, ["exam-tht", "exam-hsg"])

    def test_cards_no_longer_show_the_course_blurb(self):
        response, _ = self.slugs(tab="all")
        self.assertNotContains(response, "course-description")
        self.assertNotContains(response, "$30$")
        self.assertNotContains(response, 'class="course-tags"')
        self.assertNotContains(response, "<h2>")

    def test_students_see_their_place_instead_of_how_to_join(self):
        from judge.models import CourseRole, Organization

        student = self.user("learner_card")
        club = Organization.objects.create(
            name="CLB Demo", slug="clb-demo", short_name="CLB", about=""
        )
        self.a1.organizations.add(club)
        CourseRole.objects.create(course=self.a1, user=student.profile, role="ST")
        self.client.force_login(student)
        response, _ = self.slugs(tab="my")
        self.assertContains(response, "course-status--learning")
        self.assertContains(response, "course-card-progress")
        self.assertContains(response, ">CLB Demo</a>")
        self.assertNotContains(response, "organization-tag")

    def test_tabs_and_search_keep_the_chosen_tags(self):
        response, _ = self.slugs(tab="all", tag=["exam-hsg", "group-a"])
        self.assertContains(response, "?tab=featured&amp;tag=exam-hsg&amp;tag=group-a")
        self.assertContains(
            response, '<input type="hidden" name="tag" value="group-a">'
        )
        self.assertIn("tag=exam-hsg", response.context["page_prefix"])


class SortPermissionTests(CourseOrderBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.first = make_course("first", "First")
        cls.second = make_course("second", "Second")

    def post_order(self, *courses, **extra):
        data = {"course": [course.pk for course in courses], **extra}
        return self.client.post(reverse("course_list_order"), data)

    def test_others_see_no_button_and_cannot_save(self):
        self.client.force_login(self.user("student"))
        response = self.client.get(reverse("course_list"), {"tab": "all", "sort": "1"})
        self.assertFalse(response.context["sorting"])
        self.assertNotContains(response, "course-sort-start")
        self.assertEqual(self.post_order(self.second, self.first).status_code, 403)
        self.client.logout()
        self.assertEqual(self.post_order(self.second, self.first).status_code, 403)

    def test_superuser_arranges_on_one_page(self):
        for index in range(12):
            make_course(f"more-{index}")
        self.client.force_login(self.user("boss", superuser=True))
        response = self.client.get(reverse("course_list"), {"tab": "all"})
        self.assertContains(response, "course-sort-start")
        response = self.client.get(reverse("course_list"), {"tab": "all", "sort": "1"})
        self.assertTrue(response.context["sorting"])
        self.assertEqual(len(response.context["courses"]), 14)
        self.assertContains(response, "data-course-sort-handle", count=14)

    def test_arrange_mode_says_when_courses_are_cut_off(self):
        self.client.force_login(self.user("boss", superuser=True))
        params = {"tab": "all", "sort": "1"}
        response = self.client.get(reverse("course_list"), params)
        self.assertNotIn("sort_total", response.context)
        with mock.patch("judge.views.course.MAX_SORTED_COURSES", 1):
            response = self.client.get(reverse("course_list"), params)
        self.assertEqual(len(response.context["courses"]), 1)
        self.assertEqual(response.context["sort_total"], 2)
        self.assertContains(response, "course-sort-limit")

    def test_my_courses_tab_never_arranges_the_shared_order(self):
        # Admins arrange their own list there; see test_course_my_list.
        user = self.user("boss2", superuser=True)
        for course in (self.first, self.second):
            CourseRole.objects.create(course=course, user=user.profile)
        self.client.force_login(user)
        response = self.client.get(reverse("course_list"), {"tab": "my", "sort": "1"})
        self.assertNotContains(response, "course-sort-start")
        self.assertNotContains(response, reverse("course_list_order"))

    def test_order_permission_is_enough(self):
        user = self.user("orderer")
        user.user_permissions.add(Permission.objects.get(codename="order_courses"))
        self.client.force_login(user)
        response = self.post_order(self.second, self.first, next="/courses/?tab=all")
        self.assertRedirects(
            response, "/courses/?tab=all", fetch_redirect_response=False
        )
        _, slugs = self.slugs(tab="all")
        self.assertEqual(slugs, ["second", "first"])

    def test_bad_input_and_foreign_next(self):
        self.client.force_login(self.user("boss3", superuser=True))
        bad = self.client.post(reverse("course_list_order"), {"course": ["x"]})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.post_order(self.first, exam="exam-nope").status_code, 404)
        response = self.post_order(self.first, next="https://evil.example/")
        self.assertRedirects(
            response, reverse("course_list"), fetch_redirect_response=False
        )


class SavedOrderTests(CourseOrderBase):
    def test_shared_order_steps_by_ten_and_unnumbered_come_last_by_name(self):
        late = make_course("late", "Late", featured_order=5)
        zed = make_course("zed", "Zed")
        alpha = make_course("alpha", "Alpha")
        _, slugs = self.slugs(tab="all")
        self.assertEqual(slugs, ["late", "alpha", "zed"])

        save_course_order([zed.pk, late.pk])
        orders = dict(Course.objects.values_list("slug", "featured_order"))
        self.assertEqual(orders, {"zed": 10, "late": 20, "alpha": 0})
        _, slugs = self.slugs(tab="all")
        self.assertEqual(slugs, ["zed", "late", "alpha"])
        self.assertTrue(alpha.pk)

    def test_featured_and_joinable_tabs_follow_the_shared_order(self):
        make_course("b", "B", is_featured=True, is_open=True, featured_order=20)
        make_course("a", "A", is_featured=True, is_open=True, featured_order=10)
        make_course("none", "C", is_featured=True, is_open=True)
        for tab in ("featured", "joinable"):
            _, slugs = self.slugs(tab=tab)
            self.assertEqual(slugs, ["a", "b", "none"], tab)

    def test_each_exam_keeps_its_own_order(self):
        one = make_course("one", "One", featured_order=10)
        two = make_course("two", "Two", featured_order=20)
        for course in (one, two):
            course.tags.add(self.hsg)
        save_course_order([two.pk, one.pk], exam=self.hsg)
        self.assertEqual(
            list(
                CourseTagOrder.objects.filter(tag=self.hsg).values_list(
                    "course__slug", "order"
                )
            ),
            [("two", 10), ("one", 20)],
        )
        _, slugs = self.slugs(tab="all", tag="exam-hsg")
        self.assertEqual(slugs, ["two", "one"])
        _, slugs = self.slugs(tab="all")
        self.assertEqual(slugs, ["one", "two"])

    def test_courses_outside_the_exam_are_ignored(self):
        inside = make_course("inside")
        outside = make_course("outside")
        inside.tags.add(self.hsg)
        save_course_order([outside.pk, inside.pk], exam=self.hsg)
        self.assertEqual(
            list(CourseTagOrder.objects.values_list("course__slug", flat=True)),
            ["inside"],
        )

    def test_arranging_a_division_only_swaps_the_courses_shown(self):
        courses = {}
        for index, slug in enumerate(("a", "b", "c", "d")):
            courses[slug] = make_course(slug)
            courses[slug].tags.add(self.hsg)
            CourseTagOrder.objects.create(
                tag=self.hsg, course=courses[slug], order=(index + 1) * 10
            )
        for slug in ("b", "d"):
            courses[slug].tags.add(self.bang_a)
        _, shown = self.slugs(tab="all", tag=["exam-hsg", "group-a"])
        self.assertEqual(shown, ["b", "d"])

        superuser = self.user("arranger", superuser=True)
        self.client.force_login(superuser)
        self.client.post(
            reverse("course_list_order"),
            {"course": [courses["d"].pk, courses["b"].pk], "exam": "exam-hsg"},
        )
        _, slugs = self.slugs(tab="all", tag="exam-hsg")
        self.assertEqual(slugs, ["a", "d", "c", "b"])
        self.assertEqual(
            list(
                CourseTagOrder.objects.filter(tag=self.hsg).values_list(
                    "order", flat=True
                )
            ),
            [10, 20, 30, 40],
        )

    def test_my_courses_stay_newest_first(self):
        from judge.models import CourseRole

        user = self.user("learner")
        first = make_course("old", featured_order=10)
        second = make_course("new", featured_order=20)
        for course in (first, second):
            CourseRole.objects.create(course=course, user=user.profile, role="ST")
        self.client.force_login(user)
        _, slugs = self.slugs(tab="my")
        self.assertEqual(slugs, ["new", "old"])
