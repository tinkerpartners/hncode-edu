from operator import attrgetter

from django.contrib import admin
from django.db.models import OuterRef, Q, Subquery
from django.forms import ModelForm
from django.urls import reverse, reverse_lazy
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, gettext_lazy as _
from reversion_compare.admin import CompareVersionAdmin

from judge.models import (
    Quiz,
    QuizQuestion,
    QuizQuestionAssignment,
    QuizAnswer,
    QuizAnswerFile,
    QuizPaperVersion,
    Profile,
)
from judge.utils.quiz_paper import KINDS
from judge.utils.quiz_paper_import import format_key
from judge.utils.identity import SemanticIdentityInlineFormSet
from judge.widgets import (
    AdminHeavySelect2MultipleWidget,
    AdminHeavySelect2Widget,
    HeavyPreviewAdminPageDownWidget,
)

# =============================================================================
# QuizQuestion Admin
# =============================================================================


class QuizQuestionForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super(QuizQuestionForm, self).__init__(*args, **kwargs)
        for name in ("authors", "curators"):
            if name in self.fields:
                self.fields[name].widget.can_add_related = False

    class Meta:
        widgets = {
            "authors": AdminHeavySelect2MultipleWidget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
            "curators": AdminHeavySelect2MultipleWidget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
        }
        if HeavyPreviewAdminPageDownWidget is not None:
            widgets["content"] = HeavyPreviewAdminPageDownWidget(
                preview=reverse_lazy("blog_preview")
            )
            widgets["explanation"] = HeavyPreviewAdminPageDownWidget(
                preview=reverse_lazy("blog_preview")
            )


class QuizQuestionCreatorListFilter(admin.SimpleListFilter):
    title = parameter_name = "creator"

    def lookups(self, request, model_admin):
        queryset = Profile.objects.exclude(authored_quiz_questions=None).values_list(
            "user__username", flat=True
        )
        return [(name, name) for name in queryset]

    def queryset(self, request, queryset):
        if self.value() is None:
            return queryset
        return queryset.filter(authors__user__username=self.value())


