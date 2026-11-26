"""Catalog facets narrow permission-scoped queries; they never grant access."""

from django.db.models import Q

from judge.models import Contest, ExamDivision, ExamPaper


class QuizFilters:
    def __init__(self, request, quizzes, *, search_key="search", search=True):
        self.request = request
        self.base = quizzes.order_by()
        self.search_key = search_key
        self.search = request.GET.get(search_key, "").strip()[:100] if search else ""
        self.subject = request.GET.get("subject", "").strip()[:100]
        self.topic = request.GET.get("topic", "").strip()[:100]
        self.contest = self._number(request.GET.get("contest", ""))
        self.division = self._number(request.GET.get("division", ""))
        self.invalid = any(
            request.GET.get(key) and not self._number(request.GET[key])
            for key in ("contest", "division")
        )
        self.visible_contests = Contest.get_visible_contests(request.user).order_by()
        self.contests = self.visible_contests.filter(
            contest_problems__quiz_id__in=self.base.values("pk")
        ).distinct()
        # Division is existing exam-library metadata, not a guessed Quiz tag.
        published = ExamPaper.objects.filter(
            is_published=True, series__is_published=True
        )
        # Metadata-only facets must not reveal classifications of locked
        # lessons or a contest whose problems are not yet visible. Authors
        # explicitly publish lookup metadata through the library's flag.
        if not request.user.has_perm("judge.change_exampaper"):
            published = published.filter(list_metadata=True)
        self.papers = published.filter(
            Q(lesson__lesson_quizzes__quiz_id__in=self.base.values("pk"))
            | Q(contest__contest_problems__quiz_id__in=self.base.values("pk"))
            | Q(mock_contest__contest_problems__quiz_id__in=self.base.values("pk"))
        ).order_by()

    @staticmethod
    def _number(value):
        return (
            value if value.isascii() and value.isdecimal() and len(value) <= 10 else ""
        )

    def _fields(self, query, prefix=""):
        if self.subject:
            query = query.filter(**{prefix + "subject__iexact": self.subject})
        if self.topic:
            query = query.filter(**{prefix + "topic__iexact": self.topic})
        if self.search:
            query = query.filter(
                Q(**{prefix + "title__icontains": self.search})
                | Q(**{prefix + "code__icontains": self.search})
                | Q(**{prefix + "topic__icontains": self.search})
                | Q(**{prefix + "tags__icontains": self.search})
                | Q(**{prefix + "subject__icontains": self.search})
            )
        return query

    def apply(self, quizzes):
        if self.invalid:
            return quizzes.none()
        query = self._fields(quizzes)
        if self.contest:
            query = query.filter(
                contest_quizzes__contest_id__in=self.contests.filter(
                    pk=self.contest
                ).values("pk")
            )
        if self.division:
            papers = self.papers.filter(divisions=self.division)
            if self.contest:
                papers = papers.filter(
                    Q(contest_id=self.contest) | Q(mock_contest_id=self.contest)
                )
            query = query.filter(
                Q(course_lessons__lesson_id__in=papers.values("lesson_id"))
                | Q(contest_quizzes__contest_id__in=papers.values("contest_id"))
                | Q(contest_quizzes__contest_id__in=papers.values("mock_contest_id"))
            )
        return query.distinct()

    def apply_attempts(self, attempts):
        if self.invalid:
            return attempts.none()
        query = self._fields(attempts, "quiz__")
        if self.contest:
            query = query.filter(
                contest_participation__contest_id__in=self.contests.filter(
                    pk=self.contest
                ).values("pk")
            )
        if self.division:
            papers = self.papers.filter(divisions=self.division)
            query = query.filter(
                Q(lesson_quiz__lesson_id__in=papers.values("lesson_id"))
                | Q(contest_participation__contest_id__in=papers.values("contest_id"))
                | Q(
                    contest_participation__contest_id__in=papers.values(
                        "mock_contest_id"
                    )
                )
            )
        return query

    def context(self):
        papers = self.papers
        if self.contest:
            papers = papers.filter(
                Q(contest_id=self.contest) | Q(mock_contest_id=self.contest)
            )
        subjects = (
            self.base.exclude(subject="").values_list("subject", flat=True).distinct()
        )
        topics = self.base
        if self.subject:
            topics = topics.filter(subject__iexact=self.subject)
        return {
            "subject": self.subject,
            "topic": self.topic,
            "contest": self.contest,
            "division": self.division,
            "subjects": subjects.order_by("subject"),
            "topics": topics.exclude(topic="")
            .order_by("topic")
            .values_list("topic", flat=True)
            .distinct(),
            "contests": self.contests.order_by("name", "pk").values_list("pk", "name"),
            "divisions": ExamDivision.objects.filter(exampaper__in=papers)
            .order_by("name")
            .values_list("pk", "name")
            .distinct(),
            "active": bool(
                self.search
                or self.subject
                or self.topic
                or self.contest
                or self.division
                or self.invalid
            ),
        }


def page_prefix(request):
    query = request.GET.copy()
    query.pop("page", None)
    return "?" + (query.urlencode() + "&" if query else "") + "page="
