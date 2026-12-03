"""Celery tasks for the standardization flow.

``drain_rescore_jobs`` is the throttle between a bulk points/partial change
and ``rescore_problem``: it claims at most ``STANDARDIZATION_RESCORE_PER_MINUTE``
PENDING ``StandardizationRescoreJob`` rows, runs them, and re-schedules itself
a minute later while work remains. It holds a cache lock so a beat entry and a
command-kicked chain cannot both drain at once. ``rescore_problem_std`` wraps
``rescore_problem`` and then refreshes the problem's stats, which the stock
task does not do.
"""

import logging

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from judge.models.standardization import StandardizationRescoreJob
from judge.standardization.enums import RescoreStatus
from judge.tasks.submission import rescore_problem, update_problem_stats

__all__ = (
    "drain_rescore_jobs",
    "rescore_problem_std",
    "kick_rescore_drain",
    "run_ai_step",
    "verify_solution",
    "poll_llm_batches",
    "run_auto_apply_policies",
    "autopilot_tick",
    "check_subtask_programs_task",
    "standardization_housekeeping",
)

logger = logging.getLogger(__name__)

DRAIN_LOCK_KEY = "standardization:rescore-drain-lock"
DRAIN_LOCK_SECONDS = 110
DRAIN_INTERVAL_SECONDS = 60


def _queue_kwargs():
    queue = getattr(settings, "STANDARDIZATION_CELERY_QUEUE", None)
    return {"queue": queue} if queue else {}


def kick_rescore_drain(countdown=0):
    """Start (or nudge) the self-rescheduling drain chain."""
    return drain_rescore_jobs.apply_async(countdown=countdown, **_queue_kwargs())


@shared_task(bind=True)
def rescore_problem_std(self, job_id):
    job = StandardizationRescoreJob.objects.select_related("problem").get(pk=job_id)
    try:
        # .apply() runs the task inline with a proper request/task id, so its
        # Progress updates have somewhere to go and exceptions propagate
        # (throw=True). Read ``.result`` rather than ``.get()``: inside a worker
        # Celery refuses ``EagerResult.get()`` with "Never call result.get()
        # within a task!", which marked every job FAILED on the first dev run.
        rescored = rescore_problem.apply(args=[job.problem_id], throw=True).result
        update_problem_stats.apply(args=[job.problem_id], throw=True)
    except (
        Exception
    ) as exc:  # noqa: BLE001 - recorded on the job, never swallowed silently
        logger.exception(
            "standardization rescore failed for problem %s", job.problem_id
        )
        job.status = RescoreStatus.FAILED
        job.error = f"{type(exc).__name__}: {exc}"[:2000]
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error", "finished_at"])
        return {"job": job_id, "status": job.status}
    job.status = RescoreStatus.DONE
    job.error = ""
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "error", "finished_at"])
    return {"job": job_id, "status": job.status, "rescored": rescored}


@shared_task(bind=True)
def drain_rescore_jobs(self, limit=None, reschedule=True, sync=False):
    """Claim up to ``limit`` PENDING jobs and run them.

    ``sync=True`` runs each job inline (tests, management command); otherwise
    each job is dispatched as its own task so a slow problem does not block the
    drain. Returns a summary dict.
    """
    limit = limit or getattr(settings, "STANDARDIZATION_RESCORE_PER_MINUTE", 20)
    if not cache.add(DRAIN_LOCK_KEY, timezone.now().isoformat(), DRAIN_LOCK_SECONDS):
        return {"claimed": 0, "skipped": "locked"}
    try:
        with transaction.atomic():
            jobs = list(
                StandardizationRescoreJob.objects.select_for_update(skip_locked=True)
                .filter(status=RescoreStatus.PENDING)
                .order_by("enqueued_at")[:limit]
            )
            now = timezone.now()
            for job in jobs:
                job.status = RescoreStatus.RUNNING
                job.started_at = now
                job.attempts += 1
                job.task_id = self.request.id or ""
                job.save(update_fields=["status", "started_at", "attempts", "task_id"])
        for job in jobs:
            if sync:
                rescore_problem_std(job.pk)
            else:
                rescore_problem_std.apply_async(args=[job.pk], **_queue_kwargs())
        remaining = StandardizationRescoreJob.objects.filter(
            status=RescoreStatus.PENDING
        ).count()
    finally:
        cache.delete(DRAIN_LOCK_KEY)
    if reschedule and remaining:
        kick_rescore_drain(countdown=DRAIN_INTERVAL_SECONDS)
    return {"claimed": len(jobs), "remaining": remaining}