class QuizQuestionAdmin(CompareVersionAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    fieldsets = (
        (
            _("Basic Information"),
            {
                "fields": (
                    "question_type",
                    "title",
                    "content",
                    "is_public",
                ),
            },
        ),
        (
            _("Answer Configuration"),
            {
                "fields": (
                    "choices",
                    "correct_answers",
                    "grading_strategy",
                    "shuffle_choices",
                ),
            },
        ),
        (
            _("Feedback"),
            {
                "fields": ("explanation",),
            },
        ),
        (
            _("Categorization"),
            {
                "fields": ("subject", "topic", "tags"),
            },
        ),
        (
            _("Permissions"),
            {
                "fields": (
                    "authors",
                    "curators",
                ),
            },
        ),
    )
    list_display = [
        "id",
        "title",
        "question_type",
        "subject",
        "topic",
        "show_authors",
        "is_public",
        "created_at",
    ]
    list_display_links = ["id", "title"]
    ordering = ["-created_at"]
    search_fields = (
        "title",
        "content",
        "tags",
        "subject",
        "topic",
        "authors__user__username",
    )
    list_filter = (
        "question_type",
        "subject",
        "is_public",
        QuizQuestionCreatorListFilter,
    )
    form = QuizQuestionForm
    date_hierarchy = "created_at"
    actions_on_top = True
    actions_on_bottom = True

    def show_authors(self, obj):
        return ", ".join(map(attrgetter("user.username"), obj.authors.all()))

    show_authors.short_description = _("Authors")

    def get_queryset(self, request):
        queryset = QuizQuestion.objects.prefetch_related("authors__user")
        if request.user.has_perm("judge.edit_all_problem"):
            return queryset

        access = Q()
        if request.user.has_perm("judge.edit_own_problem"):
            access |= Q(authors__id=request.profile.id) | Q(
                curators__id=request.profile.id
            )
        return queryset.filter(access).distinct() if access else queryset.none()

    def has_change_permission(self, request, obj=None):
        if request.user.has_perm("judge.edit_all_problem") or obj is None:
            return True
        if not request.user.has_perm("judge.edit_own_problem"):
            return False
        return obj.is_editor(request.profile)

    def get_form(self, *args, **kwargs):
        form = super(QuizQuestionAdmin, self).get_form(*args, **kwargs)
        if "authors" in form.base_fields:
            form.base_fields["authors"].queryset = Profile.objects.all()
        return form

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        # Add the creator as a curator if not already an author
        if not obj.authors.filter(id=request.profile.id).exists():
            obj.curators.add(request.profile)


# =============================================================================
# Quiz Admin
# =============================================================================


class QuizQuestionAssignmentInlineForm(ModelForm):
    class Meta:
        widgets = {
            "question": AdminHeavySelect2Widget(
                data_view="quiz_question_select2", attrs={"style": "width: 100%"}
            ),
        }


class QuizQuestionAssignmentInlineFormSet(SemanticIdentityInlineFormSet):
    semantic_identity_fields = ("question",)


class QuizQuestionAssignmentInline(admin.TabularInline):
    model = QuizQuestionAssignment
    form = QuizQuestionAssignmentInlineForm
    formset = QuizQuestionAssignmentInlineFormSet
    extra = 1
    fields = ("question", "points", "order")
    ordering = ("order", "id")


class QuizForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super(QuizForm, self).__init__(*args, **kwargs)
        for name in ("authors", "curators", "testers"):
            if name in self.fields:
                self.fields[name].widget.can_add_related = False

    class Meta:
        widgets = {
            "authors": AdminHeavySelect2MultipleWidget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
            "curators": AdminHeavySelect2MultipleWidget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
            "testers": AdminHeavySelect2MultipleWidget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
        }
        if HeavyPreviewAdminPageDownWidget is not None:
            widgets["description"] = HeavyPreviewAdminPageDownWidget(
                preview=reverse_lazy("blog_preview")
            )


class QuizCreatorListFilter(admin.SimpleListFilter):
    title = parameter_name = "creator"

    def lookups(self, request, model_admin):
        queryset = Profile.objects.exclude(authored_quizzes=None).values_list(
            "user__username", flat=True
        )
        return [(name, name) for name in queryset]

    def queryset(self, request, queryset):
        if self.value() is None:
            return queryset
        return queryset.filter(authors__user__username=self.value())


class QuizAdmin(CompareVersionAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    fieldsets = (
        (
            "Phân loại",
            {"fields": ("subject", "topic", "tags")},
        ),
        (
            _("Basic Information"),
            {
                "fields": (
                    "code",
                    "title",
                    "description",
                ),
            },
        ),
        (
            _("Quiz Settings"),
            {
                "fields": (
                    "time_limit",
                    "shuffle_questions",
                    "is_shown_correctness",
                    "is_shown_answer",
                ),
            },
        ),
        (
            _("Permissions"),
            {
                "fields": (
                    "is_public",
                    "authors",
                    "curators",
                    "testers",
                ),
            },
        ),
    )
    list_display = [
        "code",
        "title",
        "quiz_format",
        "subject",
        "topic",
        "show_authors",
        "is_public",
        "created_at",
        "show_public",
    ]
    list_display_links = ["code", "title"]
    ordering = ["-created_at"]
    search_fields = (
        "code",
        "title",
        "subject",
        "topic",
        "tags",
        "authors__user__username",
    )
    list_filter = (
        "is_public",
        "is_sectioned",
        "subject",
        "shuffle_questions",
        "is_shown_correctness",
        "is_shown_answer",
        QuizCreatorListFilter,
    )
    form = QuizForm
    date_hierarchy = "created_at"
    inlines = [QuizQuestionAssignmentInline]
    actions_on_top = True
    actions_on_bottom = True
    readonly_fields = ("paper_links",)

    def get_fieldsets(self, request, obj=None):
        if obj and obj.is_sectioned:
            return [
                (
                    "Đề có phiên bản",
                    {"fields": ("code", "title", "description", "paper_links")},
                ),
                ("Phân loại", {"fields": ("subject", "topic", "tags")}),
                (
                    "Quyền quản lý",
                    {"fields": ("is_public", "authors", "curators", "testers")},
                ),
            ]
        return super().get_fieldsets(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.is_sectioned:
            return (*self.readonly_fields, "code", "title", "description", "is_public")
        return self.readonly_fields

    def get_inline_instances(self, request, obj=None):
        if obj and obj.is_sectioned:
            return []
        return super().get_inline_instances(request, obj)

    @admin.display(description="Cấu trúc đề", ordering="is_sectioned")
    def quiz_format(self, obj):
        if not obj.is_sectioned:
            return "Quiz cơ bản cũ"
        return (
            f"Bản {obj.latest_paper_version}"
            if obj.latest_paper_version
            else "Bản nháp có phiên bản"
        )

    @admin.display(description="Trình soạn và bảng rà")
    def paper_links(self, obj):
        return format_html(
            '<a href="{}">Mở trình soạn</a> · <a href="{}">Rà danh sách câu</a> · <a href="{}">Các lần giao</a> · <a href="{}">Chấm bài</a> · <a href="{}">Thống kê</a> · <a href="{}">Lịch sử chấm lại</a>',
            reverse("paper_edit", args=[obj.code]),
            reverse("paper_import_review", args=[obj.code]),
            reverse("paper_edit", args=[obj.code]) + "#paper-assignments",
            reverse("grading_dashboard") + "?quiz=" + obj.code,
            reverse("paper_stats", args=[obj.code]),
            reverse("paper_regrade", args=[obj.code]),
        )

    def show_authors(self, obj):
        return ", ".join(map(attrgetter("user.username"), obj.authors.all()))

    show_authors.short_description = _("Authors")

    def show_public(self, obj):
        if obj.is_sectioned:
            return self.paper_links(obj)
        try:
            url = obj.get_absolute_url()
            return format_html('<a href="{1}">{0}</a>', gettext("View on site"), url)
        except Exception:
            # URL pattern not yet created (Phase 3)
            return "-"

    show_public.short_description = ""

    def get_queryset(self, request):
        latest = (
            QuizPaperVersion.objects.filter(quiz_id=OuterRef("pk"))
            .order_by("-number")
            .values("number")[:1]
        )
        queryset = Quiz.objects.prefetch_related("authors__user").annotate(
            latest_paper_version=Subquery(latest)
        )
        if request.user.has_perm("judge.edit_all_problem"):
            return queryset

        access = Q()
        if request.user.has_perm("judge.edit_own_problem"):
            access |= Q(authors__id=request.profile.id) | Q(
                curators__id=request.profile.id
            )
        return queryset.filter(access).distinct() if access else queryset.none()

    def has_change_permission(self, request, obj=None):
        if request.user.has_perm("judge.edit_all_problem") or obj is None:
            return True
        if not request.user.has_perm("judge.edit_own_problem"):
            return False
        return obj.is_editor(request.profile)

    def get_form(self, *args, **kwargs):
        form = super(QuizAdmin, self).get_form(*args, **kwargs)
        if "authors" in form.base_fields:
            form.base_fields["authors"].queryset = Profile.objects.all()
        return form

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        # Add the creator as a curator if not already an author
        if not obj.authors.filter(id=request.profile.id).exists():
            obj.curators.add(request.profile)


# =============================================================================
# CourseLessonQuiz Admin
# =============================================================================


class CourseLessonQuizForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super(CourseLessonQuizForm, self).__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["lesson"].disabled = True
            self.fields["quiz"].disabled = True

    class Meta:
        widgets = {
            "lesson": AdminHeavySelect2Widget(
                data_view="course_lesson_select2", attrs={"style": "width: 100%"}
            ),
            "quiz": AdminHeavySelect2Widget(
                data_view="quiz_select2", attrs={"style": "width: 100%"}
            ),
        }


class CourseLessonQuizAdmin(CompareVersionAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    list_display = [
        "lesson",
        "quiz",
        "max_attempts",
        "points",
        "order",
        "is_visible",
        "is_result_hidden",
    ]
    list_display_links = ["lesson", "quiz"]
    list_filter = ("is_visible", "is_result_hidden")
    search_fields = ("lesson__title", "quiz__title", "quiz__code")
    form = CourseLessonQuizForm
    ordering = ["lesson", "order"]


class QuizPaperRecordsAdmin(admin.ModelAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Read-only here, but they go with the quiz, lesson or contest that is
        # being deleted: Django asks this for every row of the cascade.
        page = getattr(request.resolver_match, "url_name", None) or ""
        return obj is not None and not page.startswith(
            f"judge_{self.opts.model_name}_"
        )


class QuizPaperBankItemAdmin(QuizPaperRecordsAdmin):
    list_display = ("title", "bank_kind", "subject", "topic", "owner", "updated_at")
    list_filter = ("kind", "subject")
    search_fields = ("title", "subject", "topic", "tags", "owner__user__username")
    fields = (
        "title",
        "bank_kind",
        "subject",
        "topic",
        "tags",
        "owner",
        "updated_at",
        "bank_preview",
    )
    readonly_fields = fields

    def get_queryset(self, request):
        queryset = (
            super().get_queryset(request).select_related("owner__user").defer("data")
        )
        return (
            queryset
            if request.user.is_superuser
            else queryset.filter(owner=request.profile)
        )

    @admin.display(description="Dạng mục", ordering="kind")
    def bank_kind(self, obj):
        return KINDS.get(obj.kind, "Cụm ngữ liệu")

    @admin.display(description="Nội dung đã lưu")
    def bank_preview(self, obj):
        return format_html_join(
            "",
            "<p><strong>{}</strong> · {}<br>{}<br>Đáp án {}</p>",
            (
                (
                    q.get("id", ""),
                    KINDS.get(q.get("kind"), ""),
                    q.get("body", ""),
                    format_key(q) or "—",
                )
                for section in obj.data.get("sections", [])
                for group in section.get("groups", [])
                for q in group.get("questions", [])
            ),
        )


class QuizPaperVersionAdmin(QuizPaperRecordsAdmin):
    list_display = ("quiz", "number", "question_count", "total", "created")
    search_fields = (
        "quiz__title",
        "quiz__code",
        "quiz__subject",
        "quiz__topic",
        "quiz__tags",
    )
    fields = ("quiz", "number", "question_count", "total", "created")
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("quiz").defer("data")


class QuizPaperDeliveryAdmin(QuizPaperRecordsAdmin):
    list_display = ("version_label", "delivery_context", "time_limit")
    search_fields = (
        "version__quiz__title",
        "version__quiz__code",
        "lesson__lesson__title",
        "contest__contest__name",
    )
    fields = ("version_label", "delivery_context", "time_limit", "management_links")
    readonly_fields = fields

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("version__quiz", "lesson__lesson", "contest__contest")
            .defer("version__data")
        )

    @admin.display(description="Đề và phiên bản", ordering="version__quiz__title")
    def version_label(self, obj):
        return format_html(
            '<a href="{}">{} · bản {}</a>',
            reverse("admin:judge_quizpaperversion_change", args=[obj.version_id]),
            obj.version.quiz.title,
            obj.version.number,
        )

    @admin.display(description="Bối cảnh giao bài")
    def delivery_context(self, obj):
        if obj.lesson_id:
            return "Bài học · " + obj.lesson.lesson.title
        if obj.contest_id:
            return "Kỳ thi · " + obj.contest.contest.name
        return "Luyện tập"

    @admin.display(description="Thao tác nghiệp vụ")
    def management_links(self, obj):
        return format_html(
            '<a href="{}">Quy tắc và gia hạn</a> · <a href="{}">Thống kê lần giao</a>',
            reverse("paper_delivery_rules", args=[obj.version.quiz.code, obj.pk]),
            reverse("paper_stats", args=[obj.version.quiz.code])
            + f"?delivery={obj.pk}",
        )


# =============================================================================
# QuizAttempt Admin
# =============================================================================


class QuizAnswerInline(admin.TabularInline):
    model = QuizAnswer
    extra = 0
    fields = (
        "question",
        "answer",
        "is_correct",
        "points",
        "partial_credit",
        "graded_at",
    )
    readonly_fields = ("question", "answer", "graded_at")
    ordering = ("question__id",)
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class QuizAttemptAdmin(CompareVersionAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    list_display = [
        "id",
        "user_link",
        "quiz_link",
        "attempt_number",
        "start_time",
        "end_time",
        "is_submitted",
        "score",
        "max_score",
    ]
    list_display_links = ["id"]
    list_filter = ("is_submitted", "quiz")
    search_fields = (
        "user__user__username",
        "quiz__title",
        "quiz__code",
    )
    readonly_fields = (
        "user",
        "quiz",
        "contest_participation",
        "lesson_quiz",
        "attempt_number",
        "start_time",
        "time_limit_minutes",
    )
    ordering = ["-start_time"]
    date_hierarchy = "start_time"
    inlines = [QuizAnswerInline]

    def get_inline_instances(self, request, obj=None):
        if obj and obj.quiz.is_sectioned:
            return []
        return super().get_inline_instances(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj and obj.quiz.is_sectioned:
            return (
                *self.readonly_fields,
                "score",
                "max_score",
                "end_time",
                "is_submitted",
                "paper_grading",
            )
        return self.readonly_fields

    @admin.display(description="Bài làm có phiên bản")
    def paper_grading(self, obj):
        session = getattr(obj, "paper_session", None)
        if obj.is_submitted and session:
            return format_html(
                '<a href="{}">Mở bài và điểm từng câu</a>',
                reverse("paper_manual", args=[obj.quiz.code, session.pk]),
            )
        return "Lượt đang làm. Điểm có sau khi nộp."

    def user_link(self, obj):
        url = reverse("admin:judge_profile_change", args=[obj.user.id])
        return format_html('<a href="{}">{}</a>', url, obj.user.user.username)

    user_link.short_description = _("User")
    user_link.admin_order_field = "user__user__username"

    def quiz_link(self, obj):
        url = reverse("admin:judge_quiz_change", args=[obj.quiz.id])
        return format_html('<a href="{}">{}</a>', url, obj.quiz.title)

    quiz_link.short_description = _("Quiz")
    quiz_link.admin_order_field = "quiz__title"

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "user__user", "quiz", "contest_participation", "lesson_quiz"
            )
        )


# =============================================================================
# QuizAnswer Admin
# =============================================================================


class QuizAnswerFileInline(admin.TabularInline):
    model = QuizAnswerFile
    extra = 0
    fields = ("file", "original_filename", "uploaded_at")
    readonly_fields = ("uploaded_at",)


class QuizAnswerAdmin(CompareVersionAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    list_display = [
        "id",
        "attempt_link",
        "question_link",
        "answer_preview",
        "is_correct",
        "points",
        "graded_at",
    ]
    list_display_links = ["id"]
    list_filter = ("is_correct", "question__question_type")
    search_fields = (
        "attempt__user__user__username",
        "question__title",
        "answer",
    )
    readonly_fields = ("attempt", "question", "answered_at")
    ordering = ["-answered_at"]
    inlines = [QuizAnswerFileInline]

    def attempt_link(self, obj):
        url = reverse("admin:judge_quizattempt_change", args=[obj.attempt.id])
        return format_html('<a href="{}">{}</a>', url, str(obj.attempt))

    attempt_link.short_description = _("Attempt")

    def question_link(self, obj):
        url = reverse("admin:judge_quizquestion_change", args=[obj.question.id])
        return format_html('<a href="{}">{}</a>', url, obj.question.title)

    question_link.short_description = _("Question")

    def answer_preview(self, obj):
        answer = obj.answer
        if len(answer) > 50:
            return answer[:50] + "..."
        return answer

    answer_preview.short_description = _("Answer")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("attempt__user__user", "attempt__quiz", "question")
        )


# =============================================================================
# QuizAnswerFile Admin
# =============================================================================


class QuizAnswerFileAdmin(admin.ModelAdmin):
    change_list_template = "admin/judge/quiz/change_list.html"
    list_display = ["id", "answer", "original_filename", "get_file_size", "uploaded_at"]
    list_display_links = ["id", "original_filename"]
    search_fields = ("original_filename", "answer__attempt__user__user__username")
    readonly_fields = ("uploaded_at",)
    ordering = ["-uploaded_at"]

    def get_queryset(self, request):
        return (
            super().get_queryset(request).select_related("answer__attempt__user__user")
        )
