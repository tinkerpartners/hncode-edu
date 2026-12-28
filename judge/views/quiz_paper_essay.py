"""Essays of a paper: handing in photos of handwritten work, and grading.

Imported by judge.views.quiz_paper, which owns the shared helpers.
"""

import io
import re
from pathlib import PurePath
from urllib.parse import urlencode

from PIL import Image, UnidentifiedImageError
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from judge.models import QuizPaperAnswerFile, QuizPaperSession, QuizPaperVersion
from judge.utils.quiz_paper import PaperError, points, questions, text
from judge.utils.quiz_paper_sessions import (
    GRACE,
    finalize_due_sessions,
    finalize_locked,
    mark_essays,
    takes_files,
)
from judge.utils.quiz_workspace import can_grade_paper
from judge.views.quiz_paper import (
    _html,
    _may_finish,
    _may_work,
    _session,
    get_paper,
    json_error,
    page,
    private,
)
from judge.views.quiz_paper_manage import _delivery, place_name

# One database packet has to hold a file, as it does a recording of a paper.
MAX_FILE = 7 * 1024 * 1024
MAX_PER_QUESTION = 10
MAX_PER_SESSION = 40
IMAGES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
ROWS = 20


def _file_kind(raw):
    if len(raw) > MAX_FILE:
        raise PaperError("Mỗi tệp phải nhỏ hơn 7 MB.")
    if raw[:5] == b"%PDF-":
        return "application/pdf"
    try:
        with Image.open(io.BytesIO(raw)) as img:
            mime = IMAGES.get(img.format)
            size = img.width * img.height
            img.verify()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        SyntaxError,
    ) as err:
        raise PaperError(
            "Không đọc được tệp. Chọn ảnh JPG, PNG, WebP hoặc PDF."
        ) from err
    if not mime or size > 50_000_000:
        raise PaperError("Chọn ảnh JPG, PNG, WebP hoặc tệp PDF.")
    return mime


def _file_row(item, code):
    return {
        "token": str(item.token),
        "name": item.name,
        "image": item.mime.startswith("image/"),
        "url": reverse("paper_answer_file", args=[code, item.token]),
    }


@login_required
@require_POST
def answer_files(request, code, pk):
    """Add or remove one photo of an essay while the attempt is open."""
    quiz = get_paper(code)
    # Whose attempt it is comes first: a stranger's file is never looked at.
    session = _session(request, quiz, pk)
    done = {"result": reverse("paper_result", args=[code, pk]), "expired": True}
    if session.finished_at:
        return private(JsonResponse(done))
    upload = request.FILES.get("file")
    removing = request.POST.get("remove", "")
    qid = request.POST.get("question", "")
    raw, mime = b"", ""
    try:
        if upload and not removing:
            if not takes_files(session):
                raise PaperError("Kỳ thi nghiêm ngặt không nhận ảnh hoặc PDF.")
            if not any(
                key == qid and q["kind"] == "ES" and q.get("files")
                for key, _, q in questions(session.version.data)
            ):
                raise PaperError("Câu này không nhận tệp bài làm.")
            if upload.size > MAX_FILE:
                raise PaperError("Mỗi tệp phải nhỏ hơn 7 MB.")
            # Checking a picture takes a while: do it before the lock.
            raw = upload.read()
            mime = _file_kind(raw)
        with transaction.atomic():
            session = _session(request, quiz, pk, lock=True)
            now = timezone.now()
            if session.finished_at:
                return private(JsonResponse(done))
            if session.deadline and now >= session.deadline:
                # A photo already on its way at the bell still counts.
                if now > session.deadline + GRACE or not _may_finish(
                    request, session, now
                ):
                    finalize_locked(session, now)
                    return private(JsonResponse(done))
            elif not _may_work(request, quiz, session):
                return json_error("Kỳ thi đang bị khóa hoặc bạn đã rời kỳ thi.", 403)
            if removing:
                if not re.fullmatch(r"[0-9a-f-]{36}", removing):
                    raise PaperError("Tệp không hợp lệ.")
                session.answer_files.filter(token=removing).delete()
                return private(JsonResponse({"removed": removing}))
            if not upload:
                raise PaperError("Chọn ảnh hoặc tệp PDF bài làm.")
            if session.answer_files.count() >= MAX_PER_SESSION:
                raise PaperError(f"Mỗi bài tối đa {MAX_PER_SESSION} tệp.")
            if session.answer_files.filter(question=qid).count() >= MAX_PER_QUESTION:
                raise PaperError(f"Mỗi câu tối đa {MAX_PER_QUESTION} tệp.")
            item = QuizPaperAnswerFile.objects.create(
                session=session,
                question=qid,
                name=(PurePath(upload.name or "").name or "bai-lam")[-120:],
                mime=mime,
                content=raw,
            )
            return private(JsonResponse(_file_row(item, code)))
    except PaperError as err:
        return json_error(err)


