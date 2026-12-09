"""One conservative source gate for guided drafting and unattended application.

This validates availability/consistency, not the mathematical quality of tests.
It reads metadata and archive directories only; hidden case contents never enter
an AI prompt. All failures are closed and explainable.
"""

import re
from math import isfinite
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from zipfile import ZipFile


from judge.models import Language
from judge.models.problem_data import CHECKERS, problem_data_storage
from judge.models.standardization import (
    StandardizationDisposition as Route,
    StandardizationProposal,
)
from judge.standardization.classify import classify_problem, visible_text
from judge.standardization.contracts import read_contract, grading_manifest
from judge.standardization.hashing import compute_judge_hash, compute_statement_hash

SOURCE_FLAGS = {
    "unreadable",
    "ocr_uncertain",
    "contradiction",
    "broken_asset",
    "needs_expert",
}
TITLE_ONLY = re.compile(r"^(?:bài\s*\d+\s*[:.]\s*|đề bài\s*[:.]\s*)", re.I)


@dataclass
class Readiness:
    fingerprint: str
    classification: object
    contract: object
    issues: list = field(default_factory=list)
    reused_parking: bool = False

    @property
    def ready(self):
        return not self.issues

    @property
    def reason(self):
        return self.issues[0] if self.issues else ""

    def as_json(self):
        return {
            "ready": self.ready,
            "fingerprint": self.fingerprint,
            "issues": self.issues,
            "contract": self.contract.as_json(),
            "reused_parking": self.reused_parking,
        }


def _fingerprint_language():
    language = Language.objects.filter(key="CPP17").first() or Language.objects.first()
    if language is None:
        raise ValueError("No verification language installed")
    return language


def fingerprint(problem):
    # Tags, rating, authors and editorial edits must not retry a missing-source
    # task. Judge identity covers the statement, limits and actual data files.
    return compute_judge_hash(problem, _fingerprint_language())


def quick_fingerprint(problem):
    """``fingerprint`` from file revisions instead of contents: no test file
    is read. Equal values mean nothing the fingerprint covers has changed
    (any write changes a file's ctime); different values only mean it may
    have."""
    return compute_judge_hash(problem, _fingerprint_language(), read_files=False)


PARKED_QUICK_KEY = "standardization:parked-quick:{}"


def parked_data_changed(route):
    """Whether a parked problem's judge data changed since it was parked.

    The autopilot asks this for many parked problems every few minutes, and
    ``fingerprint`` reads the test files. So the file revisions and judge
    settings (``read_files=False``) are compared first with those seen at the
    last check that found nothing changed: equal means unchanged, without
    reading a file. Only otherwise is the full fingerprint computed."""
    from django.core.cache import cache

    problem = route.problem
    key = PARKED_QUICK_KEY.format(route.pk)
    quick = quick_fingerprint(problem)
    if cache.get(key) == (quick, route.fingerprint):
        return False
    changed = fingerprint(problem) != route.fingerprint
    if not changed:
        cache.set(key, (quick, route.fingerprint), 7 * 24 * 3600)
    return changed


def _safe_path(name):
    return (
        isinstance(name, str)
        and bool(name)
        and "\\" not in name
        and not PurePosixPath(name).is_absolute()
        and all(p not in ("..", ".") for p in name.split("/"))
    )


