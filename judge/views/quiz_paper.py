import io
import json
import logging
import os
import re
import zlib
from base64 import b64encode
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from pathlib import PurePath
from secrets import token_hex
from types import SimpleNamespace
from uuid import UUID, uuid4, uuid5
from zipfile import ZIP_DEFLATED, ZipFile

from bs4 import BeautifulSoup, NavigableString
from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings as site_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import (
    Count,
    DecimalField,
    Exists,
    F,
    IntegerField,
    Max,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.html import strip_tags
from django.utils.text import slugify
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from PIL import Image, UnidentifiedImageError

from judge.markdown import markdown
from judge.models import (
    Contest,
    ContestParticipation,
    ContestProblem,
    Course,
    CourseLesson,
    CourseLessonQuiz,
    CourseRole,
    Profile,
    Quiz,
    QuizAttempt,
    QuizPaperAsset,
    QuizPaperBankItem,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperJob,
    QuizPaperSession,
    QuizPaperVersion,
    QuizQuestion,
    QuizQuestionAssignment,
)
from judge.models.course import CourseVisit, EDITABLE_ROLES
from judge.models.quiz import get_fill_blanks
from judge.utils import quiz_ai, quiz_ai_auto, quiz_intake
from judge.utils.contest_strict import strict_quiz_gate, strict_session_ok
from judge.utils.course_prerequisites import get_lesson_lock_status
from judge.utils.grades_export import grades_workbook
from judge.utils.permissions import can_use_ai_features
from judge.utils.quiz_delivery import (
    STRICT_FILES_NOTICE,
    configure_delivery,
    strict_without_files,
)
from judge.utils.quiz_filters import QuizFilters, page_prefix
from judge.utils.quiz_import_review import (
    review_rows,
    review_totals,
    update_import_question,
)
from judge.utils.quiz_latex_import import (
    EXTRA_EXTENSIONS,
    LatexProject,
    choose_main,
    main_candidates,
    project_files,
)
from judge.utils.quiz_paper import (
    ASSET,
    KINDS,
    MAX_QUESTIONS,
    MULTIPLE_RULES,
    PaperError,
    PictureError,
    as_answer,
    assets_in,
    kind_labels,
    make_layout,
    normalize_paper,
    normalize_question,
    points,
    questions,
    quiz_labels,
    score,
    text,
)
from judge.utils.quiz_paper_examples import (
    SAMPLE_KEY,
    SAMPLE_MD,
    SIMPLE_KEY,
    SIMPLE_MD,
    word_document,
)
from judge.utils.quiz_paper_import import (
    MAX_FILE,
    MAX_PROJECT,
    apply_key,
    key_label,
    parse_markdown,
    read_source,
)
from judge.utils.quiz_paper_sessions import (
    GRACE,
    essay_files,
    finalize_due_sessions,
    finalize_locked,
    mark_essays,
    start_session,
    takes_files,
)
from judge.utils.quiz_paper_text import read_text, write_text
from judge.utils.quiz_print import document as print_document
from judge.utils.quiz_rules import (
    REVIEW_WHAT,
    REVIEW_WHEN,
    attempt_limit,
    closing,
    extension_for,
    read_rules,
    review_notice,
    review_rights,
)
from judge.utils.quiz_tikz import (
    MAX_DRAWINGS,
    build_project,
)
from judge.utils.quiz_tikz import (
    clean as clean_drawing,
)
from judge.utils.quiz_tikz import (
    render as render_drawings,
)
from judge.utils.quiz_tikz import (
    service_url as drawing_service,
)
from judge.utils.quiz_workspace import (
    can_grade_paper,
    editable_contests,
    editable_quizzes,
    reusable_questions,
    with_grading_state,
)

MAX_IMAGE = 4 * 1024 * 1024
MAX_AUDIO = 7 * 1024 * 1024
# One database packet (16 MB) has to hold it.
MAX_JOB_RESULT = 15 * 1024 * 1024


# Never a valid section id, so it cannot collide with the stored layout.
PLAYS = "*plays"


def private(response):
    add_never_cache_headers(response)
    return response


def page(request, template, title, **context):
    return private(
        TemplateResponse(
            request, "quiz/paper/" + template + ".html", {"title": title, **context}
        )
    )


def json_error(error, status=400):
    return private(JsonResponse({"error": str(error)}, status=status))


def payload(request):
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError) as err:
        raise PaperError("Dữ liệu gửi lên không hợp lệ.") from err
    if not isinstance(data, dict):
        raise PaperError("Dữ liệu gửi lên không hợp lệ.")
    return data


def get_paper(code):
    return get_object_or_404(Quiz, code=code, is_sectioned=True)


def editor(request, quiz):
    if not quiz.is_editable_by(request.user):
        raise PermissionDenied


def managed_lessons(request):
    courses = Course.objects.all()
    if not request.user.is_superuser:
        courses = courses.filter(
            pk__in=CourseRole.objects.filter(
                user=request.profile, role__in=EDITABLE_ROLES
            ).values("course_id")
        )
    return CourseLesson.objects.filter(course__in=courses).select_related("course")


def lesson_asked(request):
    """The lesson this visit started from, when its teacher opened the link."""
    value = request.GET.get("lesson", "")
    if not re.fullmatch(r"[0-9]{1,18}", value):
        return None
    return managed_lessons(request).filter(pk=int(value)).first()


def _remember_lesson(request, quiz, lesson):
    """Keep where a new paper is meant to go while it is imported and reviewed."""
    if lesson:
        plans = dict(request.session.get("paper_lessons") or {})
        plans.pop(str(quiz.pk), None)
        plans[str(quiz.pk)] = lesson.pk
        request.session["paper_lessons"] = dict(list(plans.items())[-20:])


def contest_editors(request, quiz):
    choices = Contest.objects.filter(contest_problems__quiz=quiz).order_by(
        "-start_time"
    )
    return [contest for contest in choices if contest.is_editable_by(request.user)]


def _normalize(data):
    try:
        return normalize_paper(data)
    except (AttributeError, TypeError) as err:
        raise PaperError("Một phần hoặc câu hỏi có cấu trúc không hợp lệ.") from err


def _asset_ids(data, include_explanations=True):
    result = set()
    try:
        for token in assets_in(data):
            result.add(UUID(token))
        if include_explanations:
            for _, _, question in questions(data):
                result.update(
                    UUID(token) for token in ASSET.findall(question["explanation"])
                )
    except ValueError as err:
        raise PaperError("Mã ảnh trong đề không hợp lệ.") from err
    return result


def _check_assets(quiz, data):
    ids = _asset_ids(data)
    if len(ids) != QuizPaperAsset.objects.filter(quiz=quiz, token__in=ids).count():
        raise PaperError(
            "Có ảnh không thuộc đề này. Hãy tải ảnh lên lại hoặc dùng chức năng sao chép đề."
        )


class BankDesk:
    """Stands in for a paper while one item of the question bank is written.

    An item has no paper. Its pictures belong to the item once it is saved, and
    until then to the session of the person who uploaded them.
    """

    code = title = ""
    uploads_key = "paper_bank_uploads"

    def __init__(self, request, pk):
        self.request = request
        if getattr(request, "in_contest", False):
            raise Http404
        self.item = get_object_or_404(_bank(request), pk=pk) if pk else None
        if self.item is None and not _may_fill_bank(request):
            raise PermissionDenied

    def keep(self, link):
        """Remember an upload that no saved item holds yet."""
        held = self.request.session.get(self.uploads_key) or []
        self.request.session[self.uploads_key] = [*held, link[6:]][-200:]
        return link

    def assets(self):
        mine = Q(
            quiz__isnull=True,
            token__in=self.request.session.get(self.uploads_key) or [],
        )
        if self.item:
            mine |= Q(pk__in=self.item.assets.values("pk"))
        return QuizPaperAsset.objects.filter(mine)

    def asset_url(self, token):
        return reverse(
            "paper_bank_asset", args=[self.item.pk if self.item else 0, token]
        )


def _asset_url(quiz, token):
    if isinstance(quiz, BankDesk):
        return quiz.asset_url(token)
    return reverse("paper_asset", args=[quiz.code, token])


def _save_image(quiz, raw):
    if len(raw) > MAX_IMAGE:
        raise PictureError("Mỗi ảnh phải nhỏ hơn 4 MB.")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            mime = {
                "PNG": "image/png",
                "JPEG": "image/jpeg",
                "WEBP": "image/webp",
                "GIF": "image/gif",
            }.get(img.format)
            if not mime or img.width * img.height > 16000000:
                raise PictureError(
                    "Chọn ảnh PNG, JPG, WebP hoặc GIF tối đa 16 triệu điểm ảnh."
                )
            img.verify()
    except PaperError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
        SyntaxError,
        ValueError,
    ) as err:
        raise PictureError("Không đọc được ảnh. Hãy chuyển sang PNG hoặc JPG.") from err
    asset = QuizPaperAsset.objects.create(
        quiz=quiz, content=raw, mime=mime, token=uuid4()
    )
    return "asset:" + str(asset.token)


def _save_audio(quiz, raw):
    if len(raw) > MAX_AUDIO:
        raise PaperError("Tệp âm thanh phải nhỏ hơn 7 MB. Nén MP3 64 kbps rồi tải lại.")
    if raw[:3] == b"ID3" or (
        len(raw) > 2 and raw[0] == 0xFF and raw[1] & 0xE6 in {0xE2, 0xE4, 0xE6}
    ):
        mime = "audio/mpeg"
    elif raw[4:8] == b"ftyp":
        mime = "audio/mp4"
    else:
        raise PaperError("Chọn tệp âm thanh MP3 hoặc M4A.")
    asset = QuizPaperAsset.objects.create(
        quiz=quiz, content=raw, mime=mime, token=uuid4()
    )
    return "asset:" + str(asset.token)


def _copy_assets(quiz, data, assets):
    replacements = {}
    for asset in assets:
        if asset.quiz_id != quiz.id:
            new_asset = QuizPaperAsset.objects.create(
                quiz=quiz,
                content=asset.content,
                mime=asset.mime,
                token=uuid4(),
            )
            replacements[str(asset.token)] = str(new_asset.token)
    return json.loads(
        ASSET.sub(
            lambda m: "asset:" + replacements.get(m[1], m[1]),
            json.dumps(data, ensure_ascii=False),
        )
    )


def _copy_quiz(request, title, code, source):
    quiz = Quiz(
        title=title,
        code=code,
        is_sectioned=True,
        is_public=False,
        is_shown_correctness=False,
        is_shown_answer=False,
    )
    quiz.full_clean()
    quiz.save()
    quiz.authors.add(request.profile)
    data = {
        "sections": [{"id": "A", "title": "Phần 1", "instructions": "", "groups": []}],
        "scale10": False,
    }
    if source is not None:
        data = source.paper_draft.data
        tokens = {UUID(v) for v in ASSET.findall(json.dumps(data))}
        data = _copy_assets(quiz, data, source.paper_assets.filter(token__in=tokens))
        data["info"] = {
            "title": title,
            "description": data.get("info", {}).get("description", source.description),
        }
    QuizPaperDraft.objects.create(quiz=quiz, data=data)
    return quiz


def _generated_code(title):
    prefix = (
        slugify(title.lower().replace("đ", "d")).replace("-", "_")[:13].rstrip("_")
        or "quiz"
    )
    return f"{prefix}_{token_hex(3)}"


def _unclear(data, warnings):
    """Reading went wrong somewhere; a missing answer alone is not that."""
    for _, _, question in questions(data):
        if question.get("import_issues"):
            return True
        if question.get("key"):
            try:
                normalize_question(question)
            except PaperError:
                return True
    lost = [re.match(r"(\d+) dòng ngoài câu hỏi", w) for w in warnings]
    return any(int(m[1]) >= 20 for m in lost if m)


def _create_uploaded_paper(request):
    upload = request.FILES.get("source")
    markdown_source = request.POST.get("markdown", "")
    if upload and markdown_source.strip():
        raise PaperError("Chỉ chọn tệp hoặc dán nội dung cho mỗi lần đọc đề.")
    if not upload and not markdown_source.strip():
        raise PaperError("Chọn tệp đề hoặc dán Markdown.")
    title = given_title = request.POST.get("title", "").strip()
    if not title and upload:
        title = PurePath(upload.name).stem[:255]
    if not title:
        title = f"Đề mới {timezone.localtime():%d/%m/%Y %H:%M}"
    with transaction.atomic():
        quiz = _copy_quiz(
            request,
            title,
            request.POST.get("code", "").strip() or _generated_code(title),
            None,
        )
        Quiz.objects.filter(pk=quiz.pk).update(**quiz_labels(request.POST))
        staged = None
        try:
            with transaction.atomic():
                data, warnings = _read_paper(
                    quiz,
                    upload,
                    markdown_source,
                    request.FILES.get("key"),
                    main=request.POST.get("main_file"),
                )
                unclear = request.POST.get("review") == "1" or _unclear(data, warnings)
        except PaperError:
            # Nothing readable yet: keep the text so it can be repaired.
            unclear, data, warnings = True, {}, []
        if unclear and "_source" not in data:
            for part in (upload, request.FILES.get("key")):
                if part:
                    part.seek(0)
            quiz.paper_assets.all().delete()
            staged = _intake_text(
                quiz, upload, markdown_source, request.FILES.get("key")
            )
        meta = data.pop("_meta", {})
        if meta.get("title") and not given_title:
            quiz.title = meta["title"][:255]
            quiz.save(update_fields=["title"])
        labels = {
            name: meta[name][:100]
            for name in ("subject", "topic")
            if meta.get(name) and not request.POST.get(name, "").strip()
        }
        if labels:
            Quiz.objects.filter(pk=quiz.pk).update(**labels)
        minutes = re.search(r"\d{1,4}", meta.get("minutes", ""))
        if minutes and 0 < int(minutes[0]) <= 1440:
            data["minutes"] = int(minutes[0])
        draft = quiz.paper_draft
        if staged:
            # Questions are made from this text once the teacher accepts it.
            minutes = data.get("minutes")
            data = {**draft.data, "_intake": staged}
            if minutes:
                data["minutes"] = minutes
            warnings = []
        draft.data = data
        draft.save(update_fields=["data"])
    return quiz, warnings


