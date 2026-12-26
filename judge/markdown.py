import base64
import re
import secrets
import threading

import markdown as _markdown
import bleach
from django.utils.html import escape
from bs4 import BeautifulSoup
from pymdownx import superfences, arithmatex
from django.conf import settings
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

from judge.markdown_extensions import (
    YouTubeExtension,
    EmoticonExtension,
    BlockMathPaddingExtension,
)

EXTENSIONS = [
    BlockMathPaddingExtension(),
    "pymdownx.arithmatex",
    "pymdownx.magiclink",
    "pymdownx.betterem",
    "pymdownx.details",
    "pymdownx.emoji",
    "pymdownx.inlinehilite",
    "pymdownx.tabbed",
    "pymdownx.superfences",
    "pymdownx.highlight",
    "pymdownx.tasklist",
    "markdown.extensions.footnotes",
    "markdown.extensions.attr_list",
    "markdown.extensions.def_list",
    "markdown.extensions.tables",
    "markdown.extensions.admonition",
    "markdown.extensions.toc",
    "nl2br",
    "mdx_breakless_lists",
    YouTubeExtension(),
    EmoticonExtension(),
]

EXTENSION_CONFIGS = {
    "pymdownx.arithmatex": {
        "generic": True,
    },
    "pymdownx.tabbed": {
        "alternate_style": True,
    },
    "pymdownx.superfences": {
        "custom_fences": [
            {
                "name": "sample",
                "class": "no-border",
                "format": superfences.fence_code_format,
            },
            {
                "name": "math",
                "class": "arithmatex",
                "format": arithmatex.arithmatex_fenced_format(which="generic"),
            },
        ],
    },
    "pymdownx.highlight": {
        "auto_title": True,
        "auto_title_map": {
            "Text Only": "",
        },
        "guess_lang": False,
    },
}

# Content system V1 (docs/content/), "rich" profile only: a static SVG figure
# and a reference to a reviewed interactive widget. Both leave only an inert
# placeholder; render_content_html() swaps in the real markup after bleach, so
# nothing they produce is ever user-controlled HTML. The "basic" instance does
# not know these fences and renders them as ordinary code, as before.
RICH_EXTENSION_CONFIGS = {
    **EXTENSION_CONFIGS,
    "pymdownx.superfences": {
        "custom_fences": EXTENSION_CONFIGS["pymdownx.superfences"]["custom_fences"]
        + [
            {
                "name": "svg",
                "class": "md-svg",
                "format": lambda *args, **kwargs: _fence_placeholder(
                    "svg", *args, **kwargs
                ),
            },
            {
                "name": "widget",
                "class": "content-widget",
                "format": lambda *args, **kwargs: _fence_placeholder(
                    "widget", *args, **kwargs
                ),
            },
        ],
    },
}

ALLOWED_TAGS = list(bleach.sanitizer.ALLOWED_TAGS) + [
    "img",
    "center",
    "iframe",
    "div",
    "span",
    "table",
    "tr",
    "td",
    "th",
    "tr",
    "pre",
    "code",
    "p",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "thead",
    "tbody",
    "caption",
    "sup",
    # <sub> is the pair of <sup>, which was already here — without it bleach
    # escapes it and the reader sees a literal "<sub>". Subscripts are ordinary
    # notation in problem statements and contest announcements (a_i, x_1).
    "sub",
    "dl",
    "dt",
    "dd",
    "br",
    "details",
    "summary",
    "video",
    "source",
    "input",
    "label",
]

# Inline styles are how hand-authored posts and flatpages carry their layout —
# the migrated tinhoctre.vn announcements are a page of styled <div>s and nothing
# else. bleach drops any attribute not listed here, so without "style" those
# pages render as unstyled text.
#
# "style" is only safe because every declaration is filtered against
# SAFE_CSS_PROPERTIES below: this same filter renders comments and chat
# messages, which any registered user can write.
ALLOWED_ATTRS = [
    "style",
    "src",
    "width",
    "height",
    "href",
    "class",
    "id",
    "open",
    "title",
    "frameborder",
    "allow",
    "allowfullscreen",
    "loading",
    "controls",
    "type",
    "name",
    "checked",
    "for",
    "data-tabs",
]