@shared_task(bind=True)
def run_ai_step(self, problem_id, step, batch_id=None, provider_name=None):
    """Run one AI step for one problem (PR-E). Returns a summary dict."""
    from judge.models import Problem
    from judge.models.standardization import StandardizationBatch
    from judge.standardization.steps import run_step
    from llm_service.providers import get_provider

    problem = Problem.objects.get(pk=problem_id)
    batch = (
        StandardizationBatch.objects.filter(pk=batch_id).first() if batch_id else None
    )
    result = run_step(step, problem, batch=batch, provider=get_provider(provider_name))
    return {
        "problem": problem_id,
        "step": step,
        "proposals": [p.pk for p in result.proposals],
        "statuses": result.statuses,
        "skipped": result.skipped,
        "error": result.error,
    }


@shared_task
def run_guided(batch_id):
    from judge.standardization.guided import run_queued

    run_queued(batch_id)


@shared_task
def finalize_guided(batch_id):
    from judge.models.standardization import StandardizationBatch
    from judge.standardization.production import finalize_run

    return finalize_run(StandardizationBatch.objects.get(pk=batch_id))


@shared_task(bind=True)
def verify_solution(self, proposal_id):
    """Judge a SOLUTION proposal's reference code and record the level."""
    from judge.models.standardization import StandardizationProposal
    from judge.standardization.verification import verify_solution_proposal

    proposal = StandardizationProposal.objects.select_related("problem").get(
        pk=proposal_id
    )
    row = verify_solution_proposal(proposal)
    return {"proposal": proposal_id, "level": row.level, "verification": row.pk}


SUBTASK_QUEUED_KEY = "standardization:subtask-check-queued:{}"
HOUSEKEEPING_CURSOR_KEY = "standardization:housekeeping:cursor"


def enqueue_subtask_check(proposal_id):
    """Queue the subtask check unless one is already queued or running.

    Never raises: it runs after a verification row is saved (in-run check,
    Verify button, reconcile, policy sweep), and a broker hiccup must not turn
    that passed verification into an error. The housekeeping sweep queues
    missing checks again. Returns True when sent, False when one is already
    queued, None when the broker refused it.
    """
    timeout = getattr(settings, "STANDARDIZATION_SUBTASK_JUDGE_TIMEOUT", 600)
    if not cache.add(SUBTASK_QUEUED_KEY.format(proposal_id), 1, 8 * (timeout + 120)):
        return False
    try:
        check_subtask_programs_task.apply_async(args=[proposal_id], **_queue_kwargs())
    except Exception:  # noqa: BLE001 - broker down; the sweep retries
        cache.delete(SUBTASK_QUEUED_KEY.format(proposal_id))
        logger.warning(
            "could not queue the subtask check of proposal %s; housekeeping "
            "will retry",
            proposal_id,
            exc_info=True,
        )
        return None
    return True