@login_required
@require_GET
def answer_file(request, code, token):
    """Handwritten work is private to the student and those who grade it."""
    item = get_object_or_404(
        QuizPaperAnswerFile.objects.select_related(
            "session__attempt__quiz",
            "session__attempt__contest_participation__contest",
            "session__attempt__lesson_quiz__lesson__course",
        ),
        token=token,
        session__attempt__quiz__code=code,
    )
    attempt = item.session.attempt
    # During a contest, work handed in elsewhere would be a sheet of notes.
    own = attempt.user_id == request.profile.pk and (
        not getattr(request, "in_contest", False)
        or attempt.contest_participation_id == request.participation.pk
    )
    if not own and not can_grade_paper(request.user, attempt):
        raise Http404
    response = HttpResponse(bytes(item.content), content_type=item.mime)
    response["Content-Disposition"] = content_disposition_header(False, item.name)
    response["X-Content-Type-Options"] = "nosniff"
    # A PDF can carry scripts and forms: open it cut off from this site.
    response["Content-Security-Policy"] = "default-src 'none'; sandbox allow-downloads"
    return private(response)


def _waiting(session, qid):
    return session.results.get("questions", {}).get(qid, "0") is None


def _essay_rows(delivery):
    """Finished attempts at a place, and the essays of the papers they took."""
    sessions = list(
        QuizPaperSession.objects.filter(delivery=delivery, finished_at__isnull=False)
        .select_related("attempt__user__user")
        .defer("layout")
        .order_by("attempt__user__user__username", "pk")
    )
    essays = {}
    for version in QuizPaperVersion.objects.filter(
        pk__in={session.version_id for session in sessions}
    ):
        number = 0
        for qid, _, q in questions(version.data):
            number += 1
            if q["kind"] == "ES":
                essays[version.pk, qid] = {**q, "number": number}
    photos = {}
    for item in (
        QuizPaperAnswerFile.objects.filter(session__in=[s.pk for s in sessions])
        .defer("content")
        .order_by("pk")
    ):
        photos.setdefault((item.session_id, item.question), []).append(item)
    return sessions, essays, photos