# Presentational properties only. Deliberately absent:
#   position / top / right / bottom / left / z-index — an absolutely positioned,
#     high z-index element in a comment can cover the page and capture clicks.
#   transform / filter / animation / transition / content / pointer-events —
#     same class of problem, no legitimate use in authored content.
# display and opacity are allowed: hiding your own content is the author's call
# and cannot reach outside the element.
SAFE_CSS_PROPERTIES = [
    # typography
    "color",
    "direction",
    "font",
    "font-family",
    "font-size",
    "font-style",
    "font-variant",
    "font-weight",
    "letter-spacing",
    "line-height",
    "text-align",
    "text-decoration",
    "text-indent",
    "text-transform",
    "vertical-align",
    "white-space",
    "word-break",
    "overflow-wrap",
    # box model
    "background",
    "background-color",
    "border",
    "border-bottom",
    "border-collapse",
    "border-color",
    "border-left",
    "border-radius",
    "border-right",
    "border-spacing",
    "border-style",
    "border-top",
    "border-width",
    "box-sizing",
    "clear",
    "display",
    "float",
    "height",
    "margin",
    "margin-bottom",
    "margin-left",
    "margin-right",
    "margin-top",
    "max-height",
    "max-width",
    "min-height",
    "min-width",
    "opacity",
    "padding",
    "padding-bottom",
    "padding-left",
    "padding-right",
    "padding-top",
    "width",
    # lists and tables
    "caption-side",
    "list-style",
    "list-style-position",
    "list-style-type",
]

# Added on top of SAFE_CSS_PROPERTIES for the "rich" profile only (content
# system V1: responsive static HTML). They only arrange an element's own
# children, so like display they cannot reach outside the content box. Kept
# out of "basic" so statements, comments and chat render exactly as before.
LAYOUT_CSS_PROPERTIES = [
    "align-content",
    "align-items",
    "align-self",
    "column-gap",
    "flex",
    "flex-basis",
    "flex-direction",
    "flex-flow",
    "flex-grow",
    "flex-shrink",
    "flex-wrap",
    "gap",
    "grid-column",
    "grid-row",
    "grid-template-columns",
    "grid-template-rows",
    "justify-content",
    "justify-items",
    "order",
    "overflow-x",
    "row-gap",
]

try:
    from bleach.css_sanitizer import CSSSanitizer

    _css_sanitizer = CSSSanitizer(allowed_css_properties=SAFE_CSS_PROPERTIES)
    _css_sanitizer_rich = CSSSanitizer(
        allowed_css_properties=SAFE_CSS_PROPERTIES + LAYOUT_CSS_PROPERTIES
    )
except ImportError:  # pragma: no cover - depends on tinycss2 being installed
    # Without tinycss2 bleach cannot filter declarations, and an unfiltered
    # style attribute is worse than an absent one. Fall back to dropping it.
    _css_sanitizer = None
    _css_sanitizer_rich = None
    ALLOWED_ATTRS = [attr for attr in ALLOWED_ATTRS if attr != "style"]


# tinycss2 filters declarations by PROPERTY name, never by value, so an allowed
# property can still carry one of these.
UNSAFE_STYLE_FUNCTIONS = (
    "url(",  # `background: url(//tracker/x.png)` — every reader fetches it
    "expression(",  # legacy IE, executes script
    "-moz-binding",  # legacy Firefox, loads XBL
    "image-set(",  # another way to name a remote image
)


