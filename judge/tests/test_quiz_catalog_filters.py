from django.test import RequestFactory, TestCase
from django.urls import reverse

from judge.models import (
    Contest,
    ContestParticipation,
    ContestProblem,
    ExamDivision,
    ExamPaper,
    ExamSeries,
    Quiz,
    QuizAttempt,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_filters import QuizFilters, page_prefix


class QuizCatalogFilterTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)

    def setUp(self):
        self.a = Quiz.objects.create(
            code="cat_math",
            title="Phân số minh họa",
            subject="Toán",
            topic="Phân số",
            is_public=True,
        )
        self.b = Quiz.objects.create(
            code="cat_english",
            title="Reading practice",
            subject="Tiếng Anh",
            topic="Reading",
            is_public=True,
        )
        for quiz in (self.a, self.b):
            quiz.authors.add(self.author.profile)
            ContestProblem.objects.create(
                contest=self.contest, quiz=quiz, points=10, order=quiz.pk
            )
        self.hidden = Contest.objects.create(
            key="cat_hidden",
            name="SECRET CONTEST TITLE",
            is_visible=False,
            start_time=self.contest.start_time,
            end_time=self.contest.end_time,
        )
        ContestProblem.objects.create(
            contest=self.hidden, quiz=self.a, points=10, order=0
        )
        self.series = ExamSeries.objects.create(
            title="Catalog series",
            slug="cat_series",
            category="QA",
            region="QA",
            is_published=True,
        )
        self.division = ExamDivision.objects.create(name="Bảng THCS")
        paper = ExamPaper.objects.create(
            series=self.series,
            title="Bộ đề QA",
            slug="cat_paper",
            year=2026,
            contest=self.contest,
            is_published=True,
            list_metadata=True,
        )
        paper.divisions.add(self.division)
        self.secret_division = ExamDivision.objects.create(name="SECRET DIVISION")
        paper = ExamPaper.objects.create(
            series=self.series,
            title="Private source",
            slug="secret",
            year=2026,
            contest=self.hidden,
            is_published=True,
        )
        paper.divisions.add(self.secret_division)

    def request(self, **params):
        request = RequestFactory().get("/quiz/", params)
        request.user = self.student
        request.profile = self.student.profile
        return request

    def test_combined_facets_and_search_do_not_duplicate_results(self):
        request = self.request(
            search="Phân",
            subject="Toán",
            topic="Phân số",
            contest=str(self.contest.pk),
            division=str(self.division.pk),
        )
        filters = QuizFilters(
            request, Quiz.objects.filter(pk__in=[self.a.pk, self.b.pk])
        )
        self.assertEqual(list(filters.apply(filters.base)), [self.a])
        self.assertEqual(list(filters.context()["subjects"]), ["Tiếng Anh", "Toán"])

    def test_private_contest_and_division_never_leak_from_public_quiz(self):
        scope = Quiz.objects.filter(pk=self.a.pk)
        filters = QuizFilters(self.request(), scope)
        self.assertNotIn(self.hidden.pk, dict(filters.context()["contests"]))
        self.assertNotIn(self.secret_division.pk, dict(filters.context()["divisions"]))
        for key, value in [
            ("contest", self.hidden.pk),
            ("division", self.secret_division.pk),
            ("contest", "bad"),
            ("division", "9999999999999999999999999"),
        ]:
            filters = QuizFilters(self.request(**{key: str(value)}), scope)
            self.assertFalse(filters.apply(scope).exists())

    def test_filters_never_broaden_the_callers_quiz_scope(self):
        filters = QuizFilters(
            self.request(subject="Tiếng Anh"), Quiz.objects.filter(pk=self.a.pk)
        )
        self.assertFalse(filters.apply(filters.base).exists())
        self.assertEqual(list(filters.context()["subjects"]), ["Toán"])

    def test_attempt_filter_uses_actual_contest_instead_of_quiz_membership(self):
        participation = ContestParticipation.objects.create(
            contest=self.contest, user=self.student.profile
        )
        practice = QuizAttempt.objects.create(quiz=self.a, user=self.student.profile)
        exam = QuizAttempt.objects.create(
            quiz=self.a, user=self.student.profile, contest_participation=participation
        )
        filters = QuizFilters(
            self.request(contest=str(self.contest.pk)),
            Quiz.objects.filter(pk=self.a.pk),
        )
        self.assertEqual(
            list(
                filters.apply_attempts(
                    QuizAttempt.objects.filter(pk__in=[practice.pk, exam.pk])
                )
            ),
            [exam],
        )

    def test_practice_and_library_pages_filter_and_hide_code_text(self):
        self.client.force_login(self.author)
        response = self.client.get(
            reverse("quiz_list"),
            {"subject": "Toán", "topic": "Phân số", "contest": self.contest.pk},
        )
        self.assertEqual(list(response.context_data["quizzes"]), [self.a])
        self.assertContains(response, "quiz-practice-table")
        self.assertNotContains(response, ">cat_math<")
        response = self.client.get(
            reverse("paper_library"), {"subject": "Toán", "division": self.division.pk}
        )
        self.assertEqual(list(response.context_data["papers"]), [self.a])
        self.assertNotContains(response, ">cat_math<")

    def test_pagination_preserves_all_filters_and_replaces_page(self):
        request = self.request(
            search="Đề Toán",
            subject="Toán",
            contest="12",
            division="3",
            topic="Phân số",
            page="2",
        )
        prefix = page_prefix(request)
        self.assertNotIn("page=2", prefix)
        self.assertIn("contest=12", prefix)
        self.assertIn("division=3", prefix)
        self.assertTrue(prefix.endswith("page="))
