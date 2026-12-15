"""Draft a solution and tags using the strongest evidence available."""

import logging
import re
from dataclasses import dataclass
from hashlib import sha256

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from judge.models import Problem, Submission
from judge.models.problem_data import ProblemData, ProblemSolutionCode
from judge.models.standardization import (
    LLMUsageLedger,
    StandardizationBatch,
    StandardizationProposal,
)
from judge.standardization import codeforces, config_profile, existing, format_v1
from judge.standardization.budget import batch_is_open
from judge.standardization.classify import classify_problem
from judge.standardization.contracts import read_contract
from judge.standardization.readiness import source_readiness, save_readiness
from judge.standardization.enums import (
    BatchKind,
    BatchStatus,
    FieldGroup,
    ProposalStatus,
    VerificationLevel,
)
from judge.standardization.steps import (
    GUIDED_LUNA,
    GUIDED_REFERENCE,
    GUIDED_REPAIR,
    GUIDED_SOL,
    STEP_CONTENT,
    _existing_solution,
    ensure_snapshot,
    run_step,
)
from judge.standardization.hashing import (
    compute_judge_hash,
    compute_source_hash,
    compute_statement_hash,
    dedupe_key,
)
from judge.standardization.verification import (
    check_candidate,
    current_full_verification,
    current_full_row,
    has_full_score,
    record_candidate,
    verify_solution_proposal,
)
from llm_service.providers import get_provider

logger = logging.getLogger(__name__)

VERSION = "guided_solution_v1"
LANGUAGES = ("CPP17", "CPP20", "PY3", "PYPY3")
ACTIVE = (
    BatchStatus.QUEUED,
    BatchStatus.RUNNING,
    BatchStatus.PAUSING,
    BatchStatus.PAUSED,
    BatchStatus.CANCEL_REQUESTED,
)
REPAIRABLE = {
    "CE",
    "missing_code",
    "partial_score",
    "WA",
    "TLE",
    "MLE",
    "RTE",
    "IR",
    "OLE",
    "io_mismatch",
}
TITLE_ONLY = re.compile(r"^(?:bài\s*\d+\s*[:.]\s*|đề bài\s*[:.]\s*)", re.IGNORECASE)


@dataclass(frozen=True)
class Reference:
    kind: str
    id: int
    source: str
    language: object

    @property
    def digest(self):
        return sha256(self.source.encode()).hexdigest()

    def as_json(self):
        return {
            "kind": self.kind,
            "id": self.id,
            "source_hash": self.digest,
            "language": self.language.key,
        }


def complete_editorial(editorial):
    """See ``existing.reusable_editorial`` (one shared section parser)."""
    return bool(editorial) and existing.reusable_editorial(editorial.content)


def allowed_submission(problem, submission_id, actor):
    if (
        not submission_id
        or not actor
        or not getattr(settings, "STANDARDIZATION_ALLOW_SUBMISSION_REFERENCES", False)
    ):
        return None
    submission = (
        Submission.objects.filter(
            pk=submission_id, problem=problem, language__key__in=LANGUAGES
        )
        .select_related("language", "source")
        .first()
    )
    if (
        submission
        and has_full_score(submission)
        and submission.is_accessible_by(actor)
        and hasattr(submission, "source")
    ):
        return Reference(
            "submission", submission.pk, submission.source.source, submission.language
        )
    return None


def staff_submissions(problem, limit=2, actor=None):
    """Accepted full-score submissions by the problem's authors/curators or
    site administrators, newest first. Students' code is never used: it may be
    published in the editorial and it was not written to be shared."""
    from django.db.models import Q

    if not getattr(settings, "STANDARDIZATION_STAFF_SUBMISSION_REFERENCES", False):
        return
    staff = (
        Q(user__in=problem.authors.all())
        | Q(user__in=problem.curators.all())
        | Q(user__user__is_superuser=True)
    )
    found = 0
    for submission in (
        Submission.objects.filter(
            problem=problem, result="AC", language__key__in=LANGUAGES
        )
        .filter(staff)
        .exclude(
            user__user__username=getattr(
                settings, "STANDARDIZATION_BOT_USERNAME", "standardization_bot"
            )
        )
        .select_related("language", "source")
        .order_by("-id")[:10]
    ):
        if found >= limit:
            return
        if actor is not None and not submission.is_accessible_by(actor):
            continue
        if has_full_score(submission) and hasattr(submission, "source"):
            if submission.source.source.strip():
                found += 1
                yield Reference(
                    "staff_submission",
                    submission.pk,
                    submission.source.source,
                    submission.language,
                )


def references(problem, submission_id, actor):
    for code in (
        ProblemSolutionCode.objects.filter(
            problem=problem,
            expected_result="AC",
            language__key__in=LANGUAGES,
        )
        .select_related("language")
        .order_by("order", "id")[:2]
    ):
        if code.source_code.strip():
            yield Reference("solution_code", code.pk, code.source_code, code.language)
    submission = allowed_submission(problem, submission_id, actor)
    if submission and submission.source.strip():
        yield submission
    yield from staff_submissions(problem, actor=actor)


