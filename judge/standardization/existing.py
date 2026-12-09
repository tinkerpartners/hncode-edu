"""Recognise work people already did on a problem, so automation keeps it.

A group counts as done by people when the problem already meets the house
convention for it and the current value was not written by an applied
standardization proposal. Automation then:

* skips the AI call when the editorial, tags and difficulty are all done;
* never lets a policy overwrite a teacher's editorial or difficulty (a
  reviewer may still apply a draft by hand; tags stay additive);
* shows the group as done on the dashboard instead of "needs review".

The checks only ever keep data as it is, so a false positive costs an
improvement, never a wrong write.
"""

import re

from django.conf import settings

from judge.models.standardization import StandardizationProposal
from judge.standardization.enums import FieldGroup, ProposalStatus
from judge.standardization.tag_aliases import UNCLASSIFIED

HUMAN_GROUPS = (FieldGroup.SOLUTION, FieldGroup.TAGS, FieldGroup.POINTS)
# Groups a policy may not overwrite. Tags are excluded on purpose: guided tag
# drafts only ever add to the teacher's tags (``apply._apply_tags``).
PROTECTED_GROUPS = (FieldGroup.SOLUTION, FieldGroup.POINTS)
HEADING = re.compile(
    r"^(?:#{1,4}\s+(.+?)\s*#*|\*\*(.+?)\*\*:?|<h[1-6][^>]*>(.+?)</h[1-6]>)\s*$",
    re.MULTILINE | re.IGNORECASE,
)
# Markdown headings only: the shape automation writes. A bold line is a
# heading for the generous teacher-work check, never for reuse.
STRICT_HEADING = re.compile(r"^#{1,4}\s+(.+?)\s*#*\s*$", re.MULTILINE)
NUMBERING = re.compile(r"^(?:\d+|[ivxIVX]+|[a-zA-Z])[.)]\s*")
SECTION_NAMES = {
    "algorithm": (
        "thuật toán",
        "lời giải",
        "cách giải",
        "hướng giải",
        "hướng dẫn",
        "ý tưởng",
        "algorithm",
        "solution",
        "approach",
    ),
    "complexity": ("độ phức tạp", "complexity"),
}
CODE_FENCE = re.compile(r"^[ \t]*(?:```|~~~)[^\n]*\n|<pre[\s>]", re.I | re.M)
# A Solution this long that automation did not write is a teacher's text,
# whatever its format: protection must err toward keeping it.
SUBSTANTIAL_EDITORIAL_CHARS = 400
CF_MIN, CF_MAX = 800, 3500


FENCE = re.compile(r"^[ \t]*(```|~~~)[^\n]*\n.*?^[ \t]*\1[ \t]*$", re.M | re.S)


HTML_HEADING = re.compile(r"(<h[1-6][^>]*>.*?</h[1-6]>)", re.I | re.S)


def _blank_fences(text):
    """Same length text with fenced code blanked, so `# comment` lines in
    C++/Python samples are never read as headings."""
    return FENCE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def editorial_sections(markdown, *, loose=True):
    """``{normalised title: body}`` for every heading outside code fences,
    numbering stripped. ``loose`` also reads bold lines and HTML headings as
    headings (teacher texts); otherwise only Markdown headings count, so a
    bold step line inside a section never cuts it."""
    text = markdown or ""
    if loose:
        # Legacy HTML often has several <hN> on one line: one per line.
        text = HTML_HEADING.sub(lambda m: "\n" + m.group(1) + "\n", text)
    pattern = HEADING if loose else STRICT_HEADING
    matches = list(pattern.finditer(_blank_fences(text)))
    sections = {}
    for match, nxt in zip(matches, matches[1:] + [None]):
        raw = next(g for g in match.groups() if g is not None)
        title = NUMBERING.sub("", re.sub(r"<[^>]+>", "", raw).strip().strip("*_ "))
        title = title.strip(" :.").casefold()
        body = text[match.end() : nxt.start() if nxt else len(text)]
        sections.setdefault(title, body)
    return sections


