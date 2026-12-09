from django import forms
from django.contrib import admin, messages
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_lazy as _
from reversion.admin import VersionAdmin

from judge.models import ContentWidget
from judge.widgets import HeavyPreviewAdminPageDownWidget


class ContentWidgetForm(forms.ModelForm):
    class Meta:
        model = ContentWidget
        fields = (
            "slug",
            "title",
            "description",
            "html",
            "fallback",
            "height",
            "is_enabled",
        )
        widgets = {
            "html": forms.Textarea(
                attrs={
                    "rows": 30,
                    "spellcheck": "false",
                    "style": "width: 100%; font-family: monospace; font-size: 13px;",
                }
            ),
        }
        if HeavyPreviewAdminPageDownWidget is not None:
            widgets["fallback"] = HeavyPreviewAdminPageDownWidget(
                preview=reverse_lazy("blog_preview")
            )


@admin.register(ContentWidget)
class ContentWidgetAdmin(VersionAdmin):
    """Write, review and switch off interactive figures.

    Editing the HTML creates a new revision that readers do not see until
    someone with the approve permission approves it again.
    """

    form = ContentWidgetForm
    list_display = (
        "slug",
        "title",
        "revision",
        "approval_state",
        "is_enabled",
        "updated_at",
    )
    list_filter = ("is_enabled",)
    search_fields = ("slug", "title")
    readonly_fields = (
        "revision",
        "approved_revision",
        "approved_by",
        "approved_at",
        "author",
        "usage",
        "sandbox_preview",
    )
    fieldsets = (
        (None, {"fields": ("slug", "title", "description", "is_enabled", "height")}),
        (_("Code"), {"fields": ("html", "sandbox_preview")}),
        (_("Static fallback"), {"fields": ("fallback",)}),
        (
            _("Review"),
            {
                "fields": (
                    "revision",
                    "approved_revision",
                    "approved_by",
                    "approved_at",
                    "author",
                    "usage",
                )
            },
        ),
    )
    actions = ("approve_current_revision", "disable_widgets", "enable_widgets")

    @admin.display(description=_("review"))
    def approval_state(self, obj):
        if obj.is_approved:
            return gettext("approved")
        if obj.approved_revision:
            return gettext("changed since approval (r%d)") % obj.approved_revision
        return gettext("not reviewed")

    @admin.display(description=_("usage"))
    def usage(self, obj):
        return format_html("<code>```widget<br>{}<br>```</code>", obj.slug or "slug")

    @admin.display(description=_("sandbox preview (current revision)"))
    def sandbox_preview(self, obj):
        if not obj.pk:
            return gettext("Save first to preview.")
        return format_html(
            '<iframe sandbox="allow-scripts" referrerpolicy="no-referrer" src="{}" '
            'style="width:100%;height:{}px;border:1px solid #ccc;background:#fff"></iframe>',
            obj.frame_url(obj.revision),
            obj.height,
        )

    def save_model(self, request, obj, form, change):
        if not change and obj.author_id is None:
            obj.author = getattr(request, "profile", None) or getattr(
                request.user, "profile", None
            )
        was_approved = (
            change
            and ContentWidget.objects.filter(
                pk=obj.pk, approved_revision__isnull=False
            ).exists()
        )
        super().save_model(request, obj, form, change)
        if was_approved and not obj.is_approved:
            self.message_user(
                request,
                gettext(
                    "The code changed: revision %d is not shown to readers until it "
                    "is approved again."
                )
                % obj.revision,
                messages.WARNING,
            )

    def has_approve_permission(self, request):
        return request.user.has_perm("judge.approve_contentwidget")

    @admin.action(
        description=_("Approve the current revision"), permissions=("approve",)
    )
    def approve_current_revision(self, request, queryset):
        profile = getattr(request, "profile", None) or getattr(
            request.user, "profile", None
        )
        count = 0
        for widget in queryset:
            widget.approved_revision = widget.revision
            widget.approved_by = profile
            widget.approved_at = timezone.now()
            widget.save(
                update_fields=["approved_revision", "approved_by", "approved_at"]
            )
            self.log_change(
                request, widget, "Approved revision %d" % widget.approved_revision
            )
            count += 1
        self.message_user(request, gettext("Approved %d widget(s).") % count)

    @admin.action(
        description=_("Disable (show fallback only)"), permissions=("change",)
    )
    def disable_widgets(self, request, queryset):
        for widget in queryset:
            widget.is_enabled = False
            widget.save(update_fields=["is_enabled"])
            self.log_change(request, widget, "Disabled")

    @admin.action(description=_("Enable"), permissions=("approve",))
    def enable_widgets(self, request, queryset):
        for widget in queryset:
            widget.is_enabled = True
            widget.save(update_fields=["is_enabled"])
            self.log_change(request, widget, "Enabled")