FEEDBACK_GROUPS = (FieldGroup.SOLUTION, FieldGroup.TAGS, FieldGroup.POINTS)
FEEDBACK_NOTE_CHARS = 1500


def pending_feedback(problem):
    """Rework notes on AI-drafted groups that no run has taken up yet.

    A note is consumed when a run is queued for it (``feedback_run`` on the
    reviewed draft), whatever that run's outcome, so one note buys at most
    one run. Only solution/tags/points notes count: statement and
    configuration drafts are made by rules, which a note cannot steer.
    """
    return list(
        pending_feedback_qs()
        .filter(problem=problem)
        .order_by("field_group", "-reviewed_at", "-pk")
    )


def pending_feedback_qs():
    """Unconsumed rework notes on AI-drafted groups, any problem (shared by
    the run and the autopilot so both apply the same rule)."""
    from django.db.models import Exists, OuterRef, Q

    # A newer draft supersedes the note, except one written by a run that was
    # already going when the note was given (it never saw the note) and that
    # nobody has accepted since.
    newer = StandardizationProposal.objects.filter(
        problem_id=OuterRef("problem_id"),
        field_group=OuterRef("field_group"),
        created_at__gt=OuterRef("created_at"),
    ).filter(
        Q(batch__isnull=True)
        | Q(batch__created_at__gte=OuterRef("reviewed_at"))
        | Q(
            status__in=(
                ProposalStatus.APPROVED,
                ProposalStatus.AUTO_ACCEPTED,
                ProposalStatus.APPLIED,
            )
        )
    )
    return (
        StandardizationProposal.objects.filter(
            status=ProposalStatus.REWORK,
            field_group__in=FEEDBACK_GROUPS,
            evidence_json__has_key="feedback_eligible",
        )
        .exclude(review_note="")
        .exclude(evidence_json__has_key="feedback_run")
        # A newer draft of the group (applied, approved or pending) supersedes
        # the note: it was answered or overtaken by other work.
        .annotate(_newer=Exists(newer))
        .filter(_newer=False)
    )


def review_feedback(problem, proposals=None):
    """The newest pending note per group, as prompt text."""
    proposals = pending_feedback(problem) if proposals is None else proposals
    notes, seen = [], set()
    for proposal in proposals:
        if proposal.field_group in seen:
            continue
        seen.add(proposal.field_group)
        notes.append(
            f"[{proposal.field_group}] "
            f"{proposal.review_note.strip()[:FEEDBACK_NOTE_CHARS]}"
        )
    return "\n".join(notes)


def with_review_feedback(feedback, review):
    if not review:
        return feedback
    section = (
        "REVIEWER FEEDBACK ON THE PREVIOUS DRAFT (from an authorised human reviewer). "
        "Address every point unless it contradicts the statement or grading rules; "
        "never invent rules to satisfy it:\n" + review
    )
    return f"{section}\n\n{feedback}" if feedback else section


@transaction.atomic
def queue_run(
    problem,
    actor,
    *,
    include_content=False,
    include_config=False,
    allow_sol=True,
    submission_id=None,
    cf_source="",
    budget_cap=None,
):
    Problem.objects.select_for_update().get(pk=problem.pk)
    existing = StandardizationBatch.objects.filter(
        config_version=VERSION,
        id_from=problem.pk,
        id_through=problem.pk,
        status__in=ACTIVE,
    ).first()
    if existing:
        return existing, False
    if submission_id and not allowed_submission(problem, submission_id, actor):
        raise ValueError(
            "Bài nộp không đủ điểm, không thuộc bài này hoặc chưa được phép dùng."
        )
    options = {
        "content": include_content,
        "config": include_config,
        "allow_sol": allow_sol,
        "submission_id": submission_id,
        "cf_key": codeforces.parse_source(cf_source) if cf_source else "",
    }
    feedback = pending_feedback(problem)
    options["review_feedback"] = review_feedback(problem, feedback)
    options["review_feedback_ids"] = [p.pk for p in feedback]
    batch = StandardizationBatch.objects.create(
        name=f"Chuẩn hóa {problem.code}",
        kind=BatchKind.AI_PIPELINE,
        config_version=VERSION,
        id_from=problem.pk,
        id_through=problem.pk,
        created_by=actor,
        budget_usd_cap=budget_cap,
        counters_json={"options": options},
        steps_json=[GUIDED_LUNA, *([STEP_CONTENT] if include_content else [])],
    )
    for proposal in feedback:
        StandardizationProposal.objects.filter(pk=proposal.pk).update(
            evidence_json={**(proposal.evidence_json or {}), "feedback_run": batch.pk}
        )
    return batch, True


def dispatch_run(batch):
    """Start a queued run after commit.

    A broker failure marks the run failed and records a ``dispatch_failed``
    RETRY_INFRA route, so the autopilot retries the problem after its
    cool-down (a failed run would otherwise hide it from the ``new`` step,
    with no route for the ``retry`` step). Rework notes are given back."""
    from judge.tasks.standardization import run_guided

    def send(run_id=batch.pk):
        try:
            run_guided.delay(run_id)
        except Exception:
            failed_dispatch(run_id)
            raise

    transaction.on_commit(send)


