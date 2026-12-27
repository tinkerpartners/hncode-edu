from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from judge.models import (
    Course,
    CourseLesson,
    CourseLessonProblem,
    CourseRole,
    ExamDivision,
    ExamGroup,
    ExamPaper,
    ExamSeries,
    Problem,
    Profile,
)
from judge.tests.strict_helpers import make_group, make_language
from judge.views.exam_library import fold, short_paper_title

SEED = import_module("judge.migrations.0296_seed_exam_groups")


class ExamGroupTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("group_student", password="pass")
        cls.profile, _ = Profile.objects.get_or_create(
            user=cls.user, defaults={"language": make_language()}
        )
        cls.course = Course.objects.create(
            name="Kho đề", slug="group-course", is_public=True
        )
        CourseRole.objects.create(course=cls.course, user=cls.profile, role="ST")
        cls.series = {
            slug: ExamSeries.objects.create(
                title=slug,
                slug=slug,
                category="Tin học trẻ",
                region="Toàn quốc",
                level="Phổ thông",
                is_published=True,
            )
            for slug in (*SEED.GROUPS, "hsg")
        }
        cls.youth = cls.series["tin-hoc-tre-toan-quoc"]
        cls.students = cls.series["olympic-tin-hoc-sinh-vien-toan-quoc"]
        cls.a = cls.make_paper(cls.youth, "De A 2025", "a-2025", 2025, "Bảng A")
        cls.b = cls.make_paper(cls.youth, "De B 2025", "b-2025", 2025, "Bảng B")
        cls.c = cls.make_paper(cls.youth, "De C 2021", "c-2021", 2021, "Bảng C")
        cls.c2 = cls.make_paper(cls.youth, "De C2 2024", "c2-2024", 2024, "Bảng C2")
        cls.shared = cls.make_paper(
            cls.students, "De chung", "shared", 2023, "Không chuyên", "Cao đẳng"
        )
        cls.hsg = cls.make_paper(cls.series["hsg"], "De HSG", "hsg-2025", 2025)
        cls.problem = Problem.objects.create(
            code="group_sum",
            name="Tổng",
            group=make_group(),
            description="",
            time_limit=1,
            memory_limit=65536,
            points=100,
            is_public=True,
        )
        CourseLessonProblem.objects.create(
            lesson=cls.a.lesson, problem=cls.problem, score=100
        )
        SEED.create_groups(apps, connection.schema_editor(atomic=False))

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @classmethod
    def make_paper(cls, series, title, slug, year, *divisions):
        paper = ExamPaper.objects.create(
            series=series,
            title=title,
            slug=slug,
            year=year,
            lesson=CourseLesson.objects.create(
                course=cls.course, title=title, points=100
            ),
            is_published=True,
            list_metadata=True,
        )
        paper.divisions.set(
            [ExamDivision.objects.get_or_create(name=name)[0] for name in divisions]
        )
        return paper

    def group(self, series, slug):
        return self.client.get(reverse("exam_group", args=[series.slug, slug]))

    def test_seed_creates_the_requested_groups_once(self):
        def titles(slug):
            return [group.title for group in self.series[slug].groups.all()]

        def youth(*middle):
            return ["Bảng A", "Bảng B", *middle, "Bảng D1", "Bảng M1", "Bảng M2"]

        self.assertEqual(titles("tin-hoc-tre-ha-noi"), youth("Bảng C"))
        self.assertEqual(titles("tin-hoc-tre-toan-quoc"), youth("Bảng C1", "Bảng C2"))
        self.assertEqual(
            titles("olympic-tin-hoc-sinh-vien-toan-quoc"),
            [
                "Khối Cao đẳng",
                "Khối Không Chuyên Tin",
                "Khối Chuyên Tin",
                "Khối Siêu Cup",
            ],
        )
        self.assertEqual(titles("hsg"), [])
        count = ExamGroup.objects.count()
        SEED.create_groups(apps, connection.schema_editor(atomic=False))
        self.assertEqual(ExamGroup.objects.count(), count)

    def test_series_page_shows_groups_instead_of_papers(self):
        response = self.client.get(self.youth.get_absolute_url())
        counts = [card["papers"] for card in response.context["group_cards"]]
        self.assertEqual(counts, [1, 1, 1, 1, 0, 0, 0])
        self.assertContains(response, "dành cho học sinh Tiểu học")
        self.assertContains(response, "fa-puzzle-piece")
        self.assertNotContains(response, self.a.title)

    def test_group_card_counts_problems_of_its_own_papers(self):
        self.client.force_login(self.user)
        response = self.client.get(self.youth.get_absolute_url())
        counts = [card["problems"] for card in response.context["group_cards"]]
        self.assertEqual(counts, [1, 0, 0, 0, 0, 0, 0])

    def test_group_page_lists_only_its_divisions(self):
        response = self.group(self.youth, "bang-c2")
        self.assertContains(response, self.c2.title)
        for paper in (self.a, self.b, self.c):
            self.assertNotContains(response, paper.title)
        # Papers of the former division C are kept with C1.
        self.assertContains(self.group(self.youth, "bang-c1"), self.c.title)
        # Papers of one group only keep a single address.
        self.assertNotContains(response, "?group=")

    def test_short_titles_drop_what_the_page_already_shows(self):
        series = ExamSeries(title="Tin học trẻ Toàn quốc")
        known = {fold("Bảng A"), fold("Khối Siêu cúp")}
        for title, year, academic, expected in (
            (
                "Tin học trẻ Toàn quốc 2026 - Chung kết - Bảng A",
                2026,
                False,
                "Chung kết",
            ),
            (
                "Tin học trẻ Toàn quốc 2020 - Miền Bắc - Bảng C",
                2020,
                False,
                "Miền Bắc - Bảng C",
            ),
            (
                "TIN HOC TRE toàn quốc - Vòng 2 - Năm học 2024-2025 - Ngày 1",
                2024,
                True,
                "Vòng 2 - Ngày 1",
            ),
            ("Đề 2024 lần 2024", 2025, False, "Đề 2024 lần 2024"),
            ("Tin học trẻ Toàn quốc mở rộng 2026", 2026, False, "mở rộng"),
            ("Năm học 2024 - 2025 - Vòng 1", 2024, True, "Vòng 1"),
            # Kept whole: the year cannot be cut out cleanly.
            *(
                (title, 2024, False, title)
                for title in (
                    "Tin học trẻ Toàn quốc (2024)",
                    "Tin học trẻ Toàn quốc - Chung kết (2024-2025)",
                    "Tin học trẻ Toàn quốc - Đề thi ngày 15/3/2024",
                    "Năm học 2023-2024 - Vòng 1",
                    "Năm học 2023 - 2024 - Vòng 1",
                )
            ),
        ):
            with self.subTest(title=title):
                paper = ExamPaper(
                    series=series, title=title, year=year, academic_year=academic
                )
                self.assertEqual(short_paper_title(paper, known), expected)
        with translation.override("en"):
            for title in ("Tin học trẻ Toàn quốc 2026 - Khối siêu cúp", "2026"):
                paper = ExamPaper(
                    series=series, title=title, year=2026, academic_year=False
                )
                self.assertEqual(short_paper_title(paper, known), "2026 paper")

    def test_group_page_keeps_full_titles_that_would_clash(self):
        exam = self.youth.title
        final = self.make_paper(
            self.youth, f"{exam} 2025 - Final - Bảng A", "f", 2025, "Bảng A"
        )
        for slug, title in (("x1", f"{exam} 2024 - Bảng A"), ("x2", "2024")):
            self.make_paper(self.youth, title, slug, 2024, "Bảng A")
        page = self.group(self.youth, "bang-a").context["page"]
        titles = {paper.slug: paper.short_title for paper in page}
        self.assertEqual(titles[final.slug], "Final")
        self.assertEqual(titles["x1"], f"{exam} 2024 - Bảng A")
        self.assertEqual(titles["x2"], "2024")

    def test_unpublished_copies_do_not_lengthen_published_titles(self):
        title = f"{self.youth.title} 2024 - Final - Bảng A"
        for slug in ("final", "final-copy"):
            self.make_paper(self.youth, title, slug, 2024, "Bảng A")
        ExamPaper.objects.filter(slug="final-copy").update(is_published=False)
        editor = User.objects.create_superuser("title_editor", "t@example.com", "test")
        Profile.objects.get_or_create(
            user=editor, defaults={"language": make_language()}
        )
        self.client.force_login(editor)
        page = self.group(self.youth, "bang-a").context["page"]
        titles = {paper.slug: paper.short_title for paper in page}
        self.assertEqual(titles["final"], "Final")
        self.assertEqual(titles["final-copy"], title)

    def test_section_of_several_divisions_keeps_their_names(self):
        exam = self.youth.title
        for year, division in ((2020, "Bảng C"), (2024, "Bảng C1")):
            self.make_paper(
                self.youth,
                f"{exam} {year} - Final - {division}",
                f"final-{year}",
                year,
                division,
            )
        page = self.group(self.youth, "bang-c1").context["page"]
        titles = {paper.slug: paper.short_title for paper in page}
        self.assertEqual(titles["final-2020"], "Final - Bảng C")
        self.assertEqual(titles["final-2024"], "Final")

    def test_empty_and_unknown_groups(self):
        self.assertEqual(self.group(self.youth, "bang-m1").status_code, 200)
        self.assertEqual(self.group(self.youth, "cao-dang").status_code, 404)
        ExamSeries.objects.filter(pk=self.youth.pk).update(is_published=False)
        self.assertEqual(self.group(self.youth, "bang-a").status_code, 404)

    def test_paper_shared_by_two_groups_goes_back_to_the_one_used(self):
        for slug in ("cao-dang", "khong-chuyen-tin"):
            with self.subTest(slug=slug):
                url = f"{self.shared.get_absolute_url()}?group={slug}"
                self.assertContains(self.group(self.students, slug), url)
                back = self.client.get(url).context["back_group"]
                self.assertEqual(back.slug, slug)
        response = self.client.get(self.shared.get_absolute_url())
        self.assertIsNone(response.context["back_group"])
        response = self.client.get(self.a.get_absolute_url())
        self.assertEqual(response.context["back_group"].slug, "bang-a")

    def test_divided_series_never_lists_papers_of_all_divisions(self):
        url = self.youth.get_absolute_url()
        self.client.force_login(self.user)
        for params in ({"q": "2025"}, {"tab": "saved"}, {"year": "2025"}):
            with self.subTest(params=params):
                response = self.client.get(url, params)
                self.assertEqual(len(response.context["group_cards"]), 7)
                self.assertNotContains(response, self.a.title)
                self.assertNotContains(response, 'role="search"')

    def test_editors_see_how_many_papers_have_no_group(self):
        self.make_paper(self.youth, "De le", "stray", 2025)
        url = self.youth.get_absolute_url()
        self.assertEqual(self.client.get(url).context["ungrouped"], 0)
        editor = User.objects.create_superuser("group_editor", password="pass")
        Profile.objects.get_or_create(
            user=editor, defaults={"language": make_language()}
        )
        self.client.force_login(editor)
        self.assertEqual(self.client.get(url).context["ungrouped"], 1)

    def test_papers_without_a_group_are_listed_under_the_groups(self):
        url = self.youth.get_absolute_url()
        heading = 'id="exam-other-title"'
        self.assertNotContains(self.client.get(url), heading)
        stray = self.make_paper(self.youth, "De le", "stray", 2025)
        response = self.client.get(url)
        self.assertContains(response, heading)
        self.assertEqual(response.context["other_papers"], [stray])
        self.assertContains(response, stray.get_absolute_url())
        self.assertNotContains(response, self.a.title)
        ExamPaper.objects.filter(pk=stray.pk).update(is_published=False)
        self.assertNotContains(self.client.get(url), heading)

    def test_library_search_offers_the_matching_section(self):
        def found(query):
            response = self.client.get(reverse("exam_library"), {"q": query})
            return [link for _, link in response.context["sections"]]

        self.assertEqual(found("OLYMPIC"), [self.students.get_absolute_url()])
        self.assertEqual(
            found("olympic, siêu cúp"),
            [reverse("exam_group", args=[self.students.slug, "sieu-cup"])],
        )
        self.assertEqual(
            found("tin học trẻ bảng m1"),
            [reverse("exam_group", args=[self.youth.slug, "bang-m1"])],
        )

    def test_short_terms_match_whole_words(self):
        def titles(query):
            response = self.client.get(reverse("exam_library"), {"q": query})
            return [paper.title for paper in response.context["page"].object_list]

        self.assertEqual(titles("bảng a 2025"), [self.a.title])
        self.assertEqual(titles("bảng c"), [self.c.title])
        self.assertEqual(titles("bảng c2, 2024"), [self.c2.title])
        self.assertEqual(titles("2024-2025 bảng c2"), [self.c2.title])

    def test_search_stays_inside_the_group(self):
        response = self.client.get(
            reverse("exam_group", args=[self.youth.slug, "bang-a"]), {"q": "2025"}
        )
        self.assertContains(response, self.a.title)
        self.assertNotContains(response, self.b.title)
        response = self.client.get(self.series["hsg"].get_absolute_url())
        self.assertContains(response, self.hsg.title)

    def test_admin_edits_groups_inside_the_series(self):
        admin = User.objects.create_superuser("group_admin", password="pass")
        Profile.objects.get_or_create(
            user=admin, defaults={"language": make_language()}
        )
        self.client.force_login(admin)
        response = self.client.get(
            reverse("admin:judge_examseries_change", args=[self.youth.pk])
        )
        self.assertContains(response, "groups-0-title")
        self.assertContains(response, "Bảng C1")
