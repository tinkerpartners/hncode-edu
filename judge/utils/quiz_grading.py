"""
Quiz Grading Utilities

This module contains grading algorithms for different quiz question types.
"""

import json
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Tuple

from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html


def normalize_sa(s, case_sensitive=False):
    """Normalize a short-answer string for comparison.

    Touches ONLY whitespace and case — never meaning-bearing characters.
    Commas, dots, digits, letters, brackets and operators are preserved exactly,
    so "1,2", "1.2", "12" and "1 2" all stay distinct (critical for math/CP).
    Forgives: case, leading/trailing/repeated whitespace, and spaces adjacent to
    punctuation ("5, 8" == "5,8", "Chloe: 5" == "Chloe:5"). It never removes or
    alters punctuation itself, and never removes a space between two alphanumerics
    (so "1 2" != "12").
    """
    s = "" if s is None else str(s)  # tolerate non-string entries (e.g. numbers)
    if not case_sensitive:
        s = s.lower()
    s = s.strip()
    s = re.sub(r"\s+", " ", s)  # collapse whitespace runs to a single space
    s = re.sub(r"\s*([^\w\s])\s*", r"\1", s)  # drop spaces adjacent to punctuation
    return s


def sa_exact_match(text, answers, case_sensitive=False):
    """True if `text` normalizes equal to ANY entry in `answers` (logical OR)."""
    normalized = normalize_sa(text, case_sensitive)
    return any(normalized == normalize_sa(a, case_sensitive) for a in answers)


def grade_multiple_choice(answer) -> Tuple[float, bool]:
    """
    Grade MC/TF question - single correct choice.

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct)
    """
    from judge.models.quiz import QuizQuestionAssignment

    question = answer.question
    correct_answers = question.correct_answers

    if not correct_answers:
        return (0, False)

    correct_id = correct_answers.get("answers")
    selected_id = answer.answer

    is_correct = selected_id == correct_id

    # Get points from assignment
    try:
        assignment = QuizQuestionAssignment.objects.get(
            quiz=answer.attempt.quiz, question=question
        )
        points = assignment.points if is_correct else 0
    except QuizQuestionAssignment.DoesNotExist:
        points = 1.0 if is_correct else 0  # Default fallback

    return (points, is_correct)


def grade_multiple_answer(answer) -> Tuple[float, bool]:
    """
    Grade MA question using the configured grading strategy.

    Grading Strategies:
    - all_or_nothing: Full points only if exact match (default)
    - partial_credit: Proportional credit with penalty for wrong answers
    - right_minus_wrong: +1 for each correct, -1 for each wrong (normalized)
    - correct_only: Points for correct answers, no penalty for wrong

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct)
    """
    from judge.models.quiz import QuizQuestionAssignment

    question = answer.question
    correct_answers = question.correct_answers

    if not correct_answers:
        return (0, False)

    correct_ids = set(correct_answers.get("answers", []))

    # Parse selected answers (stored as JSON string)
    selected_ids = set()
    if answer.answer:
        try:
            if isinstance(answer.answer, str):
                selected_ids = set(json.loads(answer.answer))
            elif isinstance(answer.answer, list):
                selected_ids = set(answer.answer)
        except (json.JSONDecodeError, TypeError):
            pass

    # Get all choice IDs to determine wrong choices
    all_choice_ids = set(c["id"] for c in (question.choices or []))
    wrong_ids = all_choice_ids - correct_ids

    # Calculate hits and misses
    correct_selected = len(selected_ids & correct_ids)
    wrong_selected = len(selected_ids & wrong_ids)
    total_correct = len(correct_ids)
    total_wrong = len(wrong_ids)

    # Get max points from assignment
    try:
        assignment = QuizQuestionAssignment.objects.get(
            quiz=answer.attempt.quiz, question=question
        )
        max_points = assignment.points
    except QuizQuestionAssignment.DoesNotExist:
        max_points = 1.0  # Default fallback

    # Get grading strategy (default to all_or_nothing for backwards compatibility)
    strategy = (
        getattr(question, "grading_strategy", "all_or_nothing") or "all_or_nothing"
    )

    # Apply grading strategy
    if strategy == "all_or_nothing":
        score_ratio = 1.0 if selected_ids == correct_ids else 0.0

    elif strategy == "partial_credit":
        # Proportional credit with penalty
        # Formula: (correct_selected / total_correct) - (wrong_selected / total_wrong)
        if total_correct == 0:
            score_ratio = 0.0
        else:
            credit = correct_selected / total_correct
            penalty = (wrong_selected / total_wrong) if total_wrong > 0 else 0
            score_ratio = max(0, credit - penalty)

    elif strategy == "right_minus_wrong":
        # +1 for each correct, -1 for each wrong (normalized to total_correct)
        if total_correct == 0:
            score_ratio = 0.0
        else:
            net_correct = correct_selected - wrong_selected
            score_ratio = max(0, net_correct / total_correct)

    elif strategy == "correct_only":
        # Points only for correct answers, no penalty for wrong
        if total_correct == 0:
            score_ratio = 0.0
        else:
            score_ratio = correct_selected / total_correct

    else:
        # Fallback to all_or_nothing
        score_ratio = 1.0 if selected_ids == correct_ids else 0.0

    points = max_points * score_ratio
    is_correct = score_ratio == 1.0

    return (points, is_correct)