def failed_dispatch(run_id):
    """Record a run the broker never accepted (see ``dispatch_run``)."""
    if not StandardizationBatch.objects.filter(
        pk=run_id, status=BatchStatus.QUEUED
    ).update(status=BatchStatus.FAILED, finished_at=timezone.now()):
        return
    _close_failed_run(StandardizationBatch.objects.get(pk=run_id), "dispatch_failed")


def _close_failed_run(batch, reason):
    """Give unsent rework notes back and route the problem to RETRY_INFRA,
    so the autopilot retries it after its cool-down.

    A run that only answered a note is not retried as a full run while
    rework runs are on. A note given back brings the problem back through
    the autopilot's ``rework`` step. A note the model already received
    stays consumed (``release_feedback``) so it buys no second run; the
    problem is then parked for a person (``rework_note_used``) rather than
    left with no route at all."""
    from judge.standardization.routing import record_run_outcome

    set_progress(batch, "needs_review", reason=reason)
    batch.refresh_from_db()
    released = release_feedback(batch)
    options = (batch.counters_json or {}).get("options") or {}
    rework_only = (
        options.get("review_feedback_ids")
        and not options.get("content")
        and not options.get("config")
        and getattr(settings, "STANDARDIZATION_REWORK_AUTORUN", False)
    )
    if not rework_only:
        record_run_outcome(batch)
    elif not released:
        record_run_outcome(batch, park_reason="rework_note_used")


def end_budget_stop(batch):
    """Close a run a budget cap paused.

    ``pause_batch`` parks a run at its cap, but nothing resumes a guided run
    (a person can only cancel it), and a paused run holds an autopilot slot
    and hides its problem from every candidate step. So the stop ends it as
    FAILED with a ``budget:<scope>`` reason: a daily cap is retried after the
    cool-down (``routing.record_run_outcome``), any other cap is shown for a
    person to raise. Returns the reason."""
    info = batch.counters_json or {}
    reason = info.get("reason") or ""
    if info.get("phase") != "needs_review" or not reason.startswith("budget:"):
        scope = (info.get("paused_reason") or "").split(" ", 1)[0] or "unknown"
        reason = f"budget:{scope}"
        set_progress(batch, "needs_review", reason=reason)
    StandardizationBatch.objects.filter(pk=batch.pk, status=BatchStatus.PAUSED).update(
        status=BatchStatus.FAILED, finished_at=timezone.now()
    )
    return reason


def _mark_active(batch):
    """Stamp when a run (re)entered the queue or started, for the reaper."""
    batch.counters_json = {
        **(batch.counters_json or {}),
        "active_since": timezone.now().isoformat(),
    }


STALE_RUN_SECONDS = 2 * 3600
# A run no worker has taken yet may just wait behind a long queue (a form
# can queue dozens, and subtask checks hold workers for minutes): only a far
# longer wait means its message was lost.
STALE_QUEUED_SECONDS = 24 * 3600


def reap_stale_runs():
    """Close runs a dead worker left active (killed mid-run, task lost, broker
    lost the message). Active runs hold an autopilot slot and hide their
    problem from every candidate step, so without this a few worker restarts
    would stop the autopilot for good. A started run counts as dead after
    ``STANDARDIZATION_STALE_RUN_SECONDS`` (default two hours, far beyond
    three model calls and their judging) since it started. A run still
    QUEUED is only given up after ``STANDARDIZATION_STALE_QUEUED_SECONDS``
    (default a day; reason ``queue_stale``), since it may be waiting behind
    a backlog rather than lost.
    Runs a budget cap paused (left by older code) are ended the same way as
    ``end_budget_stop``. Returns the run ids."""
    from datetime import datetime, timedelta

    limit = getattr(settings, "STANDARDIZATION_STALE_RUN_SECONDS", STALE_RUN_SECONDS)
    queued_limit = getattr(
        settings, "STANDARDIZATION_STALE_QUEUED_SECONDS", STALE_QUEUED_SECONDS
    )
    cutoff = timezone.now() - timedelta(seconds=limit)
    # Never shorter than ``limit``: the query below only reads runs older
    # than ``cutoff``.
    queued_cutoff = timezone.now() - timedelta(seconds=queued_limit)
    closing = {
        BatchStatus.QUEUED: BatchStatus.FAILED,
        BatchStatus.RUNNING: BatchStatus.FAILED,
        BatchStatus.PAUSING: BatchStatus.FAILED,
        BatchStatus.CANCEL_REQUESTED: BatchStatus.CANCELLED,
        BatchStatus.PAUSED: BatchStatus.FAILED,
    }
    reaped = []
    for batch in StandardizationBatch.objects.filter(
        config_version=VERSION, status__in=list(closing), created_at__lte=cutoff
    ).order_by("pk"):
        stamp = (batch.counters_json or {}).get("active_since")
        try:
            since = datetime.fromisoformat(stamp) if stamp else batch.created_at
        except (TypeError, ValueError):
            since = batch.created_at
        if since > (queued_cutoff if batch.status == BatchStatus.QUEUED else cutoff):
            continue
        if batch.status == BatchStatus.PAUSED:
            from judge.standardization.routing import record_run_outcome

            end_budget_stop(batch)
            batch.refresh_from_db()
            if batch.status != BatchStatus.FAILED:
                continue
            record_run_outcome(batch)
            release_feedback(batch)
            reaped.append(batch.pk)
            continue
        # A late worker finding the run closed simply does nothing.
        if not StandardizationBatch.objects.filter(
            pk=batch.pk, status=batch.status
        ).update(status=closing[batch.status], finished_at=timezone.now()):
            continue
        logger.warning("closed standardization run %s left %s", batch.pk, batch.status)
        if closing[batch.status] == BatchStatus.FAILED:
            _close_failed_run(
                batch,
                (
                    "queue_stale"
                    if batch.status == BatchStatus.QUEUED
                    else "workflow_error"
                ),
            )
        else:
            release_feedback(batch)
        reaped.append(batch.pk)
    return reaped


