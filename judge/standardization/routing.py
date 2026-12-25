"""Durable per-field outcomes; parked work is not a mandatory review queue."""

from judge.models import Problem
from judge.models.standardization import (
    StandardizationDisposition as Route,
    StandardizationProposal,
)
from judge.standardization.enums import FieldGroup, ProposalStatus
from judge.standardization.readiness import (
    fingerprint,
    quick_fingerprint,
    readiness_version,
)
from judge.standardization import format_v1

INFRA_REASONS = {
    "timeout",
    "judge_timeout",
    "judge_error",
    "judge_unavailable",
    "judge_poll_exhausted",
    "pending_submission_missing",
    "workflow_error",
    "dispatch_failed",
    "queue_stale",
    "provider:config",
    "provider:credentials",
    "provider:rate_limit",
}
# Whole-run outcomes the autopilot retries after its cool-down. A daily
# budget cap clears by itself; a per-run, per-problem or total cap needs a
# person to raise it, so those runs are parked for review instead.
RETRY_REASONS = INFRA_REASONS | {"budget:day"}

ISSUE_LABELS = {
    "source": "Đề bài, PDF/ảnh hoặc quy tắc chưa rõ",
    "tests": "Bộ test, checker hoặc hợp đồng chấm",
    "content": "Bố cục đề cần kiểm tra",
    "solution": "Hướng dẫn thuật toán cần kiểm tra",
    "tags": "Tag cần kiểm tra",
    "points": "Độ khó cần kiểm tra",
    "config": "Cấu hình chưa áp dụng được",
    "infrastructure": "Máy chấm, dịch vụ hoặc ngân sách",
    "policy": "Chờ policy hoặc đến lượt xử lý",
}


POLICY_REASONS = {"policy_blocked", "policy_not_evaluated"}


def issue_category(reason, group=""):
    if reason in POLICY_REASONS:
        return "policy"
    if reason in INFRA_REASONS or reason.startswith(
        ("provider:", "budget:", "review:")
    ):
        return "infrastructure"
    if reason in (
        "grading_contract_conflict",
        "special_judge_requires_review",
    ) or reason.startswith(
        ("test_", "full_test", "checker_", "generator_", "grading_", "invalid_test")
    ):
        return "tests"
    if reason in (
        "statement_missing",
        "pdf_statement_only",
        "statement_needs_image",
        "statement_unreadable",
        "source_clarification",
        "broken_asset",
        "unreadable",
        "needs_expert",
        "ocr_uncertain",
    ):
        return "source"
    return group or "source"


GROUP_REASONS = {
    "content": "content_preservation_unproven",
    "solution": "editorial_verification_required",
    "tags": "tag_evidence_required",
    "points": "rating_evidence_required",
    "config": "config_unresolved",
}

# A draft nobody evaluated is waiting for a policy, not failing one. Only these
# statuses can still be applied, so only they may be labelled that way.
AWAITING_POLICY_STATUSES = (ProposalStatus.PENDING_REVIEW, ProposalStatus.APPROVED)
# Drafts that may still be applied and change the field. Any other latest
# draft (applied, rejected, sent back, stale, failed …) leaves the field as
# it is now.
OPEN_DRAFT_STATUSES = (
    ProposalStatus.DRAFT,
    ProposalStatus.PENDING_REVIEW,
    ProposalStatus.APPROVED,
    ProposalStatus.AUTO_ACCEPTED,
    ProposalStatus.BLOCKED_CONTEST,
)
# A strict statement counts as done unless its latest content draft could
# still be applied, or reports the statement itself missing or unclear.
CONTENT_HOLD_STATUSES = OPEN_DRAFT_STATUSES + (
    ProposalStatus.NEEDS_SOURCE,
    ProposalStatus.NEEDS_CLARIFICATION,
)


def _editorial_uncertified(proposal):
    """AC verifies code, not prose: without a reviewer's certificate a guided
    editorial needs one, unless independent review can supply it under a
    policy (then the policy sweep is what is missing)."""
    from django.conf import settings

    from judge.standardization.verification import editorial_review_passes

    return bool(
        (proposal.evidence_json or {}).get("guided")
        and not getattr(settings, "STANDARDIZATION_INDEPENDENT_REVIEW", False)
        and not editorial_review_passes(proposal)
    )


