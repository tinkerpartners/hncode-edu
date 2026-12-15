"""Content system V1: profiles, HTML mode, SVG figures and sandboxed widgets.

See docs/content/BAO_CAO_V1.md for the policy these tests pin down.
"""

import base64
import os
import re
import time
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from judge.markdown import _extract_html_mode_svgs, _new_stash, markdown
from judge.models import ContentWidget, Language, Profile
from judge.views.content_widget import RESIZE_SCRIPT, widget_document

LEGACY_STATEMENT = r"""Cho dãy $a_1, a_2, \ldots, a_n$. Tính $\sum a_i$.

!!! question "Yêu cầu"
    In ra tổng của dãy.

???+ note "Giới hạn"
    - $1 \le n \le 10^5$

#### Input

- Dòng đầu chứa $n$.

#### Scoring

| Subtask | Điểm |
|---|---|
| 1 | 50 |

```sample
3
1 2 3
```

$$
S = \sum_{i=1}^{n} a_i
$$
"""

SVG = (
    '<svg viewBox="0 0 120 40" width="120" height="40">'
    "<title>Hai con trỏ</title>"
    '<rect x="0" y="0" width="40" height="40" fill="#cde"/>'
    "<script>alert(1)</script>"
    "</svg>"
)


def rich(value):
    return markdown(value, profile="rich")


def _decoded_svgs(html):
    return [
        base64.b64decode(m).decode("utf-8")
        for m in re.findall(r'src="data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)"', html)
    ]


class LegacyMarkdownTest(SimpleTestCase):
    """The default profile must keep rendering existing statements as before."""

    def test_legacy_dialect_still_renders(self):
        html = markdown(LEGACY_STATEMENT)
        self.assertIn('class="admonition question"', html)
        self.assertIn("<details", html)
        self.assertIn('class="no-border', html)  # ```sample
        self.assertIn('class="arithmatex"', html)
        self.assertIn("<table>", html)
        self.assertNotIn("<script", html)

    def test_profile_argument_is_optional_and_identical_for_plain_text(self):
        self.assertEqual(
            markdown(LEGACY_STATEMENT), markdown(LEGACY_STATEMENT, profile="basic")
        )


class BasicProfileUnchangedTest(SimpleTestCase):
    """basic is the pre-V1 renderer: none of the V1 syntax is active there."""

    def test_svg_fence_is_a_code_block(self):
        html = markdown("x\n\n```svg\nsource\n```\n")
        self.assertIn("<pre><span></span><code>source", html)
        self.assertNotIn("md-svg", html)
        self.assertNotIn("data:image", html)

    def test_html_marker_is_ignored(self):
        html = markdown("<!-- format: html -->\na *b*")
        self.assertIn("<em>b</em>", html)

    def test_layout_css_is_dropped(self):
        html = markdown('<div style="display:flex;gap:8px">x</div>')
        self.assertIn("display:flex", html)
        self.assertNotIn("gap", html)


class SanitizerTest(SimpleTestCase):
    VECTORS = [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        '<a href="javascript:alert(1)">x</a>',
        '<iframe src="https://evil.example/"></iframe>',
        '<div style="background:url(https://evil.example/t.png)">x</div>',
        '<svg onload="alert(1)"><circle r="3"/></svg>',
        '<object data="x.swf"></object>',
        '<form action="https://evil.example/"><input name="q"></form>',
        "<style>body{display:none}</style>",
    ]

    def _assert_inert(self, html):
        lowered = html.lower()
        self.assertNotIn("<script", lowered)
        self.assertNotRegex(lowered, r"<[^>]+\son\w+\s*=")
        self.assertNotIn("javascript:", lowered)
        self.assertNotIn("<object", lowered)
        self.assertNotIn("<form", lowered)
        self.assertNotIn("<style", lowered)
        self.assertNotIn("evil.example/t.png", lowered)
        self.assertNotIn('<iframe src="https://evil.example', lowered)

    def test_markdown_vectors(self):
        for vector in self.VECTORS:
            with self.subTest(vector=vector):
                self._assert_inert(markdown(vector, profile="rich"))

    def test_html_mode_vectors(self):
        for vector in self.VECTORS:
            with self.subTest(vector=vector):
                self._assert_inert(
                    markdown("<!-- format: html -->\n" + vector, profile="rich")
                )