def grade_short_answer(answer) -> Tuple[float, bool, bool]:
    """
    Grade SA question - match against patterns.

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct, needs_manual_grading)
    """
    from judge.models.quiz import QuizQuestionAssignment

    question = answer.question
    correct_answers = question.correct_answers
    text = (answer.answer or "").strip()

    if not correct_answers:
        return (0, False, True)  # Needs manual grading

    config = correct_answers
    case_sensitive = config.get("case_sensitive", False)
    answer_type = config.get("type", "exact")
    answers = config.get("answers", [])

    if not answers:
        return (0, False, True)

    is_correct = False

    if answer_type == "exact":
        # Normalized exact: forgives whitespace/case, never touches meaning.
        is_correct = sa_exact_match(text, answers, case_sensitive)

    elif answer_type == "regex":
        # Legacy: retained for old questions; no longer creatable in the UI.
        flags = 0 if case_sensitive else re.IGNORECASE
        for pattern in answers:
            try:
                if re.match(pattern, text, flags):
                    is_correct = True
                    break
            except re.error:
                continue

    # Get points from assignment
    try:
        assignment = QuizQuestionAssignment.objects.get(
            quiz=answer.attempt.quiz, question=question
        )
        points = assignment.points if is_correct else 0
    except QuizQuestionAssignment.DoesNotExist:
        points = 1.0 if is_correct else 0  # Default fallback

    # If correct, no manual review needed
    # If incorrect but has non-empty answer, flag for manual review
    # (teacher may want to give partial credit or the pattern was too strict)
    needs_manual = not is_correct and bool(text)

    return (points, is_correct, needs_manual)


def evaluate_blanks(answer):
    """Per-blank verdicts for an FB answer: [{blank, value, is_correct}, ...].

    Each blank is matched with the same normalized-exact rule as SA, so a blank's
    "answers" list keeps SA's logical-OR meaning: a set of equivalent alternatives
    for that ONE blank. Returns [] when the question has no usable blanks.
    """
    from judge.models.quiz import get_fill_blanks, parse_blank_values

    question = answer.question
    blanks = get_fill_blanks(question.correct_answers)
    if not blanks:
        return []

    case_sensitive = bool((question.correct_answers or {}).get("case_sensitive", False))
    values = parse_blank_values(answer.answer, len(blanks))

    return [
        {
            "blank": blank,
            "value": value,
            "is_correct": sa_exact_match(
                value.strip(), blank["answers"], case_sensitive
            ),
        }
        for blank, value in zip(blanks, values)
    ]


def count_correct_blanks(answer) -> Tuple[int, int]:
    """(correct blanks, total blanks) for an FB answer."""
    results = evaluate_blanks(answer)
    return (sum(1 for r in results if r["is_correct"]), len(results))


def fill_blank_score_ratio(answer) -> float:
    """0..1 score for an FB answer under the question's grading strategy.

    - all_or_nothing: every blank, or nothing.
    - blank_weighted: each blank's own share, normalized by the sum of all the
      weights, so an author who enters 3/7 gets the same result as 30/70.
    - blank_ladder:   a percent per *number* of correct blanks, defaulting to the
      graduation-exam 10/25/50/100 for a 4-blank question.
    - correct_only (and anything unrecognised): an even share per blank.
    """
    from judge.models.quiz import get_fill_ladder

    results = evaluate_blanks(answer)
    total = len(results)
    if not total:
        return 0.0

    correct = sum(1 for r in results if r["is_correct"])
    strategy = getattr(answer.question, "grading_strategy", "all_or_nothing")

    if strategy == "all_or_nothing":
        return 1.0 if correct == total else 0.0

    if strategy == "blank_weighted":
        pool = sum(r["blank"]["weight"] for r in results)
        if pool <= 0:
            # Nothing was weighted — fall back to an even split rather than
            # scoring every blank zero.
            return correct / total
        earned = sum(r["blank"]["weight"] for r in results if r["is_correct"])
        return min(1.0, earned / pool)

    if strategy == "blank_ladder":
        if not correct:
            return 0.0
        ladder = get_fill_ladder(answer.question.correct_answers, total)
        return ladder[correct - 1] / 100.0

    return correct / total