def _subtask_checks_pending(proposal):
    from judge.standardization.verification import (
        subtask_checks_settled,
        subtask_programs,
    )

    return bool(subtask_programs(proposal) and not subtask_checks_settled(proposal))


def _recorded_blocker(proposal):
    """True when the draft itself records why it cannot be applied as-is.

    Mirrors only evidence the pipeline wrote; it never re-runs a policy gate.
    """
    evidence = proposal.evidence_json or {}
    group = proposal.field_group
    if proposal.status not in AWAITING_POLICY_STATUSES:
        return True
    if evidence.get("needs_clarification") is True or evidence.get("deferred_reason"):
        return True
    if group == FieldGroup.CONTENT:
        validation = evidence.get("validation")
        return bool(
            (validation and validation != "STRICT_OK")
            or evidence.get("warnings")
            or evidence.get("unverified_spans")
        )
    if group == FieldGroup.SOLUTION:
        from judge.standardization.verification import current_full_verification

        return bool(
            evidence.get("solution_quality_errors")
            or not current_full_verification(proposal)
            or _subtask_checks_pending(proposal)
            or _editorial_uncertified(proposal)
        )
    if group == FieldGroup.TAGS:
        return bool(
            evidence.get("unresolved")
            or not (proposal.payload_json or {}).get("type_ids")
        )
    if group == FieldGroup.POINTS:
        return bool(
            evidence.get("insufficient_evidence") or evidence.get("in_range") is False
        )
    if group == FieldGroup.CONFIG:
        return not _config_draft_current(proposal)
    return False


def _config_draft_current(proposal):
    """A configuration draft is computed by rules, so it has all its evidence
    while it still says exactly what the profile would write now. A profile
    that cannot be resolved, or a problem whose plan changed, holds it."""
    from judge.standardization import config_profile

    try:
        # Judge availability says nothing about the draft; the policy
        # checks it when applying.
        plan = config_profile.plan_config(
            proposal.problem, config_profile.resolve_context(require_judge=False)
        )
    except Exception:  # noqa: BLE001 - any resolution failure holds the group
        return False
    return not plan.is_noop() and plan.to_json() == (proposal.diff_json or {})


def _field_reason(proposal):
    evidence = proposal.evidence_json or {}
    if evidence.get("error"):
        return evidence["error"]
    ev = evidence.get("auto_apply") or {}
    conditions = ev.get("conditions") or {}
    # Stable grouping is based on the actual failed condition, not model text.
    if isinstance(conditions, dict) and conditions:
        failed = {
            name
            for name, value in conditions.items()
            if not (value.get("ok") if isinstance(value, dict) else value[0])
        }
        if failed == {"policy"}:
            return "policy_blocked"
    elif not _recorded_blocker(proposal):
        # No policy has looked at this draft (auto-apply off or out of scope).
        # Saying "preservation unproven" here would misreport a proven draft.
        return "policy_not_evaluated"
    if proposal.field_group == FieldGroup.SOLUTION and _subtask_checks_pending(
        proposal
    ):
        return "subtask_programs_pending"
    return GROUP_REASONS.get(proposal.field_group, "conditions_not_met")


def _keep_human_route(problem, group, version, batch):
    Route.objects.update_or_create(
        problem=problem,
        field_group=group,
        defaults={
            "state": Route.State.AUTO_DONE,
            "reason_code": "human_standardized",
            "fingerprint": version,
            "batch": batch,
            "details_json": {"category": group, "evidence_kind": "existing_human_work"},
        },
    )


