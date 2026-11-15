import logging
from decimal import Decimal
from secrets import randbits

from django.db import transaction
from django.utils import timezone

from judge.models import (
    ContestParticipation,
    QuizAttempt,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.utils.quiz_paper import PaperError, questions, score, make_layout

logger = logging.getLogger(__name__)


@transaction.atomic
def start_session(quiz, participation):
    # Serialize start requests for this student without locking the entire exam.
    participation = ContestParticipation.objects.select_for_update().get(
        pk=participation.pk
    )
    previous = QuizPaperSession.objects.filter(
        attempt__quiz=quiz, attempt__contest_participation=participation
    ).first()
    if previous:
        return previous
    current = timezone.now()
    contest = participation.contest
    if (
        participation.virtual
        or not contest.start_time <= current < participation.end_time
    ):
        raise PaperError("Ca thi không mở cho lượt làm này.")
    version = QuizPaperVersion.objects.filter(quiz=quiz).first()
    if version is None:
        raise PaperError("Đề chưa được phát hành.")
    attempt = QuizAttempt.objects.create(
        quiz=quiz,
        user_id=participation.user_id,
        contest_participation=participation,
        max_score=version.total,
    )
    return QuizPaperSession.objects.create(
        attempt=attempt,
        version=version,
        deadline=participation.end_time,
        layout=make_layout(version.data, randbits(64)),
    )


def update_contest(participation_id):
    try:
        ContestParticipation.objects.get(pk=participation_id).recompute_results()
    except Exception:
        logger.exception(
            "Quiz paper score sync failed for participation %s", participation_id
        )
        raise


def grade_session(session, manual=None):
    results = {}
    subtotal = {}
    pending = False
    for qid, sid, q in questions(session.version.data):
        if manual is None:
            updated = None
        else:
            updated = manual.get(qid)
        earned = score(q, session.answers.get(qid), updated)
        results[qid] = str(earned) if earned is not None else None
        pending |= earned is None
        subtotal[sid] = subtotal.get(sid, Decimal(0)) + (earned or Decimal(0))
    session.results = {
        "questions": results,
        "sections": {sid: str(mark) for sid, mark in subtotal.items()},
    }
    session.pending = pending
    attempt = session.attempt
    attempt.score = None if pending else sum(subtotal.values(), Decimal(0))
    return session


def finalize_locked(session, now):
    if session.finished_at is not None:
        return
    session.finished_at = min(now, session.deadline)
    attempt = session.attempt
    grade_session(session)
    attempt.is_submitted = True
    attempt.end_time = session.finished_at
    attempt.save(update_fields=["score", "is_submitted", "end_time"])
    session.save(
        update_fields=[
            "answers",
            "revision",
            "results",
            "pending",
            "finished_at",
            "updated_at",
        ]
    )
    transaction.on_commit(
        lambda: update_contest(attempt.contest_participation_id), robust=True
    )


def finalize_due_sessions(limit=100):
    now = timezone.now()
    due = list(
        QuizPaperSession.objects.filter(finished_at__isnull=True, deadline__lte=now)
        .order_by("deadline", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    for pk in due:
        with transaction.atomic():
            session = QuizPaperSession.objects.select_for_update().filter(pk=pk).first()
            if session:
                finalize_locked(session, now)
    return len(due)