@login_required
@require_http_methods(["GET", "POST"])
def by_question(request, code, delivery_id):
    """One essay question for the whole class, instead of one paper at a time."""
    quiz = get_paper(code)
    delivery = _delivery(request, quiz, delivery_id)
    finalize_due_sessions(delivery=delivery)
    sessions, essays, photos = _essay_rows(delivery)
    tabs = {}
    for session in sessions:
        for (version_id, qid), q in essays.items():
            if version_id != session.version_id:
                continue
            tab = tabs.setdefault(
                qid,
                {
                    "qid": qid,
                    "number": q["number"],
                    "waiting": 0,
                    "rows": [],
                    "sample": session,
                },
            )
            if session.answers.get(qid) or (session.pk, qid) in photos:
                tab["rows"].append(session)
                tab["waiting"] += _waiting(session, qid)
    tabs = sorted(tabs.values(), key=lambda tab: tab["number"])
    if not tabs:
        messages.info(request, "Chưa có bài tự luận nào được nộp ở nơi giao này.")
        return redirect("grading_dashboard")
    wanted = request.GET.get("q")
    tab = next((t for t in tabs if t["qid"] == wanted), None) or next(
        (t for t in tabs if t["waiting"]), tabs[0]
    )
    qid = tab["qid"]
    everyone = request.GET.get("show") == "all" or not tab["waiting"]
    here = reverse("paper_essays", args=[code, delivery.pk])
    typed = {}
    if request.method == "POST":
        saved, marked, failed = 0, 0, []
        for session in tab["rows"]:
            field = f"mark_{session.pk}"
            if field not in request.POST:
                continue
            mark = request.POST[field].strip()
            comment = request.POST.get(f"comment_{session.pk}", "")
            old_mark = session.results["questions"].get(qid)
            old_comment = session.results.get("comments", {}).get(qid, "")
            try:
                grades = {}
                if mark:
                    value = points(mark)
                    if value > points(essays[session.version_id, qid]["points"]):
                        raise PaperError("Điểm vượt mức tối đa của câu.")
                    if old_mark is None or value != points(old_mark):
                        grades[qid] = value
                comment = text(comment, 6000)
                if not grades and comment == old_comment:
                    continue
                with transaction.atomic():
                    mark_essays(
                        session.pk,
                        request.POST.get(f"revision_{session.pk}"),
                        grades,
                        {qid: comment},
                        request.user,
                    )
                saved += 1
                marked += bool(grades) and old_mark is None
            except PaperError as err:
                user = session.attempt.user.user
                failed.append(f"{user.get_full_name() or user.username}: {err}")
                typed[session.pk] = (mark, comment)
        if saved:
            messages.success(request, f"Đã lưu {saved} bài.")
        for line in failed:
            messages.error(request, line)
        if not failed:
            if not saved:
                messages.info(request, "Chưa có điểm hoặc nhận xét mới để lưu.")
            if marked and marked >= tab["waiting"]:
                return redirect(here)  # this question is done: on to the next one
            stay = {"q": qid}
            for name in ("show", "page"):
                if request.GET.get(name):
                    stay[name] = request.GET[name]
            return redirect(f"{here}?{urlencode(stay)}")
        for session in tab["rows"]:
            session.refresh_from_db(fields=["results", "revision", "pending"])
        tab["waiting"] = sum(_waiting(s, qid) for s in tab["rows"])
    rows = [s for s in tab["rows"] if everyone or _waiting(s, qid) or s.pk in typed]
    listing = Paginator(rows, ROWS).get_page(request.GET.get("page"))
    entries = []
    for session in listing:
        q = essays[session.version_id, qid]
        mark, comment = typed.get(
            session.pk,
            (
                session.results["questions"].get(qid) or "",
                session.results.get("comments", {}).get(qid, ""),
            ),
        )
        entries.append(
            {
                "session": session,
                "user": session.attempt.user.user,
                "points": q["points"],
                "answer": session.answers.get(qid, ""),
                "files": photos.get((session.pk, qid), []),
                "waiting": _waiting(session, qid),
                "mark": mark,
                "comment": comment,
            }
        )
    # A question everyone left blank still shows what it asked.
    first = (rows or tab["rows"] or [tab["sample"]])[0]
    shown = essays[first.version_id, qid]
    return page(
        request,
        "essays",
        "Chấm từng câu · " + quiz.title,
        quiz=quiz,
        delivery=delivery,
        place=place_name(delivery),
        tabs=tabs,
        tab=tab,
        everyone=everyone,
        entries=entries,
        page_obj=listing,
        body=_html(quiz, shown["body"], grade_session=first.pk),
        solution=(
            _html(quiz, shown["explanation"], grade_session=first.pk)
            if shown.get("explanation")
            else ""
        ),
        here=here,
    )


urlpatterns = [
    path(
        "paper/<slug:code>/work/<int:pk>/files/",
        answer_files,
        name="paper_answer_files",
    ),
    path(
        "paper/<slug:code>/answer-file/<uuid:token>/",
        answer_file,
        name="paper_answer_file",
    ),
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/essays/",
        by_question,
        name="paper_essays",
    ),
]