def refresh_routes(problem, batch=None, *, report=None):
    """Materialize current exceptions, including fields never eligible to sweep.

    Do not overwrite model drafts or turn errors into compulsory manual review.
    The problem lock serializes route summaries with ordinary apply operations.
    ``report`` reuses a readiness report the caller just computed (triage),
    since classifying the statement and hashing the tests is the costly part.
    """
    from django.db import transaction
    from judge.standardization.readiness import source_readiness, save_readiness
    from judge.standardization.verification import current_full_verification

    from judge.standardization import existing

    from judge.standardization.verification import subtask_test_hash

    # Classifying the statement and hashing the tests is the costly part:
    # do it before taking the row lock, then check under the lock, from file
    # revisions and judge settings only, that nothing it read has changed.
    if report is None:
        report = source_readiness(problem)
    seen = quick_fingerprint(problem)
    # The per-draft checks below read the subtask test hash (a walk of the
    # test tree): warm its cache here so they do not walk it under the lock.
    subtask_test_hash(problem)
    with transaction.atomic():
        problem = Problem.objects.select_for_update().get(pk=problem.pk)
        if quick_fingerprint(problem) != seen:
            report = source_readiness(problem)
        before = Route.objects.filter(problem=problem, field_group="").first()
        whole = save_readiness(problem, report, batch)
        human = existing.human_groups(problem) if existing.protect_enabled() else set()
        latest = {}
        for p in StandardizationProposal.objects.filter(problem=problem).order_by(
            "-created_at", "-pk"
        ):
            latest.setdefault(p.field_group, p)
        # Teacher tags are only extended, so an open tag draft keeps its own
        # route until it is applied or dropped. A teacher's editorial or
        # difficulty is never replaced automatically, but an AI draft for it
        # that is still open (e.g. written before the teacher's work) stays
        # visible for a person to apply or drop, instead of being orphaned.
        open_over_human = {
            group
            for group in human
            if group in existing.PROTECTED_GROUPS
            and latest.get(group) is not None
            and latest[group].status in OPEN_DRAFT_STATUSES
        }
        human = {
            group
            for group in human
            if group not in open_over_human
            and (
                group in existing.PROTECTED_GROUPS
                or latest.get(group) is None
                or latest[group].status not in AWAITING_POLICY_STATUSES
            )
        }
        for group in human:
            _keep_human_route(problem, group, report.fingerprint, batch)
        if not report.ready:
            whole.details_json = {
                **whole.details_json,
                "category": issue_category(report.reason),
                "action": "Bổ sung hoặc sửa dữ liệu nguồn rồi chạy lại kiểm tra.",
            }
            whole.save(update_fields=["details_json", "updated_at"])
            return whole
        run_info = (batch.counters_json or {}) if batch else {}
        run_reason = run_info.get("reason", "")
        pending_technical = (
            run_info.get("phase") == "needs_review"
            and issue_category(run_reason) == "infrastructure"
        )
        completed = []
        deferred, infra, policy_waiting = [], [], []
        completed.extend(human)
        for group, p in latest.items():
            if group not in ("content", "solution", "tags", "points", "config"):
                continue
            if group in human:
                continue  # kept as people wrote it; route written above
            applied = p.status == ProposalStatus.APPLIED
            reason = _field_reason(p)
            state = Route.State.DEFERRED_VERIFICATION
            if pending_technical and group in ("solution", "tags", "points"):
                reason = run_reason
            solution_id = (
                p.pk
                if group == "solution"
                else p.evidence_json.get("solution_proposal_id")
            )
            from judge.models.standardization import StandardizationVerification

            review = (
                StandardizationVerification.objects.filter(
                    proposal_id=solution_id,
                    details_json__kind="independent_reference_review",
                )
                .order_by("-pk")
                .first()
                if solution_id
                else None
            )
            review_issues = [
                item["reason"]
                for item in (
                    review.details_json.get("result", {}).get("issues", [])
                    if review
                    else []
                )
                if item.get("group") == group
            ]
            if solution_id:
                from judge.standardization.independent_review import context

                owner = latest.get("solution")
                review_error = (
                    (owner.evidence_json or {}).get("independent_review_error")
                    if owner and owner.pk == solution_id
                    else None
                )
                if review_error and review_error.get("identity") == context(owner):
                    reason = review_error["code"]
            if group in open_over_human:
                reason = "human_work_open_draft"
            if applied:
                from judge.standardization.snapshot import capture_group

                applied = capture_group(problem, group) == (p.after_json or {})
            if applied and (
                group != "solution" or current_full_verification(p, problem)
            ):
                state, reason = Route.State.AUTO_DONE, "applied"
                if (
                    group == "content"
                    and format_v1.validate(problem.description or "").label
                    != "STRICT_OK"
                ):
                    state, reason = (
                        Route.State.AUTO_PARTIAL,
                        "headings_preserved_example_layout_deferred",
                    )
                else:
                    completed.append(group)
            elif applied and group == "solution":
                reason = "tests_changed"
            if reason in POLICY_REASONS:
                category = "policy"
                policy_waiting.append(group)
            else:
                category = issue_category(reason, group)
            if category == "infrastructure":
                state = Route.State.RETRY_INFRA
                infra.append(group)
            elif state not in (Route.State.AUTO_DONE,) and category != "policy":
                deferred.append(group)
            Route.objects.update_or_create(
                problem=problem,
                field_group=group,
                defaults={
                    "state": state,
                    "reason_code": reason,
                    "fingerprint": report.fingerprint,
                    "batch_id": p.batch_id,
                    "details_json": {
                        "category": category,
                        "proposal_id": p.pk,
                        "conditions": (p.evidence_json or {}).get("auto_apply", {}),
                        "status": p.status,
                        "review_issues": review_issues,
                        "action": "Xem bản so sánh và bằng chứng; chỉ duyệt phần này nếu đã xác nhận.",
                    },
                },
            )
        applied_groups = [g for g in completed if g not in human]
        unchanged_groups = []
        # A statement already in the strict format needs no proposal either,
        # unless a newer draft for it is still open (could still rewrite it)
        # or says the statement is unclear. A rejected, sent-back or stale
        # draft leaves the statement as it is.
        content = latest.get("content")
        if (
            "content" not in completed
            and format_v1.validate(problem.description or "").label == "STRICT_OK"
            and (content is None or content.status not in CONTENT_HOLD_STATUSES)
        ):
            completed.append("content")
            unchanged_groups.append("content")
            deferred = [g for g in deferred if g != "content"]
            policy_waiting = [g for g in policy_waiting if g != "content"]
            Route.objects.update_or_create(
                problem=problem,
                field_group="content",
                defaults={
                    "state": Route.State.AUTO_DONE,
                    "reason_code": "already_standard",
                    "fingerprint": report.fingerprint,
                    "batch": batch,
                    "details_json": {
                        "category": "content",
                        "evidence_kind": "format_v1_strict_ok",
                    },
                },
            )
        # A configuration already satisfying the profile needs no artificial
        # write/apply proposal just to make a completion counter reach five.
        if "config" not in completed:
            from judge.standardization import config_profile

            try:
                config = config_profile.plan_config(
                    problem, config_profile.resolve_context()
                )
            except config_profile.ProfileResolutionError:
                config = None
            if config is not None and config.is_noop():
                completed.append("config")
                unchanged_groups.append("config")
                deferred = [g for g in deferred if g != "config"]
                policy_waiting = [g for g in policy_waiting if g != "config"]
                Route.objects.update_or_create(
                    problem=problem,
                    field_group="config",
                    defaults={
                        "state": Route.State.AUTO_DONE,
                        "reason_code": "already_standard",
                        "fingerprint": report.fingerprint,
                        "batch": batch,
                        "details_json": {
                            "category": "config",
                            "evidence_kind": "deterministic_profile_noop",
                            "profile": config_profile.CONFIG_PROFILE_VERSION,
                        },
                    },
                )
        required = {"content", "solution", "tags", "points", "config"}
        whole.state = (
            Route.State.AUTO_DONE
            if set(completed) >= required
            else (
                Route.State.AUTO_PARTIAL
                if completed
                else (
                    Route.State.DEFERRED_VERIFICATION
                    if deferred
                    else Route.State.RETRY_INFRA if infra else Route.State.READY
                )
            )
        )
        whole.reason_code = ""
        # The outcome of the problem's last finished run (outage to retry,
        # failed verification to recheck when the data changes) is what the
        # autopilot acts on. Groups completed by rules or teachers must not
        # hide it, until every group is done.
        outcome = _last_run_outcome(problem, before)
        if outcome and not set(completed) >= required:
            whole.state = outcome["state"]
            whole.reason_code = outcome["reason"]
            whole.fingerprint = outcome["fingerprint"]
        from judge.standardization.hashing import compute_source_hash

        whole.details_json = {
            "applied_groups": applied_groups,
            "validated_unchanged_groups": unchanged_groups,
            "completed_groups": completed,
            "human_groups": sorted(human),
            "completed_source_hash": compute_source_hash(problem),
            "readiness_version": readiness_version(),
            "review_groups": deferred,
            "infrastructure_groups": infra,
            "policy_groups": policy_waiting,
            "run_outcome": outcome,
        }
        whole.save(
            update_fields=[
                "state",
                "reason_code",
                "fingerprint",
                "details_json",
                "updated_at",
            ]
        )
        return whole