def _strip_unsafe_style_functions(soup):
    """Drop style declarations whose *value* pulls in a resource or runs code.

    Removes only the offending declaration; the rest of the rule is kept, so a
    styled block loses its tracking pixel and nothing else.
    """
    for element in soup.find_all(style=True):
        declarations = [d for d in element["style"].split(";") if d.strip()]
        kept = [
            d
            for d in declarations
            if not any(bad in d.lower() for bad in UNSAFE_STYLE_FUNCTIONS)
        ]
        if len(kept) == len(declarations):
            continue
        if kept:
            element["style"] = ";".join(kept).strip() + ";"
        else:
            del element["style"]
    return soup


def _wrap_img_iframe_with_lazy_load(soup):
    for img in soup.findAll("img"):
        if img.get("src"):
            img["loading"] = "lazy"
    for img in soup.findAll("iframe"):
        if img.get("src"):
            img["loading"] = "lazy"
    return soup


def _wrap_images_with_featherlight(soup):
    for img in soup.findAll("img"):
        if img.get("src"):
            link = soup.new_tag(
                "a",
                href=img["src"],
                **{
                    "data-featherlight": "image",
                    "data-featherlight-variant": "image-widget-lightbox",
                }
            )
            img.wrap(link)
    return soup


def _open_external_links_in_new_tab(soup):
    domain = settings.SITE_DOMAIN.lower()
    for a in soup.findAll("a", href=True):
        href = a["href"]
        if href.startswith("http://") or href.startswith("https://"):
            try:
                link_domain = urlparse(href).netloc.lower()
                if link_domain != domain:
                    a["target"] = "_blank"
            except Exception:
                continue
    return soup


def _iframe_host_allowed(src):
    """Return True if the iframe src points at an allowlisted host.

    Matching is done on the parsed netloc (host only, port/userinfo stripped)
    against settings.IFRAME_ALLOWED_HOSTS using exact comparison, so tricks like
    ``youtube.com.evil.com`` or ``youtube.com@evil.com`` do not pass.
    """
    if not src:
        return False
    try:
        netloc = urlparse(src).netloc.lower()
    except ValueError:
        return False
    # Strip optional userinfo ("user@host") and port (":443").
    host = netloc.rsplit("@", 1)[-1].split(":", 1)[0]
    if not host:
        return False
    allowed = getattr(settings, "IFRAME_ALLOWED_HOSTS", [])
    return host in {h.lower() for h in allowed}


def _sanitize_iframe_sources(soup):
    """Drop iframes whose src host is not allowlisted (default-deny).

    Disallowed iframes are replaced with a plain text link to the URL so the
    content is not silently lost while no foreign page is embedded. This blocks
    phishing/clickjacking via arbitrary iframe injection in user markdown.
    """
    for iframe in soup.findAll("iframe"):
        src = iframe.get("src")
        if _iframe_host_allowed(src):
            continue
        if src:
            link = soup.new_tag("a", href=src)
            link["rel"] = "nofollow noopener"
            link.string = src
            iframe.replace_with(link)
        else:
            iframe.decompose()
    return soup


def _sanitize_iframe_autoplay(soup):
    """Remove autoplay parameters from iframe src URLs and attributes to prevent autoplay"""
    for iframe in soup.findAll("iframe"):
        try:
            # 1. Sanitize src URL parameters
            src = iframe.get("src")
            if src:
                # Parse the URL
                parsed = urlparse(src)

                # Get query parameters
                query_params = parse_qs(parsed.query)

                # Remove autoplay parameters (set to 0 if present)
                autoplay_params = ["autoplay", "auto_play", "auto-play"]
                modified = False

                for param in autoplay_params:
                    if param in query_params:
                        # Set autoplay to 0 instead of removing to be explicit
                        query_params[param] = ["0"]
                        modified = True

                # If we modified parameters, rebuild the URL
                if modified:
                    new_query = urlencode(query_params, doseq=True)
                    new_parsed = parsed._replace(query=new_query)
                    iframe["src"] = urlunparse(new_parsed)

            # 2. Remove/sanitize allow attribute that might permit autoplay
            allow_attr = iframe.get("allow")
            if allow_attr:
                # Remove autoplay from allow attribute
                allow_values = [val.strip() for val in allow_attr.split(";")]
                allow_values = [
                    val for val in allow_values if not val.startswith("autoplay")
                ]

                if allow_values:
                    iframe["allow"] = "; ".join(allow_values)
                else:
                    # Remove empty allow attribute
                    del iframe["allow"]

        except Exception:
            # If URL parsing fails, continue with next iframe
            continue

    return soup