@shared_task
def check_subtask_programs_task(proposal_id):
    """Judge a guided editorial's subtask programs (judge time only).

    Each task judges at most ``STANDARDIZATION_SUBTASK_PROGRAMS_PER_TASK``
    programs, then queues a new task for the rest: a program may wait up to
    ``STANDARDIZATION_SUBTASK_JUDGE_TIMEOUT`` seconds, and tasks queued
    meanwhile (submissions, quizzes) run in between instead of waiting for
    the whole draft."""
    from judge.models.standardization import StandardizationProposal
    from judge.standardization.verification import (
        CHECKABLE_STATUSES,
        subtask_checks_needed,
    )

    try:
        proposal = StandardizationProposal.objects.select_related("problem").get(
            pk=proposal_id
        )
        if not subtask_checks_needed(proposal):
            return {"proposal": proposal_id, "skipped": "done"}
        if proposal.status not in CHECKABLE_STATUSES:
            return {"proposal": proposal_id, "skipped": "not_applicable"}
        result = _check_subtasks(proposal)
    finally:
        cache.delete(SUBTASK_QUEUED_KEY.format(proposal_id))
    if result.get("continues"):
        # None (broker refused) leaves it to the housekeeping sweep.
        result["requeued"] = enqueue_subtask_check(proposal_id)
    return result


def _check_subtasks(proposal):
    from judge.standardization.verification import (
        SubtaskChecksContinue,
        check_subtask_programs,
        current_full_verification,
        record_subtask_check_error,
        subtask_programs,
    )

    proposal_id = proposal.pk
    programs = subtask_programs(proposal)
    timeout = getattr(settings, "STANDARDIZATION_SUBTASK_JUDGE_TIMEOUT", 600)
    # Outlive the slowest possible run, so a second trigger cannot start a
    # parallel judging of the same programs.
    lock = f"standardization:subtask-check:{proposal_id}"
    if not cache.add(lock, 1, len(programs) * (timeout + 120) + 600):
        return {"proposal": proposal_id, "skipped": "running"}
    try:
        if not current_full_verification(proposal):
            return {"proposal": proposal_id, "skipped": "full_program_not_current"}
        try:
            checks = check_subtask_programs(
                proposal,
                max_programs=getattr(
                    settings, "STANDARDIZATION_SUBTASK_PROGRAMS_PER_TASK", 1
                ),
            )
        except SubtaskChecksContinue as more:
            return {"proposal": proposal_id, "continues": True, "judged": more.judged}
        except Exception as exc:  # noqa: BLE001 - recorded, retried by the sweep
            logger.exception("subtask check failed for proposal %s", proposal_id)
            failure = record_subtask_check_error(proposal, exc)
            return {"proposal": proposal_id, "error": failure}
        if checks is None:
            # The draft moved on, or the tests were replaced while judging.
            return {"proposal": proposal_id, "skipped": "draft_or_tests_changed"}
        return {"proposal": proposal_id, "kept": sum(c["ok"] for c in checks.values())}
    finally:
        cache.delete(lock)


@shared_task
def standardization_housekeeping(limit=50):
    """Beat: retry subtask checks that were never recorded, and refresh the
    lessons report off the request path."""
    from judge.models.standardization import StandardizationProposal
    from judge.standardization.enums import FieldGroup
    from judge.standardization.lessons import refresh_cache
    from judge.standardization.verification import (
        CHECKABLE_STATUSES,
        current_full_verification,
        subtask_checks_needed,
        subtask_programs,
    )

    queued = []
    drafts = StandardizationProposal.objects.filter(
        field_group=FieldGroup.SOLUTION,
        status__in=CHECKABLE_STATUSES,
        payload_json__structured__has_key="subtask_guides",
    ).select_related("problem")
    # Walk every checkable draft across runs (cursor by pk, wrapping), so an
    # old draft with a lost check is reached however many newer ones exist.
    cursor = cache.get(HOUSEKEEPING_CURSOR_KEY) or 0
    window = list(drafts.filter(pk__gt=cursor).order_by("pk")[: limit * 4])
    if len(window) < limit * 4:
        window += list(
            drafts.filter(pk__lte=cursor).order_by("pk")[: limit * 4 - len(window)]
        )
    last = None
    for proposal in window:
        if len(queued) >= limit:
            break
        if (
            subtask_programs(proposal)
            and subtask_checks_needed(proposal)
            and current_full_verification(proposal)
        ):
            sent = enqueue_subtask_check(proposal.pk)
            if sent is None:
                break  # broker down: resume here next time, skip nothing
            if sent:
                queued.append(proposal.pk)
        last = proposal.pk
    if last is not None:
        cache.set(HOUSEKEEPING_CURSOR_KEY, last, None)
    from judge.standardization.guided import reap_stale_runs

    reaped = reap_stale_runs()
    refresh_cache()
    return {"subtask_checks_queued": queued, "stale_runs_closed": reaped}