def _last_run_outcome(problem, route):
    """The run outcome ``record_run_outcome`` stored on the whole-problem
    route, while it belongs to the problem's latest finished guided run."""
    from judge.models.standardization import StandardizationBatch
    from judge.standardization.guided import ACTIVE, VERSION

    kept = (route.details_json or {}).get("run_outcome") if route else None
    if not kept:
        return None
    latest = (
        StandardizationBatch.objects.filter(config_version=VERSION, id_from=problem.pk)
        .exclude(status__in=ACTIVE)
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
    )
    # The outcome is recorded just before its run leaves RUNNING: until then
    # the latest finished run is an older one. Only a newer finished run
    # replaces it.
    return kept if latest is None or kept.get("batch_id", 0) >= latest else None


def outcome_before_change(problem):
    """Call before this pipeline writes the problem (apply, restore).

    Returns the quick fingerprint of the data as it is now, or None when no
    run outcome is stored (then nothing is computed). Pass it to
    ``advance_run_outcome`` after the write, which advances the outcome only
    if this value still equals the one the outcome was recorded with.
    """
    route = Route.objects.filter(problem=problem, field_group="").first()
    kept = (route.details_json or {}).get("run_outcome") if route else None
    if not kept or not kept.get("quick"):
        return None
    return quick_fingerprint(problem)