def _sections(markdown):
    return set(editorial_sections(markdown))


def reusable_editorial(content):
    """Strict: may an *applied machine* editorial stand in for a new AI run?

    Needs non-trivial Thuật toán, Tính đúng and Độ phức tạp sections, the
    shape automation writes. Deliberately stricter than
    ``editorial_is_complete``: protecting a teacher's text from overwrites
    should be generous, skipping verification should not.
    """
    sections = editorial_sections(content, loose=False)
    needed = ("thuật toán", "tính đúng", "độ phức tạp")
    return all(len((sections.get(name) or "").split()) >= 3 for name in needed)


def editorial_is_complete(content):
    """Generous: does this look like a finished *teacher* editorial that
    automation must not overwrite? Algorithm and complexity sections (any
    heading style or numbering) plus a code block."""
    titles = _sections(content)
    found = {
        key
        for key, names in SECTION_NAMES.items()
        if any(name in title for title in titles for name in names)
    }
    return found == set(SECTION_NAMES) and bool(CODE_FENCE.search(content or ""))


def teacher_editorial(content):
    """Generous test used to *protect* a Solution from automated overwrites:
    a structured editorial in any heading style (Markdown, bold lines, HTML),
    or any substantial text, or text with a code block."""
    if editorial_is_complete(content):
        return True
    from judge.standardization.classify import visible_text

    text = content or ""
    return len(visible_text(text)) >= SUBSTANTIAL_EDITORIAL_CHARS or bool(
        CODE_FENCE.search(text) and len(visible_text(text)) >= 80
    )


def points_on_difficulty_scale(points):
    try:
        value = float(points)
    except (TypeError, ValueError):
        return False
    return CF_MIN <= value <= CF_MAX and value % 100 == 0


def applied_text(proposal):
    """The Solution text an applied proposal wrote (may include subtask code)."""
    after = proposal.after_json or {}
    return after.get("content", (proposal.payload_json or {}).get("content"))


def _applied(problem, group):
    """Every proposal of the group that automation applied, newest apply
    first. All of them count: a reviewer may re-apply an older draft after
    a newer one, so the newest by creation is not what the field holds."""
    return StandardizationProposal.objects.filter(
        problem=problem, field_group=group, status=ProposalStatus.APPLIED
    ).order_by("-applied_at", "-pk")


def _applied_points(proposal):
    payload = proposal.payload_json
    try:
        return float(payload.get("points")) if isinstance(payload, dict) else None
    except (TypeError, ValueError):
        return None


def _human_solution(problem):
    try:
        solution = problem.solution
    except Exception:  # RelatedObjectDoesNotExist
        return False
    if not teacher_editorial(solution.content):
        return False
    return not any(
        applied_text(p) == solution.content
        for p in _applied(problem, FieldGroup.SOLUTION)
    )


def _human_tags(problem):
    names = set(problem.types.values_list("name", flat=True))
    return (
        bool(names - {UNCLASSIFIED}) and not _applied(problem, FieldGroup.TAGS).exists()
    )


def _human_points(problem):
    if not points_on_difficulty_scale(problem.points):
        return False
    current = float(problem.points)
    return not any(
        _applied_points(p) == current for p in _applied(problem, FieldGroup.POINTS)
    )


HUMAN_CHECKS = {
    FieldGroup.SOLUTION: _human_solution,
    FieldGroup.TAGS: _human_tags,
    FieldGroup.POINTS: _human_points,
}


def human_group(problem, group):
    """Whether people already completed this one group (cheaper than
    ``human_groups`` when only one group matters, e.g. per policy check)."""
    check = HUMAN_CHECKS.get(group)
    return bool(check and check(problem))


def human_groups(problem):
    """The groups of ``HUMAN_GROUPS`` that people have already completed."""
    return {group for group, check in HUMAN_CHECKS.items() if check(problem)}


def protect_enabled():
    return getattr(settings, "STANDARDIZATION_KEEP_HUMAN_WORK", True)
