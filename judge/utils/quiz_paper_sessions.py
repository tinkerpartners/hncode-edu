import logging
from decimal import Decimal
from secrets import randbits
from datetime import timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from judge.models import (
    BestQuizAttempt,
    ContestParticipation,
    Profile,
    Quiz,
    QuizAttempt,
    QuizPaperDelivery,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.utils.contest_strict import is_strict_live
from judge.utils.quiz_grading import notify_graders_for_essay
from judge.utils.quiz_paper import PaperError, questions, score, make_layout
from judge.utils.quiz_rules import (
    attempt_limit,
    check_open,
    deadline_for,
    extension_for,
)

logger = logging.getLogger(__name__)
# Answers sent at the bell may still be on the way.
GRACE = timedelta(seconds=10)


@transaction.atomic
def start_session(quiz, participation=None, *, delivery=None, profile=None):
    # Share the assignment/publish lock, then reload the delivery: a request may
    # have resolved its entry before a teacher finished changing an unused slot.
    Quiz.objects.select_for_update().get(pk=quiz.pk)
    if delivery:
        delivery = QuizPaperDelivery.objects.select_related(
            "version", "lesson", "contest"
        ).get(pk=delivery.pk)
    deadline = None
    maximum = 0
    lesson = delivery.lesson if delivery and delivery.lesson_id else None
    if participation:
        participation = ContestParticipation.objects.select_for_update().get(
            pk=participation.pk
        )
        current = timezone.now()
        start = participation.real_start if participation.virtual else None
        start = start or participation.contest.start_time
        if (
            participation.spectate
            or participation.is_disqualified
            or not start <= current < participation.end_time
        ):
            raise PaperError("Kỳ thi không mở cho lượt làm này.")
        profile = participation.user
        deadline = participation.end_time
        maximum = delivery.contest.max_submissions if delivery else 1
    else:
        Profile.objects.select_for_update().get(pk=profile.pk)
        current = timezone.now()
        extension = extension_for(delivery, profile)
        maximum = attempt_limit(delivery, extension)
    attempts = QuizAttempt.objects.filter(
        quiz=quiz, user=profile, lesson_quiz=lesson, contest_participation=participation
    )
    previous = QuizPaperSession.objects.filter(
        attempt__in=attempts, finished_at__isnull=True
    ).first()
    if previous:
        return previous
    count = attempts.count()
    if maximum and count >= maximum:
        previous = (
            QuizPaperSession.objects.filter(attempt__in=attempts)
            .order_by("-pk")
            .first()
        )
        if previous:
            return previous
        raise PaperError("Bạn đã dùng hết số lượt làm.")
    version = (
        delivery.version
        if delivery
        else QuizPaperVersion.objects.filter(quiz=quiz).first()
    )
    if version is None:
        raise PaperError("Đề chưa sẵn sàng.")
    if delivery and participation:
        if delivery.time_limit:
            limit = current + timedelta(minutes=delivery.time_limit)
            deadline = min(deadline, limit)
    elif delivery:
        check_open(delivery, extension, current)
        deadline = deadline_for(delivery, extension, current)
    attempt = QuizAttempt.objects.create(
        quiz=quiz,
        user=profile,
        lesson_quiz=lesson,
        contest_participation=participation,
        attempt_number=count + 1,
        max_score=version.total,
    )
    return QuizPaperSession.objects.create(
        attempt=attempt,
        version=version,
        delivery=delivery,
        deadline=deadline,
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


def grade_answers(data, answers, previous, manual=None):
    """(points by question, points by section, whether an essay is waiting)."""
    results = {}
    subtotal = {}
    pending = False
    for qid, sid, q in questions(data):
        updated = None
        if q["kind"] == "ES":
            value = (manual or {}).get(qid, previous.get(qid))
            if value is not None:
                updated = Decimal(value)
        earned = score(q, answers.get(qid), updated)
        results[qid] = str(earned) if earned is not None else None
        pending |= earned is None
        subtotal[sid] = subtotal.get(sid, Decimal(0)) + (earned or Decimal(0))
    return results, {sid: str(mark) for sid, mark in subtotal.items()}, pending


def takes_files(session):
    """The file dialog counts as leaving a strict contest, which may lock it."""
    return not is_strict_live(session.attempt.contest_participation)


def essay_files(session):
    """Handed-in photos by question, without reading their content."""
    found = {}
    for item in session.answer_files.defer("content"):
        found.setdefault(item.question, []).append(item)
    return found


def answered(session, data=None):
    """The answers to grade: an essay handed in as photos alone is not blank."""
    data = data or session.version.data
    if not any(q["kind"] == "ES" and q.get("files") for _, _, q in questions(data)):
        return session.answers
    photos = session.answer_files.order_by().values_list("question", flat=True)
    return {**{qid: "[ảnh bài làm]" for qid in photos}, **session.answers}


def mark_essays(pk, revision, grades, comments, grader):
    """Save marks given by a teacher, unless somebody graded in the meantime.

    Call it inside a transaction, after checking that the grader may do so."""
    current = QuizPaperSession.objects.select_for_update().get(pk=pk)
    if revision != str(current.revision):
        raise PaperError(
            "Bài đã được chấm hoặc chấm lại ở một cửa sổ khác. "
            "Điểm mới nhất được hiển thị bên dưới; kiểm tra trước khi lưu lại."
        )
    previous = dict(current.results.get("questions", {}))
    grade_session(current, grades)
    current.results.setdefault("comments", {}).update(comments)
    log = current.results.setdefault("grading_log", [])
    log.append(
        {
            "user": grader.pk,
            "at": timezone.now().isoformat(),
            "before": previous,
            "after": current.results["questions"],
        }
    )
    current.results["grading_log"] = log[-100:]
    current.revision += 1
    current.attempt.save(update_fields=["score"])
    current.save(update_fields=["pending", "results", "revision", "updated_at"])
    sync_attempt_score(current.attempt)
    return current


def grade_session(session, manual=None):
    results, sections, pending = grade_answers(
        session.version.data,
        answered(session),
        session.results.get("questions", {}),
        manual,
    )
    retained = {
        name: session.results[name]
        for name in ("comments", "grading_log")
        if name in session.results
    }
    session.results = {
        **retained,
        "questions": results,
        "sections": sections,
    }
    session.pending = pending
    attempt = session.attempt
    attempt.score = (
        None if pending else sum(map(Decimal, sections.values()), Decimal(0))
    )
    return session


def finalize_locked(session, now):
    if session.finished_at is not None:
        return
    session.finished_at = min(now, session.deadline) if session.deadline else now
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
    sync_attempt_score(attempt)
    if session.pending:
        transaction.on_commit(lambda: notify_graders_for_essay(attempt), robust=True)


def sync_attempt_score(attempt):
    if attempt.contest_participation_id:
        transaction.on_commit(
            lambda: update_contest(attempt.contest_participation_id), robust=True
        )
    elif attempt.lesson_quiz_id and attempt.score is not None:
        transaction.on_commit(
            lambda: BestQuizAttempt.update_from_attempt(attempt), robust=True
        )


def _due_sessions(now):
    return QuizPaperSession.objects.filter(
        finished_at__isnull=True, deadline__lte=now - GRACE
    )


def close_due_soon():
    """Ask a worker to close expired papers when a page is about to show scores.

    Celery Beat does this every 15 seconds. This keeps scores coming on a server
    that has a worker but no Beat.
    """
    if _due_sessions(timezone.now()).exists() and cache.add(
        "quiz-paper-close-due", 1, 10
    ):
        from judge.tasks.quiz_paper import close_expired_quiz_papers

        try:
            close_expired_quiz_papers.delay()
        except Exception:
            # Without a queue the page still opens; the paper closes later.
            logger.exception("Could not queue closing of expired Quiz papers")


def finalize_due_sessions(limit=100, **where):
    """Close expired papers; ``where`` narrows them to one place."""
    now = timezone.now()
    due = list(
        _due_sessions(now)
        .filter(**where)
        .order_by("deadline", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    for pk in due:
        with transaction.atomic():
            # A teacher may have given more time since the list was read.
            session = _due_sessions(now).select_for_update().filter(pk=pk).first()
            if session:
                finalize_locked(session, now)
    return len(due)
