"""Access rules shared by quiz authoring and grading screens."""

from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When

from judge.models import Contest, Course, CourseRole, Quiz, QuizAnswer, QuizQuestion
from judge.models.course import EDITABLE_ROLES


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
    lesson_courses = (
        Course.objects.all()
        if user.is_superuser
        else CourseRole.objects.filter(
            user=user.profile,
            role__in=EDITABLE_ROLES,
        )
    )
    lesson_ids = lesson_courses.values("pk" if user.is_superuser else "course_id")
    assigned = (
        Q(
            contest_participation__contest_id__in=editable_contests(user).values("pk"),
        )
        | Q(lesson_quiz__lesson__course_id__in=lesson_ids)
        | Q(
            contest_participation__isnull=True,
            lesson_quiz__isnull=True,
            quiz_id__in=editable_quizzes(user).values("pk"),
        )
    )
    sectioned = Q(paper_session__isnull=False) & assigned
    return queryset.filter(is_submitted=True).filter(legacy | sectioned)


def can_grade_paper(user, attempt):
    if attempt.contest_participation_id:
        return attempt.contest_participation.contest.is_editable_by(user)
    if attempt.lesson_quiz_id:
        return Course.is_editable_by(attempt.lesson_quiz.lesson.course, user.profile)
    return attempt.quiz.is_editable_by(user)


def can_open_attempt(user, attempt):
    """Whether a link to this result leads somewhere for the viewer."""
    if not attempt.quiz.is_sectioned:
        return attempt.is_accessible_by(user)
    return attempt.user_id == user.profile.pk or can_grade_paper(user, attempt)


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