def fill_blank_partial_credit(answer) -> Decimal:
    """Partial credit for an FB answer, as the 0..1 Decimal the field accepts.

    This is the fraction of the question's points actually awarded, so it stays
    consistent with `points` under every strategy — under all_or_nothing a
    half-right answer scores 0 points and 0 partial credit, not 0.5.
    QuizAnswer.partial_credit is DecimalField(max_digits=3, decimal_places=2), so
    the ratio has to be quantized before it is stored.
    """
    ratio = Decimal(str(fill_blank_score_ratio(answer)))
    return ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def grade_fill_blank(answer) -> Tuple[float, bool, bool]:
    """
    Grade FB question - one independent blank at a time.

    The blanks are ANDed: by default the score is proportional to how many of them
    are right; grading_strategy "all_or_nothing" requires every blank.

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct, needs_manual_grading)
    """
    from judge.models.quiz import QuizQuestionAssignment

    correct, total = count_correct_blanks(answer)
    if not total:
        return (0, False, True)  # Nothing to grade against

    # Get max points from assignment
    try:
        assignment = QuizQuestionAssignment.objects.get(
            quiz=answer.attempt.quiz, question=answer.question
        )
        max_points = assignment.points
    except QuizQuestionAssignment.DoesNotExist:
        max_points = 1.0  # Default fallback

    return (max_points * fill_blank_score_ratio(answer), correct == total, False)


def grade_essay(answer) -> Tuple[float, bool, bool]:
    """
    Grade ES question - always needs manual grading.

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct, needs_manual_grading)
    """
    # Essay questions always need manual grading
    return (0, False, True)


def grade_answer(answer) -> Tuple[float, bool, bool]:
    """
    Grade a single answer based on question type.

    Args:
        answer: QuizAnswer instance

    Returns:
        Tuple of (points_earned, is_correct, needs_manual_grading)
    """
    qtype = answer.question.question_type

    if qtype in ("MC", "TF"):
        points, is_correct = grade_multiple_choice(answer)
        return (points, is_correct, False)

    elif qtype == "MA":
        points, is_correct = grade_multiple_answer(answer)
        return (points, is_correct, False)

    elif qtype == "SA":
        return grade_short_answer(answer)

    elif qtype == "FB":
        return grade_fill_blank(answer)

    elif qtype == "ES":
        return grade_essay(answer)

    return (0, False, True)


def auto_grade_answer(answer) -> bool:
    """
    Auto-grade a single answer and save the result.

    Args:
        answer: QuizAnswer instance

    Returns:
        True if grading was performed (even if incorrect),
        False if manual grading is needed
    """
    points, is_correct, needs_manual = grade_answer(answer)

    if needs_manual and answer.question.question_type == "ES":
        # Essay questions - don't mark as graded
        return False

    answer.points = points
    answer.is_correct = is_correct
    # FB is the one auto-graded type that can be genuinely partly right, so it
    # records the real per-blank ratio instead of the 0/1 the others store.
    answer.partial_credit = (
        fill_blank_partial_credit(answer)
        if answer.question.question_type == "FB"
        else (1.0 if is_correct else 0.0)
    )
    answer.graded_at = timezone.now()
    answer.save(update_fields=["points", "is_correct", "partial_credit", "graded_at"])

    return True