def test_data_issues(problem):
    """Check judge configuration and archive membership. Execution checks payloads."""
    try:
        init, issue = grading_manifest(problem)
        if issue:
            return [issue]
        if init is None:
            return ["test_manifest_missing"]
        cases = init.get("test_cases")
        if not isinstance(cases, list) or not cases:
            return ["full_tests_missing"]
        members = None
        archive = init.get("archive")
        if archive:
            if not _safe_path(archive):
                return ["unsafe_test_path"]
            with problem_data_storage.open(
                f"{problem.code}/{archive}", "rb"
            ) as stream, ZipFile(stream) as zipped:
                members = {x.filename for x in zipped.infolist() if not x.is_dir()}

        def exists(path, archived=False):
            if not _safe_path(path):
                return False
            if archived and members is not None:
                return path in members
            return problem_data_storage.exists(f"{problem.code}/{path}")

        def files(value):
            if isinstance(value, str):
                return exists(value)
            return (
                isinstance(value, list)
                and bool(value)
                and all(exists(p) for p in value)
            )

        generator = init.get("generator")
        if generator and not files(generator):
            return ["generator_missing"]

        def checker_ok(checker):
            if checker is None:
                return True
            if isinstance(checker, str):
                return (
                    exists(checker)
                    if checker.endswith(".py")
                    else checker in {key for key, _ in CHECKERS}
                )
            if not isinstance(checker, dict):
                return False
            args = checker.get("args") or {}
            if not isinstance(args, dict):
                return False
            if "files" in args and not files(args["files"]):
                return False
            if checker.get("name") in (
                "custom",
                "customcpp",
                "testlib",
                "testlibcms",
                "bridged",
            ):
                return bool(args.get("files"))
            return checker.get("name") in {key for key, _ in CHECKERS}

        if not checker_ok(init.get("checker")):
            return ["checker_missing_or_invalid"]
        count, score = 0, 0

        def visit(items, depth=0):
            nonlocal count, score
            if depth > 8 or not isinstance(items, list) or not items:
                raise ValueError("invalid_test_cases")
            for case in items:
                if not isinstance(case, dict):
                    raise ValueError("invalid_test_cases")
                if not checker_ok(case.get("checker")):
                    raise ValueError("checker_missing_or_invalid")
                points = case.get("points", 1)
                if (
                    type(points) not in (int, float)
                    or not isfinite(points)
                    or points < 0
                ):
                    raise ValueError("invalid_test_score")
                if "batched" in case:
                    before = score
                    visit(case["batched"], depth + 1)
                    score = before + points
                else:
                    generated = case.get("generator") or generator
                    if case.get("generator") and not files(case["generator"]):
                        raise ValueError("generator_missing")
                    if not generated and not all(
                        exists(case.get(key), True) for key in ("in", "out")
                    ):
                        raise ValueError("test_files_missing")
                    count += 1
                    score += points

        visit(cases)
        return [] if count and score > 0 else ["full_test_score_missing"]
    except ValueError as exc:
        return [
            (
                str(exc)
                if str(exc)
                in {
                    "invalid_test_cases",
                    "checker_missing_or_invalid",
                    "invalid_test_score",
                    "generator_missing",
                    "test_files_missing",
                }
                else "test_data_unreadable"
            )
        ]
    except Exception:  # noqa: BLE001 - unreadable storage must fail closed
        # Storage backends and bad ZIPs have different exception types. Do not
        # leak paths or treat a failed read as proof of valid tests.
        return ["test_data_unreadable"]


# A pointer to a figure ("như hình", "xem hình 2", "hình vẽ bên"), not
# geometry vocabulary such as "điểm nằm trong hình chữ nhật".
# "hình" is also the second syllable of ordinary words ("mô hình", "địa
# hình", "hình chữ nhật"), so only explicit pointers count: a pointing verb
# before it, "hình vẽ"/"hình minh họa", or a numbered figure caption.
IMAGE_REFERENCE = re.compile(
    r"(?<![\w])(?:như|theo|xem|ở|tại)\s+(?:các\s+)?(?:hình|ảnh)"
    r"(?=\s*(?:$|[.,;:!?)]|vẽ\b|minh\s+h|\d|bên\b|dưới\b|sau\b|trên\b|này\b|đây\b))"
    r"|(?<![\w])trong\s+(?:hình|ảnh)\s+(?:vẽ|minh\s+h[oọ]a|minh\s+ho[aạ]|\d+)\b"
    r"|(?<![\w]\s)(?<![\w])(?:hình|ảnh)\s+(?:vẽ|minh\s+h[oọ]a|minh\s+ho[aạ])\b"
    r"|(?:^|[.!?:;]\s+)[*_]*(?:hình|ảnh|figure|fig\.)\s*\d+\s*[:.]"
    r"|\b(?:see|shown in|as in)\s+(?:the\s+)?(?:figure|picture|image)\b"
    r"|\b(?:figure|fig\.)\s*\d+\b",
    re.I,
)
MOJIBAKE = re.compile(r"Ã[\x80-\xbf]|Ä[\x80-\xbf]|Æ[\x80-\xbf]|á[º»]|�")
IMAGE_TEXT_MIN_CHARS = 300
MOJIBAKE_MIN = 5


RULE_LINE = re.compile(r"(?m)^[ \t]*[-=*_~#]{3,}[ \t]*$")
HEADING_MARK = re.compile(r"(?m)^[ \t]*#+[ \t]*")


# Bump when readiness rules change: parked problems are then re-triaged
# instead of keeping a verdict made by the old rules.
READINESS_VERSION = "readiness_v3"


def readiness_version():
    return READINESS_VERSION


def parked_verdict_stale(route):
    """Whether a source-parked verdict was made under rules that changed.

    Only a *recorded*, different rules version counts (routes written before
    versions existed keep their verdict), and enabling PDF text only reopens
    problems that were parked because their statement was PDF-only.
    Verification-parked routes are not readiness verdicts and never qualify.
    """
    from django.conf import settings

    if route.state != Route.State.DEFERRED_SOURCE:
        return False
    stored = (route.details_json or {}).get("readiness_version")
    if stored and stored.split("|")[0] != READINESS_VERSION:
        return True
    return route.reason_code == "pdf_statement_only" and bool(
        getattr(settings, "STANDARDIZATION_PDF_TEXT_SOURCE", False)
    )


