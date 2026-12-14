from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse, reverse_lazy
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
    someone with the approve permission approves it again. Approval happens
    on the change page and names the revision the reviewer had in front of
    them, and the SHA-256 of the HTML they saw; approval is refused unless
    the stored HTML still has that hash. Reverting from the history view is
    disabled: django-reversion writes a snapshot raw (bypassing save()), which
    would restore approval and kill-switch state and reuse revision numbers.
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
        "fingerprint",
        "usage",
        "sandbox_preview",
        "approve_button",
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
                    "fingerprint",
                    "author",
                    "usage",
                )
            },
        ),
    )
    actions = ("disable_widgets", "enable_widgets")

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None or not self.has_approve_permission(request):
            return fieldsets
        # The approve button sits next to the sandbox preview it refers to.
        result = []
        for name, options in fieldsets:
            fields = tuple(options["fields"])
            if "sandbox_preview" in fields:
                fields += ("approve_button",)
            result.append((name, dict(options, fields=fields)))
        return result

    def get_urls(self):
        info = self.model._meta.app_label, self.model._meta.model_name
        return [
            path(
                "<path:object_id>/approve/<int:revision>/<str:sha256>/",
                self.admin_site.admin_view(self.approve_view),
                name="%s_%s_approve" % info,
            ),
        ] + super().get_urls()

    @admin.display(description=_("SHA-256 of the HTML"))
    def fingerprint(self, obj):
        return obj.html_sha256() if obj.pk else "-"

    @admin.display(description=_("approve"))
    def approve_button(self, obj):
        if not obj.pk:
            return "-"
        if obj.is_approved:
            return gettext("Revision %d is approved.") % obj.revision
        url = reverse(
            "admin:judge_contentwidget_approve",
            args=[obj.pk, obj.revision, obj.html_sha256()],
        )
        # formaction posts this page's form (and its CSRF token) to the approve
        # view, which only reads the revision and hash in the URL.
        return format_html(
            '<button type="submit" class="button" formaction="{}" formnovalidate>'
            "{}</button> <code>sha256 {}…</code>",
            url,
            gettext("Approve revision %d as previewed above") % obj.revision,
            obj.html_sha256()[:16],
        )

    def approve_view(self, request, object_id, revision, sha256):
        if request.method != "POST" or not self.has_approve_permission(request):
            raise PermissionDenied
        profile = getattr(request, "profile", None) or getattr(
            request.user, "profile", None
        )
        with transaction.atomic():
            widget = get_object_or_404(
                ContentWidget.objects.select_for_update(), pk=object_id
            )
            # Bound to exactly what the reviewer had in front of them: the
            # revision number and the hash of its HTML.
            updated = widget.revision == revision and widget.html_sha256() == sha256
            if updated:
                widget.approved_revision = revision
                widget.approved_sha256 = sha256
                widget.approved_by = profile
                widget.approved_at = timezone.now()
                widget.save(
                    update_fields=[
                        "approved_revision",
                        "approved_sha256",
                        "approved_by",
                        "approved_at",
                    ]
                )
        widget.refresh_from_db()
        if updated:
            self.log_change(
                request,
                widget,
                "Approved revision %d (sha256 %s)" % (revision, widget.html_sha256()),
            )
            self.message_user(
                request, gettext("Approved revision %d.") % revision, messages.SUCCESS
            )
        else:
            self.message_user(
                request,
                gettext(
                    "Not approved: the code changed after you opened the page (now "
                    "revision %d). Review it again."
                )
                % widget.revision,
                messages.ERROR,
            )
        return redirect("admin:judge_contentwidget_change", widget.pk)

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
        if (
            change
            and obj.is_enabled
            and "is_enabled" in form.changed_data
            and not self.has_approve_permission(request)
        ):
            # Anyone who may edit may switch a widget off; switching it back on
            # is a review decision.
            obj.is_enabled = False
            self.message_user(
                request,
                gettext("Only a reviewer can turn a disabled widget back on."),
                messages.WARNING,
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

    def revision_view(self, request, object_id, version_id, extra_context=None):
        raise PermissionDenied

    def recover_view(self, request, version_id, extra_context=None):
        raise PermissionDenied

    def recoverlist_view(self, request, extra_context=None):
        raise PermissionDenied

    def has_approve_permission(self, request):
        return request.user.has_perm("judge.approve_contentwidget")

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
