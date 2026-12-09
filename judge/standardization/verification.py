"""Solution verification against the live judge (spec F05, AC10/AC11).

``verify_solution_proposal`` submits the proposal's reference C++ program as
the standardization bot and records a ``StandardizationVerification``:

* ``CE`` verdict                      -> FAILED (compile)
* ``AC`` on the current test set      -> CURRENT_TESTS_PASSED
* any other verdict                   -> FAILED
* judge timeout / no judge            -> UNKNOWN (never PASS)

``test_config_hash`` pins the test/config version the verdict refers to; a
later auto-accept must compare it with the live hash. The Submission itself is
deleted afterwards unless ``STANDARDIZATION_KEEP_VERIFICATION_SUBMISSIONS``
is true (ids and metrics stay in ``details_json``).
"""

import logging
import re
from hashlib import sha256
from math import isclose

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from judge.models import Language, Profile, Submission
from judge.models.standardization import StandardizationVerification
from judge.review.submission_runner import (
    JudgeTimeout,
    judge_and_wait,
    _poll_submission,
)
from judge.standardization.enums import FieldGroup, VerificationLevel
from judge.standardization.contracts import read_contract, missing_files
from judge.standardization.hashing import compute_judge_hash, compute_statement_hash

logger = logging.getLogger(__name__)

BOT_USERNAME_DEFAULT = "standardization_bot"
NAMED_FILES = re.compile(r"(?i)\b([a-z0-9_-]+\.(?:inp|out))\b")


class VerificationError(Exception):
    pass


def get_bot_profile():
    username = getattr(settings, "STANDARDIZATION_BOT_USERNAME", BOT_USERNAME_DEFAULT)
    user, created = User.objects.get_or_create(
        username=username,
        defaults={
            "first_name": "Standardization",
            "last_name": "Bot",
            "is_active": False,
        },
    )
    if not created and user.is_active:
        raise VerificationError(
            "The standardization judge needs a dedicated inactive account."
        )
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=["password"])
    defaults = {}
    language = Language.objects.filter(key="CPP17").first() or Language.objects.first()
    if language is not None:
        defaults["language"] = language
    profile, _ = Profile.objects.get_or_create(user=user, defaults=defaults)
    return profile


def _language_for(proposal):
    key = (proposal.payload_json or {}).get("language_key") or getattr(
        settings, "STANDARDIZATION_VERIFY_LANGUAGE", "CPP17"
    )
    language = Language.objects.filter(key=key).first()
    if language is None:
        raise VerificationError(f"language {key} is not installed")
    return language


def _record(
    proposal,
    level,
    *,
    submission=None,
    metrics=None,
    verdict="",
    details=None,
    judge_name="",
    test_config_hash="",
):
    metrics = metrics or {}
    return StandardizationVerification.objects.create(
        proposal=proposal,
        level=level,
        submission=submission,
        verdict=verdict[:8],
        points=metrics.get("points"),
        time=metrics.get("time"),
        memory=metrics.get("memory"),
        test_config_hash=test_config_hash,
        judge_name=judge_name[:64],
        details_json=details or {},
    )


def has_full_score(submission):
    return (
        submission.status == "D"
        and submission.result == "AC"
        and not submission.is_pretested
        and (submission.case_total or 0) > 0
        and isclose(
            submission.case_points or 0, submission.case_total, rel_tol=0, abs_tol=1e-7
        )
    )


def missing_named_files(statement, code):
    files = set(NAMED_FILES.findall(statement or ""))
    if len(files) != 2 or {name[-3:].lower() for name in files} != {"inp", "out"}:
        return []
    return sorted(
        name
        for name in files
        if not re.search(rf"""["'](?:\./)?{re.escape(name)}["']""", code)
    )


