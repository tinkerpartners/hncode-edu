"""After a paper is assigned: its rules, extensions, corrections and statistics.

Imported by judge.views.quiz_paper, which owns the shared helpers.
"""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from judge.models import (
    Course,
    Profile,
    Quiz,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperExtension,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.utils import quiz_regrade
from judge.utils.quiz_paper import PaperError, text
from judge.utils.quiz_rules import (
    REVIEW_WHAT,
    REVIEW_WHEN,
    moment,
    read_rules,
    refresh_open_sessions,
    whole,
)
from judge.utils.quiz_stats import question_stats
from judge.views.quiz_paper import _html, editor, get_paper, page


def manages(request, delivery):
    """May this teacher change and grade at this place?"""
    if delivery.lesson_id:
        return Course.is_editable_by(delivery.lesson.lesson.course, request.profile)
    if delivery.contest_id:
        return delivery.contest.contest.is_editable_by(request.user)
    return delivery.practice.is_editable_by(request.user)


def place_name(delivery):
    if delivery.lesson_id:
        lesson = delivery.lesson.lesson
        return f"{lesson.course.name} / {lesson.title}"
    if delivery.contest_id:
        return delivery.contest.contest.name
    return "Luyện tập"


def _deliveries(quiz):
    return QuizPaperDelivery.objects.filter(version__quiz=quiz).select_related(
        "version", "practice", "lesson__lesson__course", "contest__contest"
    )


def _delivery(request, quiz, pk):
    delivery = get_object_or_404(_deliveries(quiz), pk=pk)
    if not manages(request, delivery):
        raise PermissionDenied
    return delivery


def _used(delivery):
    return delivery.quizpapersession_set.exists()


@login_required
@require_http_methods(["GET", "POST"])
def rules(request, code, delivery_id):
    """One page for a place: clock, attempts, review and personal extensions."""
    quiz = get_paper(code)
    editor(request, quiz)
    delivery = _delivery(request, quiz, delivery_id)
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            with transaction.atomic():
                Quiz.objects.select_for_update().get(pk=quiz.pk)
                delivery = _deliveries(quiz).get(pk=delivery.pk)
                if action == "extend":
                    note = _extend(request, delivery)
                elif action == "unextend":
                    delivery.extensions.filter(
                        pk=request.POST.get("extension")
                    ).delete()
                    note = "Đã bỏ gia hạn. Bài đang làm giữ hạn cũ."
                else:
                    note = _save_rules(request, quiz, delivery)
            messages.success(request, note)
        except (PaperError, ValidationError) as err:
            messages.error(
                request,
                (
                    " ".join(err.messages)
                    if isinstance(err, ValidationError)
                    else str(err)
                ),
            )
        return redirect("paper_delivery_rules", code, delivery.pk)
    latest = quiz.paper_versions.defer("data").first()
    return page(
        request,
        "rules",
        "Lần giao · " + quiz.title,
        quiz=quiz,
        delivery=delivery,
        place=place_name(delivery),
        used=_used(delivery),
        latest=latest,
        whats=REVIEW_WHAT,
        whens=REVIEW_WHEN,
        extensions=delivery.extensions.select_related("user__user"),
        local=lambda value: (
            timezone.localtime(value).strftime("%Y-%m-%dT%H:%M") if value else ""
        ),
    )


def _save_rules(request, quiz, delivery):
    timed = not delivery.contest_id
    values = read_rules(request.POST, timed)
    old_minutes = delivery.time_limit
    if timed:
        values["time_limit"] = whole(
            request.POST.get("time_limit", 0), 0, 1440, "Thời lượng"
        )
    if request.POST.get("latest") == "1":
        latest = quiz.paper_versions.first()
        if latest and latest.pk != delivery.version_id:
            if _used(delivery):
                raise PaperError(
                    "Đã có lượt làm nên giữ phiên bản. Dùng Sửa đáp án và chấm lại."
                )
            values["version"] = latest
    for field, value in values.items():
        setattr(delivery, field, value)
    delivery.save(update_fields=list(values))
    if delivery.lesson_id:
        slot = delivery.lesson
        slot.max_attempts = whole(
            request.POST.get("max_attempts", 0), 0, 100, "Số lượt"
        )
        slot.points = whole(request.POST.get("points", 0), 0, 1000, "Điểm")
        slot.is_result_hidden = request.POST.get("hide_results") == "1"
        slot.full_clean()
        slot.save()
    moved = refresh_open_sessions(delivery, old_minutes)
    return "Đã lưu lần giao." + (
        f" Đã đổi hạn của {moved} bài đang làm." if moved else ""
    )


def _extend(request, delivery):
    name = request.POST.get("username", "").strip()
    profile = Profile.objects.filter(user__username=name).first()
    if profile is None:
        raise PaperError(f"Không có tài khoản “{name[:40]}”.")
    values = {
        "minutes": whole(request.POST.get("minutes") or 0, 0, 1440, "Số phút"),
        "attempts": whole(request.POST.get("attempts") or 0, 0, 100, "Số lượt"),
        "plays": whole(request.POST.get("plays") or 0, 0, 20, "Số lượt nghe"),
        "close_at": moment(request.POST.get("close_at"), "Giờ đóng riêng"),
    }
    if delivery.contest_id:
        # A contest keeps its own clock; only listening can be granted.
        values.update(minutes=0, attempts=0, close_at=None)
    if not any(values.values()):
        raise PaperError("Nhập số phút, lượt làm, lượt nghe hoặc giờ đóng riêng.")
    QuizPaperExtension.objects.update_or_create(
        delivery=delivery, user=profile, defaults=values
    )
    moved = refresh_open_sessions(delivery, delivery.time_limit)
    return f"Đã gia hạn cho {name}." + (" Bài đang làm đã có hạn mới." if moved else "")


def _regrade_scope(request, quiz):
    """Versions in use, refused when another teacher's class shares one."""
    foreign = {}
    for delivery in _deliveries(quiz):
        if not manages(request, delivery):
            foreign.setdefault(delivery.version_id, place_name(delivery))
    used = set(
        QuizPaperSession.objects.filter(attempt__quiz=quiz)
        .order_by()
        .values_list("version_id", flat=True)
        .distinct()
    ) | set(
        QuizPaperDelivery.objects.filter(version__quiz=quiz).values_list(
            "version_id", flat=True
        )
    )
    versions = list(QuizPaperVersion.objects.filter(quiz=quiz, pk__in=used))
    allowed = [v for v in versions if v.pk not in foreign]
    return allowed, sorted(set(foreign.values()))


@login_required
@require_http_methods(["GET", "POST"])
def regrade(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    versions, foreign = _regrade_scope(request, quiz)
    draft = QuizPaperDraft.objects.get(quiz=quiz)
    rows, result, error = [], None, ""
    choices, reason = {}, ""
    try:
        fresh = quiz_regrade.current_keys(draft.data)
        seen = {}
        for version in versions:
            for row in quiz_regrade.differences(version, fresh):
                # The newest version speaks for a question; others are noted.
                kept = seen.setdefault(row["qid"], row)
                if kept is not row and row["changed"] and not kept["changed"]:
                    seen[row["qid"]] = row
        rows = sorted(seen.values(), key=lambda row: row["number"])
        for row in rows:
            row["html"] = _html(quiz, row["body"])
            row["mode"] = "new"
            row["picked"] = row["changed"] and not row["moved"]
        if request.method == "POST":
            known = {row["qid"]: row for row in rows}
            for qid in request.POST.getlist("question"):
                mode = request.POST.get("mode_" + qid, "new")
                if qid not in known or mode not in quiz_regrade.MODES:
                    raise PaperError("Chọn câu và cách chấm hợp lệ.")
                if mode != "free" and not (
                    known[qid]["changed"] or known[qid]["special"]
                ):
                    raise PaperError(
                        f"Câu {known[qid]['number']} chưa đổi đáp án trong trình soạn."
                    )
                choices[qid] = mode
            for row in rows:
                row["picked"] = row["qid"] in choices
                row["mode"] = choices.get(row["qid"], "new")
            reason = text(request.POST.get("reason", ""), 500)
            if not choices:
                raise PaperError("Chọn ít nhất một câu.")
            affected = [v for v in versions if _touches(v, choices, fresh)]
            if request.POST.get("action") == "apply":
                if not reason:
                    raise PaperError("Ghi lý do chấm lại.")
                if request.POST.get("revision") != str(draft.revision):
                    raise PaperError("Bản nháp vừa thay đổi. Xem trước lại.")
                entry = quiz_regrade.apply(
                    quiz,
                    [v.pk for v in affected],
                    choices,
                    fresh,
                    request.profile,
                    reason,
                )
                messages.success(
                    request,
                    f"Đã chấm lại {entry.attempts} bài, {entry.changed} bài đổi điểm.",
                )
                return redirect("paper_regrade", code)
            result = quiz_regrade.preview(affected, choices, fresh)
    except PaperError as err:
        error = str(err)
    return page(
        request,
        "regrade",
        "Chấm lại · " + quiz.title,
        quiz=quiz,
        rows=rows,
        changed_count=sum(row["changed"] for row in rows),
        modes=quiz_regrade.MODES,
        result=result,
        error=error,
        reason=reason,
        revision=draft.revision,
        foreign=foreign,
        has_versions=bool(versions),
        history=quiz.paper_regrades.select_related("user__user")[:20],
    )


def _touches(version, choices, fresh):
    """A version takes part when it holds a chosen question in the same shape."""
    rows = {r["qid"]: r for r in quiz_regrade.differences(version, fresh)}
    return any(
        qid in rows and (mode == "free" or rows[qid]["changed"] or rows[qid]["special"])
        for qid, mode in choices.items()
    )


@login_required
@require_GET
def stats(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    places = [
        d for d in _deliveries(quiz).defer("version__data") if manages(request, d)
    ]
    wanted = request.GET.get("delivery", "")
    chosen = [d for d in places if str(d.pk) == wanted] if wanted else places
    if wanted and not chosen:
        raise Http404
    sessions = QuizPaperSession.objects.filter(
        delivery__in=chosen, finished_at__isnull=False
    )
    latest = (
        QuizPaperVersion.objects.filter(
            pk__in=sessions.order_by().values("version_id")
        ).first()
        or quiz.paper_versions.first()
    )
    report = None
    if latest:
        report = question_stats(
            latest.data,
            sessions.only("answers", "results").order_by("pk").iterator(chunk_size=200),
        )
        for row in report["rows"]:
            row["html"] = _html(quiz, row["body"])
        scored = [
            Decimal(s)
            for s in sessions.filter(
                attempt__score__isnull=False, version=latest
            ).values_list("attempt__score", flat=True)
        ]
        report["mean"] = (
            (sum(scored) / len(scored)).quantize(Decimal("0.01")) if scored else None
        )
        report["best"] = max(scored, default=None)
        report["worst"] = min(scored, default=None)
        report["maximum"] = latest.total
        if request.GET.get("sort") == "hard":
            report["rows"].sort(
                key=lambda r: (r["mean"] is None, r["mean"] or 0, r["number"])
            )
    return page(
        request,
        "stats",
        "Thống kê · " + quiz.title,
        quiz=quiz,
        report=report,
        places=[(d.pk, place_name(d)) for d in places],
        wanted=wanted,
        sort=request.GET.get("sort", ""),
        back=reverse("paper_edit", args=[code]) + "#paper-assignments",
    )


urlpatterns = [
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/rules/",
        rules,
        name="paper_delivery_rules",
    ),
    path("paper/<slug:code>/regrade/", regrade, name="paper_regrade"),
    path("paper/<slug:code>/stats/", stats, name="paper_stats"),
]
