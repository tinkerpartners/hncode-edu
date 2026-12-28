"""Finalize a regular QuizAttempt using only answers for its own questions."""

import json
from datetime import timedelta

from django.utils import timezone

from judge.models import QuizAnswer, QuizQuestionAssignment
from judge.utils.quiz_grading import auto_grade_quiz_attempt, notify_graders_for_essay

# The page submits itself at zero, so the form always arrives a moment later.
GRACE = timedelta(seconds=10)


def late_form(attempt, data):
    """The form of an expired attempt, if it was on its way at the bell."""
    now = timezone.now()
    ends = []
    if attempt.time_limit_minutes:
        ends.append(attempt.start_time + timedelta(minutes=attempt.time_limit_minutes))
    participation = attempt.contest_participation
    if participation:
        if participation.is_disqualified or participation.strict_locked_at:
            return None
        ends.append(participation.end_time)
    return data if ends and now <= min(ends) + GRACE else None


def finish_regular_attempt(attempt, submitted=None):
    """Caller must hold the attempt lock. Omit form data after the deadline."""
    if attempt.is_submitted or attempt.quiz.is_sectioned:
        return
    types = dict(
        QuizQuestionAssignment.objects.filter(quiz_id=attempt.quiz_id).values_list(
            "question_id", "question__question_type"
        )
    )
    # Remove invalid rows created by old lesson clients before grading them.
    answers = QuizAnswer.objects.filter(attempt_id=attempt.pk)
    answers.exclude(question_id__in=types).delete()
    existing = {answer.question_id: answer for answer in answers}
    inserts = []
    updates = []
    now = timezone.now()

    for qid, kind in types.items():
        key = f"q_{qid}"
        sent = submitted is not None and (key in submitted or kind == "MA")
        value = ""
        if sent and kind in {"MA", "FB"}:
            value = json.dumps(submitted.getlist(key))
        elif sent:
            value = submitted[key]
        answer = existing.get(qid)
        if answer is None:
            inserts.append(QuizAnswer(attempt=attempt, question_id=qid, answer=value))
        elif sent and answer.answer != value:
            answer.answer = value
            answer.answered_at = now
            updates.append(answer)

    if inserts:
        QuizAnswer.objects.bulk_create(inserts)
    if updates:
        QuizAnswer.objects.bulk_update(updates, ["answer", "answered_at"])
    attempt.end_time = now
    attempt.is_submitted = True
    attempt.save(update_fields=["end_time", "is_submitted"])
    auto_grade_quiz_attempt(attempt)
    notify_graders_for_essay(attempt)