def requeue_after_rework(proposal, actor):
    """Answer a reviewer's rework note with one new budgeted run.

    Opt-in (``STANDARDIZATION_REWORK_AUTORUN``). The note reaches the model
    through ``review_feedback``; statement and configuration are left alone.
    Returns ``(batch, created)``. When a run is already active the note stays
    pending (not consumed) and is taken up by the next run.
    """
    if not getattr(settings, "STANDARDIZATION_REWORK_AUTORUN", False):
        return None, False
    proposal.refresh_from_db()
    if (
        proposal.field_group not in FEEDBACK_GROUPS
        or proposal.status != ProposalStatus.REWORK
        or not (proposal.review_note or "").strip()
    ):
        return None, False
    from judge.standardization import permissions
    from judge.standardization.autopilot import config, runs_today
    from judge.standardization.budget import BudgetExceeded, check_budget

    problem = proposal.problem
    if not permissions.can_view_problem_source(actor.user, problem):
        return None, False
    try:
        check_budget(problem)
    except BudgetExceeded:
        return None, False  # the note stays pending for a later run
    if runs_today(problem.pk) >= config()["max_retries_per_day"]:
        return None, False
    previous = proposal.batch
    options = ((previous.counters_json or {}).get("options") or {}) if previous else {}
    try:
        with transaction.atomic():
            batch, created = queue_run(
                problem,
                actor,
                allow_sol=options.get("allow_sol", True),
                budget_cap=previous.budget_usd_cap if previous else None,
            )
            if created:
                dispatch_run(batch)
    except Exception:  # noqa: BLE001 - broker down: the note was given back
        logger.exception("could not start a rework run for problem %s", problem.pk)
        return None, False
    return batch, created


def release_feedback(batch):
    """Give rework notes back when this run never sent them to a model for a
    passing reason (broker failure, budget stop, judge outage): the next run
    takes them up. Structural early exits keep them consumed (see
    ``note_unused_feedback``), so a note cannot loop on the same exit.

    A note the model already received (``feedback_sent``) stays consumed
    whatever stopped the run afterwards (worker death, budget, outage): it
    has bought its run, and releasing it would buy another for every crash.
    Returns how many notes were given back."""
    info = (
        StandardizationBatch.objects.filter(pk=batch.pk)
        .values_list("counters_json", flat=True)
        .first()
    ) or (batch.counters_json or {})
    if info.get("feedback_sent"):
        return 0
    ids = info.get("options", {}).get("review_feedback_ids") or []
    released = 0
    for proposal in StandardizationProposal.objects.filter(pk__in=ids):
        evidence = dict(proposal.evidence_json or {})
        if evidence.get("feedback_run") == batch.pk:
            evidence.pop("feedback_run")
            StandardizationProposal.objects.filter(pk=proposal.pk).update(
                evidence_json=evidence
            )
            released += 1
    return released


def settle_feedback(batch):
    """End of run: notes not sent and not reported unused are released."""
    info = batch.counters_json or {}
    if (
        info.get("options", {}).get("review_feedback_ids")
        and not info.get("feedback_sent")
        and not info.get("feedback_unused")
    ):
        release_feedback(batch)


def model_was_called(result):
    """A step result that cost a model request (success or a real failure)."""
    if result.proposals:
        return True
    error = result.error or ""
    return bool(error) and not (
        error.startswith("budget:")
        or error in ("source_changed", "provider:config", "provider:credentials")
    )


def note_unused_feedback(batch, reason):
    """The run consumed rework notes but stopped before any model call."""
    ids = batch.counters_json.get("options", {}).get("review_feedback_ids") or []
    if not ids:
        return
    for proposal in StandardizationProposal.objects.filter(pk__in=ids):
        StandardizationProposal.objects.filter(pk=proposal.pk).update(
            evidence_json={
                **(proposal.evidence_json or {}),
                "feedback_outcome": f"not_used:{reason}",
            }
        )
    set_progress(batch, batch.counters_json.get("phase", ""), feedback_unused=reason)