class HtmlModeTest(SimpleTestCase):
    def test_marker_skips_markdown_processing(self):
        src = "<!-- format: html -->\n<p>a *b*\nc</p>\n\n    <p>indented</p>"
        html = rich(src)
        self.assertIn("a *b*", html)  # no emphasis
        self.assertNotIn("<br", html)  # no nl2br
        self.assertNotIn("<pre", html)  # indentation is not a code block
        self.assertNotIn("format: html", html)

    def test_without_marker_markdown_applies(self):
        self.assertIn("<em>b</em>", rich("<p>x</p>\n\na *b*"))

    def test_marker_must_be_first(self):
        html = rich("text\n<!-- format: html -->\na *b*")
        self.assertIn("<em>b</em>", html)

    def test_inline_svg_becomes_image(self):
        html = rich("<!-- format: html -->\n<div>" + SVG + "</div>")
        self.assertNotIn("<svg", html)
        (svg,) = _decoded_svgs(html)
        self.assertIn('viewBox="0 0 120 40"', svg)  # case preserved

    def test_allowed_inline_style_kept(self):
        html = rich('<!-- format: html -->\n<div style="color: red">x</div>')
        self.assertIn("color: red", html)


class SvgFenceTest(SimpleTestCase):
    def test_svg_fence_becomes_data_image(self):
        html = rich("Trước\n\n```svg\n" + SVG + "\n```\n\nSau")
        self.assertIn('<figure class="md-svg">', html)
        self.assertNotIn("<svg", html)
        self.assertNotIn("<script", html)
        (svg,) = _decoded_svgs(html)
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', svg)
        self.assertIn('alt="Hai con trỏ"', html)
        self.assertNotIn("<p><figure", html)

    def test_existing_xmlns_not_duplicated(self):
        src = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"></svg>'
        (svg,) = _decoded_svgs(rich("```svg\n" + src + "\n```"))
        self.assertEqual(svg.count("xmlns="), 1)

    @override_settings(CONTENT_SVG_MAX_BYTES=100)
    def test_size_limit(self):
        html = rich("```svg\n<svg>" + "x" * 200 + "</svg>\n```")
        self.assertIn("md-svg-error", html)
        self.assertEqual(_decoded_svgs(html), [])

    def test_doctype_rejected(self):
        html = rich('```svg\n<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>\n```')
        self.assertIn("md-svg-error", html)

    def test_not_an_svg(self):
        self.assertIn("md-svg-error", rich("```svg\nhello\n```"))

    def test_svg_inside_indented_code_is_literal(self):
        html = rich("    ```svg\n    <svg></svg>\n    ```")
        self.assertIn("&lt;svg&gt;", html)
        self.assertEqual(_decoded_svgs(html), [])

    def test_forged_placeholder_is_not_replaced(self):
        html = rich('<div id="hnc-000000000000-0"></div>\n\n```svg\n' + SVG + "\n```")
        self.assertEqual(len(_decoded_svgs(html)), 1)
        self.assertIn('id="hnc-000000000000-0"', html)

    def test_large_nested_input_is_linear(self):
        # Review of #209: the first version rescanned the tail for every
        # nested <svg>, O(n^2). One pass over 200k tags must stay fast.
        source = "<svg>" * 200000 + "</svg>"
        started = time.monotonic()
        _extract_html_mode_svgs(source, _new_stash())
        self.assertLess(time.monotonic() - started, 2.0)

    def test_html_mode_document_size_cap(self):
        with self.settings(CONTENT_HTML_MODE_MAX_CHARS=100):
            html = rich("<!-- format: html -->\na *b*" + " " * 200)
        self.assertIn("<em>b</em>", html)  # rendered as Markdown instead

    @override_settings(CONTENT_SVG_MAX_PER_PAGE=2)
    def test_inline_svg_count_cap(self):
        html = rich("<!-- format: html -->\n" + SVG * 3)
        self.assertEqual(len(_decoded_svgs(html)), 2)

    def test_unclosed_and_stray_tags(self):
        html = rich("<!-- format: html -->\n</svg>" + SVG + "<svg><rect/>")
        self.assertEqual(len(_decoded_svgs(html)), 1)

    def test_offsets_survive_length_changing_case(self):
        # Review of #209: "İ".lower() is two characters; slicing the original
        # with offsets from a lowercased copy cut the figure apart.
        html = rich("<!-- format: html -->\n" + "İ" * 6 + SVG + "<b>after</b>")
        (svg,) = _decoded_svgs(html)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("<b>after</b>", html)
        self.assertNotIn("<svg", html)

    def test_uppercase_tags(self):
        html = rich("<!-- format: html -->\n" + SVG.replace("svg", "SVG"))
        self.assertEqual(len(_decoded_svgs(html)), 1)

    def test_two_figures(self):
        html = rich("```svg\n" + SVG + "\n```\n\n```svg\n" + SVG + "\n```")
        self.assertEqual(len(_decoded_svgs(html)), 2)