@shared_task
def resume_guided_verification(verification_id):
    from judge.models.standardization import StandardizationVerification
    from judge.standardization.guided import resume_after_verification

    row = StandardizationVerification.objects.select_related("proposal").get(
        pk=verification_id
    )
    return {"resumed": resume_after_verification(row)}


@shared_task
def poll_guided_verification(verification_id, attempt=0):
    """Wait for an existing submission; never submit again or spend on a timeout."""
    from judge.models import Submission
    from judge.models.standardization import StandardizationVerification
    from judge.standardization.enums import VerificationLevel
    from judge.standardization.verification import (
        record_candidate,
        verify_solution_proposal,
    )

    row = StandardizationVerification.objects.select_related(
        "proposal__batch", "proposal__problem"
    ).get(pk=verification_id)
    proposal = row.proposal
    if (
        not proposal.batch_id
        or proposal.batch.status not in ("running", "finished")
        or proposal.verifications.order_by("-created_at", "-pk").first().pk != row.pk
        or row.details_json.get("reason") != "timeout"
    ):
        return {"skipped": "superseded_or_stopped"}
    submission = Submission.objects.filter(
        pk=row.details_json.get("submission_id")
    ).first()

    def stop_polling(reason):
        result = record_candidate(
            proposal,
            VerificationLevel.UNKNOWN,
            {**row.details_json, "reason": reason},
            {"test_config_hash": row.test_config_hash},
            expected_latest_id=row.pk,
        )
        if result is None:
            return {"skipped": "superseded_or_stopped"}
        from judge.standardization.routing import refresh_routes

        proposal.batch.refresh_from_db()
        refresh_routes(proposal.problem, proposal.batch)
        return {"skipped": reason, "verification": result.pk}

    if not submission:
        return stop_polling("pending_submission_missing")
    if submission.status in Submission.IN_PROGRESS_GRADING_STATUS:
        max_attempts = max(
            1,
            min(
                1200,
                int(getattr(settings, "STANDARDIZATION_GUIDED_POLL_MAX_ATTEMPTS", 120)),
            ),
        )
        if attempt + 1 >= max_attempts:
            return stop_polling("judge_poll_exhausted")
        poll_guided_verification.apply_async(
            args=[verification_id, attempt + 1], countdown=30
        )
        return {"waiting": True, "attempt": attempt}
    result = verify_solution_proposal(proposal, timeout_seconds=1, reuse_only=True)
    return {"level": result.level, "verification": result.pk}


@shared_task(bind=True)
def poll_llm_batches(self):
    """Beat/manual: ingest every provider batch that has ended (PR-F)."""
    from judge.standardization.batches import poll_all

    return poll_all()


@shared_task(bind=True)
def run_auto_apply_policies(self, limit=None):
    """Beat/manual: sweep every enabled, un-halted auto-apply policy (PR-H)."""
    from judge.standardization.policy import sweep_all

    limit = limit or getattr(settings, "STANDARDIZATION_POLICY_SWEEP_LIMIT", 200)
    return sweep_all(limit=limit)


@shared_task
def autopilot_tick():
    """Beat/manual: queue the next guided runs when the autopilot is enabled."""
    from judge.standardization.autopilot import tick

    return tick()
