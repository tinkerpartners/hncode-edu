from django.contrib import admin
from django.urls import reverse_lazy
from django.forms import ModelForm

from judge.forms import ParticipationSettingsForm
from judge.models import CourseRole
from judge.widgets import (
    AdminHeavySelect2MultipleWidget,
    AdminHeavySelect2Widget,
    HeavyPreviewAdminPageDownWidget,
    AdminSelect2Widget,
)


class CourseRoleInlineForm(ModelForm):
    class Meta:
        widgets = {
            "user": AdminHeavySelect2Widget(
                data_view="profile_select2", attrs={"style": "width: 100%"}
            ),
            "role": AdminSelect2Widget,
        }


class CourseRoleInline(admin.TabularInline):
    model = CourseRole
    extra = 1
    form = CourseRoleInlineForm


class CourseForm(ParticipationSettingsForm):
    class Meta:
        widgets = {
            "organizations": AdminHeavySelect2MultipleWidget(
                data_view="organization_select2"
            ),
            "about": HeavyPreviewAdminPageDownWidget(
                preview=reverse_lazy("blog_preview")
            ),
        }


class CourseAdmin(admin.ModelAdmin):
    prepopulated_fields = {"slug": ("name",)}
    inlines = [
        CourseRoleInline,
    ]
    exclude = ("is_public", "is_open", "is_suspended")
    list_display = (
        "name",
        "is_featured",
        "featured_order",
        "is_public",
        "is_open",
        "is_suspended",
    )
    list_editable = ("is_featured", "featured_order")
    list_filter = ("is_featured", "is_suspended", "is_public", "is_open", "tags")
    search_fields = ("name", "slug")
    autocomplete_fields = ("tags",)
    form = CourseForm

    # Only superusers decide what is featured and in which order.
    SUPERUSER_FIELDS = ("is_featured", "featured_order")

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        return (
            fields if request.user.is_superuser else (*fields, *self.SUPERUSER_FIELDS)
        )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name in self.SUPERUSER_FIELDS and not request.user.is_superuser:
            kwargs["disabled"] = True
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class CourseTagAdmin(admin.ModelAdmin):
    # `order` sorts the chips of the course filter bar; `is_listed` hides one.
    list_display = ("name", "kind", "order", "is_listed", "slug")
    list_editable = ("order", "is_listed")
    list_filter = ("kind", "is_listed")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}


class CourseTagOrderAdmin(admin.ModelAdmin):
    """Order of courses inside one exam; normally set from the course list."""

    list_display = ("tag", "course", "order")
    list_editable = ("order",)
    list_filter = ("tag",)
    list_select_related = ("tag", "course")
    search_fields = ("course__name", "course__slug", "tag__name")
    autocomplete_fields = ("tag", "course")


class CourseLessonPrerequisiteAdmin(admin.ModelAdmin):
    list_display = (
        "course",
        "source_order",
        "target_order",
        "required_percentage",
    )
    list_filter = ("course",)
    search_fields = ("course__name",)
    ordering = ("course", "target_order", "source_order")


class CourseLessonProgressAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "lesson",
        "is_unlocked",
        "percentage",
    )
    list_filter = ("is_unlocked", "lesson__course")
    search_fields = ("user__user__username", "lesson__title")
    ordering = ("lesson__course", "lesson__order", "user")
    raw_id_fields = ("user", "lesson")
