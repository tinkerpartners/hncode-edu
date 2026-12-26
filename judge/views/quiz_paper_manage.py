"""After a paper is assigned: its rules, extensions, corrections and statistics.

Imported by judge.views.quiz_paper, which owns the shared helpers.
"""

from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Exists, Max, Min, OuterRef, Q
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from judge.models import (
    ContestParticipation,
    Course,
    CourseContest,
    CourseRole,
    Profile,
    Quiz,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperExtension,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.models.course import RoleInCourse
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
from judge.views.quiz_paper import _html, editor, get_paper, page, show_blanks

# A larger class is searched on the server instead of listed on the page.
PEOPLE = 300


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
    delivery = _delivery(request, quiz, delivery_id)
    can_edit = quiz.is_editable_by(request.user)
    if request.POST.get("latest") == "1" and not can_edit:
        raise PermissionDenied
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
    latest = quiz.paper_versions.defer("data").first() if can_edit else None
    listed = [_person(profile) for profile in _people(delivery)[: PEOPLE + 1]]
    extensions = list(delivery.extensions.select_related("user__user"))
    return page(
        request,
        "rules",
        "Lần giao · " + quiz.title,
        quiz=quiz,
        delivery=delivery,
        place=place_name(delivery),
        used=_used(delivery),
        back_url=(
            reverse("paper_edit", args=[code]) + "#paper-assignments"
            if can_edit
            else (
                reverse(
                    "course_lesson_detail",
                    args=[
                        delivery.lesson.lesson.course.slug,
                        delivery.lesson.lesson_id,
                    ],
                )
                if delivery.lesson_id
                else (
                    reverse("contest_view", args=[delivery.contest.contest.key])
                    if delivery.contest_id
                    else reverse("paper_delivery", args=[code, delivery.pk])
                )
            )
        ),
        latest=latest,
        whats=REVIEW_WHAT,
        whens=REVIEW_WHEN,
        people=listed if len(listed) <= PEOPLE else [],
        many_people=len(listed) > PEOPLE,
        extensions=extensions,
        extension_snapshot=signing.dumps(
            {
                "delivery": delivery.pk,
                "users": {str(e.user_id): _extension_values(e) for e in extensions},
            },
            salt="quiz-extension",
            compress=True,
        ),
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
                    "Đã có lượt làm nên giữ bản đề cũ. Dùng Sửa đáp án và chấm lại."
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


def _extension_values(extension):
    return [
        extension.minutes,
        extension.attempts,
        extension.plays,
        extension.close_at.isoformat() if extension.close_at else None,
    ]


def _people(delivery):
    """Who can take the paper at this place, for the teacher to pick from."""
    people = Q(pk__in=delivery.extensions.values("user_id"))
    if delivery.lesson_id:
        people |= Q(
            pk__in=CourseRole.objects.filter(
                course_id=delivery.lesson.lesson.course_id
            ).values("user_id")
        )
    elif delivery.contest_id:
        contest = delivery.contest.contest
        people |= Q(
            pk__in=ContestParticipation.objects.filter(contest=contest).values(
                "user_id"
            )
        )
        # Those invited may be granted more listening before they come in.
        if contest.is_in_course:
            people |= Q(
                pk__in=CourseRole.objects.filter(
                    course__in=CourseContest.objects.filter(contest=contest).values(
                        "course_id"
                    )
                ).values("user_id")
            )
        elif contest.is_private:
            people |= Q(pk__in=contest.private_contestants.values("pk"))
        elif contest.is_organization_private:
            people |= Q(
                pk__in=Profile.objects.filter(
                    organizations__in=contest.organizations.values("pk")
                ).values("pk")
            )
    else:
        people |= Q(
            pk__in=QuizPaperSession.objects.filter(delivery=delivery).values(
                "attempt__user_id"
            )
        )
    # Teachers and assistants can take it too, but students are who gets picked.
    found = Profile.objects.filter(people).select_related("user")
    if not delivery.lesson_id:
        return found.order_by("user__username")
    staff = CourseRole.objects.filter(
        course_id=delivery.lesson.lesson.course_id, user_id=OuterRef("pk")
    ).exclude(role=RoleInCourse.STUDENT)
    return found.annotate(staff=Exists(staff)).order_by("staff", "user__username")


def _person(profile):
    name, username = profile.user.get_full_name(), profile.user.username
    return username, f"{name} · {username}" if name else username


@login_required
@require_GET
def people(request, code, delivery_id):
    """Find students of a place too large to list on the page."""
    delivery = _delivery(request, get_paper(code), delivery_id)
    found = _people(delivery)
    for word in request.GET.get("term", "")[:100].split():
        found = found.filter(
            Q(user__username__icontains=word)
            | Q(user__first_name__icontains=word)
            | Q(user__last_name__icontains=word)
        )
    listing = Paginator(found, 30).get_page(request.GET.get("page"))
    return JsonResponse(
        {
            "results": [
                dict(zip(("id", "text"), _person(profile))) for profile in listing
            ],
            "pagination": {"more": listing.has_next()},
        }
    )


def _extend(request, delivery):
    names = list(
        dict.fromkeys(
            name.strip() for name in request.POST.getlist("username") if name.strip()
        )
    )
    if not names:
        raise PaperError("Chọn học sinh cần gia hạn.")
    if len(names) > 200:
        raise PaperError("Mỗi lần gia hạn tối đa 200 học sinh.")
    found = {
        profile.user.username: profile
        for profile in Profile.objects.filter(user__username__in=names).select_related(
            "user"
        )
    }
    for name in names:
        if name not in found:
            raise PaperError(f"Không có tài khoản “{name[:40]}”.")
    if not delivery.practice_id:
        allowed = set(
            _people(delivery)
            .filter(user__username__in=names)
            .values_list("user__username", flat=True)
        )
        for name in names:
            if name not in allowed:
                raise PaperError(
                    f"“{name[:40]}” không thuộc "
                    + ("khóa học này." if delivery.lesson_id else "kỳ thi này.")
                )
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
    mode = request.POST.get("mode", "set")
    if mode not in {"add", "set"}:
        raise PaperError("Chọn cách cấp thêm hoặc điều chỉnh gia hạn.")
    seen = None
    if mode == "add" or request.POST.get("snapshot"):
        try:
            snapshot = signing.loads(
                request.POST.get("snapshot", ""), salt="quiz-extension", max_age=28800
            )
        except signing.BadSignature:
            raise PaperError(
                "Form gia hạn đã hết hạn. Tải lại trang trước khi cấp thêm."
            )
        if snapshot.get("delivery") != delivery.pk:
            raise PaperError("Form gia hạn thuộc lần giao khác. Tải lại trang.")
        seen = snapshot.get("users", {})
    ids = [found[name].pk for name in names]
    current = {e.user_id: e for e in delivery.extensions.filter(user_id__in=ids)}
    new = []
    for pk in ids:
        old = current.get(pk)
        if seen is not None and seen.get(str(pk)) != (
            _extension_values(old) if old else None
        ):
            raise PaperError(
                "Gia hạn của học sinh vừa thay đổi. Tải lại để tránh cấp trùng hoặc ghi đè."
            )
        given = _added(old, values) if old and mode == "add" else values
        if old:
            for field, value in given.items():
                setattr(old, field, value)
        else:
            new.append(QuizPaperExtension(delivery=delivery, user_id=pk, **given))
    QuizPaperExtension.objects.bulk_create(new)
    QuizPaperExtension.objects.bulk_update(current.values(), list(values))
    moved = refresh_open_sessions(
        delivery, delivery.time_limit, preserve_deadlines=True, users=ids
    )
    if len(names) > 1:
        return f"Đã lưu gia hạn cho {len(names)} học sinh." + (
            f" Đã đổi hạn của {moved} bài đang làm." if moved else ""
        )
    done = "cấp thêm" if mode == "add" else "điều chỉnh gia hạn"
    return f"Đã {done} cho {names[0]}." + (
        " Bài đang làm đã có hạn mới." if moved else ""
    )


def _added(old, values):
    """What a student already has, plus what is granted now."""
    total = {
        field: whole(
            getattr(old, field) + values[field], 0, maximum, "Tổng mức gia hạn"
        )
        for field, maximum in (("minutes", 1440), ("attempts", 100), ("plays", 20))
    }
    total["close_at"] = max(
        filter(None, (values["close_at"], old.close_at)), default=None
    )
    return total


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
@transaction.atomic
def regrade(request, code):
    quiz = get_paper(code)
    if request.method == "POST":
        quiz = Quiz.objects.select_for_update().get(pk=quiz.pk)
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
            row["html"] = show_blanks(_html(quiz, row["body"]))
            row["mode"] = "new"
            row["picked"] = row["changed"] and not row["moved"]
        if request.method == "POST":
            known = {row["qid"]: row for row in rows}
            for qid in request.POST.getlist("question"):
                mode = request.POST.get("mode_" + qid, "new")
                if qid not in known or mode not in quiz_regrade.MODES:
                    raise PaperError("Chọn câu và cách chấm hợp lệ.")
                if mode != "free" and (
                    known[qid]["moved"]
                    or not (known[qid]["changed"] or known[qid]["special"])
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
                count = QuizPaperSession.objects.filter(
                    version__in=affected, finished_at__isnull=False
                ).count()
                if count > getattr(settings, "QUIZ_REGRADE_SYNC_LIMIT", 500):
                    from judge.views.quiz_paper import _queue

                    job = _queue(
                        request,
                        quiz,
                        {
                            "action": "regrade",
                            "revision": draft.revision,
                            "choices": choices,
                            "reason": reason,
                        },
                    )
                    return redirect(
                        reverse("paper_regrade", args=[code]) + "?job=" + job["job"]
                    )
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
        numbers={row["qid"]: row["number"] for row in rows},
        modes=quiz_regrade.MODES,
        result=result,
        error=error,
        reason=reason,
        revision=draft.revision,
        foreign=foreign,
        has_versions=bool(versions),
        job=request.GET.get("job", ""),
        history=quiz.paper_regrades.select_related("user__user")[:20],
    )


@transaction.atomic
def run_regrade_job(request, quiz, data):
    """Recheck scope and draft under the same lock used by the editor."""
    quiz = Quiz.objects.select_for_update().get(pk=quiz.pk)
    editor(request, quiz)
    draft = QuizPaperDraft.objects.get(quiz=quiz)
    if data.get("revision") != draft.revision:
        raise PaperError("Bản nháp đã thay đổi. Xem trước và xác nhận chấm lại từ đầu.")
    choices = data.get("choices")
    reason = text(data.get("reason", ""), 500, True)
    if not isinstance(choices, dict) or not choices or len(choices) > 200:
        raise PaperError("Chọn câu và cách chấm hợp lệ.")
    versions, _ = _regrade_scope(request, quiz)
    fresh = quiz_regrade.current_keys(draft.data)
    known = {
        row["qid"]: row for v in versions for row in quiz_regrade.differences(v, fresh)
    }
    for qid, mode in choices.items():
        if qid not in known or mode not in quiz_regrade.MODES:
            raise PaperError("Chọn câu và cách chấm hợp lệ.")
    affected = [v for v in versions if _touches(v, choices, fresh)]
    entry = quiz_regrade.apply(
        quiz, [v.pk for v in affected], choices, fresh, request.profile, reason
    )
    return {
        "message": f"Đã chấm lại {entry.attempts} bài, {entry.changed} bài đổi điểm."
    }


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
    places = [
        d for d in _deliveries(quiz).defer("version__data") if manages(request, d)
    ]
    if not places and not quiz.is_editable_by(request.user):
        raise PermissionDenied
    wanted = request.GET.get("delivery", "")
    chosen = [d for d in places if str(d.pk) == wanted] if wanted else places
    if wanted and not chosen:
        raise Http404
    sessions = QuizPaperSession.objects.filter(
        delivery__in=chosen, finished_at__isnull=False
    )
    available = QuizPaperVersion.objects.filter(
        pk__in=sessions.order_by().values("version_id")
    ).only("id", "number", "total")
    wanted_version = request.GET.get("version", "")
    if wanted_version:
        latest = (
            get_object_or_404(available, pk=wanted_version)
            if wanted_version.isdecimal()
            else None
        )
        if latest is None:
            raise Http404
    else:
        latest = (
            QuizPaperVersion.objects.filter(
                pk__in=sessions.order_by().values("version_id")
            ).first()
            or quiz.paper_versions.first()
        )
    report = None
    if latest:
        sessions = sessions.filter(version=latest)
        report = question_stats(
            latest,
            sessions.only("version_id", "answers", "results")
            .order_by("pk")
            .iterator(chunk_size=200),
        )
        for row in report["rows"]:
            row["html"] = show_blanks(_html(quiz, row["body"]))
        scored = sessions.aggregate(
            mean=Avg("attempt__score"),
            best=Max("attempt__score"),
            worst=Min("attempt__score"),
            people=Count("attempt__user", distinct=True),
        )
        report["mean"] = (
            scored["mean"].quantize(Decimal("0.01"))
            if scored["mean"] is not None
            else None
        )
        report["best"] = scored["best"]
        report["worst"] = scored["worst"]
        report["people"] = scored["people"]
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
        versions=list(available),
        selected_version=latest.pk if latest else None,
        sort=request.GET.get("sort", ""),
        back=(
            reverse("paper_edit", args=[code]) + "#paper-assignments"
            if quiz.is_editable_by(request.user)
            else reverse("grading_dashboard") + "?quiz=" + code
        ),
    )


urlpatterns = [
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/rules/",
        rules,
        name="paper_delivery_rules",
    ),
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/people/",
        people,
        name="paper_delivery_people",
    ),
    path("paper/<slug:code>/regrade/", regrade, name="paper_regrade"),
    path("paper/<slug:code>/stats/", stats, name="paper_stats"),
]
