"""Serve a reviewed interactive figure inside its sandbox.

The response carries ``Content-Security-Policy: sandbox allow-scripts`` plus a
deny-by-default policy. Even opened directly in a tab, the document therefore
runs in an opaque origin: no cookies, storage or same-origin DOM of the site,
no network (connect-src 'none'), no forms, popups or top navigation. The
embedding <iframe> repeats the sandbox (resources/content-widget.js).

Readers only ever get the approved revision, and only while
settings.CONTENT_WIDGETS_ENABLED is on and the widget is enabled. Staff with
change permission may load the current revision to review it.
"""

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_safe

from judge.models import ContentWidget

WIDGET_CSP = "; ".join(
    [
        "sandbox allow-scripts",
        "default-src 'none'",
        "script-src 'unsafe-inline'",
        "style-src 'unsafe-inline'",
        "img-src data: blob:",
        "font-src data:",
        "media-src data: blob:",
        "worker-src blob:",
        "connect-src 'none'",
        "frame-src 'none'",
        "child-src blob:",
        "manifest-src 'none'",
        "form-action 'none'",
        "base-uri 'none'",
        "frame-ancestors 'self'",
    ]
)

PERMISSIONS_POLICY = ", ".join(
    "%s=()" % feature
    for feature in (
        "camera",
        "microphone",
        "geolocation",
        "payment",
        "usb",
        "serial",
        "bluetooth",
        "display-capture",
        "clipboard-read",
        "publickey-credentials-get",
    )
)

# Reports the document height to the embedding page, which validates the
# sender window and clamps the value. Nothing else crosses the frame boundary.
RESIZE_SCRIPT = (
    "<script>(function(){var p=window.parent;if(!p||p===window)return;"
    "var last=0,t=null;function send(){t=null;"
    "var h=Math.ceil(document.documentElement.scrollHeight);"
    "if(Math.abs(h-last)<2)return;last=h;"
    "p.postMessage({type:'hncode-widget:resize',height:h},'*');}"
    "function q(){if(!t)t=setTimeout(send,100);}"
    "if(window.ResizeObserver){new ResizeObserver(q).observe(document.documentElement);}"
    "window.addEventListener('load',q);q();})();</script>"
)


def widget_document(html):
    lower = html.lower()
    cut = lower.rfind("</body>")
    if cut < 0:
        return html + RESIZE_SCRIPT
    return html[:cut] + RESIZE_SCRIPT + html[cut:]


@require_safe
@xframe_options_sameorigin
def widget_frame(request, slug, revision):
    widget = get_object_or_404(ContentWidget, slug=slug)
    reviewer = request.user.is_authenticated and request.user.has_perm(
        "judge.change_contentwidget"
    )
    published = (
        getattr(settings, "CONTENT_WIDGETS_ENABLED", False)
        and widget.is_published
        and revision == widget.approved_revision
    )
    preview = reviewer and revision == widget.revision
    if not (published or preview):
        raise Http404()

    response = HttpResponse(
        widget_document(widget.html), content_type="text/html; charset=utf-8"
    )
    response["Content-Security-Policy"] = WIDGET_CSP
    response["Permissions-Policy"] = PERMISSIONS_POLICY
    response["Referrer-Policy"] = "no-referrer"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    # Approved revisions are immutable but may be switched off at any time, so
    # keep caching short; review previews are never cached.
    response["Cache-Control"] = "private, max-age=300" if published else "no-store"
    return response