def compiler_diagnostic(output, limit=2400):
    """Keep actionable compiler errors, not just a long header/template trace."""
    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output or "")
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", clean)
    if len(clean) <= limit:
        return clean
    lines = clean.splitlines()
    errors = [
        i
        for i, line in enumerate(lines)
        if re.search(r"\b(?:fatal error|error):", line)
    ]
    selected = set()
    for index in errors[:4]:
        selected.update(range(max(0, index - 1), min(len(lines), index + 5)))
    focused = "\n".join(lines[i] for i in sorted(selected))
    if focused:
        return focused[:limit]
    # Non-GCC tools may not use 'error:'. Preserve both context and the tail.
    half = max(0, (limit - 5) // 2)
    return clean[:half] + "\n...\n" + clean[-half:]


def check_candidate(
    problem,
    language,
    source,
    *,
    timeout_seconds=None,
    keep_submission=False,
    reuse_submission_id=None,
    preflight_file_io=True,
):
    """Return judge evidence bound to the configuration used for this run."""
    problem.refresh_from_db()
    version = compute_judge_hash(problem, language)
    identity = {
        "kind": "full_judge",
        "source_hash": sha256(source.encode()).hexdigest(),
        "judge_hash": version,
    }
    contract = read_contract(problem, problem.description or "")
    if contract.issues:
        return (
            VerificationLevel.UNKNOWN,
            {
                **identity,
                "reason": "grading_contract_conflict",
                "issues": contract.issues,
            },
            {"test_config_hash": version},
        )
    if contract.kind in ("function", "interactive", "output_only"):
        return (
            VerificationLevel.UNKNOWN,
            {**identity, "reason": "special_judge_requires_review"},
            {"test_config_hash": version},
        )
    if preflight_file_io and language.key in ("CPP17", "CPP20"):
        missing = missing_files(contract, source)
        if missing:
            return (
                VerificationLevel.FAILED,
                {
                    **identity,
                    "reason": "io_mismatch",
                    "missing_files": missing,
                    "grading_contract": contract.as_json(),
                },
                {"test_config_hash": version},
            )
    profile = get_bot_profile()
    judge_id = getattr(settings, "STANDARDIZATION_JUDGE_ID", None)
    timeout_seconds = timeout_seconds or getattr(
        settings, "STANDARDIZATION_JUDGE_TIMEOUT", 90
    )
    try:
        if reuse_submission_id:
            previous = Submission.objects.filter(
                pk=reuse_submission_id,
                problem=problem,
                language=language,
                user=profile,
                source__source=source,
            ).first()
            if not previous:
                return (
                    VerificationLevel.UNKNOWN,
                    {**identity, "reason": "pending_submission_missing"},
                    {"test_config_hash": version},
                )
            submission = (
                _poll_submission(previous.pk, timeout_seconds)
                if previous.status in Submission.IN_PROGRESS_GRADING_STATUS
                else previous
            )
        else:
            submission = judge_and_wait(
                problem,
                language,
                source,
                profile,
                timeout_seconds=timeout_seconds,
                judge_id=judge_id,
            )
    except JudgeTimeout as exc:
        return (
            VerificationLevel.UNKNOWN,
            {
                "reason": "timeout",
                "submission_id": exc.submission_id,
                "kept_submission": bool(exc.submission_id),
                "judge_hash": version,
                "source_hash": sha256(source.encode()).hexdigest(),
            },
            {"test_config_hash": version},
        )
    except Exception:
        logger.exception("Standardization judge failed for problem %s", problem.pk)
        return (
            VerificationLevel.UNKNOWN,
            {**identity, "reason": "judge_error"},
            {"test_config_hash": version},
        )

    try:
        problem.refresh_from_db()
        unchanged = version == compute_judge_hash(problem, language)
        verdict = submission.result or ""
        details = {
            "kind": "full_judge",
            "submission_id": submission.pk,
            "kept_submission": bool(keep_submission),
            "verdict": verdict,
            "case_points": submission.case_points,
            "case_total": submission.case_total,
            "language": language.key,
            "judge_hash": version,
            "source_hash": sha256(source.encode()).hexdigest(),
            "reason": "",
        }
        if not unchanged:
            level, details["reason"] = VerificationLevel.UNKNOWN, "tests_changed"
        elif has_full_score(submission):
            level, details["reason"] = (
                VerificationLevel.CURRENT_TESTS_PASSED,
                "full_score",
            )
        elif verdict in ("", "IE", "AB") or (
            verdict == "AC" and not submission.case_total
        ):
            level, details["reason"] = VerificationLevel.UNKNOWN, "judge_unavailable"
        else:
            level, details["reason"] = VerificationLevel.FAILED, (
                "partial_score" if verdict == "AC" else verdict
            )
            if verdict == "CE":
                details["compile_error"] = compiler_diagnostic(submission.error)
            else:
                first_failure = (
                    submission.test_cases.exclude(status="AC")
                    .order_by("case")
                    .values("case", "status")
                    .first()
                )
                if first_failure:
                    details["first_failure"] = first_failure
        fields = {
            "submission": submission if keep_submission else None,
            "metrics": {
                "points": submission.points,
                "time": submission.time,
                "memory": submission.memory,
            },
            "verdict": verdict,
            "judge_name": submission.judged_on.name if submission.judged_on_id else "",
            "test_config_hash": version,
        }
        return level, details, fields
    finally:
        if not keep_submission:
            Submission.objects.filter(pk=submission.pk).delete()


NOT_A_PARTIAL_SCORE = {
    "CE",
    "io_mismatch",
    "timeout",
    "judge_error",
    "judge_unavailable",
    "tests_changed",
    "grading_contract_conflict",
    "special_judge_requires_review",
    "pending_submission_missing",
}


SUBTASK_HASH_CACHE_SECONDS = 120
SUBTASK_GIVE_UP_RETRY = 24 * 3600


def subtask_test_hash(problem, *, fresh=False):
    """Version of the tests subtask programs are judged on (always C++17).

    Hashing walks the test tree, so the value is cached briefly per problem
    for renders and gates. Judging reads it ``fresh``: results are labelled
    with the tests they were judged on. ``None`` means unknown (e.g. tests
    being uploaded): callers then neither publish subtask code nor queue a
    re-check.
    """
    from django.core.cache import cache

    key = f"standardization:subtask-test-hash:{problem.pk}"
    value = None if fresh else cache.get(key)
    if value is not None:
        return value
    language = Language.objects.filter(key="CPP17").first()
    try:
        value = compute_judge_hash(problem, language) if language else ""
    except OSError:
        logger.info("test data of problem %s unreadable while hashing", problem.pk)
        return None
    cache.set(key, value, SUBTASK_HASH_CACHE_SECONDS)
    return value


def subtask_checks_state(proposal, problem=None):
    """``current`` | ``stale`` | ``missing`` | ``gave_up`` | ``unknown``.

    * current: results judged on the tests in place now;
    * stale: results from replaced tests (re-judge; publish nothing);
    * gave_up: three attempts hit judge outages; retried after a day, and
      the editorial may meanwhile be applied without subtask code;
    * unknown: the test version cannot be read right now.
    """
    evidence = proposal.evidence_json or {}
    if "subtask_checks" in evidence:
        current = subtask_test_hash(problem or proposal.problem)
        if current is None:
            return "unknown"
        return (
            "current"
            if evidence.get("subtask_checks_test_hash") == current
            else "stale"
        )
    if evidence.get("subtask_checks_gave_up"):
        return "gave_up"
    return "missing"


def subtask_checks_current(proposal, problem=None):
    """Results that may be published: judged on the current tests."""
    return subtask_checks_state(proposal, problem) == "current"


def reviewed_programs(proposal):
    """Subtask programs a person saw in the text they approved or certified
    (keys of ``subtask_checks``), or None before any such decision."""
    reviewed = (proposal.evidence_json or {}).get("subtask_reviewed")
    return None if reviewed is None else {str(key) for key in reviewed}


def visible_programs(proposal, problem=None):
    """Keys of the subtask programs the published text shows right now."""
    evidence = proposal.evidence_json or {}
    if not subtask_checks_current(proposal, problem):
        return set()
    shown = {
        key
        for key, check in (evidence.get("subtask_checks") or {}).items()
        if check.get("ok")
    }
    reviewed = reviewed_programs(proposal)
    return shown if reviewed is None else shown & reviewed


def freeze_subtask_section(proposal, problem=None):
    """Record which subtask programs the text a person is approving or
    certifying shows. Later results can then only drop programs from the
    published text, never add code nobody reviewed (a check that finishes
    after approval, or a retry after judging was given up). Returns the
    evidence to save; the caller holds the row lock."""
    return {
        **(proposal.evidence_json or {}),
        "subtask_reviewed": sorted(visible_programs(proposal, problem)),
    }


def subtask_checks_settled(proposal, problem=None):
    """Nothing to wait for: current results, judging given up for now (the
    editorial is then published without subtask code), or a person already
    reviewed a text without subtask code (no later result can be shown)."""
    if reviewed_programs(proposal) == set():
        return True
    return subtask_checks_state(proposal, problem) in ("current", "gave_up")


def subtask_checks_needed(proposal, problem=None):
    """Whether a (re-)check should be queued now."""
    if reviewed_programs(proposal) == set():
        return False  # nothing judged now could join the reviewed text
    state = subtask_checks_state(proposal, problem)
    if state in ("missing", "stale"):
        return True
    if state == "gave_up":
        from datetime import datetime

        stamp = (proposal.evidence_json or {}).get("subtask_checks_gave_up")
        try:
            age = timezone.now() - datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            return True
        return age.total_seconds() >= SUBTASK_GIVE_UP_RETRY
    return False


def published_text(proposal, problem=None):
    """The editorial as it will be published: the draft text plus the
    subtask programs the judge confirmed on the current tests, limited to
    those a person saw when approving or certifying it."""
    from judge.standardization.steps import editorial_with_subtasks

    evidence = dict(proposal.evidence_json or {})
    reviewed = reviewed_programs(proposal)
    if reviewed is not None:
        evidence["subtask_checks"] = {
            key: check
            for key, check in (evidence.get("subtask_checks") or {}).items()
            if key in reviewed
        }
    return editorial_with_subtasks(
        proposal.payload_json or {},
        evidence,
        current=subtask_checks_current(proposal, problem),
    )


def subtask_programs(proposal):
    from judge.standardization.steps import full_subtask_index

    structured = (proposal.payload_json or {}).get("structured") or {}
    guides = structured.get("subtask_guides") or []
    full = full_subtask_index(guides)
    return [
        (index, item)
        for index, item in enumerate(guides)
        if index != full and (item.get("cpp_code") or "").strip()
    ]


def subtask_batches(problem, count):
    """True when the problem's test batches (``S`` markers) match the subtasks
    one-to-one, so subtask ``i`` can be checked against batch ``i``."""
    return count > 0 and problem.cases.filter(type="S").count() == count


def _batch_passed(submission, position):
    """Whether batch ``position + 1`` (judge batches are numbered from 1 in
    test order) passed entirely. A batch with no recorded rows did not."""
    cases = list(submission.test_cases.filter(batch=position + 1))
    return bool(cases) and all(row.status == "AC" for row in cases)


def _covered_subtasks(guides, index):
    """Subtasks whose every test a correct program for ``index`` solves: itself
    and those it ``includes`` (1-based numbers stated by the model), closed
    transitively. Drafts written before ``includes`` existed assume nested
    subtasks (each includes all earlier ones)."""
    if "includes" not in guides[index]:
        return set(range(index + 1))
    covered, todo = set(), [index]
    while todo:
        current = todo.pop()
        if current in covered:
            continue
        covered.add(current)
        for number in guides[current].get("includes") or []:
            if (
                isinstance(number, int)
                and not isinstance(number, bool)
                and 1 <= number <= len(guides)
            ):
                todo.append(number - 1)
    return covered


def _required_share(guides, index):
    """Least fraction of the score a correct program for subtask ``index``
    earns: the shares of the subtasks it covers. None if one is not stated."""
    shares = [
        guides[i].get("percent") for i in sorted(_covered_subtasks(guides, index))
    ]
    if any(
        isinstance(share, bool) or not isinstance(share, (int, float))
        for share in shares
    ):
        return None
    return sum(shares) / 100


class SubtaskJudgeUnavailable(Exception):
    """The judge gave no verdict (outage, timeout, changed tests): retry later."""


class SubtaskChecksContinue(Exception):
    """This task judged its share of programs; the rest go to a new task."""

    def __init__(self, judged):
        super().__init__(judged)
        self.judged = judged


# Reasons that say nothing about the program, only about the judge.
JUDGE_INFRA_REASONS = {
    "judge_error",
    "judge_unavailable",
    "tests_changed",
    "pending_submission_missing",
}
# Drafts that can still be applied; subtask results stay useful for them.
CHECKABLE_STATUSES = ("pending_review", "approved", "auto_accepted", "blocked_contest")


def subtask_fingerprint(proposal):
    """Identity of the programs being judged, to detect a changed draft."""
    return sha256(
        "\n\x00".join(
            item["cpp_code"] for _, item in subtask_programs(proposal)
        ).encode()
    ).hexdigest()


def check_subtask_programs(proposal, *, max_programs=None):
    """Judge every subtask program of a guided editorial on the real tests.

    Results are stored as evidence only; the draft's text is never rewritten.
    ``steps.editorial_with_subtasks`` adds the passing programs to the text
    that reviewers see, certify and that ``apply`` publishes.

    * When the test batches line up with the subtasks, program ``i`` must pass
      every case of batch ``i`` (right for nested and independent subtasks).
    * Otherwise it must earn the shares of the subtasks it covers: its own
      plus those whose limits it includes (``includes``: nested subtasks
      include all earlier ones, independent ones none). With a share not
      stated it is dropped.
    * A program still grading when our wait runs out (slow brute force) is a
      final "not passed" for that program only.
    * A judge outage raises ``SubtaskJudgeUnavailable``; results of programs
      already judged in that attempt are kept and reused by the retry.
    * ``max_programs`` bounds how many programs one call judges: after that
      the results so far are kept the same way and ``SubtaskChecksContinue``
      asks for a new task, so a draft with several slow programs never holds
      one worker for long.

    Returns the checks, or None when there is nothing to judge or the draft
    changed meanwhile.
    """
    programs = subtask_programs(proposal)
    if not programs:
        return None
    started = subtask_fingerprint(proposal)
    structured = (proposal.payload_json or {}).get("structured") or {}
    guides = structured.get("subtask_guides") or []
    checks = {}
    skipped = ""
    if not getattr(settings, "STANDARDIZATION_VERIFY_SUBTASK_CODE", True):
        skipped = "disabled"
    else:
        problem = proposal.problem
        tests = subtask_test_hash(problem, fresh=True)
        if tests is None:
            raise SubtaskJudgeUnavailable("test_data_unreadable")
        partial = {
            key: value
            for key, value in (
                (proposal.evidence_json or {}).get("subtask_checks_partial") or {}
            ).items()
            if value.get("tests") == tests
        }
        language = Language.objects.get(key="CPP17")
        batches = subtask_batches(problem, len(guides))
        timeout = getattr(settings, "STANDARDIZATION_SUBTASK_JUDGE_TIMEOUT", 600)
        judged_now = 0
        for index, item in programs:
            source_hash = sha256(item["cpp_code"].encode()).hexdigest()
            reused = partial.get(str(index))
            if reused and reused.get("source_hash") == source_hash:
                checks[str(index)] = reused
                continue
            if max_programs and judged_now >= max_programs:
                _keep_partial(proposal, checks, tests)
                raise SubtaskChecksContinue(judged_now)
            judged_now += 1
            level, details, fields = check_candidate(
                problem,
                language,
                item["cpp_code"],
                timeout_seconds=timeout,
                keep_submission=bool(batches),
            )
            submission = (fields or {}).get("submission")
            reason = details.get("reason", "")
            ratio, need = 0.0, None
            try:
                if reason == "timeout":
                    # Still grading after the wait: too slow to show as a
                    # working program for its subtask. Final for this one.
                    rule, ok = "timeout", False
                elif (
                    level == VerificationLevel.UNKNOWN or reason in JUDGE_INFRA_REASONS
                ):
                    _keep_partial(proposal, checks, tests)
                    raise SubtaskJudgeUnavailable(reason or str(level))
                else:
                    total = details.get("case_total") or 0
                    ratio = (details.get("case_points") or 0) / total if total else 0.0
                    judged = reason not in NOT_A_PARTIAL_SCORE and total > 0
                    if batches and submission is not None:
                        rule = "batch"
                        ok = judged and _batch_passed(submission, index)
                    else:
                        need = _required_share(guides, index)
                        if need is None:
                            # No stated share and no batch to check: the
                            # program cannot be shown to solve its subtask.
                            rule, ok = "share_unknown", False
                        else:
                            rule = "share"
                            ok = judged and ratio > 0 and ratio + 1e-9 >= need
            finally:
                _discard_judge_run(submission, details)
            checks[str(index)] = {
                "ok": ok,
                "rule": rule,
                "ratio": round(ratio, 4),
                "need": need,
                "reason": reason,
                "title": item.get("title", ""),
                "source_hash": source_hash,
                "tests": tests,
            }
    return _store_subtask_checks(
        proposal, started, checks, skipped, tests=None if skipped else tests
    )


def _keep_partial(proposal, checks, tests):
    """Save the programs judged so far, so a retry does not redo them."""
    if not checks:
        return
    with transaction.atomic():
        current = type(proposal).objects.select_for_update().get(pk=proposal.pk)
        evidence = dict(current.evidence_json or {})
        kept = dict(evidence.get("subtask_checks_partial") or {})
        kept.update({key: {**value, "tests": tests} for key, value in checks.items()})
        evidence["subtask_checks_partial"] = kept
        current.evidence_json = evidence
        current.save(update_fields=["evidence_json"])


def _discard_judge_run(submission, details):
    """Remove a subtask judge run, including one left grading by a timeout."""
    if getattr(settings, "STANDARDIZATION_KEEP_VERIFICATION_SUBMISSIONS", False):
        return
    pk = submission.pk if submission is not None else None
    if pk is None and details.get("kept_submission"):
        pk = details.get("submission_id")
    if not pk:
        return
    pending = Submission.objects.filter(pk=pk).first()
    if pending is None:
        return
    if pending.status not in ("D", "IE", "CE", "AB"):
        try:
            from judge.judgeapi import abort_submission

            abort_submission(pending)
        except Exception:  # noqa: BLE001 - bridge down: deleting is still right
            logger.warning("could not abort subtask judge run %s", pk)
    Submission.objects.filter(pk=pk).delete()


def _store_subtask_checks(proposal, started, checks, skipped="", *, tests=None):
    """Merge the results into the current row as evidence only.

    Judging takes minutes; the draft may meanwhile be approved (results still
    apply), applied/rejected (results are moot) or replaced by different
    programs (results are stale). Other evidence written meanwhile is kept.
    ``tests`` is the test version read before judging: results are stored
    only while the tests are still that version, otherwise they are dropped
    and the housekeeping sweep judges again on the new tests.
    """
    with transaction.atomic():
        current = type(proposal).objects.select_for_update().get(pk=proposal.pk)
        if (
            current.status not in CHECKABLE_STATUSES
            or subtask_fingerprint(current) != started
        ):
            logger.info(
                "subtask checks for proposal %s discarded: draft moved on", proposal.pk
            )
            return None
        now = subtask_test_hash(current.problem, fresh=True)
        if now is None:
            return None  # tests are changing right now; the sweep retries
        if tests is not None and now != tests:
            logger.info(
                "subtask checks for proposal %s discarded: tests replaced while "
                "judging",
                proposal.pk,
            )
            return None
        evidence = dict(current.evidence_json or {})
        evidence["subtask_checks"] = checks
        evidence["subtask_checks_test_hash"] = now
        for key in (
            "subtask_checks_error",
            "subtask_checks_skipped",
            "subtask_checks_partial",
            "subtask_checks_gave_up",
        ):
            evidence.pop(key, None)
        if skipped:
            evidence["subtask_checks_skipped"] = skipped
        current.evidence_json = evidence
        current.save(update_fields=["evidence_json"])
    proposal.evidence_json = evidence
    return checks


SUBTASK_CHECK_MAX_ATTEMPTS = 3


def record_subtask_check_error(proposal, error):
    """Count a failed attempt. After the last one, mark the check as given up:
    the editorial may be applied without subtask code meanwhile, and the
    housekeeping task tries again after a day. Nothing is stored as results."""
    with transaction.atomic():
        current = type(proposal).objects.select_for_update().get(pk=proposal.pk)
        evidence = dict(current.evidence_json or {})
        failure = dict(evidence.get("subtask_checks_error") or {})
        failure = {
            "attempts": int(failure.get("attempts", 0)) + 1,
            "last": str(error)[:300],
        }
        if failure["attempts"] >= SUBTASK_CHECK_MAX_ATTEMPTS:
            evidence["subtask_checks_gave_up"] = timezone.now().isoformat()
        evidence["subtask_checks_error"] = failure
        current.evidence_json = evidence
        current.save(update_fields=["evidence_json"])
    return failure


def verify_solution_proposal(
    proposal, *, timeout_seconds=None, keep_submission=None, reuse_only=False
):
    """Judge the proposal's reference code; return the verification row."""
    if proposal.field_group != FieldGroup.SOLUTION:
        raise VerificationError("only SOLUTION proposals are verified by judging")
    source = (proposal.payload_json or {}).get("cpp_code") or ""
    if not source.strip():
        return record_candidate(
            proposal, VerificationLevel.UNKNOWN, {"reason": "missing_code"}, {}
        )
    evidence = proposal.evidence_json or {}
    if evidence.get("guided"):
        if evidence.get("statement_hash") and evidence[
            "statement_hash"
        ] != compute_statement_hash(proposal.problem):
            return record_candidate(
                proposal, VerificationLevel.UNKNOWN, {"reason": "source_changed"}, {}
            )
    if keep_submission is None:
        keep_submission = getattr(
            settings, "STANDARDIZATION_KEEP_VERIFICATION_SUBMISSIONS", False
        )
    language = _language_for(proposal)
    latest = proposal.verifications.order_by("-created_at", "-pk").first()
    pending = (
        latest.details_json
        if latest and latest.level == VerificationLevel.UNKNOWN
        else {}
    )
    reuse = None
    if (
        pending.get("reason") in ("timeout", "judge_poll_exhausted")
        and pending.get("submission_id")
        and pending.get("judge_hash") == compute_judge_hash(proposal.problem, language)
        and pending.get("source_hash") == sha256(source.encode()).hexdigest()
    ):
        reuse = pending["submission_id"]
    if reuse_only and not reuse:
        return record_candidate(
            proposal,
            VerificationLevel.UNKNOWN,
            {"reason": "pending_evidence_changed"},
            {},
        )
    level, details, fields = check_candidate(
        proposal.problem,
        language,
        source,
        timeout_seconds=timeout_seconds,
        keep_submission=keep_submission,
        **({"preflight_file_io": False} if evidence.get("reference") else {}),
        **({"reuse_submission_id": reuse} if reuse else {}),
    )
    return record_candidate(proposal, level, details, fields)


def current_full_row(proposal, problem=None):
    source = (proposal.payload_json or {}).get("cpp_code") or ""
    if not source:
        return None
    problem = problem or proposal.problem
    contract = read_contract(problem, problem.description or "")
    if contract.issues or contract.kind in ("function", "interactive", "output_only"):
        return None
    version = compute_judge_hash(problem, _language_for(proposal))
    source_hash = sha256(source.encode()).hexdigest()
    for row in proposal.verifications.filter(
        test_config_hash=version, details_json__source_hash=source_hash
    ).order_by("-created_at", "-pk"):
        # New hard failures defeat earlier successes of this exact identity.
        # Informational checks must not hide a full judge pass.
        if row.level == VerificationLevel.FAILED:
            return None
        details = row.details_json or {}
        if (
            row.level
            in (
                VerificationLevel.CURRENT_TESTS_PASSED,
                VerificationLevel.ADDITIONAL_CHECKS_PASSED,
            )
            and details.get("reason") == "full_score"
            and details.get("kind", "full_judge") == "full_judge"
        ):
            return row
    return None


def current_full_verification(proposal, problem=None):
    return current_full_row(proposal, problem) is not None


def editorial_review_passes(proposal, problem=None):
    """A full judge pass verifies code, not explanatory prose.

    Certificates are server records, never flags supplied in model JSON.
    Uncertified prose is deferred; reviewing it is optional, not a required
    action for the other field groups to continue.
    """
    problem = problem or proposal.problem
    digest = sha256(published_text(proposal).encode()).hexdigest()
    code = sha256((proposal.payload_json.get("cpp_code") or "").encode()).hexdigest()
    row = (
        proposal.verifications.filter(
            details_json__kind="editorial_consistency",
            details_json__editorial_hash=digest,
            details_json__source_hash=code,
            test_config_hash=compute_judge_hash(problem, _language_for(proposal)),
        )
        .order_by("-created_at", "-pk")
        .first()
    )
    return bool(
        row
        and row.level == VerificationLevel.ADDITIONAL_CHECKS_PASSED
        and row.details_json.get("method") == "human_review"
        and row.details_json.get("reviewer_id")
    )


def record_editorial_review(proposal, actor, *, note=""):
    from judge.standardization.permissions import (
        can_review_standardization,
        can_view_problem_source,
    )
    from judge.standardization.apply import StandardizationError

    if not can_review_standardization(actor.user) or not can_view_problem_source(
        actor.user, proposal.problem
    ):
        raise StandardizationError("Không có quyền xác nhận lời giải.")
    if proposal.field_group != FieldGroup.SOLUTION or not current_full_verification(
        proposal
    ):
        raise StandardizationError(
            "Cần chấm đủ test hiện tại trước khi xác nhận nội dung lời giải."
        )
    if subtask_programs(proposal) and not subtask_checks_settled(proposal):
        raise StandardizationError(
            "Code subtask đang được chấm; xác nhận sau khi chấm xong để duyệt đúng bản sẽ đăng."
        )
    with transaction.atomic():
        proposal = type(proposal).objects.select_for_update().get(pk=proposal.pk)
        if subtask_programs(proposal):
            # The certified text is the published text from now on.
            proposal.evidence_json = freeze_subtask_section(proposal)
            proposal.save(update_fields=["evidence_json"])
        return _record(
            proposal,
            VerificationLevel.ADDITIONAL_CHECKS_PASSED,
            test_config_hash=compute_judge_hash(
                proposal.problem, _language_for(proposal)
            ),
            details={
                "kind": "editorial_consistency",
                "method": "human_review",
                "reviewer_id": actor.pk,
                "reason": "editorial_reviewed",
                "note": note[:2000],
                "editorial_hash": sha256(published_text(proposal).encode()).hexdigest(),
                "source_hash": sha256(
                    (proposal.payload_json.get("cpp_code") or "").encode()
                ).hexdigest(),
            },
        )


def record_candidate(proposal, level, details, fields, *, expected_latest_id=None):
    with transaction.atomic():
        proposal = type(proposal).objects.select_for_update().get(pk=proposal.pk)
        if (
            expected_latest_id is not None
            and proposal.verifications.order_by("-created_at", "-pk").first().pk
            != expected_latest_id
        ):
            return None
        row = _record(proposal, level, details=details, **fields)
        evidence = dict(proposal.evidence_json or {})
        evidence["verification"] = level
        evidence["verification_id"] = row.pk
        proposal.evidence_json = evidence
        proposal.save(update_fields=["evidence_json"])
    from judge.standardization.reconciliation import reconcile_verification

    reconcile_verification(row)
    if (
        level == VerificationLevel.CURRENT_TESTS_PASSED
        and details.get("reason") == "full_score"
        and subtask_programs(proposal)
        and subtask_checks_needed(proposal)
    ):
        # Every judge path (in-run, Verify, late reconcile, policy) ends here,
        # so subtask programs are judged once the full program is confirmed,
        # on their own task with a longer timeout.
        from judge.tasks.standardization import enqueue_subtask_check

        transaction.on_commit(lambda: enqueue_subtask_check(proposal.pk))
    if level == VerificationLevel.FAILED and (proposal.evidence_json or {}).get(
        "guided"
    ):
        from judge.tasks.standardization import resume_guided_verification

        transaction.on_commit(lambda: resume_guided_verification.delay(row.pk))
    if details.get("reason") == "timeout" and (proposal.evidence_json or {}).get(
        "guided"
    ):
        from judge.tasks.standardization import poll_guided_verification

        transaction.on_commit(
            lambda: poll_guided_verification.apply_async(args=[row.pk], countdown=30)
        )
    return row


def latest_level(proposal):
    row = proposal.verifications.order_by("-created_at", "-pk").first()
    return row.level if row else VerificationLevel.UNVERIFIED
