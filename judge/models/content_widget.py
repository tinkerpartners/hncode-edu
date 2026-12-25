"""Reviewed interactive figures that Markdown content can reference.

A widget is one self-contained HTML document (markup, CSS and JS inline). It
never runs in the site's DOM: readers start it on demand inside an
``<iframe sandbox="allow-scripts">`` whose document is served by
``judge.views.content_widget`` with a CSP ``sandbox`` header, so it gets an
opaque origin with no access to cookies, storage, the parent page or the
network. See docs/content/ for the full policy.

Editing the HTML bumps ``revision``; only the revision a reviewer approved is
ever served to readers, so changed code always needs a fresh review.
"""

import hashlib

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from judge.models.profile import Profile

__all__ = ["ContentWidget"]

WIDGET_HTML_MAX_BYTES = 512 * 1024


class ContentWidget(models.Model):
    slug = models.CharField(
        max_length=64,
        unique=True,
        verbose_name=_("slug"),
        validators=[
            RegexValidator(
                r"^[a-z0-9][a-z0-9_-]{0,63}$",
                _("Lowercase letters, digits, '-' and '_' only."),
            )
        ],
        help_text=_(
            "Referenced from Markdown as a ```widget fence containing this slug."
        ),
    )
    title = models.CharField(max_length=200, verbose_name=_("title"))
    description = models.TextField(
        blank=True, verbose_name=_("notes"), help_text=_("For reviewers; not shown.")
    )
    html = models.TextField(
        verbose_name=_("HTML document"),
        help_text=_(
            "One self-contained HTML document with inline <style> and <script>. "
            "It runs in a sandbox: no network, no cookies, no access to the page."
        ),
    )
    fallback = models.TextField(
        blank=True,
        verbose_name=_("static fallback (Markdown)"),
        help_text=_(
            "Shown in place of the widget until a reader runs it, on pages where "
            "interactive figures are off, and in print."
        ),
    )
    height = models.PositiveIntegerField(
        default=400,
        validators=[MinValueValidator(80), MaxValueValidator(2000)],
        verbose_name=_("initial height (px)"),
    )
    is_enabled = models.BooleanField(
        default=True,
        verbose_name=_("enabled"),
        help_text=_("Off: every page shows the fallback only (kill switch)."),
    )
    revision = models.PositiveIntegerField(default=1, editable=False)
    approved_revision = models.PositiveIntegerField(
        null=True, blank=True, editable=False, verbose_name=_("approved revision")
    )
    approved_by = models.ForeignKey(
        Profile,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
        verbose_name=_("approved by"),
    )
    approved_at = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name=_("approved at")
    )
    # What was actually reviewed. The revision number only names it (and
    # busts caches); approval holds only while the HTML still has this hash.
    approved_sha256 = models.CharField(
        max_length=64, blank=True, default="", editable=False
    )
    author = models.ForeignKey(
        Profile,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
        verbose_name=_("author"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("interactive figure")
        verbose_name_plural = _("interactive figures")
        permissions = (("approve_contentwidget", "Approve interactive figures"),)

    def __str__(self):
        return "%s (%s)" % (self.title, self.slug)

    def clean(self):
        super().clean()
        if len((self.html or "").encode("utf-8")) > WIDGET_HTML_MAX_BYTES:
            raise ValidationError(
                {"html": _("The HTML document is larger than 512 KB.")}
            )

    APPROVAL_FIELDS = (
        "approved_revision",
        "approved_by_id",
        "approved_at",
        "approved_sha256",
    )

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if not self.pk or update_fields is not None:
            if self.pk and "html" in update_fields:
                raise ValueError("Save the widget HTML with a full save().")
            return super().save(*args, **kwargs)
        with transaction.atomic():
            # Locked, so two overlapping saves are numbered one after the other.
            current = (
                type(self)
                .objects.select_for_update()
                .filter(pk=self.pk)
                .values("html", "revision", *self.APPROVAL_FIELDS)
                .first()
            )
            if current is not None:
                # A full save (the admin form) must not overwrite a review made
                # meanwhile with the values it loaded earlier: approval is
                # only ever written by the approve view.
                for field in self.APPROVAL_FIELDS:
                    setattr(self, field, current[field])
                self.revision = current["revision"]
                if current["html"] != self.html:
                    self.revision += 1  # new code, new review
            super().save(*args, **kwargs)

    def html_sha256(self):
        return hashlib.sha256((self.html or "").encode("utf-8")).hexdigest()

    @property
    def is_approved(self):
        return (
            self.approved_revision is not None
            and self.approved_revision == self.revision
            and bool(self.approved_sha256)
            and self.approved_sha256 == self.html_sha256()
        )

    @property
    def is_published(self):
        return self.is_enabled and self.is_approved

    def frame_url(self, revision=None):
        return reverse(
            "content_widget_frame",
            args=[self.slug, revision or self.approved_revision or self.revision],
        )
