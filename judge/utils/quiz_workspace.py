"""Access rules shared by quiz authoring and grading screens."""

from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When

from judge.models import Contest, Quiz, QuizAnswer, QuizQuestion


def editable_quizzes(user):
    if not user.is_authenticated:
        return Quiz.objects.none()
    if user.is_superuser:
        return Quiz.objects.all()
    return Quiz.objects.filter(
        Q(authors=user.profile) | Q(curators=user.profile)
    ).distinct()


def reusable_questions(user):
    if not user.is_authenticated:
        return QuizQuestion.objects.filter(is_public=True)
    if user.is_superuser:
        return QuizQuestion.objects.all()
    return QuizQuestion.objects.filter(
        Q(is_public=True) | Q(authors=user.profile) | Q(curators=user.profile)
    ).distinct()


def editable_contests(user):
    if not user.is_authenticated:
        return Contest.objects.none()
    if user.has_perm("judge.edit_all_contest"):
        return Contest.objects.all()
    return Contest.objects.filter(
        Q(authors=user.profile) | Q(curators=user.profile)
    ).distinct()


def grading_scope(queryset, user):
    legacy = Q(
        quiz__is_sectioned=False, quiz_id__in=editable_quizzes(user).values("pk")
    )
    sectioned = Q(
        quiz__is_sectioned=True,
        paper_session__isnull=False,
        contest_participation__contest_id__in=editable_contests(user).values("pk"),
    )
    return queryset.filter(is_submitted=True).filter(legacy | sectioned)


def with_grading_state(queryset):
    ungraded_essays = QuizAnswer.objects.filter(
        attempt_id=OuterRef("pk"),
        question__question_type="ES",
        graded_at__isnull=True,
    )
    return queryset.annotate(
        needs_review=Case(
            When(
                Q(paper_session__pending=True) | Exists(ungraded_essays),
                then=Value(True),
            ),
            default=Value(False),
            output_field=BooleanField(),
        )
    )