WIDGET_HTML = """<!doctype html><html><body>
<div id="out"></div>
<script>document.getElementById('out').textContent = 'ok';</script>
</body></html>"""


class WidgetBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.language, _ = Language.objects.get_or_create(
            key="PY3",
            defaults={
                "name": "Python 3",
                "short_name": "PY3",
                "common_name": "Python",
                "ace": "python",
                "pygments": "python3",
                "template": "",
            },
        )

    def make_widget(self, approved=True, **kwargs):
        fields = {
            "slug": "tram-k-nhom",
            "title": "Đoạn k nhóm gần trạm",
            "html": WIDGET_HTML,
            "fallback": "Hình tĩnh: đoạn **[4, 8, 9]**, chi phí 6.",
        }
        fields.update(kwargs)
        widget = ContentWidget.objects.create(**fields)
        if approved:
            ContentWidget.objects.filter(pk=widget.pk).update(
                approved_revision=widget.revision,
                approved_sha256=widget.html_sha256(),
            )
            widget.refresh_from_db()
        return widget


FENCE = "Minh họa:\n\n```widget\ntram-k-nhom\n```\n"


class WidgetRenderTest(WidgetBase):
    def test_unknown_widget(self):
        html = markdown("```widget\nkhong-co\n```", profile="rich")
        self.assertIn("content-widget-missing", html)
        self.assertNotIn("data-src", html)

    def test_unapproved_widget_is_not_shown(self):
        self.make_widget(approved=False)
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            html = markdown(FENCE, profile="rich")
        self.assertIn("content-widget-missing", html)
        self.assertNotIn("data-src", html)

    def test_basic_profile_does_not_resolve_widgets(self):
        self.make_widget()
        with self.settings(CONTENT_WIDGETS_ENABLED=True), self.assertNumQueries(0):
            html = markdown(FENCE)
        self.assertIn("<pre><span></span><code>tram-k-nhom", html)
        self.assertNotIn("content-widget", html)
        self.assertNotIn("data-src", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("<iframe", html)

    def test_fallback_may_contain_svg(self):
        self.make_widget(fallback="```svg\n" + SVG + "\n```")
        html = markdown(FENCE, profile="rich")
        self.assertEqual(len(_decoded_svgs(html)), 1)

    def test_full_save_keeps_a_concurrent_approval(self):
        widget = self.make_widget(approved=False)
        stale = ContentWidget.objects.get(pk=widget.pk)
        ContentWidget.objects.filter(pk=widget.pk).update(
            approved_revision=1, approved_sha256=widget.html_sha256()
        )
        stale.title = "Sửa tiêu đề"
        stale.save()  # a form loaded before the approval
        stale.refresh_from_db()
        self.assertTrue(stale.is_approved)

    def test_raw_html_change_drops_approval(self):
        # Review of #209: anything writing html without save() (a reversion
        # revert does) keeps the revision number but must not stay approved.
        widget = self.make_widget()
        ContentWidget.objects.filter(pk=widget.pk).update(html="<p>other</p>")
        widget.refresh_from_db()
        self.assertEqual(widget.revision, 1)
        self.assertFalse(widget.is_approved)
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            self.assertIn("content-widget-missing", markdown(FENCE, profile="rich"))

    def test_revision_numbers_come_from_the_database(self):
        widget = self.make_widget()
        first = ContentWidget.objects.get(pk=widget.pk)
        second = ContentWidget.objects.get(pk=widget.pk)
        first.html += "<!-- a -->"
        first.save()
        second.html += "<!-- b -->"
        second.save()
        second.refresh_from_db()
        self.assertEqual(second.revision, 3)
        self.assertFalse(second.is_approved)

    def test_rich_profile_with_kill_switch_off(self):
        self.make_widget()
        with self.settings(CONTENT_WIDGETS_ENABLED=False):
            html = markdown(FENCE, profile="rich")
        self.assertIn("<strong>[4, 8, 9]</strong>", html)
        self.assertNotIn("data-src", html)
        self.assertNotIn("<script", html)

    def test_rich_profile_enabled_is_click_to_run(self):
        widget = self.make_widget()
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            html = markdown(FENCE + "\n" + FENCE, profile="rich")
        self.assertIn('data-src="%s"' % widget.frame_url(), html)
        self.assertIn('class="content-widget-run"', html)
        self.assertNotIn("<iframe", html)  # nothing runs before the click
        self.assertEqual(html.count("content-widget.js"), 1)
        self.assertNotIn("<p><div", html)

    def test_disabled_widget(self):
        self.make_widget(is_enabled=False)
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            html = markdown(FENCE, profile="rich")
        # Kill switch: the reviewed fallback stays, nothing can be started.
        self.assertIn("<strong>[4, 8, 9]</strong>", html)
        self.assertNotIn("data-src", html)
        self.assertNotIn("<script", html)

    def test_code_change_needs_new_review(self):
        widget = self.make_widget()
        self.assertTrue(widget.is_published)
        widget.html = WIDGET_HTML.replace("ok", "changed")
        widget.save()
        widget.refresh_from_db()
        self.assertEqual(widget.revision, 2)
        self.assertFalse(widget.is_published)
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            self.assertIn("content-widget-missing", markdown(FENCE, profile="rich"))

    def test_fallback_or_title_change_keeps_approval(self):
        widget = self.make_widget()
        widget.fallback = "khác"
        widget.title = "Tên mới"
        widget.save()
        widget.refresh_from_db()
        self.assertTrue(widget.is_published)

    def test_widget_inside_fallback_is_not_expanded(self):
        self.make_widget(fallback="```widget\ntram-k-nhom\n```")
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            html = markdown(FENCE, profile="rich")
        self.assertEqual(html.count("data-src="), 1)

    @override_settings(CONTENT_WIDGETS_ENABLED=True, CONTENT_WIDGET_MAX_PER_PAGE=2)
    def test_per_page_limit(self):
        self.make_widget()
        html = markdown(FENCE * 3, profile="rich")
        self.assertEqual(html.count("data-src="), 2)
        self.assertEqual(html.count("content-widget-missing"), 1)

    def test_invalid_slug(self):
        html = markdown('```widget\n"><script>alert(1)</script>\n```', profile="rich")
        self.assertIn("content-widget-missing", html)
        self.assertNotIn("<script", html)

    def test_title_is_escaped(self):
        self.make_widget(title='<img src=x onerror="alert(1)">')
        with self.settings(CONTENT_WIDGETS_ENABLED=True):
            html = markdown(FENCE, profile="rich")
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<img onerror", html)


class WidgetFrameViewTest(WidgetBase):
    def setUp(self):
        self.client = Client()
        self.widget = self.make_widget()
        self.url = self.widget.frame_url()

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_published_widget_headers(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        csp = response["Content-Security-Policy"]
        self.assertTrue(csp.startswith("sandbox allow-scripts;"))
        self.assertNotIn("allow-same-origin", csp)
        for directive in (
            "default-src 'none'",
            "connect-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
            "frame-ancestors 'self'",
        ):
            self.assertIn(directive, csp)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertIn("camera=()", response["Permissions-Policy"])
        body = response.content.decode()
        self.assertIn("hncode-widget:resize", body)
        self.assertLess(
            body.index("hncode-widget:resize"), body.lower().rindex("</body>")
        )

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_disabled_widget_frame_is_404(self):
        self.widget.is_enabled = False
        self.widget.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_kill_switch_off_is_404(self):
        with self.settings(CONTENT_WIDGETS_ENABLED=False):
            self.assertEqual(self.client.get(self.url).status_code, 404)

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_unapproved_revision_is_404_for_readers(self):
        self.widget.html += "<!-- v2 -->"
        self.widget.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(
            self.client.get(self.widget.frame_url(self.widget.revision)).status_code,
            404,
        )

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_wrong_revision_404(self):
        self.assertEqual(self.client.get(self.widget.frame_url(99)).status_code, 404)

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_post_not_allowed(self):
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_reviewer_preview_of_current_revision(self):
        user = User.objects.create_user(username="reviewer", password="pw-12345!")
        Profile.objects.get_or_create(user=user, defaults={"language": self.language})
        user.is_staff = True
        user.save()
        user.user_permissions.add(
            Permission.objects.get(codename="change_contentwidget")
        )
        self.widget.html += "<!-- v2 -->"
        self.widget.save()
        self.client.force_login(user)
        with self.settings(CONTENT_WIDGETS_ENABLED=False):
            response = self.client.get(self.widget.frame_url(self.widget.revision))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertTrue(
            response["Content-Security-Policy"].startswith("sandbox allow-scripts;")
        )

    def test_url_shape_matches_loader_check(self):
        # resources/content-widget.js only accepts this shape.
        self.assertRegex(self.url, r"^/content-widget/[a-z0-9_-]+/\d+/$")


class WidgetDocumentTest(SimpleTestCase):
    def test_script_goes_before_the_last_body_end(self):
        doc = widget_document("<body></body><p>x</p></BODY >")
        self.assertEqual(doc, "<body></body><p>x</p>" + RESIZE_SCRIPT + "</BODY >")

    def test_offset_not_shifted_by_case_mapping(self):
        # "İ".lower() is two characters: offsets from a lowered copy would
        # cut the original one character too late per "İ".
        html = "<body>" + "İ" * 6 + "<p>after</p></body>"
        doc = widget_document(html)
        self.assertEqual(
            doc, "<body>" + "İ" * 6 + "<p>after</p>" + RESIZE_SCRIPT + "</body>"
        )

    def test_without_body_end_appends(self):
        self.assertEqual(widget_document("<p>x</p>"), "<p>x</p>" + RESIZE_SCRIPT)


class ExampleFilesTest(WidgetBase):
    """The examples in docs/content/examples/ must render as documented."""

    EXAMPLES = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "docs",
        "content",
        "examples",
    )

    def read(self, name):
        with open(os.path.join(self.EXAMPLES, name), encoding="utf-8") as f:
            return f.read()

    @override_settings(CONTENT_WIDGETS_ENABLED=True)
    def test_solution_example(self):
        self.make_widget(
            html=self.read("tram-k-nhom.html"),
            fallback=self.read("tram-k-nhom.fallback.md"),
        )
        html = markdown(self.read("sol-hai-con-tro.md"), profile="rich")
        self.assertEqual(len(_decoded_svgs(html)), 1)
        self.assertIn('class="arithmatex"', html)
        self.assertIn("highlight", html)  # C++ block
        self.assertIn("data-src=", html)
        self.assertIn("<strong>[4, 8, 9]</strong>", html)  # fallback
        self.assertNotIn("<script>", html)

    def test_post_example(self):
        html = markdown(self.read("bai-viet-mau.md"), profile="rich")
        self.assertIn("<details", html)
        self.assertIn('class="admonition warning"', html)
        self.assertIn("<table>", html)
        self.assertIn('data-featherlight="image"', html)

    def test_static_html_example(self):
        html = markdown(self.read("trang-html-tinh.html"), profile="rich")
        self.assertIn("display: flex", html)
        self.assertIn("flex-wrap: wrap", html)
        self.assertIn("gap: 12px", html)
        self.assertEqual(len(_decoded_svgs(html)), 1)
        self.assertNotIn("<br", html)
        self.assertNotIn("<svg", html)

    def test_layout_properties_do_not_include_positioning(self):
        html = rich(
            '<div style="position: fixed; top: 0; z-index: 9; display: grid; '
            'grid-template-columns: 1fr 1fr">x</div>'
        )
        self.assertNotIn("position", html)
        self.assertNotIn("z-index", html)
        self.assertIn("grid-template-columns: 1fr 1fr", html)


class WidgetAdminTest(WidgetBase):
    def login(self, username, *perms, superuser=False):
        if superuser:
            user = User.objects.create_superuser(
                username=username, password="pw-12345!", email="%s@t.local" % username
            )
        else:
            user = User.objects.create_user(username=username, password="pw-12345!")
            user.is_staff = True
            user.save()
            for codename in perms:
                user.user_permissions.add(Permission.objects.get(codename=codename))
        Profile.objects.get_or_create(user=user, defaults={"language": self.language})
        client = Client()
        client.force_login(user)
        return client

    def approve(self, client, widget, revision=None, sha256=None):
        return client.post(
            reverse(
                "admin:judge_contentwidget_approve",
                args=[
                    widget.pk,
                    revision or widget.revision,
                    sha256 or widget.html_sha256(),
                ],
            )
        )

    def test_superuser_creates_and_approves(self):
        client = self.login("admin1", superuser=True)
        self.assertEqual(
            client.get(reverse("admin:judge_contentwidget_add")).status_code, 200
        )
        response = client.post(
            reverse("admin:judge_contentwidget_add"),
            {
                "slug": "demo",
                "title": "Demo",
                "description": "",
                "html": WIDGET_HTML,
                "fallback": "",
                "height": 300,
                "is_enabled": "on",
            },
        )
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        widget = ContentWidget.objects.get(slug="demo")
        self.assertFalse(widget.is_approved)
        self.assertIsNotNone(widget.author)
        page = client.get(reverse("admin:judge_contentwidget_change", args=[widget.pk]))
        self.assertContains(page, 'sandbox="allow-scripts"')
        self.assertContains(
            page,
            reverse(
                "admin:judge_contentwidget_approve",
                args=[widget.pk, 1, widget.html_sha256()],
            ),
        )
        self.assertContains(page, widget.html_sha256())
        self.approve(client, widget)
        widget.refresh_from_db()
        self.assertTrue(widget.is_approved)
        self.assertIsNotNone(widget.approved_by)

    def test_editor_without_approve_permission_cannot_approve(self):
        widget = self.make_widget(approved=False)
        client = self.login("editor", "view_contentwidget", "change_contentwidget")
        self.assertEqual(self.approve(client, widget).status_code, 403)
        page = client.get(reverse("admin:judge_contentwidget_change", args=[widget.pk]))
        self.assertNotContains(page, "/approve/")
        widget.refresh_from_db()
        self.assertFalse(widget.is_approved)

    def test_approval_is_bound_to_the_reviewed_revision(self):
        # Review of #209: the reviewer looked at r1, the code became r2.
        widget = self.make_widget(approved=False)
        reviewed = widget.html_sha256()
        widget.html += "<!-- swapped after review -->"
        widget.save()
        client = self.login("admin3", superuser=True)
        self.approve(client, widget, revision=1, sha256=reviewed)
        widget.refresh_from_db()
        self.assertEqual(widget.revision, 2)
        self.assertIsNone(widget.approved_revision)
        self.assertFalse(widget.is_approved)

    def test_same_revision_number_with_other_html_is_refused(self):
        # Review of #209: a revision number may be reused, the hash may not.
        widget = self.make_widget(approved=False)
        reviewed = widget.html_sha256()
        ContentWidget.objects.filter(pk=widget.pk).update(html="<p>unseen</p>")
        client = self.login("admin6", superuser=True)
        self.approve(client, widget, revision=1, sha256=reviewed)
        widget.refresh_from_db()
        self.assertFalse(widget.is_approved)
        self.assertEqual(widget.approved_sha256, "")

    def test_approval_records_the_hash(self):
        widget = self.make_widget(approved=False)
        client = self.login("admin7", superuser=True)
        self.approve(client, widget)
        widget.refresh_from_db()
        self.assertEqual(widget.approved_sha256, widget.html_sha256())
        self.assertTrue(widget.is_approved)

    def test_revert_and_recover_are_disabled(self):
        # Review of #209: reversion's revert writes revision, approval and
        # is_enabled raw, bypassing save() and the kill-switch rule.
        from reversion.models import Version

        client = self.login("admin8", superuser=True)
        widget = self.make_widget()
        url = reverse("admin:judge_contentwidget_change", args=[widget.pk])
        client.post(url, self._form_data(widget, title="v2"))
        version = Version.objects.get_for_object(widget).first()
        self.assertIsNotNone(version)
        for name, args in (
            ("revision", [widget.pk, version.pk]),
            ("recover", [version.pk]),
            ("recoverlist", []),
        ):
            with self.subTest(view=name):
                response = client.get(
                    reverse("admin:judge_contentwidget_%s" % name, args=args)
                )
                self.assertEqual(response.status_code, 403)

    def test_get_does_not_approve(self):
        widget = self.make_widget(approved=False)
        client = self.login("admin4", superuser=True)
        url = reverse(
            "admin:judge_contentwidget_approve",
            args=[widget.pk, 1, widget.html_sha256()],
        )
        self.assertEqual(client.get(url).status_code, 403)
        widget.refresh_from_db()
        self.assertFalse(widget.is_approved)

    def _form_data(self, widget, **changes):
        data = {
            "slug": widget.slug,
            "title": widget.title,
            "description": widget.description,
            "html": widget.html,
            "fallback": widget.fallback,
            "height": widget.height,
        }
        if widget.is_enabled:
            data["is_enabled"] = "on"
        data.update(changes)
        return {k: v for k, v in data.items() if v is not None}

    def test_editor_can_disable_but_not_re_enable(self):
        widget = self.make_widget()
        client = self.login("editor2", "view_contentwidget", "change_contentwidget")
        url = reverse("admin:judge_contentwidget_change", args=[widget.pk])
        client.post(url, self._form_data(widget, is_enabled=None))
        widget.refresh_from_db()
        self.assertFalse(widget.is_enabled)
        client.post(url, self._form_data(widget, is_enabled="on"))
        widget.refresh_from_db()
        self.assertFalse(widget.is_enabled)
        self.assertTrue(widget.is_approved)

    def test_reviewer_can_re_enable(self):
        widget = self.make_widget(is_enabled=False)
        client = self.login("admin5", superuser=True)
        url = reverse("admin:judge_contentwidget_change", args=[widget.pk])
        client.post(url, self._form_data(widget, is_enabled="on"))
        widget.refresh_from_db()
        self.assertTrue(widget.is_enabled)

    def test_bad_slug_rejected(self):
        client = self.login("admin2", superuser=True)
        client.post(
            reverse("admin:judge_contentwidget_add"),
            {"slug": "Bad Slug", "title": "x", "html": "x", "height": 300},
        )
        self.assertFalse(ContentWidget.objects.exists())


class OpenGraphTest(SimpleTestCase):
    def test_data_uri_images_are_skipped(self):
        from judge.utils import opengraph

        html = (
            '<div><p>Mô tả</p><img src="data:image/svg+xml;base64,AAAA">'
            '<img src="/media/real.png"></div>'
        )
        with mock.patch.object(
            opengraph, "markdown", return_value=html
        ), mock.patch.object(
            opengraph.cache, "get", return_value=None
        ), mock.patch.object(
            opengraph.cache, "set"
        ):
            _description, image = opengraph.generate_opengraph("k", "x")
        self.assertEqual(image, "/media/real.png")

    def test_only_data_images_gives_none(self):
        from judge.utils import opengraph

        html = '<div><p>x</p><img src="data:image/png;base64,AAAA"></div>'
        with mock.patch.object(
            opengraph, "markdown", return_value=html
        ), mock.patch.object(
            opengraph.cache, "get", return_value=None
        ), mock.patch.object(
            opengraph.cache, "set"
        ):
            self.assertIsNone(opengraph.generate_opengraph("k", "x")[1])
