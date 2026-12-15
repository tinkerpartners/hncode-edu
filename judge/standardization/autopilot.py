"""Unattended pacing for the guided pipeline. Off unless explicitly enabled.

Each tick queues a few runs, never more than the configured concurrency, and
only while every budget cap still has room. Candidates, in priority order:

1. ``rework``    – a reviewer asked for changes; the note goes to the model.
                   Only with ``STANDARDIZATION_REWORK_AUTORUN`` (the same
                   switch as the run started from the review view).
2. ``changed``   – a parked problem whose statement/tests changed since it was
                   parked (a teacher fixed the data); parked problems whose
                   data did not change are never retried.
3. ``retry``     – an infrastructure failure, after a cool-down and at most
                   ``max_retries_per_day`` runs per problem.
4. ``new``       – never processed by the current workflow version.

The autopilot only drafts and verifies. Writing to a problem still needs
``STANDARDIZATION_GUIDED_AUTO_APPLY`` plus an enabled, scoped policy.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from judge.models import Problem, Profile
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
)
from judge.standardization import permissions
from judge.standardization.budget import BudgetExceeded, check_budget

DEFAULTS = {
    "enabled": False,
    "actor": None,  # username with review permission; defaults to the author account
    "from_id": 1,
    "through_id": 0,  # 0 = no upper bound
    "per_tick": 5,
    "max_active": 3,
    "budget_per_problem": "0.10",
    "allow_sol": "auto",  # True / False / "auto" (decided from measured rescue rate)
    "include_public": True,
    "retry_after_seconds": 3600,
    "max_retries_per_day": 3,
    "recheck_parked": 50,
    "triage_per_tick": 50,  # extra candidates checked (and parked) per tick
}
logger = logging.getLogger(__name__)
STATUS_KEY = "standardization:autopilot:last"
PARKED_CURSOR_KEY = "standardization:autopilot:parked-cursor"
NEW_CURSOR_KEY = "standardization:autopilot:new-cursor"
LOCK_KEY = "standardization:autopilot:lock"
LOCK_SECONDS = 900  # well beyond TICK_SECONDS, so the lock cannot lapse mid-tick
LOCK_MARGIN = 60  # release only while the lock surely has not expired
TICK_SECONDS = 240  # stop examining candidates after this; the cursor resumes


@dataclass
class Candidate:
    problem: Problem
    reason: str


def config():
    return {**DEFAULTS, **(getattr(settings, "STANDARDIZATION_AUTOPILOT", {}) or {})}


def _actor(cfg):
    username = cfg["actor"] or getattr(
        settings, "STANDARDIZATION_AUTHOR_USERNAME", "MrTee"
    )
    profile = (
        Profile.objects.select_related("user").filter(user__username=username).first()
    )
    if not profile or not permissions.can_review_standardization(profile.user):
        return None
    return profile


def _in_scope(cfg):
    problems = Problem.objects.filter(pk__gte=cfg["from_id"])
    if cfg["through_id"]:
        problems = problems.filter(pk__lte=cfg["through_id"])
    if not cfg["include_public"]:
        problems = problems.filter(is_public=False)
    return problems


def wrapped_window(queryset, cursor, size):
    """Up to ``size`` rows after ``cursor`` in pk order, wrapping to the
    start: successive calls that move the cursor reach every row."""
    rows = list(queryset.filter(pk__gt=cursor).order_by("pk")[:size])
    if len(rows) < size:
        rows += list(queryset.filter(pk__lte=cursor).order_by("pk")[: size - len(rows)])
    return rows


def _runs(problem_id=None):
    from judge.standardization.guided import VERSION

    runs = StandardizationBatch.objects.filter(config_version=VERSION)
    return runs.filter(id_from=problem_id) if problem_id is not None else runs


def candidates(cfg, limit, *, record_cursor=False, deadline=None):
    from judge.standardization.guided import ACTIVE
    from judge.standardization.guided import pending_feedback_qs
    from judge.standardization.readiness import (
        parked_data_changed,
        parked_verdict_stale,
    )

    if limit <= 0:
        return []
    scope = _in_scope(cfg)
    active = _runs().filter(status__in=ACTIVE).values("id_from")
    picked, seen = [], set()

    def take(problem, reason):
        if problem.pk not in seen and len(picked) < limit:
            seen.add(problem.pk)
            picked.append(Candidate(problem, reason))

    now = timezone.now()

    def under_daily_limit(problem_id):
        return runs_today(problem_id) < cfg["max_retries_per_day"]

    # 1. Rework notes on AI drafts that no run has taken up. Queuing the run
    # consumes the note, so a note buys at most one run. Notes only buy runs
    # when rework runs are switched on; otherwise they wait for a person.
    if getattr(settings, "STANDARDIZATION_REWORK_AUTORUN", False):
        rework_ids = (
            pending_feedback_qs()
            .filter(problem__in=scope)
            .exclude(problem_id__in=active)
            .values_list("problem_id", flat=True)
            .distinct()
        )
        for problem in scope.filter(pk__in=list(rework_ids)[: limit * 2]).order_by(
            "pk"
        ):
            if under_daily_limit(problem.pk):
                take(problem, "rework")

    # 2. Parked problems whose judge-relevant data changed since parking.
    # A cursor walks the whole parked list across ticks, so a fix to any
    # parked problem is noticed, not only to the oldest few.
    parked_qs = (
        Route.objects.filter(
            field_group="",
            state__in=(Route.State.DEFERRED_SOURCE, Route.State.DEFERRED_VERIFICATION),
            problem__in=scope,
        )
        .exclude(problem_id__in=active)
        .select_related("problem")
        .order_by("pk")
    )
    parked = wrapped_window(
        parked_qs, cache.get(PARKED_CURSOR_KEY) or 0, cfg["recheck_parked"]
    )
    last_checked = None
    for route in parked:
        if len(picked) >= limit:
            break
        # Fingerprinting walks the test tree: stop at the tick's deadline and
        # resume from the cursor next tick.
        if deadline is not None and time.monotonic() > deadline:
            break
        last_checked = route.pk
        try:
            changed = parked_data_changed(route) or parked_verdict_stale(route)
        except ValueError:
            changed = False
        # The daily bound also stops a loop if an apply ever changed the
        # fingerprint without the route being refreshed.
        if changed and under_daily_limit(route.problem_id):
            take(route.problem, "changed")
    if last_checked is not None and record_cursor:
        cache.set(PARKED_CURSOR_KEY, last_checked, None)

    # 3. Infrastructure failures after a cool-down, bounded per day.
    retry = (
        Route.objects.filter(
            field_group="",
            state=Route.State.RETRY_INFRA,
            problem__in=scope,
            updated_at__lte=now - timedelta(seconds=cfg["retry_after_seconds"]),
        )
        .exclude(problem_id__in=active)
        .select_related("problem")
        .order_by("updated_at")[: limit * 2]
    )
    for route in retry:
        if under_daily_limit(route.problem_id):
            take(route.problem, "retry")

    # 4. Never processed by this workflow version, lowest id first.
    if len(picked) < limit:
        # A problem set aside at triage comes back through step 2 once its
        # statement or tests change.
        # Only routes parked at triage are skipped here; READY routes written
        # by readiness checks or older pipelines still need their first run.
        fresh = (
            scope.exclude(pk__in=_runs().values("id_from"))
            .exclude(
                pk__in=Route.objects.filter(
                    field_group="", state=Route.State.DEFERRED_SOURCE
                ).values("problem_id")
            )
            .exclude(pk__in=seen)
            .order_by("pk")
        )
        batch = wrapped_window(
            fresh, cache.get(NEW_CURSOR_KEY) or 0, limit - len(picked)
        )
        for problem in batch:
            take(problem, "new")
    return picked


def _triage(problem, dry_run):
    """Return the blocking source issue, recording the route unless dry-run."""
    from judge.standardization.readiness import source_readiness
    from judge.standardization.routing import refresh_routes

    report = source_readiness(problem)
    if report.ready:
        return ""
    if not dry_run:
        refresh_routes(problem, report=report)
    return report.reason


def runs_today(problem_id):
    since = timezone.now() - timedelta(days=1)
    return _runs(problem_id).filter(created_at__gte=since).count()


def status():
    return cache.get(STATUS_KEY) or {}


def tick(*, dry_run=False, force=False):
    """Queue at most ``per_tick`` runs. Returns a JSON-safe summary."""
    from judge.standardization.guided import (
        ACTIVE,
        dispatch_run,
        queue_run,
        release_feedback,
    )
    from judge.standardization.lessons import sol_enabled

    cfg = config()
    summary = {"at": timezone.now().isoformat(), "dry_run": dry_run, "queued": []}
    if not (cfg["enabled"] or force):
        summary["skipped"] = "disabled"
        return summary
    token = uuid.uuid4().hex
    if not dry_run and not cache.add(LOCK_KEY, token, LOCK_SECONDS):
        summary["skipped"] = "another_tick_running"
        return summary
    started = time.monotonic()
    deadline = started + TICK_SECONDS
    try:
        actor = _actor(cfg)
        if actor is None:
            summary["skipped"] = "actor_missing_or_without_review_permission"
            return _save(summary, dry_run)
        try:
            check_budget()
        except BudgetExceeded as exc:
            summary["skipped"] = f"budget:{exc.scope}"
            return _save(summary, dry_run)
        active = _runs().filter(status__in=ACTIVE).count()
        slots = max(0, min(int(cfg["per_tick"]), int(cfg["max_active"]) - active))
        summary["active"] = active
        if not slots:
            summary["skipped"] = "concurrency_limit"
            return _save(summary, dry_run)
        allow_sol = sol_enabled()
        summary["allow_sol"] = allow_sol
        cap = Decimal(str(cfg["budget_per_problem"]))
        queued = 0
        last_new = None
        triage = int(cfg["triage_per_tick"])
        for candidate in candidates(
            cfg, slots + triage, record_cursor=not dry_run, deadline=deadline
        ):
            if queued >= slots:
                break
            if time.monotonic() > deadline:
                summary["stopped"] = "time_budget"  # resume from the cursor
                break
            problem = candidate.problem
            if candidate.reason == "new":
                # The cursor only moves past problems actually looked at.
                last_new = problem.pk
            row = {"id": problem.pk, "code": problem.code, "reason": candidate.reason}
            if not permissions.can_view_problem_source(actor.user, problem):
                row["result"] = "actor_cannot_view_source"
                summary["queued"].append(row)
                continue
            if candidate.reason in ("new", "changed"):
                # Missing, PDF-only, image or garbled statements are parked
                # here: no run, no worker slot, no model call.
                blocked = _triage(problem, dry_run)
                if blocked:
                    row.update(result="set_aside", issue=blocked)
                    summary["queued"].append(row)
                    continue
            queued += 1
            if dry_run:
                row["result"] = "would_queue"
            else:
                batch, created = None, False
                try:
                    with transaction.atomic():
                        batch, created = queue_run(
                            problem,
                            actor,
                            # Rework answers a note on the drafts; leave the
                            # statement and configuration proposals as they are.
                            include_content=candidate.reason != "rework",
                            include_config=candidate.reason != "rework",
                            allow_sol=allow_sol,
                            budget_cap=cap,
                        )
                        if created:
                            dispatch_run(batch)
                except Exception:  # noqa: BLE001 - one broken run must not end the tick
                    logger.exception(
                        "autopilot could not start a run for %s", problem.pk
                    )
                    if batch is not None and created:
                        release_feedback(batch)
                    row["result"] = "dispatch_failed"
                    summary["queued"].append(row)
                    continue
                row.update(batch=batch.pk, result="queued" if created else "active")
            summary["queued"].append(row)
        if last_new is not None and not dry_run:
            cache.set(NEW_CURSOR_KEY, last_new, None)
        return _save(summary, dry_run)
    finally:
        # Compare-and-delete is two cache calls, not one atomic step. It is
        # safe while our lock cannot have expired, since then no other tick
        # can hold the key. Past that, leave the key to expire rather than
        # risk deleting a lock another tick took in between.
        if (
            not dry_run
            and time.monotonic() - started < LOCK_SECONDS - LOCK_MARGIN
            and cache.get(LOCK_KEY) == token
        ):
            cache.delete(LOCK_KEY)


def _save(summary, dry_run):
    if not dry_run:
        cache.set(STATUS_KEY, summary, 7 * 24 * 3600)
    return summary
