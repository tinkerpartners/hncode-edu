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
    Quiz,
    QuizPaperRegrade,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.utils.quiz_paper import (
    MULTIPLE_RULES,
    PaperError,
    normalize_question,
    questions,
)
from judge.utils.quiz_paper_import import key_label
from judge.utils.quiz_paper_sessions import answered, grade_answers, update_contest

FIELDS = (
    "key",
    "tolerance",
    "decimals",
    "case_sensitive",
    "partial",
    "ladder",
    "rule",
)
MODES = {
    "new": "Chỉ đáp án mới",
    "both": "Nhận cả hai đáp án",
    "free": "Cho điểm mọi bài",
}


def _items(question, name):
    return [(item.get("id"), item.get("text")) for item in question.get(name) or []]


def _shape(question):
    return (
        question.get("kind"),
        question.get("body"),
        _items(question, "options"),
        _items(question, "targets"),
        question.get("_context"),
        # Filling blanks needs the same number of blanks.
        len(question["key"]) if question.get("kind") == "FB" else 0,
    )


def _contexts(data):
    """The material a student saw is part of a question's identity."""
    return {
        f"{section['id']}/{q['id']}": (
            section.get("instructions", ""),
            group.get("title", ""),
            group.get("prompt", ""),
            group.get("audio"),
        )
        for section in data["sections"]
        for group in section["groups"]
        for q in group["questions"]
    }


def _label(question):
    """The key, with how it is marked when that is not the usual way."""
    rule = MULTIPLE_RULES.get(question.get("rule"))
    return key_label(question) + (f" ({rule})" if rule else "")


def current_keys(draft):
    """Questions of the draft that are complete enough to compare."""
    found = {}
    try:
        contexts = _contexts(draft)
        for qid, _, question in questions(draft):
            try:
                found[qid] = normalize_question(question)
                found[qid]["_context"] = contexts[qid]
            except (PaperError, TypeError, AttributeError, KeyError):
                continue
    except (TypeError, AttributeError, KeyError) as error:
        raise PaperError("Bản nháp có phần bị lỗi cấu trúc.") from error
    return found


def differences(version, fresh):
    """Questions whose answer in the draft is not the one being graded."""
    rows, number = [], 0
    contexts = _contexts(version.data)
    for qid, _, question in questions(version.data):
        number += 1
        if question["kind"] == "ES":
            continue
        new = fresh.get(qid)
        same = new is not None and _shape(new) == _shape(
            {**question, "_context": contexts[qid]}
        )
        changed = same and any(new.get(f) != question.get(f) for f in FIELDS)
        rows.append(
            {
                "qid": qid,
                "number": number,
                "version": version.pk,
                "body": question["body"],
                "old": _label(question),
                "new": _label(new) if same else "",
                "changed": changed,
                "moved": new is not None and not same,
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
    contexts = _contexts(data)
    for qid, _, question in questions(data):
        mode = choices.get(qid)
        if mode is None:
            continue
        new = fresh.get(qid)
        before = _label(question)
        if mode == "free":
            question["free"] = True
        else:
            if new is None or _shape(new) != _shape(
                {**question, "_context": contexts[qid]}
            ):
                raise PaperError(
                    f"Câu {qid} đã đổi nội dung, phương án hoặc ngữ liệu. "
                    "Không thể áp đáp án mới vào bản đã phát."
                )
            old_key = question.get("key")
            for field in FIELDS:
                if field in new:
                    question[field] = deepcopy(new[field])
                elif field == "rule":
                    question.pop(field, None)
            question.pop("free", None)
            keys = question.pop("alt_keys", []) + [old_key] if mode == "both" else []
            question.pop("alt_keys", None)
            keys = [
                k
                for i, k in enumerate(keys)
                if k not in keys[:i] and k != question["key"]
            ]
            if keys:
                question["alt_keys"] = keys[-8:]
            if new.get("explanation"):
                question["explanation"] = new["explanation"]
        log.append(
            {"qid": qid, "mode": mode, "before": before, "after": _label(question)}
        )
    return data, log


def choices_by_version(versions, choices, fresh):
    """The chosen corrections each version can take.

    A question reworded in the draft no longer matches an older version. It is
    left out there, unless no version takes it: then ``corrected`` says why.
    """
    fits = {}
    for version in versions:
        shapes = {row["qid"]: row for row in differences(version, fresh)}
        fits[version.pk] = {
            qid
            for qid, mode in choices.items()
            if mode == "free" or not shapes.get(qid, {"moved": True})["moved"]
        }
    taken = set().union(*fits.values())
    return {
        pk: {
            qid: mode
            for qid, mode in choices.items()
            if qid in found or qid not in taken
        }
        for pk, found in fits.items()
    }


def _scores(session, data):
    return grade_answers(
        data, answered(session, data), session.results.get("questions", {})
    )


def preview(versions, choices, fresh, limit=200):
    """What regrading would do, without saving anything."""
    rows, total, changed, up, down = [], 0, 0, 0, 0
    chosen = choices_by_version(versions, choices, fresh)
    for version in versions:
        data, _ = corrected(version.data, chosen[version.pk], fresh)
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
    versions = list(
        QuizPaperVersion.objects.select_for_update().filter(
            quiz=quiz, pk__in=version_ids
        )
    )
    chosen = choices_by_version(versions, choices, fresh)
    for version in versions:
        data, log = corrected(version.data, chosen[version.pk], fresh)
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
            session.revision += 1
            attempt = session.attempt
            attempt.score = None if pending else _sum(results)
            attempt.save(update_fields=["score"])
            session.save(update_fields=["results", "pending", "revision", "updated_at"])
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

    # Each score on its own: one that fails must not hold back the others.
    for attempt in attempts:
        transaction.on_commit(
            lambda attempt=attempt: BestQuizAttempt.update_from_attempt(attempt),
            robust=True,
        )
    for pk in participations:
        transaction.on_commit(lambda pk=pk: update_contest(pk), robust=True)
    return entry
