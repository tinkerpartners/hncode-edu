"""Correct answer keys of a paper in use and grade its attempts again.

Only the key, how it is compared, and the solution may change. Every change keeps
the old and the new key, who made it and why.
"""

from copy import deepcopy
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from judge.models import (
    BestQuizAttempt,
    ContestParticipation,
    Quiz,
    QuizPaperRegrade,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.utils.quiz_paper import PaperError, normalize_question, questions
from judge.utils.quiz_paper_import import format_key
from judge.utils.quiz_paper_sessions import grade_answers

FIELDS = ("key", "tolerance", "decimals", "case_sensitive", "partial", "ladder")
MODES = {
    "new": "Chỉ đáp án mới",
    "both": "Nhận cả hai đáp án",
    "free": "Cho điểm mọi bài",
}


def _ids(question, name):
    return [item.get("id") for item in question.get(name) or []]


def _shape(question):
    return (
        question.get("kind"),
        _ids(question, "options"),
        _ids(question, "targets"),
        # Filling blanks needs the same number of blanks.
        len(question["key"]) if question.get("kind") == "FB" else 0,
    )


def current_keys(draft):
    """Questions of the draft that are complete enough to compare."""
    found = {}
    try:
        for qid, _, question in questions(draft):
            try:
                found[qid] = normalize_question(question)
            except (PaperError, TypeError, AttributeError, KeyError):
                continue
    except (TypeError, AttributeError, KeyError) as error:
        raise PaperError("Bản nháp có phần bị lỗi cấu trúc.") from error
    return found


def differences(version, fresh):
    """Questions whose answer in the draft is not the one being graded."""
    rows, number = [], 0
    for qid, _, question in questions(version.data):
        number += 1
        if question["kind"] == "ES":
            continue
        new = fresh.get(qid)
        same = new is not None and _shape(new) == _shape(question)
        changed = same and any(new.get(f) != question.get(f) for f in FIELDS)
        rows.append(
            {
                "qid": qid,
                "number": number,
                "version": version.pk,
                "body": question["body"],
                "old": format_key(question),
                "new": format_key(new) if same else "",
                "changed": changed,
                "moved": same and new["body"] != question["body"],
                "free": bool(question.get("free")),
                # An earlier correction can be taken back with the key alone.
                "special": bool(question.get("free") or question.get("alt_keys")),
            }
        )
    return rows


def corrected(data, choices, fresh):
    """A copy of the version with the chosen corrections, and what they were."""
    data = deepcopy(data)
    log = []
    for qid, _, question in questions(data):
        mode = choices.get(qid)
        if mode is None:
            continue
        new = fresh.get(qid)
        before = format_key(question)
        if mode == "free":
            question["free"] = True
        else:
            if new is None or _shape(new) != _shape(question):
                raise PaperError(
                    f"Câu {qid} trong bản nháp đã đổi dạng hoặc phương án."
                )
            old_key = question.get("key")
            for field in FIELDS:
                if field in new:
                    question[field] = deepcopy(new[field])
            question.pop("free", None)
            if mode == "both" and old_key != question["key"]:
                keys = question.get("alt_keys", []) + [old_key]
                question["alt_keys"] = [
                    k for i, k in enumerate(keys) if k not in keys[:i]
                ][-8:]
            else:
                question.pop("alt_keys", None)
            if new.get("explanation"):
                question["explanation"] = new["explanation"]
        log.append(
            {"qid": qid, "mode": mode, "before": before, "after": format_key(question)}
        )
    return data, log


def _scores(session, data):
    return grade_answers(data, session.answers, session.results.get("questions", {}))


def preview(versions, choices, fresh, limit=200):
    """What regrading would do, without saving anything."""
    rows, total, changed, up, down = [], 0, 0, 0, 0
    for version in versions:
        data, _ = corrected(version.data, choices, fresh)
        for session in (
            QuizPaperSession.objects.filter(version=version, finished_at__isnull=False)
            .select_related("attempt__user__user")
            .defer("layout")
            .iterator(chunk_size=200)
        ):
            total += 1
            before = _sum(session.results.get("questions", {}))
            after = _sum(_scores(session, data)[0])
            if before == after:
                continue
            changed += 1
            up += after > before
            down += after < before
            if len(rows) < limit:
                user = session.attempt.user.user
                rows.append(
                    {
                        "name": user.get_full_name() or user.username,
                        "before": before,
                        "after": after,
                    }
                )
    return {
        "rows": rows,
        "total": total,
        "changed": changed,
        "up": up,
        "down": down,
    }


def _sum(results):
    return sum((Decimal(v) for v in results.values() if v is not None), Decimal(0))


@transaction.atomic
def apply(quiz, version_ids, choices, fresh, profile, reason):
    """The caller has checked that every place using these versions is managed."""
    Quiz.objects.select_for_update().get(pk=quiz.pk)
    now = timezone.now()
    changes, total, changed = [], 0, 0
    participations, attempts = set(), []
    for version in QuizPaperVersion.objects.select_for_update().filter(
        quiz=quiz, pk__in=version_ids
    ):
        data, log = corrected(version.data, choices, fresh)
        if not log:
            continue
        version.data = data
        version.save(update_fields=["data"])
        changes.append({"version": version.number, "questions": log})
        for session in (
            QuizPaperSession.objects.select_for_update()
            .select_related("attempt")
            .filter(version_id=version.pk, finished_at__isnull=False)
            .order_by("pk")
        ):
            total += 1
            before = session.results.get("questions", {})
            results, sections, pending = _scores(session, data)
            if results == before and pending == session.pending:
                continue
            changed += _sum(before) != _sum(results)
            entries = session.results.get("grading_log", [])
            entries.append(
                {
                    "user": profile.user_id,
                    "at": now.isoformat(),
                    "reason": reason,
                    "before": before,
                    "after": results,
                }
            )
            session.results = {
                **session.results,
                "questions": results,
                "sections": sections,
                "grading_log": entries[-100:],
            }
            session.pending = pending
            attempt = session.attempt
            attempt.score = None if pending else _sum(results)
            attempt.save(update_fields=["score"])
            session.save(update_fields=["results", "pending", "updated_at"])
            if attempt.contest_participation_id:
                participations.add(attempt.contest_participation_id)
            elif attempt.lesson_quiz_id:
                attempts.append(attempt)
    if not changes:
        raise PaperError("Chưa chọn câu nào để chấm lại.")
    entry = QuizPaperRegrade.objects.create(
        quiz=quiz,
        user=profile,
        reason=reason,
        changes=changes,
        attempts=total,
        changed=changed,
    )

    def publish():
        for attempt in attempts:
            BestQuizAttempt.update_from_attempt(attempt)
        for participation in ContestParticipation.objects.filter(
            pk__in=participations
        ).select_related("contest"):
            participation.recompute_results()

    transaction.on_commit(publish)
    return entry