def auto_grade_quiz_attempt(attempt) -> float:
    """
    Auto-grade all answers in an attempt.

    Args:
        attempt: QuizAttempt instance

    Returns:
        Total score achieved
    """
    total_score = 0

    for answer in attempt.answers.all():
        qtype = answer.question.question_type

        if qtype in ("MC", "TF"):
            points, is_correct = grade_multiple_choice(answer)
            answer.points = points
            answer.is_correct = is_correct
            answer.partial_credit = 1.0 if is_correct else 0.0
            answer.graded_at = timezone.now()

        elif qtype == "MA":
            points, is_correct = grade_multiple_answer(answer)
            answer.points = points
            answer.is_correct = is_correct
            answer.partial_credit = 1.0 if is_correct else 0.0
            answer.graded_at = timezone.now()

        elif qtype == "SA":
            points, is_correct, needs_manual = grade_short_answer(answer)
            answer.points = points
            answer.is_correct = is_correct
            answer.partial_credit = 1.0 if is_correct else 0.0
            # Always mark as graded — wrong answers get 0 points,
            # teacher can manually adjust via grading dashboard if needed
            answer.graded_at = timezone.now()

        elif qtype == "FB":
            points, is_correct, needs_manual = grade_fill_blank(answer)
            answer.points = points
            answer.is_correct = is_correct
            # Real per-blank ratio — an FB answer can be genuinely partly right.
            answer.partial_credit = fill_blank_partial_credit(answer)
            answer.graded_at = timezone.now()

        elif qtype == "ES":
            # Essay always needs manual grading
            answer.points = 0
            answer.is_correct = False
            answer.partial_credit = 0.0
            # Don't set graded_at - needs manual review

        answer.save()
        total_score += answer.points

    # Calculate max score from assignments
    from judge.models.quiz import QuizQuestionAssignment

    max_score = 0
    assignments = QuizQuestionAssignment.objects.filter(quiz=attempt.quiz)
    for assignment in assignments:
        max_score += assignment.points

    # Update attempt score and max_score
    attempt.score = total_score
    attempt.max_score = max_score
    attempt.save(update_fields=["score", "max_score"])

    # Update contest participation if applicable
    if hasattr(attempt, "contest_participation") and attempt.contest_participation:
        try:
            attempt.contest_participation.recompute_results()
            # Post ranking-update event for live scoreboard
            from judge.models import Contest
            from judge import event_poster as event

            contest = attempt.contest_participation.contest
            if contest.scoreboard_visibility == Contest.SCOREBOARD_VISIBLE:
                event.post(
                    "contest_%s" % contest.key,
                    {"type": "ranking-update"},
                )
        except Exception:
            pass

    # Update best quiz attempt cache for course lesson grade tracking
    from judge.models import BestQuizAttempt

    BestQuizAttempt.update_from_attempt(attempt)

    return total_score


def calculate_attempt_score(attempt) -> Tuple[float, float]:
    """
    Calculate the total score and max score for an attempt.

    Args:
        attempt: QuizAttempt instance

    Returns:
        Tuple of (score, max_score)
    """
    from judge.models.quiz import QuizQuestionAssignment

    total_score = 0
    max_score = 0

    assignments = QuizQuestionAssignment.objects.filter(quiz=attempt.quiz)
    assignment_points = {a.question_id: a.points for a in assignments}

    for answer in attempt.answers.all():
        total_score += answer.points or 0
        max_score += assignment_points.get(answer.question_id, 1.0)  # Default fallback

    return (total_score, max_score)


def notify_graders_for_essay(attempt):
    """
    Notify the people who grade this attempt when essay answers need grading.

    An ordinary Quiz is graded by its authors and curators. A sectioned Quiz is
    graded where it was assigned: the course teachers or the contest editors.

    Args:
        attempt: QuizAttempt instance
    """
    if attempt.quiz.is_sectioned:
        session = attempt.paper_session
        if session.pending:
            url = reverse("paper_manual", args=[attempt.quiz.code, session.pk])
            _notify_graders(attempt, _paper_grader_ids(attempt), url)
        return

    # Check if there are essay questions that need grading
    has_essays = attempt.answers.filter(
        question__question_type="ES",
        graded_at__isnull=True,
    ).exists()

    if not has_essays:
        return

    _notify_graders(
        attempt,
        _editor_ids(attempt.quiz),
        reverse("attempt_grade", args=[attempt.id]),
    )


def _editor_ids(item):
    return {
        *item.authors.values_list("id", flat=True),
        *item.curators.values_list("id", flat=True),
    }


def _paper_grader_ids(attempt):
    """The same people can_grade_paper lets in, without site administrators."""
    from judge.models.course import EDITABLE_ROLES, CourseRole

    if attempt.contest_participation_id:
        return set(attempt.contest_participation.contest.editor_ids)
    if attempt.lesson_quiz_id:
        return set(
            CourseRole.objects.filter(
                course_id=attempt.lesson_quiz.lesson.course_id,
                role__in=EDITABLE_ROLES,
            ).values_list("user_id", flat=True)
        )
    return _editor_ids(attempt.quiz)


def _notify_graders(attempt, grader_ids, url):
    from judge.models.notification import Notification, NotificationCategory

    if not grader_ids:
        return
    quiz = attempt.quiz
    Notification.objects.bulk_create_notifications(
        user_ids=list(grader_ids),
        category=NotificationCategory.QUIZ_NEEDS_GRADING,
        html_link=format_html('<a href="{}">{}</a>', url, quiz.title),
        author=attempt.user,
        extra_data={
            "quiz_code": quiz.code,
            "quiz_title": quiz.title,
            "student_username": attempt.user.user.username,
            "attempt_id": attempt.id,
        },
        deduplicate=True,
    )