def set_progress(batch, phase, **updates):
    batch.refresh_from_db()
    batch.counters_json = {**batch.counters_json, "phase": phase, **updates}
    batch.save(update_fields=["counters_json"])


def tag_outcome(proposals, accepted):
    from judge.standardization.reconciliation import update_metadata

    update_metadata(proposals, accepted)


def failure_context(proposal, reason, detail):
    code = (proposal.payload_json or {}).get("cpp_code", "")
    files = ", ".join(detail.get("missing_files", []))
    diagnostic = detail.get("compile_error") or files
    contract = read_contract(proposal.problem, proposal.problem.description or "")
    diagnostic += "\n" + contract.prompt()
    if reason in ("WA", "partial_score"):
        diagnostic += (
            "\nNo hidden testcase content is provided. Recheck parsing and exact I/O first, "
            "then the invariant, complexity, overflow and edge cases. Construct an independent small "
            "counterexample before changing an algorithm; do not repeat the same claim without a correction."
        )
    return (
        f"Verification result: {reason}\n{diagnostic}\nPrevious code:\n{code[:14000]}"
    )


def judge_attempt(proposal, prechecked=None):
    if prechecked:
        return record_candidate(proposal, *prechecked)
    if current_full_verification(proposal):
        return current_full_row(proposal)
    return verify_solution_proposal(proposal)


def rule_proposal(problem, batch, classification, group, step, payload, diff, evidence):
    version = compute_source_hash(problem)
    snapshot = ensure_snapshot(problem, version, batch, classification)
    return StandardizationProposal.objects.get_or_create(
        dedupe_key=dedupe_key(
            problem.pk, version, group, step, repr(payload) + "|rules_v2"
        ),
        defaults={
            "snapshot": snapshot,
            "batch": batch,
            "problem": problem,
            "field_group": group,
            "step": step,
            "prompt_version": step,
            "status": ProposalStatus.PENDING_REVIEW,
            "provider": "rules",
            "payload_json": payload,
            "diff_json": diff,
            "evidence_json": {**evidence, "guided_workflow": True},
        },
    )[0]


def prepare_metadata(problem, batch, classification, options):
    if options.get("config"):
        data = ProblemData.objects.filter(problem=problem).first()
        special = data and (
            data.use_ioi_signature
            or data.output_only
            or data.is_communication
            or data.interactive_judge
        )
        if special:
            set_progress(
                batch,
                "metadata",
                config_note="Bài dùng trình chấm đặc biệt, cần xác nhận cấu hình tương thích.",
            )
        else:
            try:
                config = config_profile.plan_config(
                    problem, config_profile.resolve_context()
                )
            except config_profile.ProfileResolutionError as exc:
                set_progress(batch, "metadata", config_note=str(exc))
            else:
                if not config.is_noop():
                    rule_proposal(
                        problem,
                        batch,
                        classification,
                        FieldGroup.CONFIG,
                        VERSION,
                        {"require_judge": True},
                        config.to_json(),
                        {"rules": config.rules_changed},
                    )
    if options.get("cf_key"):
        from requests import RequestException

        key = options["cf_key"]
        try:
            rating = codeforces.get_rating(key)
        except (RequestException, ValueError, KeyError):
            rating = None
        if rating is None:
            set_progress(
                batch,
                "metadata",
                points_note="Chưa lấy được rating chính thức từ Codeforces.",
            )
        elif rating != problem.points:
            source = f"https://codeforces.com/problemset/problem/{key}"
            rule_proposal(
                problem,
                batch,
                classification,
                FieldGroup.POINTS,
                VERSION,
                {
                    "points": rating,
                    "label": "Rating chính thức của bài Codeforces đã đối chiếu",
                },
                {"points_from": problem.points, "points_to": rating},
                {
                    "cf_source_url": source,
                    "official_rating": rating,
                    "source_confirmed_by": batch.created_by_id,
                    "statement_hash": compute_statement_hash(problem),
                },
            )