_markdown_local = threading.local()


def _get_markdown_instance(rich=False, *, emoticons=True):
    instances = getattr(_markdown_local, "instances", None)
    if instances is None:
        instances = _markdown_local.instances = {}
    key = (rich, emoticons)
    inst = instances.get(key)
    if inst is None:
        inst = _markdown.Markdown(
            extensions=[
                extension
                for extension in EXTENSIONS
                if emoticons or not isinstance(extension, EmoticonExtension)
            ],
            extension_configs=RICH_EXTENSION_CONFIGS if rich else EXTENSION_CONFIGS,
        )
        instances[key] = inst
    return inst


# ---------------------------------------------------------------------------
# Content system V1: profiles, HTML mode, SVG figures, widget references.
# See docs/content/ for the author-facing description.
# ---------------------------------------------------------------------------

# Profiles:
#   basic  problem statements, contests, comments, chat, tickets, profiles...
#          Exactly the renderer as it was before V1: no HTML mode, ```svg and
#          ```widget stay ordinary code blocks, original CSS allowlist.
#   rich   editorials, blog posts, lessons, courses, flat pages. Adds HTML
#          mode, ```svg figures, flex/grid inline styles and ```widget
#          references; a reviewed widget may be started by the reader
#          (click-to-run) when settings.CONTENT_WIDGETS_ENABLED is on.
# Both go through the same tag/attribute allowlist.
PROFILE_BASIC = "basic"
PROFILE_RICH = "rich"

# First line of a source that should skip Markdown processing (nl2br,
# indented-code, emphasis...) and go straight to the HTML sanitizer.
HTML_MODE_RE = re.compile(r"\A\s*<!--\s*format:\s*html\s*-->[ \t]*(\r?\n)?", re.I)

WIDGET_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SVG_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
SVG_OPEN_RE = re.compile(r"<svg\b[^>]*>", re.I)
PLACEHOLDER_PREFIX = "hnc-"


def _content_setting(name, default):
    return getattr(settings, name, default)


def is_html_mode(value):
    return bool(value) and HTML_MODE_RE.match(value) is not None


def _new_stash():
    return {"nonce": secrets.token_hex(6), "items": {}}


def _stash_item(stash, kind, payload):
    key = "%s%s-%d" % (PLACEHOLDER_PREFIX, stash["nonce"], len(stash["items"]))
    stash["items"][key] = (kind, payload)
    # An empty div with an id is all bleach needs to keep; the nonce makes the
    # id unguessable, so an author cannot forge a placeholder by hand.
    return '<div id="%s"></div>' % key


def _fence_placeholder(kind, source, language, class_name, options, md, **kwargs):
    stash = getattr(md, "_content_stash", None)
    if stash is None:  # rendered outside markdown(): keep it as a code block
        return superfences.fence_code_format(
            source, language, class_name, options, md, **kwargs
        )
    return _stash_item(stash, kind, source)


# ASCII-only case folding on the original text: str.lower() can change the
# length (e.g. "İ"), which would shift every offset.
SVG_TAG_RE = re.compile(r"<svg(?=[\s>/]|$)|</svg\s*>", re.IGNORECASE | re.ASCII)