@login_required
@require_http_methods(["GET", "POST"])
def library(request):
    can_create = request.user.has_perm("judge.add_quiz")
    import_mode = request.method == "POST" and request.POST.get("action") == "import"
    if request.method == "POST":
        managing = request.POST.get("action") in {"archive", "restore", "delete"}
        if not can_create and not managing:
            raise PermissionDenied
        try:
            action = request.POST.get("action")
            if action in {"archive", "restore", "delete"}:
                _library_action(request, action)
                return redirect(request.get_full_path())
            if import_mode:
                quiz, warnings = _create_uploaded_paper(request)
                _remember_lesson(request, quiz, lesson_asked(request))
                messages.success(
                    request,
                    "Đã nhập vào bản nháp. Kiểm tra nội dung và đáp án trước khi giao bài.",
                )
                for warning in warnings + _question_warnings(quiz.paper_draft.data):
                    messages.warning(request, warning)
                return redirect("paper_edit", quiz.code)
            title = request.POST.get("title", "").strip()
            code = request.POST.get("code", "").strip()
            source_code = request.POST.get("source")
            source = get_paper(source_code) if source_code else None
            if source:
                editor(request, source)
            with transaction.atomic():
                if not title:
                    raise PaperError("Nhập tên đề.")
                quiz = _copy_quiz(
                    request,
                    title,
                    code or _generated_code(title),
                    source,
                )
                Quiz.objects.filter(pk=quiz.pk).update(**quiz_labels(request.POST))
            _remember_lesson(request, quiz, lesson_asked(request))
            return redirect("paper_edit", quiz.code)
        except (ValidationError, IntegrityError, PaperError) as err:
            messages.error(
                request,
                (
                    " ".join(err.messages)
                    if isinstance(err, ValidationError)
                    else (
                        str(err) if isinstance(err, PaperError) else "Mã đề đã tồn tại."
                    )
                ),
            )
    own = editable_quizzes(request.user)
    catalog = QuizFilters(request, own, search_key="q", search=False)
    source_papers = (
        own.filter(is_sectioned=True).order_by("-id").only("code", "title")[:100]
    )
    search = request.GET.get("q", "").strip()[:100]
    kind = request.GET.get("kind", "")
    if kind in {"basic", "sectioned"}:
        own = own.filter(is_sectioned=kind == "sectioned")
    if search:
        own = own.filter(
            Q(title__icontains=search)
            | Q(code__icontains=search)
            | Q(subject__icontains=search)
            | Q(topic__icontains=search)
            | Q(tags__icontains=search)
        )
    subject = request.GET.get("subject", "").strip()[:100]
    own = catalog.apply(own)
    subjects = (
        editable_quizzes(request.user)
        .exclude(subject="")
        .order_by("subject")
        .values_list("subject", flat=True)
        .distinct()
    )
    latest = QuizPaperVersion.objects.filter(quiz_id=OuterRef("pk"))
    assigned = (
        QuizPaperDelivery.objects.filter(version__quiz_id=OuterRef("pk"))
        .order_by()
        .values("version__quiz_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    basic = (
        QuizQuestionAssignment.objects.filter(quiz_id=OuterRef("pk"))
        .order_by()
        .values("quiz_id")
        .annotate(size=Count("pk"), total=Sum("points"))
    )
    own = own.annotate(
        published_number=Subquery(latest.values("number")[:1]),
        delivery_count=Coalesce(Subquery(assigned), 0),
        question_count=Coalesce(
            F("paper_draft__question_count"),
            Subquery(basic.values("size")),
            0,
            output_field=IntegerField(),
        ),
        max_points=Coalesce(
            F("paper_draft__total"),
            Subquery(basic.values("total")),
            Value(Decimal("0")),
            output_field=DecimalField(max_digits=10, decimal_places=2),
        ),
        has_attempts=Exists(QuizAttempt.objects.filter(quiz_id=OuterRef("pk"))),
        has_submissions=Exists(
            QuizAttempt.objects.filter(quiz_id=OuterRef("pk"), is_submitted=True)
        ),
    )
    status = request.GET.get("status", "")
    own = own.annotate(is_archived=Coalesce(F("paper_draft__archived"), Value(False)))
    # Count the same search/subject scope before selecting a lifecycle tab.
    totals = own.aggregate(
        all=Count("pk", filter=Q(is_archived=False)),
        draft=Count(
            "pk",
            filter=Q(
                is_archived=False, is_sectioned=True, published_number__isnull=True
            ),
        ),
        ready=Count(
            "pk",
            filter=Q(
                is_archived=False,
                is_sectioned=True,
                published_number__isnull=False,
                delivery_count=0,
            ),
        ),
        assigned=Count("pk", filter=Q(is_archived=False, delivery_count__gt=0)),
        archived=Count("pk", filter=Q(is_archived=True)),
    )
    own = own.filter(is_archived=status == "archived")
    if status == "draft":
        own = own.filter(is_sectioned=True, published_number__isnull=True)
    elif status == "ready":
        own = own.filter(
            is_sectioned=True, published_number__isnull=False, delivery_count=0
        )
    elif status == "assigned":
        own = own.filter(delivery_count__gt=0)
    copy_from = (
        editable_quizzes(request.user)
        .filter(code=request.GET.get("copy", ""), is_sectioned=True)
        .only("code", "title")
        .first()
    )
    source_papers = list(source_papers)
    if copy_from and all(item.pk != copy_from.pk for item in source_papers):
        source_papers.append(copy_from)
    sort = request.GET.get("sort", "newest")
    ordering = {"newest": ("-id",), "oldest": ("id",), "title": ("title", "-id")}
    if sort not in ordering:
        sort = "newest"
    page_obj = Paginator(own.order_by(*ordering[sort]), 25).get_page(
        request.GET.get("page")
    )
    return page(
        request,
        "library",
        gettext("Kho đề Quiz"),
        papers=page_obj,
        totals=totals,
        sort=sort,
        source_papers=source_papers,
        status=status,
        copy_from=copy_from,
        search=search,
        kind=kind,
        page_obj=page_obj,
        can_create=can_create,
        subject=subject,
        subjects=subjects,
        catalog=catalog.context(),
        catalog_page_prefix=page_prefix(request),
        for_lesson=lesson_asked(request),
    )


@login_required
@require_http_methods(["GET", "POST"])
def paper_upload(request):
    if getattr(request, "in_contest", False) or not request.user.has_perm(
        "judge.add_quiz"
    ):
        raise PermissionDenied
    if request.method == "POST":
        try:
            quiz, warnings = _create_uploaded_paper(request)
        except (ValidationError, PaperError, IntegrityError) as err:
            messages.error(
                request,
                (
                    " ".join(err.messages)
                    if isinstance(err, ValidationError)
                    else (
                        str(err) if isinstance(err, PaperError) else "Mã đề đã tồn tại."
                    )
                ),
            )
        else:
            _remember_lesson(request, quiz, lesson_asked(request))
            for warning in warnings:
                messages.warning(request, warning)
            if request.POST.get("flow") == "editor" and not quiz.paper_draft.data.get(
                "_intake"
            ):
                return redirect(reverse("paper_edit", args=[quiz.code]) + "?imported=1")
            return redirect(
                (
                    "paper_edit"
                    if quiz.paper_draft.data.get("_intake")
                    else "paper_import_review"
                ),
                quiz.code,
            )
    return page(
        request,
        "batch-import",
        gettext("Nhập đề"),
        mode="paper",
        show_upload=True,
        sample_text=_sample_text(request),
    )


@login_required
@require_http_methods(["GET", "POST"])
def paper_import_review(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    if request.method == "POST":
        try:
            with transaction.atomic():
                draft = QuizPaperDraft.objects.select_for_update().get(quiz=quiz)
                if request.POST.get("revision") != str(draft.revision):
                    raise PaperError(
                        "Bản nháp vừa thay đổi. Kiểm tra bảng mới rồi sửa lại."
                    )
                if request.POST.get("action") == "points":
                    value = str(points(request.POST.get("points", "")))
                    chosen = request.POST.get("part", "")
                    sections = [
                        s
                        for s in draft.data["sections"]
                        if not chosen or s["id"] == chosen
                    ]
                    if not sections:
                        raise PaperError("Phần đã chọn không còn tồn tại.")
                    for section in sections:
                        for group in section["groups"]:
                            for question in group["questions"]:
                                question["points"] = value
                elif request.POST.get("action") == "keys":
                    _apply_review_key(draft.data, request.FILES.get("key"))
                else:
                    _update_review_question(request, draft.data)
                draft.revision += 1
                draft.save(update_fields=["data", "revision"])
            messages.success(request, "Đã cập nhật bảng rà của bản nháp.")
        except PaperError as err:
            messages.error(request, str(err))
        return redirect("paper_import_review", code)
    draft = quiz.paper_draft
    rows, structure = [], ""
    autocheck = dict.fromkeys(("missing", "source", "structure", "multipart"), 0)
    try:
        checks = [quiz_ai.audit(q) for _, _, q in questions(draft.data)]
        autocheck = {
            code: sum(any(i["code"] == code for i in found) for found in checks)
            for code in autocheck
        }
        rows = review_rows(draft.data, {})
        if rows and not any(row["error"] for row in rows):
            normalized, _, _ = _normalize(draft.data)
            _check_assets(quiz, normalized)
    except (PaperError, KeyError, TypeError, AttributeError) as err:
        structure = (
            str(err)
            if isinstance(err, PaperError)
            else "Bản nháp có phần bị lỗi cấu trúc. Mở trình soạn để rà lại."
        )
    return page(
        request,
        "batch-import",
        "Rà danh sách câu hỏi",
        quiz=quiz,
        mode="paper",
        rows=rows,
        structure=structure,
        revision=draft.revision,
        totals=review_totals(rows),
        kinds=kind_labels(),
        autocheck=autocheck,
    )


@login_required
@require_GET
def history(request):
    attempt_query = (
        QuizAttempt.objects.filter(user=request.profile)
        .select_related(
            "quiz",
            "contest_participation__contest",
            "lesson_quiz__lesson__course",
            "paper_session",
        )
        .defer(
            "paper_session__layout", "paper_session__answers", "paper_session__results"
        )
    )
    scope = request.GET.get("scope", "")
    current = getattr(request, "participation", None)
    in_contest = bool(current and getattr(request, "in_contest", False))
    if in_contest:
        scope = "contest"
        attempt_query = attempt_query.filter(
            contest_participation__contest_id=current.contest_id
        )
    elif scope == "contest":
        attempt_query = attempt_query.filter(contest_participation__isnull=False)
    elif scope == "lesson":
        attempt_query = attempt_query.filter(lesson_quiz__isnull=False)
    elif scope == "practice":
        attempt_query = attempt_query.filter(
            contest_participation__isnull=True, lesson_quiz__isnull=True
        )
    catalog = QuizFilters(
        request, Quiz.objects.filter(pk__in=attempt_query.order_by().values("quiz_id"))
    )
    attempt_query = catalog.apply_attempts(attempt_query)
    page_obj = Paginator(
        with_grading_state(attempt_query).order_by("-start_time", "-pk"), 25
    ).get_page(request.GET.get("page"))
    attempts = list(page_obj)
    contest_ids = {
        a.contest_participation.contest_id
        for a in attempts
        if a.contest_participation_id
    }
    quiz_ids = {a.quiz_id for a in attempts}
    slots = {
        (slot.contest_id, slot.quiz_id): slot
        for slot in ContestProblem.objects.filter(
            contest_id__in=contest_ids, quiz_id__in=quiz_ids
        ).select_related("contest")
    }
    can_continue_contest = in_contest
    rows = []
    for attempt in attempts:
        quiz = attempt.quiz
        visible = False
        target = ""
        source = "Luyện tập"
        state = "Đang làm"
        session = getattr(attempt, "paper_session", None)
        if attempt.lesson_quiz_id:
            link = attempt.lesson_quiz
            lesson = link.lesson
            source = lesson.course.name + " / " + lesson.title
            visible = not quiz.should_hide_result(request.user, lesson_quiz=link)
            if link.is_visible:
                target = reverse(
                    (
                        "lesson_quiz_result"
                        if attempt.is_submitted
                        else "lesson_quiz_take"
                    ),
                    args=[lesson.course.slug, lesson.pk, quiz.code, attempt.pk],
                )
        elif attempt.contest_participation_id:
            participation = attempt.contest_participation
            source = participation.contest.name
            slot = slots.get((participation.contest_id, quiz.pk))
            if quiz.is_sectioned:
                session = getattr(attempt, "paper_session", None)
                visible = session and _visible(request, quiz, session, slot=slot)
                if session and (
                    attempt.is_submitted
                    or (can_continue_contest and current.pk == participation.pk)
                ):
                    target = reverse(
                        "paper_result" if attempt.is_submitted else "paper_take",
                        args=[quiz.code, session.pk],
                    )
            else:
                visible = slot is not None and not quiz.should_hide_result(
                    request.user, contest_problem=slot
                )
                if attempt.is_submitted or (
                    can_continue_contest and current.pk == participation.pk
                ):
                    target = reverse(
                        "quiz_result" if attempt.is_submitted else "quiz_take",
                        args=[quiz.code, attempt.pk],
                    )
        else:
            visible = True
            target = reverse(
                "quiz_result" if attempt.is_submitted else "quiz_take",
                args=[quiz.code, attempt.pk],
            )
        if session and not attempt.contest_participation_id:
            visible = _visible(request, quiz, session)
            target = reverse(
                "paper_result" if attempt.is_submitted else "paper_take",
                args=[quiz.code, session.pk],
            )
        if attempt.is_submitted:
            if not visible:
                state = "Đã nộp · Chưa công bố"
            elif attempt.needs_review:
                state = "Chờ chấm"
            else:
                state = "Đã nộp"
        rows.append(
            {
                "attempt": attempt,
                "source": source,
                "state": state,
                "target": target,
                "show_score": bool(
                    attempt.is_submitted
                    and visible
                    and not attempt.needs_review
                    and attempt.score is not None
                ),
            }
        )
    return page(
        request,
        "history",
        "Bài đã làm",
        rows=rows,
        scope=scope,
        page_obj=page_obj,
        current_contest=current.contest if in_contest else None,
        catalog=catalog.context(),
        search=catalog.search,
        catalog_page_prefix=page_prefix(request),
    )


@login_required
@require_GET
def edit(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    draft = quiz.paper_draft
    version = quiz.paper_versions.defer("data").first()
    managed_contests = editable_contests(request.user)
    upcoming = managed_contests.filter(start_time__gt=timezone.now()).order_by(
        "start_time"
    )[:100]
    all_lessons = managed_lessons(request)
    lessons = all_lessons.filter(is_visible=True)
    _remember_lesson(request, quiz, lesson_asked(request))
    planned = lessons.filter(
        pk=(request.session.get("paper_lessons") or {}).get(str(quiz.pk))
    ).first()
    scoped_attempts = (
        QuizAttempt.objects.filter(quiz_id=OuterRef("version__quiz_id"))
        .filter(
            Q(lesson_quiz_id=OuterRef("lesson_id"))
            | Q(contest_participation__contest_id=OuterRef("contest__contest_id"))
            | Q(
                quiz_id=OuterRef("practice_id"),
                lesson_quiz__isnull=True,
                contest_participation__isnull=True,
            )
        )
        .order_by()
        .values("quiz_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    deliveries = (
        QuizPaperDelivery.objects.filter(version__quiz=quiz)
        .filter(
            Q(practice=quiz)
            | Q(lesson__lesson__in=all_lessons.order_by().values("pk"))
            | Q(contest__contest__in=managed_contests)
        )
        .select_related(
            "version",
            "lesson__lesson__course",
            "contest__contest",
        )
        .defer("version__data")
        .annotate(attempt_count=Coalesce(Subquery(scoped_attempts), 0))
    )
    deliveries = list(deliveries)
    delivery_configs = []
    for delivery in deliveries:
        if delivery.lesson_id:
            target, source_id = "lesson", delivery.lesson.lesson_id
            delivery.source_url = reverse(
                "course_lesson_detail",
                args=[delivery.lesson.lesson.course.slug, source_id],
            )
            delivery.results_url = (
                reverse("grading_dashboard")
                + f"?quiz={quiz.code}&scope=lesson&lesson={source_id}"
            )
        elif delivery.contest_id:
            target, source_id = "contest", delivery.contest.contest_id
            delivery.source_url = reverse(
                "contest_view", args=[delivery.contest.contest.key]
            )
            delivery.results_url = reverse("paper_report", args=[quiz.code, source_id])
        else:
            target, source_id = "practice", quiz.pk
            delivery.source_url = reverse(
                "paper_delivery", args=[quiz.code, delivery.pk]
            )
            delivery.results_url = (
                reverse("grading_dashboard") + f"?quiz={quiz.code}&scope=practice"
            )
        locked = bool(delivery.attempt_count) or bool(
            delivery.contest_id
            and delivery.contest.contest.start_time <= timezone.now()
        )
        delivery.can_configure = not locked
        if delivery.lesson_id:
            delivery.open = delivery.lesson.is_visible
        else:
            delivery.open = bool(delivery.contest_id) or quiz.is_public
        delivery.lifecycle = place_state(delivery, timezone.now())
        delivery_configs.append(
            {
                "id": delivery.pk,
                "target": target,
                "source": source_id,
                "locked": locked,
                "time_limit": delivery.time_limit,
                "points": (
                    delivery.lesson.points
                    if delivery.lesson_id
                    else delivery.contest.points if delivery.contest_id else None
                ),
                "max_attempts": (
                    delivery.lesson.max_attempts if delivery.lesson_id else None
                ),
                "hide_results": (
                    delivery.lesson.is_result_hidden if delivery.lesson_id else None
                ),
                "review_what": delivery.review_what,
                "review_when": delivery.review_when,
                "open_at": _local_input(delivery.open_at),
                "close_at": _local_input(delivery.close_at),
                "review_at": _local_input(delivery.review_at),
            }
        )
    return page(
        request,
        "edit",
        quiz.title,
        quiz=quiz,
        draft=draft,
        version=version,
        has_multiple_versions=bool(version and version.number > 1),
        kinds=kind_labels(),
        contests=contest_editors(request, quiz),
        upcoming=upcoming,
        lessons=[
            *([planned] if planned else []),
            *lessons.exclude(pk=planned.pk if planned else None).order_by(
                "course__name", "order", "pk"
            )[:100],
        ],
        planned_lesson=planned,
        deliveries=deliveries,
        delivery_configs=delivery_configs,
        review_whats=REVIEW_WHAT,
        review_whens=REVIEW_WHEN,
        has_attempts=any(d.attempt_count for d in deliveries),
        can_draw=bool(drawing_service()),
        ai_state=(
            "1" if quiz_ai.enabled() and can_use_ai_features(request.user) else ""
        ),
    )


def _local_input(value):
    return timezone.localtime(value).strftime("%Y-%m-%dT%H:%M") if value else ""


def _publish(quiz, data, count, total, settings):
    # Locking the Quiz serializes publishing against attaching a new version.
    if quiz.contest_quizzes.filter(
        contest__start_time__lte=timezone.now(),
        contest__end_time__gt=timezone.now(),
        paper_delivery__isnull=True,
    ).exists():
        raise PaperError(
            "Đề đang được dùng trong kỳ thi. Có thể lưu nháp và giao bản mới sau khi kỳ thi kết thúc."
        )
    number = (quiz.paper_versions.values_list("number", flat=True).first() or 0) + 1
    quiz.is_shown_answer = settings.get("answers") is True
    quiz.is_shown_correctness = settings.get("correctness") is True
    data["review"] = {
        "answers": quiz.is_shown_answer,
        "correctness": quiz.is_shown_correctness,
    }
    data["assets"] = sorted(
        str(token) for token in _asset_ids(data, include_explanations=False)
    )
    data["title"] = quiz.title
    data["description"] = quiz.description
    quiz.save(
        update_fields=[
            "title",
            "description",
            "is_shown_answer",
            "is_shown_correctness",
        ]
    )
    latest = quiz.paper_versions.first()
    if latest and latest.data == data:
        return latest
    return QuizPaperVersion.objects.create(
        quiz=quiz, data=data, number=number, question_count=count, total=total
    )


PROJECT_PATH = re.compile(
    r"(?!.*(?:^|/)\.)[\w .,()+@-]{1,80}(?:/[\w .,()+@-]{1,80}){0,7}\Z"
)
PROJECT_TEXT = (".tex", *sorted(EXTRA_EXTENSIONS))


def _project_source(paper):
    """Check the LaTeX project kept in a draft before parsing or compiling it."""
    source = paper.get("_source") if isinstance(paper, dict) else None
    files = source.get("files") if isinstance(source, dict) else None
    if (
        not isinstance(files, dict)
        or not files
        or len(files) > 120
        or any(
            not isinstance(name, str)
            or not isinstance(value, str)
            or not PROJECT_PATH.fullmatch(name)
            or not name.lower().endswith(PROJECT_TEXT)
            for name, value in files.items()
        )
        or not any(name.lower().endswith(".tex") for name in files)
        or sum(len(value) for value in files.values()) > 400000
    ):
        raise PaperError(
            "Nguồn LaTeX không có, vượt giới hạn hoặc không đúng cấu trúc."
        )
    images = source.get("images", {})
    if (
        not isinstance(images, dict)
        or len(images) > 120
        or any(
            not isinstance(name, str)
            or not isinstance(value, str)
            or not PROJECT_PATH.fullmatch(name)
            or not re.fullmatch(r"asset:[0-9a-f-]{36}", value)
            for name, value in images.items()
        )
    ):
        raise PaperError("Tài nguyên project không hợp lệ.")
    main = source.get("main")
    return files, main if isinstance(main, str) else None, images


def _project_images(quiz, images):
    """Pictures in the format that their file names promise to the compiler."""
    records = {
        str(record.token): record
        for record in QuizPaperAsset.objects.filter(
            quiz=quiz, token__in=[value[6:] for value in images.values()]
        )
    }
    files, total = {}, 0
    for name, value in images.items():
        record = records.get(value[6:])
        if record is None:
            continue
        raw = bytes(record.content)
        ending = PurePath(name).suffix.lower()
        kind = "JPEG" if ending in {".jpg", ".jpeg"} else "PNG"
        if ending not in {".png", ".jpg", ".jpeg"}:
            continue
        if record.mime != f"image/{kind.lower()}" or len(raw) > 900_000:
            try:
                with Image.open(io.BytesIO(raw)) as picture:
                    picture.thumbnail((1400, 1400))
                    if kind == "JPEG" and picture.mode not in {"RGB", "L"}:
                        picture = picture.convert("RGB")
                    out = io.BytesIO()
                    picture.save(out, kind)
                    raw = out.getvalue()
            except (OSError, ValueError):
                continue
        total += len(raw)
        if total > 24_000_000:
            raise PaperError("Ảnh của project quá lớn để biên dịch.")
        files[name] = raw
    return files


@contextmanager
def _heavy(kind, seconds):
    """A few long tasks at a time for the whole site: each holds a process.

    AI only waits for the network, so it has its own, larger share and never
    blocks a LaTeX build.
    """
    total = (
        getattr(site_settings, "QUIZ_AI_SLOTS", 6)
        if kind == "ai"
        else getattr(site_settings, "QUIZ_HEAVY_SLOTS", 2)
    )
    pool = "quiz-ai-slot" if kind == "ai" else "quiz-heavy"
    slot = next(
        (
            name
            for name in (f"{pool}:{i}" for i in range(total))
            if cache.add(name, kind, seconds)
        ),
        None,
    )
    if slot is None:
        raise PaperError("Máy chủ đang bận xử lý việc khác. Thử lại sau ít phút.")
    try:
        yield
    finally:
        cache.delete(slot)


def _project_aliases(files, main):
    """Resolve a ZIP's enclosing folder without changing stored source paths."""
    parent = str(PurePath(main).parent)
    aliases, result = {}, {}
    for name, value in files.items():
        local = name
        if parent != "." and name.startswith(parent + "/"):
            local = name[len(parent) + 1 :]
            aliases[local] = name
        if local in result and result[local] != value:
            raise PaperError(f"Project có tệp trùng tên {local} ở nhiều thư mục.")
        result[local] = value
    return result, aliases


def _compile_project(request, quiz, data):
    paper = data.get("paper")
    files, main, images = _project_source(paper)
    tex = {k: v for k, v in files.items() if k.lower().endswith(".tex")}
    main = choose_main(tex, main)
    engine = paper["_source"].get("engine")
    if engine not in {"pdflatex", "xelatex"}:
        engine = (
            "xelatex"
            if re.search(
                r"\\usepackage[^}]*\{(?:fontspec|unicode-math|polyglossia)", tex[main]
            )
            else "pdflatex"
        )
    want = "pdf" if data.get("want") == "pdf" else ""
    inputs, aliases = _project_aliases(
        {
            **{name: value.encode() for name, value in files.items()},
            **_project_images(quiz, images),
        },
        main,
    )
    compile_main = next(
        (alias for alias, name in aliases.items() if name == main), main
    )
    lock = f"quiz-tikz:{request.user.pk}"
    if not cache.add(lock, 1, 170):
        raise PaperError("Đang biên dịch. Chờ xong rồi thử lại.")
    try:
        with _heavy("tex", 170):
            result = build_project(
                compile_main,
                inputs,
                engine,
                want,
            )
    finally:
        cache.delete(lock)
    return {
        "engine": engine,
        "pages": [page for page in result["pages"] if isinstance(page, str)][:60],
        "sizes": result.get("sizes", [])[:60],
        "pdf": result.get("pdf", ""),
        "problems": [
            {**problem, "file": aliases.get(problem.get("file"), problem.get("file"))}
            for problem in result.get("problems", [])[:120]
        ],
        "files": [aliases.get(name, name) for name in result.get("files", [])],
        "boxes": result.get("boxes", [])[:30000],
        "timeout": bool(result.get("timeout")),
        "log": str(result.get("log", ""))[-12000:],
    }


def _ai(request, quiz, data):
    """Run one AI task on the question or text on screen. Saves nothing."""
    if not can_use_ai_features(request.user):
        raise PermissionDenied
    if not quiz_ai.enabled():
        raise PaperError("Máy chủ chưa bật AI.")
    task, question = data.get("task"), data.get("question")
    if task not in {"review", "mend", "auto"}:
        raise PaperError("Thao tác không hợp lệ.")
    if task not in {"mend", "auto"} and (
        not isinstance(question, dict) or len(json.dumps(question)) > 120000
    ):
        raise PaperError("Câu hỏi không hợp lệ.")
    # A few questions at a time per person.
    lock = next(
        (
            name
            for name in (f"quiz-ai:{request.user.pk}:{i}" for i in range(3))
            if cache.add(name, 1, 320)
        ),
        None,
    )
    if lock is None:
        raise PaperError("AI đang xử lý các câu trước. Chờ một chút.")
    try:
        if task == "auto":
            with _heavy("ai", 280):
                return quiz_ai_auto.process(request, quiz, data)

        def load(token):
            record = QuizPaperAsset.objects.filter(quiz=quiz, token=token).first()
            if record is None or not record.mime.startswith("image/"):
                return None
            return bytes(record.content)

        if task == "mend":
            with _heavy("ai", 220):
                result = quiz_ai.mend(
                    text(data.get("text", ""), 20000),
                    data.get("target"),
                    text(data.get("request", ""), 1000),
                    text(data.get("key", ""), 8000),
                    data.get("fragment") is True,
                    source_pages=quiz.paper_draft.data.get("_intake", {}).get(
                        "pdf_pages", []
                    ),
                    load=load,
                )
                quiz_ai_auto._record(
                    request.user,
                    quiz,
                    {
                        "action": "format_proposal",
                        "ref": "Nguồn đề",
                        "changed": {
                            "source_text": {
                                "before": data.get("text", ""),
                                "after": result["text"],
                            }
                        },
                        "result": {
                            "model": quiz_ai._models()[0],
                            "cost": result["cost"],
                            "prompt_version": quiz_ai.PROMPT_VERSION,
                            "reasoning": "\n".join(result["notes"] + result["warnings"])
                            or "Đề xuất định dạng để giáo viên xem lại, chưa áp dụng.",
                        },
                    },
                )
                return result

        with _heavy("ai", 220):
            return quiz_ai.review(
                question,
                text(data.get("prompt", ""), 20000),
                load,
                audio_missing=data.get("audio_missing") is True,
            )
    except (KeyError, TypeError, AttributeError, ValidationError) as error:
        raise PaperError("Câu hỏi có phần bị lỗi cấu trúc.") from error
    finally:
        cache.delete(lock)


def _intake(data):
    """Check exam text block by block before it becomes questions."""
    raw, key, step = data.get("text"), data.get("key", ""), data.get("step")
    if not isinstance(raw, str) or not isinstance(key, str):
        raise PaperError("Nội dung không hợp lệ.")
    if len(raw) > quiz_intake.MAX_TEXT or len(key) > quiz_intake.MAX_KEY:
        raise PaperError("Nội dung vượt giới hạn nhập.")
    if step == "answer":
        return {"text": quiz_intake.set_answer(raw, data.get("value") or "")}
    if step == "answers":
        answers = quiz_intake.read_answers(str(data.get("value") or "")[:20000])
        return {"text": quiz_intake.set_answers(raw, answers), "count": len(answers)}
    if step == "take":
        paper = parse_markdown(raw)
        paper.pop("_meta", None)
        warnings = paper.pop("_warnings", [])
        if sum(1 for _ in questions(paper)) > MAX_QUESTIONS:
            raise PaperError(f"Mỗi tệp nhập tối đa {MAX_QUESTIONS} câu.")
        if key.strip():
            apply_key(paper, key)
        return {"paper": paper, "warnings": warnings + _question_warnings(paper)}
    return quiz_intake.inspect(raw, key)


logger = logging.getLogger(__name__)
PRINT_FILE = "de-in.tex"


def _print_paper(request, quiz, data):
    """Write the draft on screen as LaTeX and compile it for printing."""
    paper, options = data.get("paper"), data.get("options")
    if not isinstance(paper, dict) or not isinstance(options, dict):
        raise PaperError("Bản nháp không đúng cấu trúc.")
    if len(json.dumps(paper.get("sections"))) > 1400000:
        raise PaperError("Nội dung đề vượt giới hạn dung lượng.")
    title = text(data.get("title", ""), 255, True)
    records = {
        str(record.token): record
        for record in QuizPaperAsset.objects.filter(
            quiz=quiz, token__in=set(ASSET.findall(json.dumps(paper.get("sections"))))
        )
    }
    prepared = {}

    def size_of(token):
        if token not in prepared and token in records:
            prepared[token] = _print_image(bytes(records[token].content))
        found = prepared.get(token)
        return found and found[:2]

    tex, images, notes, marks = print_document(
        paper, title, options, lambda value: _html(quiz, value), size_of
    )
    files = {
        PRINT_FILE: tex.encode(),
        **{name: prepared[token][2] for name, token in images.items()},
    }
    if sum(map(len, files.values())) > 24_000_000:
        raise PaperError("Ảnh trong đề quá lớn để in.")
    if data.get("want") == "tex":
        out = io.BytesIO()
        with ZipFile(out, "w", ZIP_DEFLATED) as archive:
            for name, raw in files.items():
                archive.writestr(name, raw)
        return {"zip": b64encode(out.getvalue()).decode(), "notes": notes}
    lock = f"quiz-tikz:{request.user.pk}"
    if not cache.add(lock, 1, 170):
        raise PaperError("Đang biên dịch. Chờ xong rồi thử lại.")
    try:
        with _heavy("tex", 170):
            result = build_project(PRINT_FILE, files, "xelatex", "both")
    finally:
        cache.delete(lock)
    problems = []
    for problem in result.get("problems", []):
        line = problem.get("line", 0)
        if problem.get("level") != "error" or "text" not in problem:
            continue
        found = [where for at, where in marks if at <= line]
        item = {"at": found[-1] if found else "", "text": str(problem["text"])}
        if item not in problems:
            problems.append(item)
    if not result.get("pdf"):
        notes = notes + [
            "Chưa tạo được PDF. "
            + (
                "Đề quá dài để biên dịch."
                if result.get("timeout")
                else "Sửa công thức lỗi rồi thử lại."
            )
        ]
    return {
        "pdf": result.get("pdf", ""),
        "pages": result["pages"][:60],
        "problems": problems[:40],
        "notes": notes[:20],
    }


def _print_image(raw):
    """(screen width, file ending, bytes): opaque and no finer than paper needs."""
    try:
        with Image.open(io.BytesIO(raw)) as picture:
            width = picture.width
            picture = picture.convert("RGBA")
            picture.thumbnail((1200, 1200))
            page = Image.new("RGB", picture.size, "white")
            page.paste(picture, mask=picture.getchannel("A"))
            found = []
            for ending, kind, extra in (
                ("png", "PNG", {}),
                ("jpg", "JPEG", {"quality": 90, "subsampling": 0}),
            ):
                out = io.BytesIO()
                page.save(out, kind, **extra)
                found.append((width, ending, out.getvalue()))
            return min(found, key=lambda item: len(item[2]))
    except (OSError, ValueError):
        return None


def _render_drawings(request, quiz, data):
    """Render TikZ drawings of the imported project and keep them as pictures."""
    paper, ids = data.get("paper"), data.get("ids")
    if (
        not isinstance(paper, dict)
        or not isinstance(ids, list)
        or not 0 < len(ids) <= MAX_DRAWINGS
        or any(not isinstance(item, str) for item in ids)
    ):
        raise PaperError("Danh sách hình không hợp lệ.")
    edited = paper.get("_tikz")
    edited = edited if isinstance(edited, dict) else {}
    own = [item for item in ids if OWN_DRAWING.fullmatch(item)]
    if own:
        if len(own) != len(ids):
            raise PaperError("Dựng hình tự soạn và hình của project riêng từng lượt.")
        return _render_own_drawings(request, quiz, own, edited)
    files, main, images = _project_source(paper)
    project = LatexProject(files, main)
    joined, drawings, _ = project.expanded()
    index = {name: i for i, name in enumerate(project.drawing_names(joined, drawings))}
    wanted, named = {}, {}
    for item in ids:
        if item not in index:
            raise PaperError(
                "Hình không còn trong nguồn LaTeX. Đọc lại câu hỏi từ nguồn."
            )
        first, last = drawings[index[item]]
        code = edited.get(item)
        if not isinstance(code, str) or not code.strip():
            code = clean_drawing(joined[first:last])
        if len(code) > 60000:
            raise PaperError("Mã hình quá dài.")
        wanted[index[item]] = code
        named[index[item]] = item
    styles = {
        name: b64encode(value.encode()).decode()
        for name, value in project.extra.items()
        if "/" not in name
        and name.lower().endswith((".sty", ".cls", ".clo", ".def", ".cfg"))
    }
    return _draw(
        request,
        quiz,
        joined,
        drawings,
        wanted,
        named,
        {**styles, **_drawing_files(quiz, images, wanted)},
    )


# Drawings written in the editor itself, not read from a LaTeX project.
OWN_DRAWING = re.compile(r"ve00-[0-9]{1,3}")
OWN_PREAMBLE = r"""\documentclass{article}
\usepackage[utf8]{inputenc}
\usepackage[utf8]{vietnam}
\usepackage{amsmath,amssymb,tikz,pgfplots,tkz-tab}
\usetikzlibrary{calc,angles,quotes,intersections,arrows.meta,patterns,positioning}
\pgfplotsset{compat=1.15}
\begin{document}
"""


def _render_own_drawings(request, quiz, ids, codes):
    source, drawings, wanted, named = OWN_PREAMBLE, [], {}, {}
    for number, item in enumerate(dict.fromkeys(ids)):
        code = codes.get(item)
        if not isinstance(code, str) or not code.strip() or len(code) > 60000:
            raise PaperError("Mã hình trống hoặc quá dài.")
        drawings.append((len(source), len(source) + 1))
        source += "x\n"
        wanted[number], named[number] = code, item
    return _draw(request, quiz, source + "\\end{document}", drawings, wanted, named, {})


def _draw(request, quiz, source, drawings, wanted, named, files):
    # Cache the complete compilation context, not just a picture's code: macros,
    # packages and included images can all change its appearance.
    digest = sha256(
        json.dumps(
            [source, drawings, wanted, named, files, drawing_service()],
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    key = f"quiz-tikz-v1:{quiz.pk}:{digest}"
    held = cache.get(key)
    if held:
        tokens = [value.removeprefix("asset:") for value in held.values()]
        if QuizPaperAsset.objects.filter(quiz=quiz, token__in=tokens).count() == len(
            tokens
        ):
            return {"images": held, "errors": {}, "cached": len(held)}
    # One heavy run per person at a time.
    lock = f"quiz-tikz:{request.user.pk}"
    if not cache.add(lock, 1, 130):
        raise PaperError("Đang dựng hình khác. Chờ xong rồi thử lại.")
    rendering = key + ":busy"
    if not cache.add(rendering, 1, 130):
        cache.delete(lock)
        raise PaperError("Đề này đang dựng cùng bộ hình. Chờ xong rồi thử lại.")
    try:
        with _heavy("tex", 130):
            drawn, problems = render_drawings(source, drawings, wanted, files)
        saved = {}
        with transaction.atomic():
            for number, raw in drawn.items():
                try:
                    saved[named[number]] = _save_image(quiz, raw)
                except PaperError as err:
                    problems[number] = str(err)
        if not problems and len(saved) == len(wanted):
            cache.set(key, saved, 30 * 24 * 60 * 60)
        return {
            "images": saved,
            "errors": {named[i]: reason for i, reason in problems.items()},
            "cached": 0,
        }
    finally:
        cache.delete(rendering)
        cache.delete(lock)


def _drawing_files(quiz, images, wanted):
    """Pictures that the drawings themselves include, renamed to plain names."""
    files, total = {}, 0
    for index, code in wanted.items():

        def swap(match):
            nonlocal total
            path = match[2].strip()
            token = next(
                (
                    v
                    for k, v in images.items()
                    if isinstance(v, str) and (k == path or k.rsplit(".", 1)[0] == path)
                ),
                "",
            )
            found = ASSET.fullmatch(token)
            record = (
                QuizPaperAsset.objects.filter(quiz=quiz, token=found[1]).first()
                if found
                else None
            )
            ending = {"image/png": "png", "image/jpeg": "jpg"}.get(
                record.mime if record else ""
            )
            if not ending:
                return ""
            raw = bytes(record.content)
            name = f"p{found[1]}.{ending}"
            if name not in files:
                total += len(raw)
                if total > 6_000_000:
                    raise PaperError("Ảnh trong hình vẽ quá lớn để dựng.")
                files[name] = b64encode(raw).decode()
            return f"\\includegraphics{match[1] or ''}{{{name}}}"

        wanted[index] = re.sub(
            r"\\includegraphics\s*(\[[^\]]*\])?\s*\{([^{}]*)\}", swap, code
        )
    return files


JOBS = {
    "compile": lambda request, quiz, data: _compile_project(request, quiz, data),
    "ai": lambda request, quiz, data: _ai(request, quiz, data),
    "print": lambda request, quiz, data: _print_paper(request, quiz, data),
    "tikz": lambda request, quiz, data: _render_drawings(request, quiz, data),
    "regrade": lambda request, quiz, data: quiz_paper_manage.run_regrade_job(
        request, quiz, data
    ),
}


def _pack(value):
    return zlib.compress(json.dumps(value).encode(), 3)


def _unpack(raw):
    return json.loads(zlib.decompress(bytes(raw)))


def _queue(request, quiz, data):
    from judge.tasks.quiz_paper import run_quiz_job

    if len(json.dumps(data)) > 8_000_000:
        raise PaperError("Nội dung quá lớn để xử lý.")
    waiting = QuizPaperJob.objects.filter(
        owner=request.profile, state__in=("queued", "running")
    )
    if waiting.count() >= 6:
        raise PaperError("Đang có nhiều việc chờ xử lý. Chờ xong rồi thử lại.")
    job = QuizPaperJob.objects.create(
        owner=request.profile, quiz=quiz, action=data["action"], payload=_pack(data)
    )
    queue = getattr(site_settings, "QUIZ_JOB_QUEUE", None) or os.environ.get(
        "QUIZ_JOB_QUEUE"
    )
    transaction.on_commit(
        lambda: run_quiz_job.apply_async(
            (str(job.pk),), **({"queue": queue} if queue else {})
        )
    )
    return {"job": str(job.pk)}


def _job_state(request, pk):
    try:
        job = QuizPaperJob.objects.get(pk=UUID(str(pk)), owner=request.profile)
    except (ValueError, QuizPaperJob.DoesNotExist):
        return json_error("Không còn việc này. Thử lại.", 404)
    if job.state in ("queued", "running"):
        return private(JsonResponse({"job": str(job.pk), "state": job.state}))
    result = _unpack(job.result)
    job.delete()
    if job.state == "error":
        return json_error(result.get("error", "Chưa xử lý được. Thử lại."))
    return private(JsonResponse(result))


def run_job(pk):
    """Run one queued job in a worker, with the rights of the person who asked."""
    updated = QuizPaperJob.objects.filter(pk=pk, state="queued").update(state="running")
    job = (
        QuizPaperJob.objects.select_related("owner__user", "quiz").filter(pk=pk).first()
    )
    if not updated or job is None:
        return
    owner = job.owner
    request = SimpleNamespace(user=owner.user, profile=owner)
    try:
        if not job.quiz.is_editable_by(owner.user):
            raise PermissionDenied
        result, state = (
            JOBS[job.action](request, job.quiz, _unpack(job.payload)),
            "done",
        )
    except (PaperError, AttributeError) as err:
        result, state = {"error": str(err)}, "error"
    except PermissionDenied:
        result, state = {"error": "Bạn không còn quyền sửa đề này."}, "error"
    except SoftTimeLimitExceeded:
        result, state = {
            "error": "Xử lý quá lâu. Thử lại với nội dung ngắn hơn."
        }, "error"
    except Exception:
        logger.exception("Quiz job %s failed", pk)
        result, state = {"error": "Chưa xử lý được. Thử lại sau."}, "error"
    packed = _pack(result)
    try:
        if len(packed) > MAX_JOB_RESULT:
            raise ValueError("result too large")
        QuizPaperJob.objects.filter(pk=pk).update(state=state, result=packed)
    except (ValueError, DatabaseError):
        logger.exception("Quiz job %s could not store its result", pk)
        QuizPaperJob.objects.filter(pk=pk).update(
            state="error",
            result=_pack(
                {"error": "Kết quả quá lớn. Giảm dung lượng ảnh rồi thử lại."}
            ),
        )


def _editor_tool(quiz, data):
    """Actions of the editor that only read what is on screen, or None."""
    action = data.get("action")
    if action in {"to_text", "from_text"}:
        return private(JsonResponse(_text_view(data)))
    if action == "try_answer":
        question = normalize_question(data.get("question", {}))
        earned = score(question, as_answer(question, data.get("answer")))
        return private(
            JsonResponse(
                {
                    "earned": str(earned) if earned is not None else None,
                    "maximum": question["points"],
                }
            )
        )
    if action == "render":
        # Editor cards, sanitized by the same renderer as the student page.
        values = data.get("texts")
        if (
            not isinstance(values, list)
            or len(values) > 400
            or any(not isinstance(v, str) or len(v) > 30000 for v in values)
        ):
            raise PaperError("Nội dung hiển thị không hợp lệ.")
        return private(JsonResponse({"html": [_html(quiz, v) for v in values]}))
    return None


def _preview(request, quiz, title, normalized, count, total):
    # Keep preview answer-free and use the exact same renderer as the student route.
    return page(
        request,
        "preview",
        "Xem trước",
        quiz=quiz,
        preview_title=title,
        sections=display(quiz, normalized, make_layout(normalized, 42)),
        count=count,
        total=total,
    )


def _text_view(data):
    """Show draft sections as plain exam text, or read edited text back."""
    old = data.get("sections")
    if not isinstance(old, list) or len(old) > 24:
        raise PaperError("Bản nháp không đúng cấu trúc.")
    if data["action"] == "to_text":
        return {"text": write_text(old)}
    raw = data.get("text")
    if not isinstance(raw, str) or len(raw) > 1000000:
        raise PaperError("Nội dung vượt giới hạn dung lượng.")
    return read_text(raw, old)


@login_required
@require_POST
def save(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    try:
        data = payload(request)
        action = data.get("action")
        if action == "job":
            return _job_state(request, data.get("id"))
        if action == "ai_history":
            before = data.get("before")
            if before is not None and (type(before) is not int or before < 1):
                raise PaperError("Mốc nhật ký không hợp lệ.")
            return private(
                JsonResponse(
                    {"entries": quiz_ai_auto.history(quiz, limit=20, before=before)}
                )
            )
        if action == "ai_finalize":
            return private(
                JsonResponse(quiz_ai_auto.finalize(request, quiz, data.get("revision")))
            )
        if action in JOBS:
            if action == "ai" and not can_use_ai_features(request.user):
                raise PermissionDenied
            if action == "ai" and not quiz_ai.enabled():
                raise PaperError("Máy chủ chưa bật AI.")
            if getattr(site_settings, "QUIZ_JOBS_ASYNC", False) and not (
                action == "print" and data.get("want") == "tex"
            ):
                return private(JsonResponse(_queue(request, quiz, data)))
            return private(JsonResponse(JOBS[action](request, quiz, data)))
        if action == "intake":
            return private(JsonResponse(_intake(data)))
        shown = _editor_tool(quiz, data)
        if shown is not None:
            return shown
        title = text(data.get("title", ""), 255, True)
        description = text(data.get("description", ""), 6000)
        labels = quiz_labels(data.get("labels", {})) if "labels" in data else None
        raw = data.get("paper")
        if not isinstance(raw, dict) or not isinstance(raw.get("sections"), list):
            raise PaperError("Bản nháp không đúng cấu trúc.")
        if len(json.dumps(raw)) > 1400000:
            raise PaperError(
                "Nội dung đề vượt giới hạn dung lượng. Tải hình qua nút chèn ảnh."
            )
        action = data.get("action")
        if action in {"publish", "prepare", "preview"}:
            normalized, count, total = _normalize(raw)
            _check_assets(quiz, normalized)
        if action == "preview":
            return _preview(request, quiz, title, normalized, count, total)
        if action not in {"save", "publish", "prepare"}:
            raise PaperError("Thao tác không hợp lệ.")
        with transaction.atomic():
            quiz = Quiz.objects.select_for_update().get(pk=quiz.pk)
            draft = QuizPaperDraft.objects.select_for_update().get(quiz=quiz)
            if data.get("revision") != draft.revision:
                return json_error(
                    "Đề đã được lưu ở một cửa sổ khác. Tải lại trang trước khi lưu.",
                    409,
                )
            if labels is not None:
                Quiz.objects.filter(pk=quiz.pk).update(**labels)
            settings = data.get("settings", {})
            raw["info"] = {"title": title, "description": description}
            raw["review"] = {
                "answers": settings.get("answers") is True,
                "correctness": settings.get("correctness") is True,
            }
            # Whole-paper approval belongs to the saved content, never to a
            # client-supplied flag. Any later edit invalidates it.
            reviewed = draft.data.get("_ai_review")
            raw.pop("_ai_review", None)
            if reviewed and reviewed.get("fingerprint") == quiz_ai_auto.content_digest(
                raw
            ):
                raw["_ai_review"] = reviewed
            if (
                action in {"publish", "prepare"}
                and any(
                    q.get("ai_auto")
                    for source in (draft.data, raw)
                    for _, _, _, q in quiz_ai_auto.entries(source)
                )
                and "_ai_review" not in raw
            ):
                raise PaperError(
                    "Xác nhận đã xem lại toàn đề sau khi AI tự chỉnh trước khi giao bài."
                )
            if action in {"publish", "prepare"}:
                quiz.title = title
                quiz.description = description
                version = _publish(quiz, normalized, count, total, settings)
            else:
                version = None
            draft.data = raw
            draft.revision += 1
            draft.save(update_fields=["data", "revision"])
        return private(
            JsonResponse(
                {
                    "revision": draft.revision,
                    "version": version.number if version else None,
                    "version_id": version.pk if version else None,
                }
            )
        )
    except (PaperError, AttributeError) as err:
        return json_error(err)


def _read_upload(upload, save_image, main=None):
    limit = MAX_PROJECT if upload.name.lower().endswith(".zip") else MAX_FILE
    if upload.size > limit:
        raise PaperError(f"Tệp phải nhỏ hơn {limit // 1024 // 1024} MB.")
    return read_source(upload.name, upload.read(), save_image, main)


def _read_paper(quiz, upload, markdown_source, key_upload, main=None):
    if upload and upload.name.lower().endswith(".pdf"):
        raise PaperError("PDF cần mở trong màn rà soát nguồn trước khi tạo câu.")
    if upload and markdown_source.strip():
        raise PaperError("Chọn một nguồn nội dung: tệp đề hoặc phần đã dán.")

    def save_image(raw):
        if quiz is None:
            raise PaperError(
                "Để giữ ảnh nhúng, nhập tệp qua Kho đề rồi lưu câu hoặc cụm vào Ngân hàng từ trình soạn."
            )
        return _save_image(quiz, raw)

    source, warnings = (
        _read_upload(upload, save_image, main) if upload else (markdown_source, [])
    )
    if len(source) > MAX_FILE:
        raise PaperError("Nội dung vượt giới hạn nhập.")
    data = source if isinstance(source, dict) else parse_markdown(source)
    warnings = warnings + data.pop("_warnings", [])
    if sum(1 for _ in questions(data)) > MAX_QUESTIONS:
        raise PaperError(f"Mỗi tệp nhập tối đa {MAX_QUESTIONS} câu.")
    if key_upload:
        key, key_warnings = _read_upload(key_upload, save_image)
        warnings += key_warnings
        if not isinstance(key, str):
            raise PaperError("Tệp đáp án rời dùng Word, Markdown hoặc văn bản.")
        apply_key(data, key)
    return data, warnings


def _intake_text(quiz, upload, pasted, key_upload):
    """Exam text to check by hand, with its pictures already stored."""
    if upload and pasted.strip():
        raise PaperError("Chọn một nguồn nội dung: tệp đề hoặc phần đã dán.")

    def save_image(raw):
        return _save_image(quiz, raw)

    source, key, warnings = pasted, "", []
    pdf_pages = []
    if upload and upload.name.lower().endswith(".tex"):
        if upload.size > MAX_FILE:
            raise PaperError("Tệp phải nhỏ hơn 10 MB.")
        try:
            source = upload.read().decode("utf-8-sig")
        except UnicodeDecodeError as err:
            raise PaperError("Tệp văn bản cần dùng mã hóa UTF-8.") from err
    elif upload:
        source, warnings = _read_upload(upload, save_image)
        if isinstance(source, dict) and source.get("_pdf"):
            pdf_pages, source = source["pdf_pages"], source["text"]
        if not isinstance(source, str):
            raise PaperError(
                "Project LaTeX được nhập thẳng. Sửa nguồn trong chế độ LaTeX."
            )
    if key_upload:
        key, more = _read_upload(key_upload, save_image)
        warnings = warnings + more
        if not isinstance(key, str):
            raise PaperError("Tệp đáp án rời dùng Word, Markdown hoặc văn bản.")
    source, key = quiz_intake.clean_source(source), quiz_intake.clean_source(key)
    if not source.strip():
        raise PaperError("Tệp không có nội dung văn bản để đọc.")
    if len(source) > quiz_intake.MAX_TEXT or len(key) > quiz_intake.MAX_KEY:
        raise PaperError("Nội dung vượt giới hạn nhập.")
    return {
        "text": source,
        "key": key,
        "warnings": warnings,
        **({"pdf_pages": pdf_pages} if pdf_pages else {}),
    }


def _question_warnings(data):
    issues = []
    for qid, _, question in questions(data):
        try:
            normalize_question(question)
        except PaperError as err:
            issues.append(f"Câu {qid}: {err}")
    if issues:
        return [f"{len(issues)} câu cần rà lại. " + " ".join(issues[:3])]
    return []


def _editor_upload(quiz, files):
    """Keep one picture or recording sent by the editor, or return None."""
    audio, image = files.get("audio"), files.get("image")
    if audio:
        if audio.size > MAX_AUDIO:
            raise PaperError(
                "Tệp âm thanh phải nhỏ hơn 7 MB. Nén MP3 64 kbps rồi tải lại."
            )
        return {"audio": _save_audio(quiz, audio.read())}
    if image:
        if image.size > MAX_IMAGE:
            raise PaperError("Mỗi ảnh phải nhỏ hơn 4 MB.")
        return {"image": f"![Hình minh họa]({_save_image(quiz, image.read())})"}
    return None


@login_required
@require_POST
def ingest(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    try:
        with transaction.atomic():

            def save_image(raw):
                return _save_image(quiz, raw)

            media = _editor_upload(quiz, request.FILES)
            if media:
                return private(JsonResponse(media))
            if request.POST.get("latex_source"):
                source = json.loads(request.POST["latex_source"])
                files, main, images = _project_source({"_source": source})
                project = LatexProject(files, main, images)
                parsed = project.parse()
                if source.get("engine") in {"pdflatex", "xelatex"}:
                    parsed["_source"]["engine"] = source["engine"]
                _check_assets(quiz, parsed)
                return private(
                    JsonResponse(
                        {
                            "paper": parsed,
                            "warnings": project.warnings + _question_warnings(parsed),
                        }
                    )
                )
            upload, key_upload = request.FILES.get("source"), request.FILES.get("key")
            if upload and request.POST.get("markdown", "").strip():
                raise PaperError("Chỉ chọn tệp hoặc dán nội dung cho mỗi lần đọc đề.")
            if request.POST.get("intake") == "1":
                return private(
                    JsonResponse(
                        _intake_text(
                            quiz, upload, request.POST.get("markdown", ""), key_upload
                        )
                    )
                )
            if request.POST.get("key_only") == "1":
                raw = json.loads(request.POST.get("paper", "{}"))
                # Validate the structural schema before indexing IDs in the key file.
                if not key_upload:
                    raise PaperError("Chưa chọn tệp đáp án.")
                key, warnings = _read_upload(key_upload, save_image)
                covered = apply_key(raw, key)
                kept = [
                    str(at)
                    for at, (_, part, q) in enumerate(questions(raw), 1)
                    if q["kind"] != "ES" and (part, q["id"]) not in covered
                ]
                if kept:
                    warnings.append(
                        f"Tệp đáp án không có {len(kept)} câu, các câu này giữ đáp án "
                        "đang có: câu "
                        + ", ".join(kept[:20])
                        + ("…." if len(kept) > 20 else ".")
                    )
                return private(JsonResponse({"paper": raw, "warnings": warnings}))
            data, warnings = _read_paper(
                quiz,
                upload,
                request.POST.get("markdown", ""),
                key_upload,
                main=request.POST.get("main_file"),
            )
            data.pop("_meta", None)
            return private(
                JsonResponse(
                    {"paper": data, "warnings": warnings + _question_warnings(data)}
                )
            )
    except (PaperError, ValueError, KeyError, TypeError, AttributeError) as err:
        return json_error(err)


def _bank(request):
    return QuizPaperBankItem.objects.filter(owner=request.profile)


def _may_fill_bank(request):
    return request.user.has_perm("judge.add_quiz") or request.user.has_perm(
        "judge.add_quizquestion"
    )


def _bank_paper(group):
    return {"sections": [{"id": "bank", "title": "Ngân hàng", "groups": [group]}]}


def _store_bank_item(item, paper, title, labels):
    """Put one checked question or cluster into its item. Pictures are the caller's."""
    group = paper["sections"][0]["groups"][0]
    item.title = text(title, 255, True)
    for name, value in labels.items():
        setattr(item, name, value)
    item.kind = (
        group["questions"][0]["kind"]
        if len(group["questions"]) == 1 and not group["prompt"]
        else ""
    )
    item.data = paper
    item.save()


def _apply_review_key(paper, upload):
    if not upload:
        raise PaperError("Chọn tệp đáp án.")

    def reject_image(raw):
        raise PaperError("Tệp đáp án cần dùng bảng chữ hoặc văn bản.")

    key, _ = _read_upload(upload, reject_image)
    if not isinstance(key, str):
        raise PaperError("Tệp đáp án rời dùng Word, Markdown hoặc văn bản.")
    apply_key(paper, key)


def _update_review_question(request, paper):
    update_import_question(
        paper,
        request.POST.get("reference", ""),
        request.POST.get("points", ""),
        request.POST.get("answer", ""),
        request.POST.get("kind", ""),
        body=request.POST.get("body"),
        explanation=request.POST.get("explanation"),
        reviewed=request.POST.get("reviewed") == "1",
        option_texts=(
            request.POST.getlist("option_text")
            if "option_text" in request.POST
            else None
        ),
        target_texts=(
            request.POST.getlist("target_text")
            if "target_text" in request.POST
            else None
        ),
    )


def _bank_import_rows(paper, labels):
    rows = review_rows(paper, labels)
    for row in rows:
        if row["error"]:
            continue
        try:
            if _asset_ids(row["data"]):
                raise PaperError(
                    "Nhập câu có ảnh vào Kho đề rồi lưu mục từ trình soạn."
                )
        except PaperError as err:
            row["error"] = str(err)
            row["points"] = None
    return rows


@login_required
@require_http_methods(["GET", "POST"])
def bank_import(request):
    if getattr(request, "in_contest", False) or not _may_fill_bank(request):
        raise PermissionDenied
    key = "quiz_bank_import_preview"
    staged = request.session.get(key)
    if staged and (
        "paper" not in staged
        or staged["owner"] != request.profile.pk
        or (timezone.now().timestamp() - staged["created"]) > 1800
    ):
        request.session.pop(key, None)
        staged = None
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action in {"apply", "update", "keys"}:
                if not staged or request.POST.get("batch") != staged["id"]:
                    raise PaperError(
                        "Bản xem trước đã hết hạn hoặc đã được lưu. Hãy xem lại Ngân hàng hoặc chọn lại tệp."
                    )
                if request.POST.get("revision", str(staged["revision"])) != str(
                    staged["revision"]
                ):
                    raise PaperError(
                        "Bảng rà vừa thay đổi. Hãy kiểm tra lại nội dung đang hiển thị."
                    )
            if action in {"update", "keys"}:
                if action == "keys":
                    paper = deepcopy(staged["paper"])
                    _apply_review_key(paper, request.FILES.get("key"))
                    staged["paper"] = paper
                else:
                    _update_review_question(request, staged["paper"])
                staged["revision"] += 1
                if request.POST.get("has_selection") == "1":
                    staged["selected"] = request.POST.getlist("selected")
                request.session[key] = staged
                messages.success(request, "Đã cập nhật nội dung trong bảng rà.")
                return redirect("paper_bank_import")
            if action == "apply":
                chosen = set(request.POST.getlist("selected"))
                items = []
                for index, row in enumerate(
                    _bank_import_rows(staged["paper"], staged["labels"])
                ):
                    if str(index) in chosen and not row["error"]:
                        items.append(
                            QuizPaperBankItem(
                                owner=request.profile,
                                import_key=uuid5(UUID(staged["id"]), str(index)),
                                title=row["title"],
                                kind=row["kind"],
                                data=row["data"],
                                **row["labels"],
                            )
                        )
                if not items:
                    raise PaperError("Chọn ít nhất một câu hoặc cụm hợp lệ.")
                with transaction.atomic():
                    Profile.objects.select_for_update().get(pk=request.profile.pk)
                    keys = set(
                        _bank(request)
                        .filter(import_key__in=[item.import_key for item in items])
                        .values_list("import_key", flat=True)
                    )
                    QuizPaperBankItem.objects.bulk_create(
                        [item for item in items if item.import_key not in keys]
                    )
                request.session.pop(key, None)
                messages.success(
                    request, f"Đã lưu {len(items)} mục đã chọn vào Ngân hàng."
                )
                return redirect(reverse("question_bank_list") + "?kind=groups")
            request.session.pop(key, None)
            staged = None
            upload = request.FILES.get("source")
            markdown_source = request.POST.get("markdown", "")
            if not upload and not markdown_source.strip():
                raise PaperError("Chọn tệp hoặc dán nội dung câu hỏi.")
            paper, warnings = _read_paper(
                None,
                upload,
                markdown_source,
                request.FILES.get("key"),
                main=request.POST.get("main_file"),
            )
            if len(json.dumps(paper, ensure_ascii=False).encode()) > 750000:
                raise PaperError(
                    "Bản nhập quá dài để rà soát cùng lúc. Chia thành các tệp nhỏ hơn."
                )
            staged = {
                "id": uuid4().hex,
                "owner": request.profile.pk,
                "created": timezone.now().timestamp(),
                "paper": paper,
                "labels": quiz_labels(request.POST),
                "revision": 0,
                "warnings": warnings,
            }
            request.session[key] = staged
        except PaperError as err:
            messages.error(request, str(err))
    rows = _bank_import_rows(staged["paper"], staged["labels"]) if staged else []
    return page(
        request,
        "batch-import",
        "Nhập vào Ngân hàng",
        staged=staged,
        kinds=kind_labels(),
        mode="bank",
        show_upload=not staged,
        sample_text=_sample_text(request),
        rows=rows,
        totals=review_totals(rows),
        revision=staged["revision"] if staged else None,
    )


def _bank_editor(request, desk):
    """The editor of papers, opened on one question or cluster of the bank."""
    item = desk.item
    return page(
        request,
        "edit",
        "Sửa câu hỏi" if item else "Viết câu hỏi",
        desk=desk,
        item=item,
        draft={"data": item.data if item else {"sections": []}},
        revision=item.updated_at.isoformat() if item else "",
        labels={
            name: getattr(item, name) if item else ""
            for name in ("subject", "topic", "tags")
        },
        may_add=_may_fill_bank(request),
        kinds=kind_labels(),
    )


@login_required
@require_GET
def write_question(request):
    return _bank_editor(request, BankDesk(request, 0))


@login_required
@require_http_methods(["GET", "POST"])
def saved_group(request, pk):
    desk = BankDesk(request, pk)
    if request.method == "GET":
        return _bank_editor(request, desk)
    if request.POST.get("action") != "delete":
        return json_error("Thao tác ngân hàng không hợp lệ.")
    with transaction.atomic():
        item = get_object_or_404(_bank(request).select_for_update(), pk=pk)
        if request.POST.get("revision") != item.updated_at.isoformat():
            messages.error(
                request, "Câu này vừa được sửa ở nơi khác. Kiểm tra lại rồi xóa."
            )
            return redirect("paper_saved_group", pk)
        # Pictures made for this item alone go with it; those of a paper stay.
        held = list(item.assets.filter(quiz__isnull=True).values_list("pk", flat=True))
        item.delete()
        QuizPaperAsset.objects.filter(
            pk__in=held, quiz__isnull=True, quizpaperbankitem__isnull=True
        ).delete()
    messages.success(
        request, "Đã xóa khỏi Ngân hàng. Các đề đã lấy câu này vẫn giữ nội dung riêng."
    )
    return redirect("question_bank_list")


@login_required
@require_POST
def bank_save(request, pk):
    """What the editor asks for while it writes a bank item."""
    desk = BankDesk(request, pk)
    try:
        data = payload(request)
        shown = _editor_tool(desk, data)
        if shown is not None:
            return shown
        action, raw = data.get("action"), data.get("paper")
        if action not in {"preview", "store"}:
            raise PaperError("Thao tác ngân hàng không hợp lệ.")
        sections = raw.get("sections") if isinstance(raw, dict) else None
        groups = [
            group
            for section in (sections if isinstance(sections, list) else [])
            for group in section["groups"]
        ]
        if len(groups) != 1 or not groups[0].get("questions"):
            raise PaperError("Mỗi mục ngân hàng là một câu hoặc một cụm câu.")
        if len(json.dumps(groups)) > 1400000:
            raise PaperError(
                "Nội dung vượt giới hạn dung lượng. Tải hình qua nút chèn ảnh."
            )
        paper, count, total = _normalize(_bank_paper(groups[0]))
        used = _asset_ids(paper)
        if desk.assets().filter(token__in=used).count() != len(used):
            raise PaperError(
                "Có ảnh hoặc bài nghe không thuộc câu này. Hãy tải lên lại."
            )
        if action == "preview":
            paper["sections"][0]["title"] = "Câu hỏi"
            return _preview(request, desk, "Xem như học sinh", paper, count, total)
        with transaction.atomic():
            if pk:
                item = get_object_or_404(_bank(request).select_for_update(), pk=pk)
                if data.get("revision") != item.updated_at.isoformat():
                    return json_error(
                        "Câu này vừa được sửa ở nơi khác. Tải lại trang trước khi lưu.",
                        409,
                    )
            else:
                item = QuizPaperBankItem(owner=request.profile)
            # Read before saving: these are the pictures the item may keep.
            chosen = list(desk.assets().filter(token__in=used))
            _store_bank_item(
                item, paper, data.get("title", ""), quiz_labels(data.get("labels", {}))
            )
            item.assets.set(chosen)
            item.refresh_from_db(fields=["updated_at"])
        return private(
            JsonResponse({"id": item.pk, "revision": item.updated_at.isoformat()})
        )
    except (PaperError, AttributeError, KeyError, TypeError) as err:
        return json_error(
            err
            if isinstance(err, PaperError)
            else "Một phần hoặc câu hỏi có cấu trúc không hợp lệ."
        )


@login_required
@require_POST
def bank_upload(request, pk):
    desk = BankDesk(request, pk)
    try:
        media = _editor_upload(None, request.FILES)
        if not media:
            raise PaperError("Chọn một ảnh hoặc tệp âm thanh.")
    except PaperError as err:
        return json_error(err)
    desk.keep("asset:" + ASSET.search(next(iter(media.values())))[1])
    return private(JsonResponse(media))


@login_required
@require_GET
def bank_asset(request, pk, token):
    desk = BankDesk(request, pk)
    return _send_asset(request, get_object_or_404(desk.assets(), token=token))


@login_required
@require_GET
def label_suggestions(request):
    if getattr(request, "in_contest", False):
        raise PermissionDenied
    found = {name: {} for name in ("subject", "topic", "tags")}
    sources = (
        editable_quizzes(request.user),
        _bank(request),
        reusable_questions(request.user),
    )
    for source in sources:
        for subject, topic, tags in source.values_list(
            "subject", "topic", "tags"
        ).distinct()[:300]:
            for name, values in (
                ("subject", [subject]),
                ("topic", [topic]),
                ("tags", tags.split(",")),
            ):
                for value in values:
                    value = " ".join(value.split())
                    if value:
                        found[name].setdefault(value.casefold(), value)
    return private(
        JsonResponse(
            {
                name: sorted(values.values(), key=str.casefold)[:100]
                for name, values in found.items()
            }
        )
    )


def _ordinary_bank(request):
    return reusable_questions(request.user)


def _ordinary_group(question):
    kind = question.question_type
    old = question.correct_answers or {}
    q = dict(
        id=f"q{question.id}",
        kind=kind,
        points="1",
        body=question.content,
        explanation=question.explanation,
        subject=question.subject,
        topic=question.topic,
        tags=question.tags,
    )
    if kind in {"MC", "MA", "TF"}:
        q["options"] = question.choices or []
        key = old.get("answers", [])
        q["key"] = key if isinstance(key, list) else [key]
        if kind == "MA" and question.grading_strategy in MULTIPLE_RULES:
            q["rule"] = question.grading_strategy
    elif kind == "FB":
        q["key"] = [blank["answers"] for blank in get_fill_blanks(old)]
        # Weights and ladders have no counterpart here: each blank counts alike.
        q["partial"] = question.grading_strategy != "all_or_nothing"
        q["case_sensitive"] = old.get("case_sensitive", False)
    elif kind == "SA":
        if old.get("type", "exact") != "exact":
            raise PaperError(
                "Câu dùng biểu thức chính quy cũ cần nhập lại đáp án trước khi dùng."
            )
        q["key"] = [old.get("answers", [])]
        q["case_sensitive"] = old.get("case_sensitive", False)
    return {"id": f"bank{question.id}", "title": "", "prompt": "", "questions": [q]}


def _own_papers(request):
    return editable_quizzes(request.user).filter(is_sectioned=True)


def _draft_groups(data):
    """Yield every readable group of a draft with its position."""
    sections = data.get("sections") if isinstance(data, dict) else None
    for si, section in enumerate(sections if isinstance(sections, list) else []):
        groups = section.get("groups") if isinstance(section, dict) else None
        for gi, group in enumerate(groups if isinstance(groups, list) else []):
            found = group.get("questions") if isinstance(group, dict) else None
            if not found or not isinstance(found, list):
                continue
            if all(isinstance(q, dict) for q in found):
                yield si, gi, section, group


def _group_text(group):
    return " ".join(
        str(part or "")
        for part in [group.get("title"), group.get("prompt")]
        + [
            part
            for q in group["questions"]
            for part in (
                [q.get("body"), q.get("topic"), q.get("tags")]
                + [o.get("text") for o in q.get("options") or [] if isinstance(o, dict)]
            )
        ]
    )


def _paper_source(request, quiz):
    """List papers to take from, or the questions of one paper."""
    search = request.GET.get("q", "").strip()[:100]
    needle = search.casefold()
    chosen = request.GET.get("paper", "").strip()
    if chosen:
        source = get_object_or_404(_own_papers(request), code=chosen)
        draft = get_object_or_404(QuizPaperDraft, quiz=source)
        rows = []
        number = 0
        for si, gi, section, group in _draft_groups(draft.data):
            first = number + 1
            number += len(group["questions"])
            if needle and needle not in _group_text(group).casefold():
                continue
            body = str(group["questions"][0].get("body") or "")
            cluster = bool(group.get("prompt") or len(group["questions"]) > 1)
            rows.append(
                {
                    "at": [si, gi],
                    "label": (
                        f"Câu {first}–{number}" if number > first else f"Câu {first}"
                    ),
                    "kind": (
                        f"Cụm {len(group['questions'])} câu"
                        if cluster
                        else KINDS.get(group["questions"][0].get("kind"), "")
                    ),
                    "part": str(section.get("title") or ""),
                    "hint": str((group.get("prompt") if cluster else body) or body)[
                        :220
                    ],
                }
            )
        return {"title": source.title, "groups": rows[:400]}
    papers = _own_papers(request).exclude(pk=quiz.pk).order_by("-id")
    if not search:
        found = list(papers[:30])
    else:
        found = list(
            papers.filter(
                Q(title__icontains=search)
                | Q(subject__icontains=search)
                | Q(topic__icontains=search)
                | Q(tags__icontains=search)
            )[:30]
        )
        known = {p.pk for p in found}
        # Recent drafts are also searched by the text of their questions.
        recent = QuizPaperDraft.objects.filter(
            quiz_id__in=list(papers.values_list("pk", flat=True)[:60])
        ).select_related("quiz")
        for draft in recent:
            if draft.quiz_id not in known and any(
                needle in _group_text(group).casefold()
                for *_, group in _draft_groups(draft.data)
            ):
                found.append(draft.quiz)
    return {
        "papers": [
            {
                "code": p.code,
                "title": p.title,
                "subject": " · ".join(v for v in (p.subject, p.topic) if v),
            }
            for p in found
        ]
    }


def _take_group(request, quiz, data):
    """Copy one question or cluster, with its pictures, from another draft."""
    source = get_object_or_404(_own_papers(request), code=str(data.get("paper", "")))
    draft = get_object_or_404(QuizPaperDraft, quiz=source)
    at = data.get("at")
    group = next(
        (g for si, gi, _, g in _draft_groups(draft.data) if [si, gi] == at), None
    )
    if group is None:
        raise PaperError("Đề nguồn vừa thay đổi. Mở lại danh sách câu.")
    group = json.loads(json.dumps(group, ensure_ascii=False))
    for q in group["questions"]:
        q.pop("source", None)
    tokens = set(ASSET.findall(json.dumps(group, ensure_ascii=False)))
    return _copy_assets(quiz, group, source.paper_assets.filter(token__in=tokens))


@login_required
@require_http_methods(["GET", "POST"])
def bank(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    if request.method == "GET":
        if request.GET.get("from") == "papers":
            return private(JsonResponse(_paper_source(request, quiz)))
        search = request.GET.get("q", "").strip()[:100]
        subject = request.GET.get("subject", "").strip()[:100]
        items = _bank(request)
        if subject:
            items = items.filter(subject__icontains=subject)
        if search:
            items = items.filter(
                Q(title__icontains=search)
                | Q(topic__icontains=search)
                | Q(subject__icontains=search)
                | Q(tags__icontains=search)
            )
        ordinary = (
            _ordinary_bank(request)
            .filter(
                Q(title__icontains=search)
                | Q(subject__icontains=search)
                | Q(topic__icontains=search)
                | Q(tags__icontains=search)
            )
            .order_by("-id")
            if search
            else QuizQuestion.objects.none()
        )
        found = [
            {
                "id": i.pk,
                "title": i.title,
                "subject": i.subject,
                "topic": i.topic,
                "tags": i.tags,
                "kind": KINDS.get(i.kind, "Cụm ngữ liệu"),
                "source": "paper",
            }
            for i in items[:101]
        ]
        more = len(found) > 100
        found = found[:100]
        found.extend(
            {
                "id": i.pk,
                "title": i.title,
                "subject": i.subject,
                "kind": KINDS.get(i.question_type, ""),
                "topic": i.topic,
                "tags": i.tags,
                "source": "quiz",
            }
            for i in ordinary[:20]
        )
        return private(JsonResponse({"items": found, "more": more}))
    try:
        data = payload(request)
        action = data.get("action")
        with transaction.atomic():
            if action in {"store", "update"}:
                paper, _, _ = _normalize(_bank_paper(data.get("group")))
                _check_assets(quiz, paper)
                if action == "update":
                    item = get_object_or_404(_bank(request), pk=data.get("id"))
                else:
                    item = QuizPaperBankItem(owner=request.profile)
                _store_bank_item(
                    item,
                    paper,
                    data.get("title", ""),
                    {k: v for k, v in quiz_labels(data).items() if k in data},
                )
                item.assets.set(quiz.paper_assets.filter(token__in=_asset_ids(paper)))
                return private(JsonResponse({"id": item.pk}))
            if action == "load":
                if data.get("source") == "draft":
                    return private(
                        JsonResponse({"group": _take_group(request, quiz, data)})
                    )
                if data.get("source") == "quiz":
                    group = _ordinary_group(
                        get_object_or_404(_ordinary_bank(request), pk=data.get("id"))
                    )
                else:
                    item = get_object_or_404(_bank(request), pk=data.get("id"))
                    group = _copy_assets(quiz, item.data, item.assets.all())[
                        "sections"
                    ][0]["groups"][0]
                return private(JsonResponse({"group": group}))
        raise PaperError("Thao tác ngân hàng không hợp lệ.")
    except (PaperError, ValueError) as err:
        return json_error(err)


@login_required
@require_POST
def delivery_state(request, code, delivery_id):
    """Stop or reopen one place; stopping closes the attempts in progress."""
    quiz = get_paper(code)
    editor(request, quiz)
    opening = request.POST.get("state") == "open"
    with transaction.atomic():
        Quiz.objects.select_for_update().get(pk=quiz.pk)
        delivery = get_object_or_404(
            QuizPaperDelivery.objects.select_related("lesson__lesson__course"),
            pk=delivery_id,
            version__quiz=quiz,
            contest__isnull=True,
        )
        if delivery.lesson_id:
            slot = delivery.lesson
            if not Course.is_editable_by(slot.lesson.course, request.profile):
                raise PermissionDenied
            slot.is_visible = opening
            slot.save()
        else:
            Quiz.objects.filter(pk=quiz.pk).update(is_public=opening)
        closed = 0
        if not opening:
            now = timezone.now()
            for session in (
                QuizPaperSession.objects.select_for_update()
                .filter(delivery=delivery, finished_at__isnull=True)
                .order_by("pk")
            ):
                finalize_locked(session, now)
                closed += 1
    messages.success(
        request,
        (
            "Đã mở lại."
            if opening
            else "Đã ngừng giao."
            + (f" Đã chốt {closed} bài đang làm." if closed else "")
        ),
    )
    return redirect(reverse("paper_edit", args=[code]) + "#paper-assignments")


def _library_action(request, action):
    """Archive, restore or delete one paper from the library."""
    quiz = get_paper(request.POST.get("code", ""))
    editor(request, quiz)
    with transaction.atomic():
        quiz = Quiz.objects.select_for_update().get(pk=quiz.pk)
        if action in {"archive", "restore"}:
            QuizPaperDraft.objects.filter(quiz=quiz).update(
                archived=action == "archive"
            )
            messages.success(
                request,
                f"Đã {'lưu trữ' if action == 'archive' else 'khôi phục'} “{quiz.title}”.",
            )
            return
        if (
            QuizAttempt.objects.filter(quiz=quiz).exists()
            or quiz.contest_quizzes.exists()
            or quiz.course_lessons.exists()
        ):
            raise PaperError(
                "Đề đã giao hoặc đã có lượt làm nên không xóa được. Dùng Lưu trữ."
            )
        title = quiz.title
        quiz.paper_assets.filter(quizpaperbankitem__isnull=True).delete()
        quiz.delete()
    messages.success(request, f"Đã xóa đề “{title}”.")


def assignment_version(request, quiz):
    version_id = request.POST.get("version_id")
    versions = quiz.paper_versions.defer("data")
    if version_id:
        if not version_id.isascii() or not version_id.isdecimal():
            raise Http404
        return get_object_or_404(versions, pk=version_id)
    return versions.first()


@login_required
@require_POST
def attach(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    contest = get_object_or_404(Contest, pk=request.POST.get("contest"))
    if not contest.is_editable_by(request.user):
        raise PermissionDenied
    try:
        weight = int(request.POST.get("points", "10"))
        if not 1 <= weight <= 1000:
            raise ValueError
    except ValueError:
        messages.error(request, "Điểm trong kỳ thi phải là số nguyên từ 1 đến 1000.")
        return redirect("paper_edit", code)
    with transaction.atomic():
        Quiz.objects.select_for_update().get(pk=quiz.pk)
        contest = Contest.objects.select_for_update().get(pk=contest.pk)
        if contest.start_time <= timezone.now():
            messages.error(request, "Chọn kỳ thi chưa bắt đầu.")
            return redirect("paper_edit", code)
        version = assignment_version(request, quiz)
        if not version:
            messages.error(
                request, "Đề chưa sẵn sàng. Mở đề, bấm Giao bài rồi chọn kỳ thi."
            )
            return redirect("paper_edit", code)
        rows = contest.contest_problems
        try:
            # A refused rule takes the new place in the contest back with it.
            with transaction.atomic():
                slot = rows.filter(quiz=quiz).first()
                if slot is None:
                    last = rows.order_by("-order").values_list("order", flat=True)
                    slot = ContestProblem.objects.create(
                        contest=contest,
                        quiz=quiz,
                        points=weight,
                        max_submissions=1,
                        order=(last.first() or 0) + 1,
                        is_result_hidden=True,
                    )
                configure_delivery(
                    quiz,
                    version,
                    "contest",
                    slot,
                    settings={"points": weight},
                    rules=read_rules(request.POST, timed=False),
                )
        except PaperError as error:
            messages.error(request, str(error))
        else:
            messages.success(
                request,
                "Đã giao đề vào kỳ thi. Xem và công bố điểm ở trang Theo dõi.",
            )
            if strict_without_files(contest):
                messages.warning(request, STRICT_FILES_NOTICE)
    return redirect("paper_edit", code)


def _lessons_to_assign(request):
    ids = set(request.POST.getlist("lesson")) - {""}
    if not ids:
        raise PaperError("Chọn ít nhất một bài học.")
    if len(ids) > 50:
        raise PaperError("Mỗi lần giao tối đa 50 bài học.")
    if any(not re.fullmatch(r"[0-9]{1,18}", value) for value in ids):
        raise Http404
    # A fixed order keeps two teachers from locking each other out.
    lessons = list(
        CourseLesson.objects.select_related("course")
        .select_for_update()
        .filter(pk__in=ids, is_visible=True)
        .order_by("pk")
    )
    if len(lessons) != len(ids):
        raise Http404
    if any(not Course.is_editable_by(item.course, request.profile) for item in lessons):
        raise PermissionDenied
    return lessons


@login_required
@require_POST
def assign(request, code):
    quiz = get_paper(code)
    editor(request, quiz)
    where = ""
    try:
        time_limit = int(request.POST.get("time_limit", 0))
        if not 0 <= time_limit <= 1440:
            raise ValueError
        with transaction.atomic():
            Quiz.objects.select_for_update().get(pk=quiz.pk)
            version = assignment_version(request, quiz)
            if version is None:
                raise PaperError("Đề chưa sẵn sàng. Mở đề rồi bấm Giao bài.")
            target = request.POST.get("target")
            rules = read_rules(request.POST)
            if target == "practice":
                configure_delivery(
                    quiz, version, "practice", quiz, time_limit, rules=rules
                )
                Quiz.objects.filter(pk=quiz.pk).update(is_public=True)
            elif target == "lesson":
                lessons = _lessons_to_assign(request)
                maximum = int(request.POST.get("max_attempts", 1))
                weight = int(request.POST.get("points", 10))
                if not 0 <= maximum <= 100 or not 0 <= weight <= 1000:
                    raise ValueError
                settings = {
                    "max_attempts": maximum,
                    "points": weight,
                    "is_result_hidden": request.POST.get("hide_results") == "1",
                }
                done, refused = [], []
                for lesson in lessons:
                    try:
                        # One lesson in use must not hold back the others.
                        with transaction.atomic():
                            last = lesson.lesson_quizzes.aggregate(last=Max("order"))
                            slot, _ = CourseLessonQuiz.objects.get_or_create(
                                lesson=lesson,
                                quiz=quiz,
                                defaults={
                                    **settings,
                                    "order": (last["last"] or 0) + 1,
                                },
                            )
                            configure_delivery(
                                quiz,
                                version,
                                "lesson",
                                slot,
                                time_limit,
                                settings,
                                rules,
                            )
                        done.append(lesson)
                    except PaperError as error:
                        refused.append(f"{lesson.title}: {error}")
                if refused and not done:
                    raise PaperError(" ".join(refused))
                for text_refused in refused:
                    messages.error(request, "Chưa giao " + text_refused)
                plans = dict(request.session.get("paper_lessons") or {})
                if plans.get(str(quiz.pk)) in {lesson.pk for lesson in done}:
                    del plans[str(quiz.pk)]
                    request.session["paper_lessons"] = plans
                where = f" cho {len(done)} bài học" if len(lessons) > 1 else ""
            else:
                raise PaperError("Chọn nơi giao bài.")
        edition = f", bản {version.number}" if version.number > 1 else ""
        messages.success(request, f"Đã giao đề{where}{edition}.")
    except (ValueError, PaperError) as err:
        messages.error(
            request,
            (
                str(err)
                if isinstance(err, PaperError)
                else "Thời lượng, số lượt hoặc điểm không hợp lệ."
            ),
        )
    return redirect("paper_edit", code)


def _participation(request, quiz):
    participation = getattr(request, "participation", None)
    if (
        not getattr(request, "in_contest", False)
        or participation is None
        or participation.spectate
    ):
        return None
    if not ContestProblem.objects.filter(
        contest_id=participation.contest_id, quiz=quiz
    ).exists():
        return None
    return participation


def _may_use_delivery(request, delivery):
    if getattr(request, "in_contest", False):
        return False
    if delivery.lesson_id:
        slot = delivery.lesson
        return (
            slot.is_visible
            and slot.lesson.is_visible
            and Course.is_accessible_by(slot.lesson.course, request.profile)
        )
    return bool(delivery.practice_id and delivery.practice.is_public)


def _entry(request, quiz, delivery_id):
    deliveries = QuizPaperDelivery.objects.filter(version__quiz=quiz).select_related(
        "version",
        "lesson__lesson__course",
        "contest__contest",
        "practice",
    )
    participation = _participation(request, quiz)
    if delivery_id is not None:
        delivery = get_object_or_404(deliveries, pk=delivery_id)
        if delivery.contest_id:
            if (
                not participation
                or delivery.contest.contest_id != participation.contest_id
            ):
                raise Http404
        elif not _may_use_delivery(request, delivery):
            raise Http404
        if delivery.lesson_id:
            lesson = delivery.lesson.lesson
            if not Course.is_editable_by(
                lesson.course, request.profile
            ) and get_lesson_lock_status(request.profile, lesson.course).get(lesson.pk):
                raise Http404
        return participation, delivery
    if participation:
        return (
            participation,
            deliveries.filter(contest__contest_id=participation.contest_id).first(),
        )
    delivery = deliveries.filter(practice_id=quiz.pk).first()
    return None, delivery if delivery and _may_use_delivery(request, delivery) else None


def _delivery_source(session):
    attempt = session.attempt
    if attempt.contest_participation_id:
        contest = attempt.contest_participation.contest
        return contest.name, reverse("contest_view", args=[contest.key])
    if attempt.lesson_quiz_id:
        lesson = attempt.lesson_quiz.lesson
        return lesson.title, reverse(
            "course_lesson_detail", args=[lesson.course.slug, lesson.pk]
        )
    return "Luyện tập", reverse("quiz_list")


def _session(request, quiz, pk, lock=False):
    # The locking query targets only the answer row to avoid contention on the shared version.
    query = QuizPaperSession.objects.all()
    if lock:
        query = query.select_related("attempt").select_for_update()
    else:
        query = query.select_related(
            "version",
            "attempt__contest_participation__contest",
            "attempt__lesson_quiz__lesson__course",
            "delivery__lesson__lesson__course",
            "delivery__practice",
        )
    return get_object_or_404(
        query, pk=pk, attempt__quiz=quiz, attempt__user=request.profile
    )


@login_required
@require_GET
def intro(request, code, delivery_id=None):
    quiz = get_paper(code)
    can_edit = quiz.is_editable_by(request.user)
    participation, delivery = _entry(request, quiz, delivery_id)
    if not can_edit and not participation and not delivery:
        raise Http404
    if delivery and delivery.lesson_id:
        # Outside /course/, so CourseMiddleware does not see that a lesson was
        # opened. _entry() has refused hidden and locked ones.
        lesson = delivery.lesson.lesson
        CourseVisit.record(request.profile.pk, lesson.course_id, lesson.pk)
    if participation or delivery:
        previous = (
            QuizPaperSession.objects.filter(
                attempt__quiz=quiz,
                attempt__user=request.profile,
                attempt__contest_participation=participation,
                attempt__lesson_quiz_id=delivery.lesson_id if delivery else None,
            )
            .order_by("-pk")
            .first()
        )
        if previous:
            one_attempt = bool(
                participation
                and (not delivery or delivery.contest.max_submissions == 1)
            )
            if not previous.finished_at or one_attempt:
                return redirect("paper_take", code, previous.pk)
    version = delivery.version if delivery else quiz.paper_versions.first()
    limits = {}
    if delivery and not participation:
        extension = extension_for(delivery, request.profile)
        now, close = timezone.now(), closing(delivery, extension)
        used = QuizAttempt.objects.filter(
            quiz=quiz,
            user=request.profile,
            lesson_quiz_id=delivery.lesson_id,
            contest_participation__isnull=True,
        ).count()
        maximum = attempt_limit(delivery, extension)
        limits = {
            "minutes": delivery.time_limit
            and delivery.time_limit + (extension.minutes if extension else 0),
            "opens": delivery.open_at,
            "closes": close,
            "used": used,
            "maximum": maximum,
            "early": bool(delivery.open_at and now < delivery.open_at),
            "closed": bool(close and now >= close),
            "spent": bool(maximum and used >= maximum),
        }
    from judge.utils.quiz_rules import review_summary

    policy = review_summary(version, delivery, participation) if version else None
    return page(
        request,
        "intro",
        quiz.title,
        quiz=quiz,
        version=version,
        participation=participation,
        delivery=delivery,
        limits=limits,
        review_policy=policy,
        can_begin=bool(participation or delivery)
        and not any(limits.get(x) for x in ("early", "closed", "spent")),
        start_url=(
            reverse("paper_delivery_begin", args=[code, delivery.pk])
            if delivery
            else reverse("paper_begin", args=[code])
        ),
        can_edit=can_edit,
    )


@login_required
@require_POST
def begin(request, code, delivery_id=None):
    quiz = get_paper(code)
    participation, delivery = _entry(request, quiz, delivery_id)
    if not participation and not delivery:
        raise Http404
    if participation and participation.is_disqualified:
        raise PermissionDenied
    # A strict contest must already have its normal fullscreen session armed.
    if participation and participation.contest.is_strict:
        allowed, why = strict_session_ok(participation)
        if not allowed:
            messages.error(request, why)
            return redirect("paper_intro", code)
    try:
        session = start_session(
            quiz, participation, delivery=delivery, profile=request.profile
        )
    except PaperError as err:
        messages.error(request, str(err))
        if delivery_id is not None:
            return redirect("paper_delivery", code, delivery_id)
        return redirect("paper_intro", code)
    return redirect("paper_take", code, session.pk)


@lru_cache(maxsize=512)
def _cached_markdown(value):
    """Reuse sanitized fragments. Answer values are added after this step."""
    # In an exam "B)" is a choice and "D:" a label, never a smiley.
    return markdown(value, emoticons=False)


def _html(quiz, value, review_session=None, work_session=None, grade_session=None):
    suffix = f"?review={review_session}" if review_session is not None else ""
    if work_session is not None:
        suffix = f"?work={work_session}"
    if grade_session is not None:
        suffix = f"?grade={grade_session}"
    source = ASSET.sub(lambda m: _asset_url(quiz, m[1]) + suffix, value)
    source = source.replace("<u>", '<span style="text-decoration:underline">').replace(
        "</u>", "</span>"
    )
    return (
        _cached_markdown(source)
        if len(source) <= 4096
        else markdown(source, emoticons=False)
    )


INLINE_BLANK = re.compile(r"\[\[([0-9]{1,2})\]\]")
ANSWER_FRACTION = re.compile(
    r"\(\s*(\[\[[0-9]{1,2}\]\])\s*\)\s*/\s*\(\s*(\[\[[0-9]{1,2}\]\])\s*\)"
)


def place_state(delivery, now):
    """A place in a word; a contest opens and closes by its own clock."""
    opens, closes = delivery.open_at, delivery.close_at
    if delivery.contest_id:
        opens = delivery.contest.contest.start_time
        closes = delivery.contest.contest.end_time
    if not delivery.open:
        return "Ngừng giao"
    if opens and opens > now:
        return "Chưa mở"
    if closes and closes <= now:
        return "Đã đóng"
    return "Đang mở"


def show_blanks(html):
    """A page without inputs shows where the blanks were, not their marks."""
    return INLINE_BLANK.sub(r"____ (\1)", html)


def _inline_blanks(html, count, answer):
    """Insert inputs into sanitized text nodes, never into HTML attributes."""
    if not INLINE_BLANK.search(html):
        return html, False
    tree = BeautifulSoup(html, "html.parser")
    nodes = [node for node in tree.find_all(string=True) if INLINE_BLANK.search(node)]
    matches = sorted(
        int(value)
        for node in nodes
        for value in INLINE_BLANK.findall(node)
        if not any(parent.name in {"code", "pre", "script"} for parent in node.parents)
    )
    if matches != list(range(1, count + 1)):
        return html, False
    for node in nodes:
        if any(parent.name in {"code", "pre", "script"} for parent in node.parents):
            continue
        last = 0
        for match in ANSWER_FRACTION.finditer(node):
            node.insert_before(NavigableString(node[last : match.start()]))
            fraction = tree.new_tag("span", attrs={"class": "paper-answer-fraction"})
            for part, text in zip(("numerator", "denominator"), match.groups()):
                slot = tree.new_tag("span", attrs={"class": "paper-" + part})
                slot.string = text
                fraction.append(slot)
            node.insert_before(fraction)
            last = match.end()
        if last:
            node.insert_before(NavigableString(node[last:]))
            node.extract()
    nodes = [node for node in tree.find_all(string=True) if INLINE_BLANK.search(node)]
    for node in nodes:
        if any(parent.name in {"code", "pre", "script"} for parent in node.parents):
            continue
        last = 0
        for match in INLINE_BLANK.finditer(node):
            i = int(match.group(1))
            node.insert_before(NavigableString(node[last : match.start()]))
            control = tree.new_tag(
                "input",
                attrs={
                    "type": "text",
                    "class": "paper-blank-inline",
                    "maxlength": 400,
                    "data-blank-index": i,
                    "aria-label": f"Ô {i}",
                    "autocomplete": "off",
                    "value": answer[i - 1] if answer and i <= len(answer) else "",
                },
            )
            part = node.parent.get("class", [])
            if "paper-numerator" in part or "paper-denominator" in part:
                label = "Tử số" if "paper-numerator" in part else "Mẫu số"
                control["aria-label"] = f"{label}, ô {i}"
            node.insert_before(control)
            last = match.end()
        node.insert_before(NavigableString(node[last:]))
        node.extract()
    return str(tree), True


def display(
    quiz,
    paper,
    layout,
    answers=None,
    session_results=None,
    work_session=None,
    upload=True,
    review_session=None,
    files=None,
    grade_session=None,
):
    answers = answers or {}
    files = files or {}
    sections = []
    ordinal = 0
    render = lru_cache(maxsize=256)(
        lambda value: (
            _html(
                quiz,
                value,
                review_session=review_session,
                work_session=work_session,
                grade_session=grade_session,
            )
            if value
            else ""
        )
    )
    for section in paper["sections"]:
        sl = layout[section["id"]]
        sections.append(
            {
                "title": section["title"],
                "instructions_html": render(section["instructions"]),
                "count": sum(len(group["questions"]) for group in section["groups"]),
                "blocks": [],
            }
        )
        by_group = {g["id"]: g for g in section["groups"]}
        for gid in sl["groups"]:
            group = by_group[gid]
            block = {
                "title": group["title"],
                "prompt_html": render(group["prompt"]),
                "items": [],
            }
            if group.get("audio"):
                plays = group["audio"]["plays"]
                if plays:
                    plays += layout.get(PLAYS + "+", 0)
                used = layout.get(PLAYS, {}).get(f"{section['id']}/{gid}", 0)
                block["audio"] = {
                    "key": f"{section['id']}/{gid}",
                    "plays": plays,
                    "left": max(0, plays - used),
                    "url": _asset_url(quiz, group["audio"]["asset"][6:])
                    + (
                        f"?work={work_session}"
                        if work_session is not None
                        else (
                            f"?review={review_session}"
                            if review_session is not None
                            else (
                                f"?grade={grade_session}"
                                if grade_session is not None
                                else ""
                            )
                        )
                    ),
                }
            sections[-1]["blocks"].append(block)
            for q in group["questions"]:
                ordinal += 1
                qid = f"{section['id']}/{q['id']}"
                variants = sl["variants"][q["id"]]
                option_map = {o["id"]: o for o in q.get("options", [])}
                target_map = {o["id"]: o for o in q.get("targets", [])}
                choices = variants["options"]
                previous = answers.get(qid)
                if q["kind"] == "OR" and previous:
                    choices = previous + [opt for opt in choices if opt not in previous]

                def render_items(ids, options):
                    return [
                        {"id": item, "html": render(options[item]["text"])}
                        for item in ids
                    ]

                blanks = q.get("key", []) if q["kind"] == "FB" else []
                rendered = render(q["body"])
                inline = False
                if blanks and session_results is None:
                    rendered, inline = _inline_blanks(rendered, len(blanks), previous)
                elif blanks:
                    rendered = show_blanks(rendered)
                item = dict(
                    ordinal=ordinal,
                    key=qid,
                    kind=q["kind"],
                    type_label=gettext(KINDS[q["kind"]]),
                    points=q["points"],
                    body_html=rendered,
                    answer=previous,
                    inline=inline,
                    options=render_items(choices, option_map),
                    targets=render_items(variants["targets"], target_map),
                    blanks=len(blanks),
                    # The picture already carries the letters; keep them single.
                    bare=bool(choices)
                    and all(
                        option_map[c]["text"] == c.upper() and len(c) == 1
                        for c in choices
                    ),
                    touched=qid in answers and bool(previous),
                )
                if q["kind"] == "ES" and (q.get("files") or qid in files):
                    item["takes_files"] = True
                    item["files"] = files.get(qid, [])
                    item["files_closed"] = not upload
                    if work_session is not None and upload:
                        item["upload_url"] = reverse(
                            "paper_answer_files", args=[quiz.code, work_session]
                        )
                if session_results is not None:
                    item["earned"] = session_results.get(qid)
                block["items"].append(item)
    return sections


def _may_work(request, quest, session, live=True):
    participation = _participation(request, quest)
    attempt = session.attempt
    if not attempt.contest_participation_id:
        return bool(
            session.delivery_id and _may_use_delivery(request, session.delivery)
        )
    if (
        not participation
        or participation.pk != attempt.contest_participation_id
        or participation.is_disqualified
    ):
        return False
    if not participation.contest.is_strict:
        return True
    return strict_quiz_gate(attempt, need_live_session=live)[0]


@login_required
@require_GET
def take(request, code, pk):
    quiz = get_paper(code)
    session = _session(request, quiz, pk)
    if session.finished_at:
        return redirect("paper_result", code, pk)
    now = timezone.now()
    if session.deadline and now >= session.deadline:
        # Just after the bell the page still opens, to send what this browser
        # kept: `work` takes it for a few seconds and closes the paper.
        if not _may_finish(request, session, now):
            with transaction.atomic():
                locked = _session(request, quiz, pk, lock=True)
                finalize_locked(locked, now)
            return redirect("paper_result", code, pk)
    elif not _may_work(request, quiz, session, live=False):
        raise PermissionDenied
    return page(
        request,
        "take",
        session.version.data.get("title", quiz.title),
        quiz=quiz,
        session=session,
        sections=display(
            quiz,
            session.version.data,
            _with_extra_plays(session),
            session.answers,
            work_session=session.pk,
            upload=takes_files(session),
            files=essay_files(session),
        ),
        seconds=(
            max(0, (session.deadline - timezone.now()).total_seconds())
            if session.deadline
            else None
        ),
    )


def _with_extra_plays(session):
    extension = extension_for(session.delivery, session.attempt.user)
    if not extension or not extension.plays:
        return session.layout
    return {**session.layout, PLAYS + "+": extension.plays}


def _count_play(session, key):
    """Count a listening on the server, so that a reload does not reset it."""
    limit = next(
        (
            group["audio"]["plays"]
            for section in session.version.data["sections"]
            for group in section["groups"]
            if group.get("audio") and f"{section['id']}/{group['id']}" == key
        ),
        None,
    )
    if limit is None:
        raise PaperError("Bài nghe không thuộc đề của bạn.")
    extension = extension_for(session.delivery, session.attempt.user)
    if limit and extension:
        limit += extension.plays
    counts = session.layout.setdefault(PLAYS, {})
    used = counts.get(key, 0)
    if limit and used >= limit:
        return json_error("Bạn đã dùng hết lượt nghe.", 403)
    counts[key] = used + 1
    session.save(update_fields=["layout", "updated_at"])
    return private(JsonResponse({"left": max(0, limit - used - 1) if limit else None}))


def _may_finish(request, session, now):
    """Just after the bell the contest is over, so ask only who is barred."""
    if now > session.deadline + GRACE:
        return False
    attempt = session.attempt
    if attempt.contest_participation_id:
        participation = attempt.contest_participation
        return not (participation.is_disqualified or participation.strict_locked_at)
    return bool(session.delivery_id and _may_use_delivery(request, session.delivery))


def _take_late_answers(session, data):
    """Accept answers on the way; never an edit that conflicts with a saved one."""
    changes, bases = data.get("answers"), data.get("base")
    if not isinstance(changes, dict) or not isinstance(bases, dict):
        return
    index = {qid: q for qid, _, q in questions(session.version.data)}
    for qid, answer in changes.items():
        try:
            value = _clean_paper_answer(index[qid], answer)
            base = _clean_paper_answer(index[qid], bases.get(qid))
        except (PaperError, KeyError):
            continue
        if qid not in bases or session.answers.get(qid) != base:
            continue
        if value is None:
            session.answers.pop(qid, None)
        else:
            session.answers[qid] = value
        session.revision += 1


@login_required
@require_POST
def work(request, code, pk):
    quiz = get_paper(code)
    try:
        data = payload(request)
        with transaction.atomic():
            session = _session(request, quiz, pk, lock=True)
            now = timezone.now()
            result_url = reverse("paper_result", args=[code, pk])
            late = bool(session.deadline and now >= session.deadline)
            if session.finished_at or late:
                if not session.finished_at and _may_finish(request, session, now):
                    _take_late_answers(session, data)
                finalize_locked(session, now)
                return private(JsonResponse({"result": result_url, "expired": True}))
            if not _may_work(request, quiz, session):
                return json_error("Kỳ thi đang bị khóa hoặc bạn đã rời kỳ thi.", 403)
            if "play" in data:
                return _count_play(session, data["play"])
            changes = data.get("answers", {})
            if not isinstance(changes, dict):
                raise PaperError("Dữ liệu câu trả lời không hợp lệ.")
            submit = data.get("submit") is True
            stale = data.get("revision") != session.revision
            normalized = {}
            if changes:
                index = {qid: q for qid, _, q in questions(session.version.data)}
                for qid, answer in changes.items():
                    if qid not in index:
                        raise PaperError("Câu hỏi không thuộc bản đề của bạn.")
                    normalized[qid] = _clean_paper_answer(index[qid], answer)
            changed = {
                qid: value
                for qid, value in normalized.items()
                if session.answers.get(qid) != value
            }
            if stale or "base" in data:
                bases = data.get("base", {})
                if not isinstance(bases, dict):
                    raise PaperError("Dữ liệu đồng bộ đáp án không hợp lệ.")
                conflicts = [
                    qid
                    for qid in changed
                    if (qid not in bases and stale)
                    or (
                        qid in bases
                        and session.answers.get(qid)
                        != _clean_paper_answer(index[qid], bases[qid])
                    )
                ]
                if conflicts or (stale and submit):
                    return private(
                        JsonResponse(
                            {
                                "error": "Lượt làm có thay đổi từ một cửa sổ khác.",
                                "revision": session.revision,
                                "answers": session.answers,
                                "conflicts": conflicts,
                            },
                            status=409,
                        )
                    )
            for qid, value in changed.items():
                if value is not None:
                    session.answers[qid] = value
                else:
                    session.answers.pop(qid, None)
            if changed:
                session.revision += 1
            if submit:
                finalize_locked(session, now)
                return private(JsonResponse({"result": result_url}))
            if changed:
                session.save(update_fields=["answers", "revision", "updated_at"])
            result = {
                "revision": session.revision,
                "saved": len(session.answers),
                "accepted": normalized,
                "seconds": (
                    max(0, (session.deadline - now).total_seconds())
                    if session.deadline
                    else None
                ),
            }
            if stale:
                result["answers"] = session.answers
            return private(JsonResponse(result))
    except PaperError as err:
        return json_error(err)


def _clean_paper_answer(question, value):
    value = as_answer(question, value)
    if question["kind"] == "MA" and value:
        return sorted(value)
    if question["kind"] == "FB" and not any(value or ()):
        return None
    return value or None


def _visible(request, quiz, session, slot=None):
    if session.attempt.lesson_quiz_id:
        lesson_quiz = session.attempt.lesson_quiz
        return (
            lesson_quiz.is_visible
            and lesson_quiz.lesson.is_visible
            and Course.is_accessible_by(lesson_quiz.lesson.course, request.profile)
            and not lesson_quiz.is_result_hidden
            and not getattr(request, "in_contest", False)
        )
    if not session.attempt.contest_participation_id:
        return not getattr(request, "in_contest", False)
    participation = session.attempt.contest_participation
    contest = participation.contest
    if contest.is_editable_by(request.user):
        return True
    if participation.library_deadline is not None:
        return participation.library_deadline <= timezone.now()
    # A practice run of a past contest ends with the person's own clock.
    over = participation.ended if participation.virtual else contest.ended
    if slot is not None:
        return over and not slot.is_result_hidden
    return (
        over
        and ContestProblem.objects.filter(
            quiz=quiz,
            contest=contest,
            is_result_hidden=False,
        ).exists()
    )


def _review_details(quiz, session, show_keys):
    items = index_in_order(session)
    scores = session.results["questions"]
    return [
        dict(
            ordinal=i,
            earned=scores[qid],
            comment=session.results.get("comments", {}).get(qid, ""),
            points=q["points"],
            given=_answer_label(q, session.answers.get(qid), variants),
            key=_key_label(q, variants) if show_keys else "",
            free=bool(q.get("free")),
            explanation=(
                _html(quiz, q["explanation"], review_session=session.pk)
                if show_keys and q["explanation"]
                else ""
            ),
        )
        for i, (qid, q, variants) in enumerate(items, 1)
    ]


def _review_sections(quiz, session, show_keys):
    """The paper as the student saw it, with the answer given to each question."""
    details = {d["ordinal"]: d for d in _review_details(quiz, session, show_keys)}
    by_id = {qid: q for qid, q, _ in index_in_order(session)}
    sections = display(
        quiz,
        session.version.data,
        session.layout,
        session.answers,
        session_results=session.results["questions"],
        review_session=session.pk,
        files=essay_files(session),
    )
    for section in sections:
        for block in section["blocks"]:
            for item in block["items"]:
                detail = details[item["ordinal"]]
                q = by_id[item["key"]]
                given = session.answers.get(item["key"])
                key = q.get("key") if show_keys else None
                earned = detail["earned"]
                item["detail"] = detail
                item["state"] = (
                    "pending"
                    if earned is None
                    else (
                        "right"
                        if Decimal(earned) >= Decimal(q["points"])
                        else "wrong" if Decimal(earned) == 0 else "partly"
                    )
                )
                for option in item["options"]:
                    oid = option["id"]
                    if q["kind"] in {"MC", "MA", "TF"}:
                        option["given"] = bool(given) and oid in given
                        keys = [key, *q.get("alt_keys", [])] if key else []
                        option["right"] = any(oid in k for k in keys)
                    elif q["kind"] == "TG":
                        option["said"] = (given or {}).get(oid)
                        option["truth"] = (key or {}).get(oid)
    return sections


def _key_label(q, variants):
    """A corrected question may accept more than one key."""
    keys = [q.get("key"), *q.get("alt_keys", [])]
    label = " hoặc ".join(_answer_label(q, key, variants) for key in keys if key)
    return label.replace(".", ",") if q["kind"] == "NU" else label


def index_in_order(session):
    for section in session.version.data["sections"]:
        sid = section["id"]
        layout = session.layout[sid]
        groups = {g["id"]: g for g in section["groups"]}
        for gid in layout["groups"]:
            for q in groups[gid]["questions"]:
                yield f"{sid}/{q['id']}", q, layout["variants"][q["id"]]


def _answer_label(q, value, variants):
    kind = q["kind"]
    if not value:
        return ""
    if kind in {"MC", "MA"}:
        return ", ".join(chr(65 + variants["options"].index(item)) for item in value)
    if kind == "TF":
        return "Đúng" if value[0] == "true" else "Sai"
    if kind == "TG":
        return ", ".join(
            f"{key}: {'Đúng' if answer else 'Sai'}" for key, answer in value.items()
        )
    if kind == "MT":
        targets = {item["id"]: strip_tags(item["text"]) for item in q["targets"]}
        return "; ".join(
            f"{strip_tags(item['text'])} → {targets[value[item['id']]]}"
            for item in q["options"]
            if item["id"] in value
        )
    if kind == "OR":
        labels = {item["id"]: strip_tags(item["text"]) for item in q["options"]}
        return " → ".join(labels[choice] for choice in value)
    if isinstance(value, list):
        return " | ".join(" / ".join(v) if isinstance(v, list) else v for v in value)
    return value


def _may_try_again(request, session):
    """Link for another attempt, when the place still allows one."""
    delivery = session.delivery
    if not delivery or delivery.contest_id or not _may_use_delivery(request, delivery):
        return ""
    extension = extension_for(delivery, request.profile)
    now, close = timezone.now(), closing(delivery, extension)
    maximum = attempt_limit(delivery, extension)
    used = QuizAttempt.objects.filter(
        quiz_id=session.attempt.quiz_id,
        user=request.profile,
        lesson_quiz_id=delivery.lesson_id,
        contest_participation__isnull=True,
    ).count()
    if (close and now >= close) or (maximum and used >= maximum):
        return ""
    return reverse("paper_delivery", args=[session.attempt.quiz.code, delivery.pk])


@login_required
@require_GET
def result(request, code, pk):
    quiz = get_paper(code)
    session = _session(request, quiz, pk)
    if not session.finished_at:
        return redirect("paper_take", code, pk)
    visible = _visible(request, quiz, session)
    source, source_url = _delivery_source(session)
    report = []
    details = []
    notice, partial, graded_max, waiting_max = "", None, Decimal(0), Decimal(0)
    if visible:
        waiting = _waiting(session)
        for section in session.version.data["sections"]:
            qs = [q for group in section["groups"] for q in group["questions"]]
            total = sum((Decimal(q["points"]) for q in qs), Decimal(0))
            sec_waiting = waiting.get(section["id"], Decimal(0))
            sec_graded_max = total - sec_waiting
            graded_max += sec_graded_max
            waiting_max += sec_waiting
            earned = (
                None
                if sec_graded_max == 0 and sec_waiting > 0
                else session.results["sections"].get(section["id"])
            )
            report.append((section["title"], earned, total, sec_waiting))
        marks, answers = review_rights(session)
        if marks or answers:
            details = _review_sections(quiz, session, answers)
        notice = review_notice(session)
        if session.pending:
            partial = sum(map(Decimal, session.results["sections"].values()))
    return page(
        request,
        "result",
        "Kết quả · " + session.version.data.get("title", quiz.title),
        quiz=quiz,
        session=session,
        visible=visible,
        stopped=bool(
            session.attempt.lesson_quiz_id
            and not session.attempt.lesson_quiz.is_visible
        ),
        report=report,
        details=details,
        notice=notice,
        partial=partial,
        graded_max=graded_max,
        waiting_max=waiting_max,
        again=_may_try_again(request, session),
        source=source,
        source_url=source_url,
    )


@login_required
@require_GET
def asset(request, code, token):
    quiz = get_paper(code)
    review = request.GET.get("review")
    work_id = request.GET.get("work")
    if work_id is not None:
        if not re.fullmatch(r"[0-9]{1,18}", work_id):
            raise Http404
        session = _session(request, quiz, int(work_id))
        if (
            session.finished_at
            or (session.deadline and timezone.now() >= session.deadline)
            or not _may_work(request, quiz, session, live=False)
            or str(token) not in session.version.data.get("assets", [])
        ):
            raise Http404
    elif review is not None:
        if not re.fullmatch(r"[0-9]{1,18}", review):
            raise Http404
        session = _session(request, quiz, int(review))
        data = session.version.data
        marks, answers = review_rights(session)
        shown = (marks or answers) and str(token) in data.get("assets", [])
        explained = answers and any(
            str(token) in ASSET.findall(q["explanation"]) for _, _, q in questions(data)
        )
        if not (
            session.finished_at
            and _visible(request, quiz, session)
            and (shown or explained)
        ):
            raise Http404
    elif "grade" in request.GET:
        # A teacher of the class may grade a paper that somebody else wrote.
        if not re.fullmatch(r"[0-9]{1,18}", request.GET["grade"]):
            raise Http404
        session = get_object_or_404(
            QuizPaperSession.objects.select_related(
                "version",
                "attempt__quiz",
                "attempt__contest_participation__contest",
                "attempt__lesson_quiz__lesson__course",
            ),
            pk=int(request.GET["grade"]),
            attempt__quiz=quiz,
        )
        data = session.version.data
        if not can_grade_paper(request.user, session.attempt) or not (
            str(token) in data.get("assets", [])
            or any(
                str(token) in ASSET.findall(q["explanation"])
                for _, _, q in questions(data)
            )
        ):
            raise Http404
    elif not quiz.is_editable_by(request.user):
        participation = _participation(request, quiz)
        candidates = QuizPaperSession.objects.filter(
            attempt__quiz=quiz,
            attempt__user=request.profile,
            attempt__contest_participation=participation,
        ).select_related("version", "attempt__contest_participation__contest")
        session = candidates.first() if participation else None
        if not session or not _may_work(request, quiz, session, live=False):
            raise Http404
        tokens = session.version.data.get("assets", [])
        if str(token) not in tokens or (
            (
                session.finished_at
                or (session.deadline and timezone.now() >= session.deadline)
            )
            and not _visible(request, quiz, session)
        ):
            raise Http404
    return _send_asset(
        request, get_object_or_404(QuizPaperAsset, quiz=quiz, token=token)
    )


def _send_asset(request, record):
    content = bytes(record.content)
    wanted = re.fullmatch(
        r"bytes=(\d{0,12})-(\d{0,12})", request.headers.get("Range", "")
    )
    if wanted and record.mime.startswith("audio/") and (wanted[1] or wanted[2]):
        size = len(content)
        if wanted[1]:
            first = int(wanted[1])
            last = min(int(wanted[2]) if wanted[2] else size - 1, size - 1)
        else:
            first, last = max(0, size - int(wanted[2])), size - 1
        if first > last or first >= size:
            refused = HttpResponse(status=416)
            refused["Content-Range"] = f"bytes */{size}"
            return private(refused)
        response = HttpResponse(
            content[first : last + 1], status=206, content_type=record.mime
        )
        response["Content-Range"] = f"bytes {first}-{last}/{size}"
        response["Accept-Ranges"] = "bytes"
        response["X-Content-Type-Options"] = "nosniff"
        return private(response)
    response = HttpResponse(content, content_type=record.mime)
    if record.mime.startswith("audio/"):
        response["Accept-Ranges"] = "bytes"
    response["X-Content-Type-Options"] = "nosniff"
    return private(response)


def _report_sessions(quiz, contest):
    return (
        QuizPaperSession.objects.filter(
            attempt__quiz=quiz,
            attempt__contest_participation__contest=contest,
        )
        .select_related("attempt__user__user", "version")
        .defer("version__data")
        .order_by("-attempt__score", "attempt__user__user__username")
    )


def _waiting(session):
    """Points of the essays nobody has marked yet, by section."""
    found = {}
    if session.pending:
        marks = session.results.get("questions", {})
        for qid, sid, q in questions(session.version.data):
            if marks.get(qid) is None:
                found[sid] = found.get(sid, Decimal(0)) + Decimal(q["points"])
    return found


def _with_partial(sessions):
    sessions = list(sessions)
    for session in sessions:
        marks = session.results.get("sections", {})
        session.partial = sum(map(Decimal, marks.values())) if session.pending else None
    return sessions


@login_required
@require_http_methods(["GET", "POST"])
def report(request, code, contest_id):
    quiz = get_paper(code)
    cp = get_object_or_404(
        ContestProblem.objects.select_related("contest"),
        quiz=quiz,
        contest_id=contest_id,
    )
    contest = cp.contest
    if not contest.is_editable_by(request.user):
        raise PermissionDenied
    if request.method == "POST":
        if not contest.ended:
            messages.error(request, "Chỉ công bố điểm sau khi kỳ thi kết thúc.")
        else:
            cp.is_result_hidden = request.POST.get("visible") != "1"
            cp.save(update_fields=["is_result_hidden"])
        return redirect("paper_report", code, contest_id)
    finalize_due_sessions(
        attempt__quiz=quiz, attempt__contest_participation__contest=contest
    )
    sessions = _report_sessions(quiz, contest).defer("layout", "answers")
    enrolled = ContestParticipation.objects.filter(
        contest=contest, virtual=ContestParticipation.LIVE
    )
    not_started = enrolled.exclude(quiz_attempts__quiz=quiz).select_related(
        "user__user"
    )
    limit = 60
    try:
        p = max(1, min(100000, int(request.GET.get("page", 1))))
    except ValueError:
        p = 1
    available = sessions.count()
    not_started_count = not_started.count()
    section_names = {}
    used_versions = sessions.order_by().values_list("version_id", flat=True).distinct()
    versions = quiz.paper_versions.filter(pk__in=used_versions)
    if not available:
        versions = quiz.paper_versions.all()[:1]
    for version in versions.iterator():
        for s in version.data["sections"]:
            section_names.setdefault(s["id"], s["title"])
    section_ids = list(section_names)
    if request.GET.get("format") == "xlsx":

        def rows():
            for i, s in enumerate(sessions.iterator(chunk_size=200), 1):
                partial = s.results.get("sections", {})
                yield [
                    i,
                    s.attempt.user.user.username,
                    s.attempt.user.user.get_full_name() or s.attempt.user.user.username,
                    (
                        "Chờ chấm"
                        if s.pending
                        else ("Đã nộp" if s.finished_at else "Đang làm")
                    ),
                    *[float(partial[k]) if k in partial else None for k in section_ids],
                    float(s.attempt.score) if s.attempt.score is not None else None,
                ]
            for i, entry in enumerate(
                not_started.order_by("user__user__username").iterator(chunk_size=200),
                available + 1,
            ):
                user = entry.user.user
                yield [
                    i,
                    user.username,
                    user.get_full_name() or user.username,
                    "Chưa bắt đầu",
                    *[None for _ in section_ids],
                    None,
                ]

        return grades_workbook(
            [
                "STT",
                "Tài khoản",
                "Họ tên",
                "Trạng thái",
                *section_names.values(),
                "Tổng điểm",
            ],
            rows(),
            f"quiz-{quiz.code}-{contest_id}",
        )
    return page(
        request,
        "report",
        "Điểm · " + quiz.title,
        essays_url=(
            reverse("paper_essays", args=[code, cp.paper_delivery.pk])
            if hasattr(cp, "paper_delivery") and sessions.filter(pending=True).exists()
            else ""
        ),
        quiz=quiz,
        contest=contest,
        cp=cp,
        sessions=_with_partial(sessions[(p - 1) * limit : p * limit]),
        section_names=section_names,
        available=available,
        page_number=p,
        has_next=available + not_started_count > p * limit,
        not_started_count=not_started_count,
        not_started=not_started.order_by("user__user__username")[
            max(0, (p - 1) * limit - available) : max(0, p * limit - available)
        ],
    )


@login_required
@require_http_methods(["GET", "POST"])
def manual(request, code, pk):
    quiz = get_paper(code)
    session = get_object_or_404(
        QuizPaperSession.objects.select_related(
            "version",
            "attempt__contest_participation__contest",
            "attempt__user__user",
            "attempt__lesson_quiz__lesson__course",
        ),
        pk=pk,
        attempt__quiz=quiz,
        finished_at__isnull=False,
    )
    if not can_grade_paper(request.user, session.attempt):
        raise PermissionDenied
    if session.attempt.contest_participation_id:
        back_url = reverse(
            "paper_report",
            args=[code, session.attempt.contest_participation.contest_id],
        )
    else:
        back_url = reverse("grading_dashboard")
    files = essay_files(session)
    essays = {
        qid: q
        for qid, _, q in questions(session.version.data)
        if q["kind"] == "ES" and (session.answers.get(qid) or qid in files)
    }
    if request.method == "POST":
        try:
            grades = {}
            for qid, q in essays.items():
                if qid not in request.POST or not request.POST[qid].strip():
                    continue
                value = points(request.POST[qid])
                if value > Decimal(q["points"]):
                    raise PaperError(f"Câu {qid} vượt điểm tối đa.")
                grades[qid] = value
            with transaction.atomic():
                mark_essays(
                    pk,
                    request.POST.get("revision"),
                    grades,
                    {
                        qid: text(request.POST["comment_" + qid], 6000)
                        for qid in essays
                        if "comment_" + qid in request.POST
                    },
                    request.user,
                )
            messages.success(request, "Đã lưu điểm chấm.")
            if request.POST.get("next") == "1":
                candidates = (
                    QuizPaperSession.objects.filter(
                        attempt__quiz=quiz,
                        delivery_id=session.delivery_id,
                        finished_at__isnull=False,
                        pending=True,
                    )
                    .exclude(pk=pk)
                    .select_related(
                        "attempt__contest_participation__contest",
                        "attempt__lesson_quiz__lesson__course",
                    )
                    .order_by("pk")[:50]
                )
                for candidate in candidates:
                    if can_grade_paper(request.user, candidate.attempt):
                        return redirect("paper_manual", code, candidate.pk)
            return redirect(back_url)
        except PaperError as err:
            messages.error(request, str(err))
            session.refresh_from_db()
    # The number the student saw, which shuffling may have changed.
    numbers = {qid: i for i, (qid, _, _) in enumerate(index_in_order(session), 1)}
    return page(
        request,
        "manual",
        "Chấm bài · " + quiz.title,
        quiz=quiz,
        back_url=back_url,
        session=session,
        partial=(
            sum(map(Decimal, session.results["sections"].values()))
            if session.pending
            else None
        ),
        graded_max=(
            sum(Decimal(q["points"]) for _, _, q in questions(session.version.data))
            - sum(_waiting(session).values())
        ),
        corrections=[
            entry
            for entry in session.results.get("grading_log", [])
            if entry.get("reason")
        ],
        sections=display(
            quiz,
            session.version.data,
            session.layout,
            session.answers,
            session.results.get("questions"),
            grade_session=session.pk,
        ),
        essays=[
            (qid, q, _html(quiz, q["body"], grade_session=session.pk), numbers[qid])
            for qid, q in essays.items()
        ],
        files=files,
    )


def _may_see_samples(user):
    return any(
        user.has_perm(p)
        for p in ("judge.add_quiz", "judge.change_quiz", "judge.add_quizquestion")
    )


def _sample_text(request):
    """What a sample chosen on its page puts in the box of the import page."""
    from judge.utils.quiz_samples import KEYS, SAMPLES

    chosen = SAMPLES.get(request.GET.get("sample"))
    return chosen["source"] if chosen and chosen["group"] != KEYS else ""


@login_required
@require_GET
def samples(request):
    """Read a sample as text and as students get it; the dialog asks for a part."""
    from judge.utils.quiz_samples import (
        KEYS,
        SAMPLES,
        grouped,
        sample_paper,
    )
    from judge.utils.quiz_templates import GUIDE, PROFILES, template_file

    if not _may_see_samples(request.user):
        raise PermissionDenied
    slug = request.GET.get("sample") or "independent"
    chosen = SAMPLES.get(slug)
    if chosen is None:
        raise Http404
    context = {
        "slug": slug,
        "sample": chosen,
        "menu": grouped(),
        "pair": SAMPLES.get(chosen.get("pair")),
        "takes_paste": bool(chosen["source"]) and chosen["group"] != KEYS,
        "import_url": (
            reverse("paper_upload")
            if request.user.has_perm("judge.add_quiz")
            else reverse("paper_bank_import") if _may_fill_bank(request) else None
        ),
    }
    if slug == "guide":
        context["text_html"] = markdown(GUIDE.partition("\n")[2], emoticons=False)
    elif chosen["group"] == KEYS:
        context["text_html"] = markdown(chosen["source"], emoticons=False)
    else:
        paper = sample_paper(slug)
        context["sections"] = display(None, paper, make_layout(paper, 42))
        context["answers"] = [
            (section["title"], n, key_label(q) or "Giáo viên chấm tay")
            for section in paper["sections"]
            for n, q in enumerate(
                (q for g in section["groups"] for q in g["questions"]), 1
            )
        ]
    if slug in PROFILES:
        context["latex"] = template_file(slug, "tex")[0].decode()
    if request.GET.get("part"):
        return private(TemplateResponse(request, "quiz/paper/_sample.html", context))
    return page(request, "samples", gettext("Tệp mẫu"), page_type="papers", **context)


@login_required
@require_GET
def sample(request, kind):
    if not _may_see_samples(request.user):
        raise PermissionDenied
    if request.GET.get("profile") or request.GET.get("sample"):
        from judge.utils.quiz_samples import sample_file
        from judge.utils.quiz_templates import template_file

        try:
            content, filename, mime = (
                sample_file(request.GET["sample"], kind)
                if request.GET.get("sample")
                else template_file(request.GET["profile"], kind)
            )
        except PaperError:
            raise Http404
        response = HttpResponse(content, content_type=mime)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return private(response)
    if kind in {"tex", "latex_zip"}:
        from judge.utils.quiz_latex_examples import LATEX_MAIN, latex_project

        response = HttpResponse(
            LATEX_MAIN if kind == "tex" else latex_project(),
            content_type=(
                "text/x-tex; charset=utf-8" if kind == "tex" else "application/zip"
            ),
        )
        filename = "mau-hncode.tex" if kind == "tex" else "mau-project-hncode.zip"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
    elif kind in {"docx", "simple_docx"}:
        response = HttpResponse(
            word_document(SIMPLE_MD if kind == "simple_docx" else SAMPLE_MD),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        filename = "mau-quiz-de-doc.docx" if kind == "simple_docx" else "mau-quiz.docx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
    elif kind in {"md", "key", "simple_md", "simple_key"}:
        source, filename = {
            "md": (SAMPLE_MD, "mau-quiz.md"),
            "key": (SAMPLE_KEY, "mau-dap-an.md"),
            "simple_md": (SIMPLE_MD, "mau-quiz-de-doc.md"),
            "simple_key": (SIMPLE_KEY, "mau-dap-an-de-doc.md"),
        }[kind]
        response = HttpResponse(
            source,
            content_type="text/markdown; charset=utf-8",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
    else:
        raise Http404
    return response


@login_required
@require_POST
def project_manifest(request):
    if request.in_contest or not any(
        request.user.has_perm(permission)
        for permission in (
            "judge.add_quiz",
            "judge.change_quiz",
            "judge.add_quizquestion",
        )
    ):
        raise PermissionDenied
    upload = request.FILES.get("source")
    if not upload or upload.size > MAX_PROJECT:
        return json_error("Chọn tệp .tex hoặc ZIP dưới 30 MB.")
    try:
        if PurePath(upload.name).suffix.lower() not in {".tex", ".zip"}:
            raise PaperError("Chọn tệp .tex hoặc ZIP project.")
        _, files = project_files(upload.name, upload.read(), inventory=True)
        candidates = main_candidates(files)
        return private(
            JsonResponse(
                {
                    "files": sorted(files),
                    "candidates": candidates,
                    "selected": (
                        candidates[0]
                        if len(candidates) == 1
                        else sorted(files)[0] if len(files) == 1 else None
                    ),
                }
            )
        )
    except PaperError as err:
        return json_error(err)


urlpatterns = [
    path("papers/project/", project_manifest, name="paper_project_manifest"),
    path("questions/import/", bank_import, name="paper_bank_import"),
    path("questions/write/", write_question, name="paper_bank_new"),
    path("questions/groups/<int:pk>/", saved_group, name="paper_saved_group"),
    path("questions/desk/<int:pk>/save/", bank_save, name="paper_bank_save"),
    path("questions/desk/<int:pk>/files/", bank_upload, name="paper_bank_upload"),
    path(
        "questions/desk/<int:pk>/asset/<uuid:token>/",
        bank_asset,
        name="paper_bank_asset",
    ),
    path("papers/labels/", label_suggestions, name="paper_label_suggestions"),
    path("papers/", library, name="paper_library"),
    path("papers/import/", paper_upload, name="paper_upload"),
    path("my-attempts/", history, name="quiz_my_attempts"),
    path("papers/samples/", samples, name="paper_samples"),
    path("papers/sample/<slug:kind>/", sample, name="paper_sample"),
    path("paper/<slug:code>/", intro, name="paper_intro"),
    path("paper/<slug:code>/edit/", edit, name="paper_edit"),
    path("paper/<slug:code>/save/", save, name="paper_save"),
    path("paper/<slug:code>/import/", ingest, name="paper_import"),
    path(
        "paper/<slug:code>/import-review/",
        paper_import_review,
        name="paper_import_review",
    ),
    path("paper/<slug:code>/bank/", bank, name="paper_bank"),
    path("paper/<slug:code>/attach/", attach, name="paper_attach"),
    path("paper/<slug:code>/assign/", assign, name="paper_assign"),
    path("paper/<slug:code>/delivery/<int:delivery_id>/", intro, name="paper_delivery"),
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/state/",
        delivery_state,
        name="paper_delivery_state",
    ),
    path(
        "paper/<slug:code>/delivery/<int:delivery_id>/start/",
        begin,
        name="paper_delivery_begin",
    ),
    path("paper/<slug:code>/start/", begin, name="paper_begin"),
    path("paper/<slug:code>/take/<int:pk>/", take, name="paper_take"),
    path("paper/<slug:code>/work/<int:pk>/", work, name="paper_work"),
    path("paper/<slug:code>/result/<int:pk>/", result, name="paper_result"),
    path("paper/<slug:code>/asset/<uuid:token>/", asset, name="paper_asset"),
    path("paper/<slug:code>/report/<int:contest_id>/", report, name="paper_report"),
    path("paper/<slug:code>/grade/<int:pk>/", manual, name="paper_manual"),
]

# These screens reuse the helpers above, so they are loaded last.
from judge.views import quiz_paper_essay, quiz_paper_manage  # noqa: E402

urlpatterns += quiz_paper_manage.urlpatterns + quiz_paper_essay.urlpatterns