def guide(problem, batch):
    options = batch.counters_json["options"]
    source_hash = compute_source_hash(problem)
    classification = classify_problem(problem)
    readiness = source_readiness(problem, classification=classification)
    save_readiness(problem, readiness, batch)
    if not readiness.ready:
        set_progress(
            batch,
            "needs_source",
            reason=readiness.reason,
            source_readiness=readiness.as_json(),
            contract=readiness.contract.as_json(),
        )
        note_unused_feedback(batch, readiness.reason)
        return
    prepare_metadata(problem, batch, classification, options)
    primary = getattr(settings, "STANDARDIZATION_GUIDED_MODEL", "openai/gpt-6-luna")
    editorial = _existing_solution(problem)
    rating_proposal = (
        StandardizationProposal.objects.filter(
            problem=problem,
            field_group=FieldGroup.POINTS,
            status=ProposalStatus.APPLIED,
            evidence_json__statement_hash=compute_statement_hash(problem),
        )
        .order_by("-pk")
        .first()
    )
    rated = rating_proposal and rating_proposal.payload_json.get("points") == float(
        problem.points
    )
    certificate = (
        StandardizationProposal.objects.filter(
            problem=problem, field_group=FieldGroup.SOLUTION
        )
        .order_by("-created_at", "-pk")
        .first()
    )
    reuse_editorial = (
        complete_editorial(editorial)
        and problem.types.exists()
        and rated
        and certificate
        and certificate.status == ProposalStatus.APPLIED
        and existing.applied_text(certificate) == editorial.content
        and current_full_verification(certificate, problem)
    )
    human = existing.human_groups(problem) if existing.protect_enabled() else set()
    covered = set(human) | ({FieldGroup.POINTS} if rated else set())
    # People already wrote the editorial, tags and difficulty: keep them and
    # do not buy a draft that could only compete with their work.
    kept_by_people = not reuse_editorial and set(existing.HUMAN_GROUPS) <= covered
    description = problem.description or ""
    if options["content"] and format_v1.validate(description).label != "STRICT_OK":
        set_progress(batch, "content")
        fixed, preservation = format_v1.preserve_format(description)
        if preservation:
            rule_proposal(
                problem,
                batch,
                classification,
                FieldGroup.CONTENT,
                VERSION,
                {"description": fixed},
                {},
                {
                    "preservation": preservation,
                    "validation": format_v1.validate(fixed).label,
                },
            )
        else:
            if settings.STANDARDIZATION_GUIDED_AI_REWRITE:
                result = run_step(
                    STEP_CONTENT,
                    problem,
                    batch=batch,
                    provider=get_provider("openrouter"),
                    classification=classification,
                    guided_content=True,
                    model=primary,
                    expected_source_hash=source_hash,
                )
                if result.error == "source_changed" or not batch_is_open(batch):
                    set_progress(
                        batch, "needs_review", reason=result.error or result.skipped
                    )
                    return
            else:
                # Do not buy an unconstrained rewrite that cannot be proven
                # equivalent. Keep the source and continue other field groups.
                held = rule_proposal(
                    problem,
                    batch,
                    classification,
                    FieldGroup.CONTENT,
                    VERSION,
                    {"description": description},
                    {},
                    {"deferred_reason": "preservation_unproven"},
                )
                if held.status == ProposalStatus.PENDING_REVIEW:
                    held.status = ProposalStatus.NEEDS_CLARIFICATION
                    held.save(update_fields=["status"])
    if reuse_editorial:
        set_progress(batch, "existing_solution", reason="editorial_and_tags_covered")
        note_unused_feedback(batch, "editorial_and_tags_covered")
        return
    if kept_by_people:
        set_progress(batch, "existing_solution", reason="human_standardized")
        note_unused_feedback(batch, "human_standardized")
        return
    if not batch_is_open(batch):
        return

    set_progress(batch, "reference")
    reference, evidence = None, None
    attempted_references = []
    for candidate in references(problem, options["submission_id"], batch.created_by):
        if not batch_is_open(batch):
            return
        # Author references may use macros/concatenated literals for filenames.
        # Only the real judge can decide whether their I/O is correct.
        checked = check_candidate(
            problem, candidate.language, candidate.source, preflight_file_io=False
        )
        attempted_references.append(
            {
                "kind": candidate.kind,
                "id": candidate.id,
                "reason": checked[1].get("reason", ""),
            }
        )
        if checked[0] == VerificationLevel.CURRENT_TESTS_PASSED:
            reference, evidence = candidate, checked
            break
        if checked[0] == VerificationLevel.UNKNOWN:
            set_progress(
                batch,
                "needs_review",
                reason=checked[1]["reason"],
                reference_attempts=attempted_references,
            )
            return

    set_progress(
        batch,
        "reference",
        reference_status=(
            "verified"
            if reference
            else "not_verified" if attempted_references else "not_found"
        ),
        reference_attempts=attempted_references,
        has_existing_editorial=bool(editorial and editorial.content.strip()),
    )

    generate_attempts(
        problem,
        batch,
        classification,
        source_hash,
        reference,
        evidence,
        feedback=with_review_feedback("", options.get("review_feedback", "")),
    )