def _extract_html_mode_svgs(html, stash):
    """Pull top-level <svg>...</svg> blocks out of HTML-mode source.

    Not a sanitizer: the extracted markup is only ever shown through
    <img src="data:...">, where the browser runs no script and loads nothing.
    Done on the raw text because an HTML parser would lowercase viewBox.
    One pass over the open/close tags, so linear in the input size.
    """
    out = []
    pos = 0
    depth = 0
    start = None
    limit = _content_setting("CONTENT_SVG_MAX_PER_PAGE", 50)
    for match in SVG_TAG_RE.finditer(html):
        if not match.group(0).startswith("</"):
            if depth == 0:
                start = match.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                if len(stash["items"]) >= limit:
                    break
                out.append(html[pos:start])
                out.append(_stash_item(stash, "svg", html[start : match.end()]))
                pos = match.end()
    out.append(html[pos:])
    return "".join(out)


def _svg_markup(soup, source):
    source = (source or "").strip()
    limit = _content_setting("CONTENT_SVG_MAX_BYTES", 200 * 1024)
    lowered = source.lower()
    problem = None
    if len(source.encode("utf-8")) > limit:
        problem = "SVG is larger than %d KB." % (limit // 1024)
    elif "<svg" not in lowered:
        problem = "The svg block does not contain an <svg> element."
    elif "<!entity" in lowered or "<!doctype" in lowered:
        problem = "DOCTYPE and ENTITY declarations are not allowed in SVG."
    if problem:
        note = soup.new_tag("div", attrs={"class": "md-svg md-svg-error"})
        note.string = problem
        return note

    opening = SVG_OPEN_RE.search(source)
    if opening and "xmlns=" not in opening.group(0):
        tag = opening.group(0)
        source = (
            source[: opening.start()]
            + tag[:4]
            + ' xmlns="http://www.w3.org/2000/svg"'
            + tag[4:]
            + source[opening.end() :]
        )
    title = SVG_TITLE_RE.search(source)
    alt = (
        BeautifulSoup(title.group(1), "html.parser").get_text(" ", strip=True)
        if title
        else ""
    )
    data = base64.b64encode(source.encode("utf-8")).decode("ascii")

    figure = soup.new_tag("figure", attrs={"class": "md-svg"})
    img = soup.new_tag(
        "img",
        attrs={
            "src": "data:image/svg+xml;base64," + data,
            "alt": alt or "SVG",
            "loading": "lazy",
            "decoding": "async",
        },
    )
    figure.append(img)
    return figure


def _widget_markup(soup, source, profile, counter, nested=False):
    from django.templatetags.static import static
    from django.utils.translation import gettext as _

    from judge.models.content_widget import ContentWidget

    slug = next((line.strip() for line in source.splitlines() if line.strip()), "")
    widget = None
    counter["widgets"] += 1
    if (
        not nested
        and WIDGET_SLUG_RE.match(slug)
        and counter["widgets"] <= _content_setting("CONTENT_WIDGET_MAX_PER_PAGE", 10)
    ):
        widget = ContentWidget.objects.filter(slug=slug).first()

    # Unreviewed code shows nothing of the widget. A reviewed but disabled
    # widget (kill switch) still shows its static fallback.
    if widget is None or not widget.is_approved:
        missing = soup.new_tag(
            "div", attrs={"class": "content-widget content-widget-missing"}
        )
        missing.string = _("Interactive figure \u201c%s\u201d is not available.") % (
            slug or "?"
        )
        return missing

    root = soup.new_tag("div", attrs={"class": "content-widget"})
    fallback = soup.new_tag("div", attrs={"class": "content-widget-fallback"})
    if widget.fallback.strip():
        fallback.append(
            BeautifulSoup(
                # nested: a fallback never expands widget fences itself,
                # which would recurse when it names its own widget.
                render_content_html(
                    widget.fallback, profile=PROFILE_RICH, _nested=True
                ),
                "html.parser",
            )
        )
    else:
        caption = soup.new_tag("p", attrs={"class": "content-widget-caption"})
        caption.string = widget.title
        fallback.append(caption)
    root.append(fallback)

    runnable = (
        widget.is_enabled
        and profile == PROFILE_RICH
        and _content_setting("CONTENT_WIDGETS_ENABLED", False)
    )
    if not runnable:
        return root

    root["data-src"] = widget.frame_url()
    root["data-height"] = str(widget.height)
    root["data-title"] = widget.title
    root["data-run-label"] = _("Run interactive figure")
    root["data-stop-label"] = _("Stop")
    root["data-max-active"] = str(_content_setting("CONTENT_WIDGET_MAX_ACTIVE", 3))
    bar = soup.new_tag("div", attrs={"class": "content-widget-bar"})
    run = soup.new_tag(
        "button", attrs={"type": "button", "class": "content-widget-run"}
    )
    run.string = root["data-run-label"]
    bar.append(run)
    title = soup.new_tag("span", attrs={"class": "content-widget-title"})
    title.string = widget.title
    bar.append(title)
    root.insert(0, bar)
    counter["active"] += 1
    if counter["active"] == 1:
        counter["loader"] = static("content-widget.js")
    return root


def _replace_placeholders(soup, stash, profile, nested=False):
    counter = {"widgets": 0, "active": 0, "loader": None}
    if not stash["items"]:
        return counter
    for key, (kind, payload) in stash["items"].items():
        node = soup.find(id=key)
        if node is None:
            continue
        if kind == "svg":
            replacement = _svg_markup(soup, payload)
        else:
            replacement = _widget_markup(soup, payload, profile, counter, nested)
        # Markdown may have wrapped the placeholder in a <p>; a <figure> or
        # <div> inside <p> is invalid, so replace the lone wrapper instead.
        parent = node.parent
        if (
            parent is not None
            and parent.name == "p"
            and len([c for c in parent.contents if str(c).strip()]) == 1
        ):
            parent.replace_with(replacement)
        else:
            node.replace_with(replacement)
    return counter


def render_content_html(
    value, lazy_load=False, profile=PROFILE_BASIC, _nested=False, *, emoticons=True
):
    """Render authored content to sanitized HTML, without the outer wrapper."""
    rich = profile == PROFILE_RICH
    # In "basic" there is no stash, so the ```svg / ```widget fences fall back
    # to ordinary code blocks and the output is the pre-V1 renderer's.
    stash = _new_stash() if rich else None
    html_mode = (
        rich
        and is_html_mode(value)
        and len(value) <= _content_setting("CONTENT_HTML_MODE_MAX_CHARS", 512 * 1024)
    )
    if html_mode:
        html = HTML_MODE_RE.sub("", value, count=1)
        html = _extract_html_mode_svgs(html, stash)
    else:
        md = _get_markdown_instance(rich, emoticons=emoticons)
        md.reset()
        md._content_stash = stash
        try:
            html = md.convert(value)
        finally:
            md._content_stash = None

    html = bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        css_sanitizer=_css_sanitizer_rich if rich else _css_sanitizer,
    )

    if not html:
        html = escape(value)

    soup = BeautifulSoup(html, features="html.parser")
    if lazy_load:
        soup = _wrap_img_iframe_with_lazy_load(soup)

    soup = _wrap_images_with_featherlight(soup)
    soup = _open_external_links_in_new_tab(soup)
    soup = _sanitize_iframe_sources(soup)
    soup = _sanitize_iframe_autoplay(soup)
    soup = _strip_unsafe_style_functions(soup)
    # After every user-content transform, so the trusted markup that replaces
    # the placeholders is never touched (or re-sanitized away) by them.
    if stash is None:
        return str(soup)
    counter = _replace_placeholders(soup, stash, profile, _nested)
    html = str(soup)
    if counter["loader"]:
        html += '<script src="%s" defer></script>' % escape(counter["loader"])
    return html


def markdown(value, lazy_load=False, profile=PROFILE_BASIC, *, emoticons=True):
    html = render_content_html(
        value, lazy_load=lazy_load, profile=profile, emoticons=emoticons
    )
    return '<div class="md-typeset content-description">%s</div>' % html