def statement_body(text):
    """Visible text without rule lines, heading marks or CR/LF noise."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = HEADING_MARK.sub("", RULE_LINE.sub("", text))
    return " ".join(text.split()).strip(" -_:")


def statement_form_issues(classification, plain):
    """Statement forms automation must set aside rather than guess from.

    * a statement that exists only as PDF text (formulas, tables and layout
      are lost) unless ``STANDARDIZATION_PDF_TEXT_SOURCE`` allows it;
    * a statement that lives in, or points the reader to, an image the model
      cannot see;
    * text with broken encoding.
    """
    from django.conf import settings

    from judge.standardization.enums import SourceKind

    issues = []
    kinds = set(classification.source_kinds)
    primary = classification.primary_source
    if primary == SourceKind.PDF_TEXT and not getattr(
        settings, "STANDARDIZATION_PDF_TEXT_SOURCE", False
    ):
        issues.append("pdf_statement_only")
    headings = (classification.inventory or {}).get("headings") or {}
    # A short statement with an illustration is fine when it still states its
    # input and output; without them the task is probably in the picture.
    short_without_io = len(plain) < IMAGE_TEXT_MIN_CHARS and not (
        headings.get("input") and headings.get("output")
    )
    if SourceKind.IMAGE in kinds and (
        not primary
        or (
            primary in (SourceKind.MARKDOWN, SourceKind.LEGACY_HTML)
            and (short_without_io or IMAGE_REFERENCE.search(plain))
        )
    ):
        issues.append("statement_needs_image")
    if len(MOJIBAKE.findall(classification.extracted_text or "")) >= MOJIBAKE_MIN:
        issues.append("statement_unreadable")
    return issues


def source_readiness(
    problem,
    *,
    classification=None,
    require_tests=True,
    use_parking=True,
    with_fingerprint=True,
):
    classification = classification or classify_problem(problem)
    contract = read_contract(problem, classification.extracted_text)
    # The fingerprint hashes the test tree; storage-free callers skip it.
    report = Readiness(
        fingerprint(problem) if with_fingerprint else "", classification, contract
    )
    plain = statement_body(visible_text(classification.extracted_text))
    # Specific reasons first: the first issue is what people see and act on.
    report.issues.extend(statement_form_issues(classification, plain))
    report.issues.extend(sorted(set(classification.quality_flags) & SOURCE_FLAGS))
    if (
        classification.needs_source
        or not TITLE_ONLY.sub("", plain).strip()
        or (TITLE_ONLY.match(plain) and len(plain.split()) <= 10)
        or plain.casefold() == statement_body(visible_text(problem.name)).casefold()
    ):
        report.issues.append("statement_missing")
    if contract.issues:
        report.issues.append("grading_contract_conflict")
    if contract.kind in ("function", "interactive", "output_only"):
        report.issues.append("special_judge_requires_review")
    if require_tests and not report.issues:
        report.issues.extend(test_data_issues(problem))
    if use_parking and not report.issues:
        latest = (
            StandardizationProposal.objects.filter(
                problem=problem, field_group="solution"
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        evidence = latest.evidence_json if latest else {}
        if evidence.get("needs_clarification") is True and evidence.get(
            "statement_hash"
        ) == compute_statement_hash(problem):
            report.issues.append("source_clarification")
        if latest:
            from judge.standardization.independent_review import context

            review = (
                latest.verifications.filter(
                    details_json__kind="independent_reference_review"
                )
                .order_by("-pk")
                .first()
            )
            if (
                review
                and review.details_json.get("identity") == context(latest)
                and any(
                    item.get("group") == "source"
                    for item in review.details_json.get("result", {}).get("issues", [])
                )
            ):
                report.issues.append("source_clarification")
    if use_parking and not report.issues:
        parked = Route.objects.filter(
            problem=problem,
            field_group="",
            fingerprint=report.fingerprint,
            state=Route.State.DEFERRED_SOURCE,
        ).first()
        if parked and not parked_verdict_stale(parked):
            report.issues = [parked.reason_code]
            report.reused_parking = True
    return report


def save_readiness(problem, report, batch=None):
    from judge.standardization.routing import issue_category

    previous = Route.objects.filter(
        problem=problem,
        field_group="",
        fingerprint=report.fingerprint,
        state__in=(Route.State.AUTO_DONE, Route.State.AUTO_PARTIAL),
    ).first()
    state = (
        previous.state
        if report.ready and previous
        else Route.State.READY if report.ready else Route.State.DEFERRED_SOURCE
    )
    return Route.objects.update_or_create(
        problem=problem,
        field_group="",
        defaults={
            "state": state,
            "reason_code": report.reason,
            "fingerprint": report.fingerprint,
            "details_json": {
                **report.as_json(),
                "category": issue_category(report.reason) if report.reason else "",
                "readiness_version": readiness_version(),
            },
            "batch": batch,
        },
    )[0]