def advance_run_outcome(problem, before):
    """Move the stored run outcome to the data the pipeline itself just
    wrote. Applying or restoring a standardization draft is not new
    information for the failed run, so it must not look like a data fix
    to the parked recheck (that would buy a run that fails the same way).
    A change made by anyone else before the write (``before`` is None)
    keeps the old fingerprint, so it is still noticed."""
    if before is None:
        return
    after = quick_fingerprint(problem)
    if after == before:
        return
    route = Route.objects.filter(problem=problem, field_group="").first()
    kept = (route.details_json or {}).get("run_outcome") if route else None
    # Equal only if nothing changed between the run and this write.
    if not kept or kept.get("quick") != before:
        return
    old = kept.get("fingerprint")
    kept = {**kept, "fingerprint": fingerprint(problem), "quick": after}
    route.details_json = {**(route.details_json or {}), "run_outcome": kept}
    fields = ["details_json", "updated_at"]
    if route.fingerprint == old:
        route.fingerprint = kept["fingerprint"]
        fields.append("fingerprint")
    route.save(update_fields=fields)


def record_run_outcome(batch, *, park_reason=""):
    """Route the problem by how its run ended. ``park_reason`` parks it for
    a person (DEFERRED_VERIFICATION) under that reason instead of the
    automatic retry the run's own reason would get."""
    info = batch.counters_json or {}
    reason, phase = info.get("reason", ""), info.get("phase", "")
    if phase not in ("needs_review", "needs_source"):
        return
    problem = Problem.objects.get(pk=batch.id_from)
    version = fingerprint(problem)
    quick = quick_fingerprint(problem)
    # A semantic ambiguity in the task is as blocking as an unreadable PDF.
    # Do not retry it with a different model while the task data is unchanged.
    if phase == "needs_source" or reason in {
        "source_clarification",
        "grading_contract_conflict",
        "special_judge_requires_review",
    }:
        state = Route.State.DEFERRED_SOURCE
        details = {**info.get("source_readiness", {}), "batch_id": batch.pk}
    elif park_reason:
        state = Route.State.DEFERRED_VERIFICATION
        details = {"run_reason": reason}
        reason = park_reason
    else:
        state = (
            Route.State.RETRY_INFRA
            if reason in RETRY_REASONS or reason.startswith("provider:")
            else Route.State.DEFERRED_VERIFICATION
        )
        details = {}
    Route.objects.update_or_create(
        problem=problem,
        field_group="",
        defaults={
            "state": state,
            "reason_code": reason,
            "fingerprint": version,
            "details_json": {
                **details,
                "phase": phase,
                "readiness_version": readiness_version(),
                # Kept by ``refresh_routes`` (finalize, reviewer actions) while
                # this is the problem's latest finished run.
                "run_outcome": {
                    "batch_id": batch.pk,
                    "state": state,
                    "reason": reason,
                    "fingerprint": version,
                    "quick": quick,
                },
            },
            "batch": batch,
        },
    )