def generate_attempts(
    problem,
    batch,
    classification,
    source_hash,
    reference=None,
    evidence=None,
    *,
    step=None,
    feedback="",
):
    options = batch.counters_json["options"]
    primary = getattr(settings, "STANDARDIZATION_GUIDED_MODEL", "openai/gpt-6-luna")
    fallback = getattr(
        settings, "STANDARDIZATION_GUIDED_FALLBACK_MODEL", "openai/gpt-6-sol"
    )
    step = step or (GUIDED_REFERENCE if reference else GUIDED_LUNA)
    while batch_is_open(batch):
        model = fallback if step == GUIDED_SOL else primary
        set_progress(batch, step, model=model)
        provider = get_provider("openrouter")
        result = run_step(
            step,
            problem,
            batch=batch,
            provider=provider,
            classification=classification,
            reference=reference,
            model=model,
            feedback=feedback,
            expected_source_hash=source_hash,
        )
        if options.get("review_feedback") and model_was_called(result):
            set_progress(batch, step, feedback_sent=True)
        if result.error or not result.proposals:
            if (
                step == GUIDED_LUNA
                and result.error
                and (
                    result.error == "provider:truncated"
                    or result.error.startswith("schema:")
                )
            ):
                step, feedback = (
                    GUIDED_REPAIR,
                    with_review_feedback(
                        "Previous response was incomplete or invalid JSON. "
                        "Return concise valid JSON.",
                        options.get("review_feedback", ""),
                    ),
                )
                continue
            set_progress(batch, "needs_review", reason=result.error or result.skipped)
            return
        proposal = next(
            p for p in result.proposals if p.field_group == FieldGroup.SOLUTION
        )
        if proposal.status in (
            ProposalStatus.NEEDS_SOURCE,
            ProposalStatus.NEEDS_CLARIFICATION,
        ):
            if reference and evidence[1].get("judge_hash") == compute_judge_hash(
                problem, reference.language
            ):
                record_candidate(proposal, *evidence)
            tag_outcome(result.proposals, False)
            set_progress(
                batch,
                "needs_review",
                reason=(
                    "source_clarification"
                    if proposal.evidence_json.get("needs_clarification")
                    else "solution_quality_incomplete"
                ),
                proposal_id=proposal.pk,
            )
            return
        if proposal.status in (
            ProposalStatus.ERROR,
            ProposalStatus.REJECTED,
            ProposalStatus.REWORK,
            ProposalStatus.STALE,
            ProposalStatus.RESTORED,
        ):
            tag_outcome(result.proposals, False)
            set_progress(
                batch, "needs_review", reason=proposal.status, proposal_id=proposal.pk
            )
            return
        if (
            reference
            and evidence[1].get("judge_hash")
            and evidence[1]["judge_hash"]
            != compute_judge_hash(problem, reference.language)
        ):
            set_progress(
                batch, "needs_review", reason="tests_changed", proposal_id=proposal.pk
            )
            tag_outcome(result.proposals, False)
            return
        check = judge_attempt(proposal, evidence)
        reason = check.details_json.get("reason", "")
        accepted = check.level == VerificationLevel.CURRENT_TESTS_PASSED
        tag_outcome(result.proposals, accepted)
        if accepted:
            latest = {p.field_group: p for p in result.proposals}
            for item in batch.proposals.order_by("-pk"):
                latest.setdefault(item.field_group, item)
            held = [
                group
                for group, item in latest.items()
                if item.status
                in (
                    ProposalStatus.NEEDS_CLARIFICATION,
                    ProposalStatus.NEEDS_SOURCE,
                    ProposalStatus.ERROR,
                )
            ]
            set_progress(
                batch,
                "partial_ready" if held else "ready",
                reason=(
                    (
                        "content_needs_review"
                        if FieldGroup.CONTENT in held
                        else "metadata_needs_review"
                    )
                    if held
                    else "full_score"
                ),
                proposal_id=proposal.pk,
                held_groups=held,
            )
            return
        if step == GUIDED_LUNA and reason in REPAIRABLE:
            step = GUIDED_REPAIR
        elif (
            step == GUIDED_REPAIR
            and reason in REPAIRABLE
            and options["allow_sol"]
            and fallback != primary
        ):
            step = GUIDED_SOL
        else:
            set_progress(batch, "needs_review", reason=reason, proposal_id=proposal.pk)
            return
        feedback = with_review_feedback(
            failure_context(proposal, reason, check.details_json),
            options.get("review_feedback", ""),
        )


def resume_after_verification(row):
    """Claim at most the next original, budgeted repair stage after a late WA."""
    from judge.standardization.reconciliation import reconcile_verification

    if (
        row.level != VerificationLevel.FAILED
        or row.details_json.get("reason") not in REPAIRABLE
    ):
        return False
    if not reconcile_verification(row):
        return False
    with transaction.atomic():
        Problem.objects.select_for_update().get(pk=row.proposal.problem_id)
        batch = StandardizationBatch.objects.select_for_update().get(
            pk=row.proposal.batch_id
        )
        if batch.status != BatchStatus.FINISHED:
            return False
        proposal = StandardizationProposal.objects.get(pk=row.proposal_id)
        if (
            proposal.verifications.order_by("-created_at", "-pk").first().pk != row.pk
            or proposal.status != ProposalStatus.PENDING_REVIEW
            or proposal.reviewed_at
            or proposal.decisions.exists()
        ):
            return False
        primary = getattr(settings, "STANDARDIZATION_GUIDED_MODEL", "openai/gpt-6-luna")
        fallback = getattr(
            settings, "STANDARDIZATION_GUIDED_FALLBACK_MODEL", "openai/gpt-6-sol"
        )
        if proposal.step == GUIDED_LUNA:
            step = GUIDED_REPAIR
        elif (
            proposal.step == GUIDED_REPAIR
            and batch.counters_json["options"].get("allow_sol")
            and fallback != primary
        ):
            step = GUIDED_SOL
        else:
            return False
        if (
            batch.proposals.filter(step=step).exists()
            or StandardizationBatch.objects.filter(
                config_version=VERSION, id_from=proposal.problem_id, status__in=ACTIVE
            )
            .exclude(pk=batch.pk)
            .exists()
        ):
            return False
        # Only an explicit timeout in this workflow can reopen it automatically.
        # A manual recheck of an ordinary failure must not start a paid run.
        if (
            not row.details_json.get("submission_id")
            or not proposal.verifications.filter(
                details_json__reason="timeout",
                details_json__submission_id=row.details_json["submission_id"],
                details_json__source_hash=row.details_json.get("source_hash"),
                test_config_hash=row.test_config_hash,
            ).exists()
        ):
            return False
        batch.counters_json = {
            **batch.counters_json,
            "resume_verification": {
                "proposal_id": proposal.pk,
                "verification_id": row.pk,
                "step": step,
            },
        }
        _mark_active(batch)
        batch.status = BatchStatus.QUEUED
        batch.save(update_fields=["status", "counters_json"])
        # A broker failure closes the reopened run instead of leaving it
        # queued for ever (see ``dispatch_run``).
        dispatch_run(batch)
    return True