def save_field_outcome(proposal, evaluation, *, applied=False):
    problem = Problem.objects.get(pk=proposal.problem_id)
    state = Route.State.AUTO_DONE if applied else Route.State.DEFERRED_VERIFICATION
    reason = "applied" if applied else _field_reason(proposal)
    if (
        applied
        and proposal.field_group == FieldGroup.CONTENT
        and format_v1.validate(problem.description or "").label != "STRICT_OK"
    ):
        state, reason = (
            Route.State.AUTO_PARTIAL,
            "headings_preserved_example_layout_deferred",
        )
    Route.objects.update_or_create(
        problem=problem,
        field_group=proposal.field_group,
        defaults={
            "state": state,
            "reason_code": reason,
            "fingerprint": fingerprint(problem),
            "details_json": {
                "proposal_id": proposal.pk,
                "conditions": evaluation.as_json(),
                "category": issue_category(reason, proposal.field_group),
            },
            "batch_id": proposal.batch_id,
        },
    )
    current = Route.objects.filter(problem=problem, field_group="").first()
    if (
        current
        and current.state == Route.State.DEFERRED_SOURCE
        and current.fingerprint == fingerprint(problem)
    ):
        return
    latest = {}
    for row in StandardizationProposal.objects.filter(problem=problem).order_by(
        "-created_at", "-pk"
    ):
        latest.setdefault(row.field_group, row)
    completed = {g for g, p in latest.items() if p.status == ProposalStatus.APPLIED}
    from judge.standardization.verification import current_full_verification

    required = {
        str(g)
        for g in (
            FieldGroup.CONTENT,
            FieldGroup.SOLUTION,
            FieldGroup.TAGS,
            FieldGroup.POINTS,
            FieldGroup.CONFIG,
        )
    }
    fully_verified = (
        completed >= required
        and format_v1.validate(problem.description or "").label == "STRICT_OK"
        and current_full_verification(latest[FieldGroup.SOLUTION], problem)
    )
    if completed or not applied:
        # AC alone is deliberately insufficient. AUTO_DONE requires all five
        # groups applied; unchanged groups need a separate certificate first.
        state = (
            Route.State.AUTO_DONE
            if fully_verified
            else (
                Route.State.AUTO_PARTIAL
                if completed
                else Route.State.DEFERRED_VERIFICATION
            )
        )
        Route.objects.update_or_create(
            problem=problem,
            field_group="",
            defaults={
                "state": state,
                "reason_code": "",
                "fingerprint": fingerprint(problem),
                "details_json": {
                    "applied_groups": sorted(completed),
                    "readiness_version": readiness_version(),
                },
                "batch_id": proposal.batch_id,
            },
        )