def run_queued(batch_id):
    if not StandardizationBatch.objects.filter(
        pk=batch_id,
        config_version=VERSION,
        status=BatchStatus.QUEUED,
    ).update(status=BatchStatus.RUNNING):
        return
    batch = StandardizationBatch.objects.select_related("created_by").get(pk=batch_id)
    _mark_active(batch)
    batch.save(update_fields=["counters_json"])
    try:
        problem = Problem.objects.get(pk=batch.id_from)
        resume = batch.counters_json.get("resume_verification")
        if resume:
            from judge.standardization.verification import _language_for

            proposal = batch.proposals.get(pk=resume["proposal_id"])
            row = proposal.verifications.order_by("-created_at", "-pk").first()
            if (
                not row
                or row.pk != resume["verification_id"]
                or proposal.evidence_json.get("statement_hash")
                != compute_statement_hash(problem)
                or row.test_config_hash
                != compute_judge_hash(problem, _language_for(proposal))
                or row.details_json.get("source_hash")
                != sha256(
                    proposal.payload_json.get("cpp_code", "").encode()
                ).hexdigest()
                or proposal.status != ProposalStatus.PENDING_REVIEW
                or proposal.decisions.exists()
            ):
                set_progress(batch, "needs_review", reason="resume_evidence_changed")
                return
            generate_attempts(
                problem,
                batch,
                classify_problem(problem),
                compute_source_hash(problem),
                step=resume["step"],
                # A resumed repair still answers the reviewer's note, which
                # ``feedback_sent`` already marked as consumed.
                feedback=with_review_feedback(
                    failure_context(
                        proposal, row.details_json.get("reason"), row.details_json
                    ),
                    batch.counters_json.get("options", {}).get("review_feedback", ""),
                ),
            )
        else:
            guide(problem, batch)
    except Exception:
        set_progress(batch, "needs_review", reason="workflow_error")
        StandardizationBatch.objects.filter(
            pk=batch.pk, status=BatchStatus.RUNNING
        ).update(status=BatchStatus.FAILED, finished_at=timezone.now())
        raise
    finally:
        batch.refresh_from_db()
        from judge.standardization.routing import record_run_outcome

        if batch.status == BatchStatus.PAUSED:
            end_budget_stop(batch)
            batch.refresh_from_db()
        record_run_outcome(batch)
        settle_feedback(batch)
        amount = (
            LLMUsageLedger.objects.filter(batch=batch).aggregate(total=Sum("cost_usd"))[
                "total"
            ]
            or 0
        )
        StandardizationBatch.objects.filter(pk=batch.pk).update(spent_usd=amount)
        StandardizationBatch.objects.filter(
            pk=batch.pk, status=BatchStatus.RUNNING
        ).update(
            status=BatchStatus.FINISHED,
            finished_at=timezone.now(),
            checkpoint_id=batch.id_from,
        )
        StandardizationBatch.objects.filter(
            pk=batch.pk, status=BatchStatus.CANCEL_REQUESTED
        ).update(
            status=BatchStatus.CANCELLED,
            finished_at=timezone.now(),
        )
        StandardizationBatch.objects.filter(
            pk=batch.pk, status=BatchStatus.PAUSING
        ).update(status=BatchStatus.PAUSED)

        batch.refresh_from_db()
        if batch.status == BatchStatus.FINISHED:
            from judge.standardization.production import finalize_run

            finalize_run(batch)


def cancel_run(batch):
    if StandardizationBatch.objects.filter(
        pk=batch.pk, status__in=(BatchStatus.QUEUED, BatchStatus.PAUSED)
    ).update(
        status=BatchStatus.CANCELLED,
        finished_at=timezone.now(),
    ):
        return
    StandardizationBatch.objects.filter(
        pk=batch.pk, status__in=(BatchStatus.RUNNING, BatchStatus.PAUSING)
    ).update(
        status=BatchStatus.CANCEL_REQUESTED,
    )
