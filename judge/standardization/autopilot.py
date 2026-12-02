"""Unattended pacing for the guided pipeline. Off unless explicitly enabled.

Each tick queues a few runs, never more than the configured concurrency, and
only while every budget cap still has room. Candidates, in priority order:

1. ``rework``    – a reviewer asked for changes; the note goes to the model.
2. ``changed``   – a parked problem whose statement/tests changed since it was
                   parked (a teacher fixed the data); parked problems whose
                   data did not change are never retried.
3. ``retry``     – an infrastructure failure, after a cool-down and at most
                   ``max_retries_per_day`` runs per problem.
4. ``new``       – never processed by the current workflow version.

The autopilot only drafts and verifies. Writing to a problem still needs
``STANDARDIZATION_GUIDED_AUTO_APPLY`` plus an enabled, scoped policy.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from judge.models import Problem, Profile
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationProposal,
)
from judge.standardization import permissions
from judge.standardization.budget import BudgetExceeded, check_budget
from judge.standardization.enums import ProposalStatus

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
STATUS_KEY = "standardization:autopilot:last"
LOCK_KEY = "standardization:autopilot:lock"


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


def _runs(problem_id=None):
    from judge.standardization.guided import VERSION

    runs = StandardizationBatch.objects.filter(config_version=VERSION)
    return runs.filter(id_from=problem_id) if problem_id is not None else runs


def candidates(cfg, limit):
    from judge.standardization.guided import ACTIVE
    from judge.standardization.readiness import fingerprint

    if limit <= 0:
        return []
    scope = _in_scope(cfg)
    active = _runs().filter(status__in=ACTIVE).values("id_from")
    picked, seen = [], set()

    def take(problem, reason):
        if problem.pk not in seen and len(picked) < limit:
            seen.add(problem.pk)
            picked.append(Candidate(problem, reason))

    # 1. Rework notes on the newest draft of a group, not answered by a later run.
    newer = StandardizationProposal.objects.filter(
        problem_id=OuterRef("problem_id"),
        field_group=OuterRef("field_group"),
        created_at__gt=OuterRef("created_at"),
    )
    rework_ids = (
        StandardizationProposal.objects.filter(
            status=ProposalStatus.REWORK, problem__in=scope
        )
        .exclude(review_note="")
        .exclude(problem_id__in=active)
        .annotate(_newer=Exists(newer))
        .filter(_newer=False)
        .values_list("problem_id", flat=True)
        .distinct()
    )
    for problem in scope.filter(pk__in=list(rework_ids)[:limit]).order_by("pk"):
        take(problem, "rework")

    # 2. Parked problems whose judge-relevant data changed since parking.
    parked = (
        Route.objects.filter(
            field_group="",
            state__in=(Route.State.DEFERRED_SOURCE, Route.State.DEFERRED_VERIFICATION),
            problem__in=scope,
        )
        .exclude(problem_id__in=active)
        .select_related("problem")
        .order_by("updated_at")[: cfg["recheck_parked"]]
    )
    now = timezone.now()

    def under_daily_limit(problem_id):
        recent = _runs(problem_id).filter(created_at__gte=now - timedelta(days=1))
        return recent.count() < cfg["max_retries_per_day"]

    for route in parked:
        if len(picked) >= limit:
            break
        try:
            changed = fingerprint(route.problem) != route.fingerprint
        except ValueError:
            changed = False
        # The daily bound also stops a loop if an apply ever changed the
        # fingerprint without the route being refreshed.
        if changed and under_daily_limit(route.problem_id):
            take(route.problem, "changed")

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
        # A problem set aside at triage already has a route; it comes back
        # through step 2 once its statement or tests change.
        fresh = (
            scope.exclude(pk__in=_runs().values("id_from"))
            .exclude(pk__in=Route.objects.filter(field_group="").values("problem_id"))
            .exclude(pk__in=seen)
            .order_by("pk")[: limit - len(picked)]
        )
        for problem in fresh:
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
        refresh_routes(problem)
    return report.reason


def status():
    return cache.get(STATUS_KEY) or {}


def tick(*, dry_run=False, force=False):
    """Queue at most ``per_tick`` runs. Returns a JSON-safe summary."""
    from judge.standardization.guided import ACTIVE, dispatch_run, queue_run
    from judge.standardization.lessons import sol_enabled

    cfg = config()
    summary = {"at": timezone.now().isoformat(), "dry_run": dry_run, "queued": []}
    if not (cfg["enabled"] or force):
        summary["skipped"] = "disabled"
        return summary
    if not dry_run and not cache.add(LOCK_KEY, 1, 240):
        summary["skipped"] = "another_tick_running"
        return summary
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
        triage = int(cfg["triage_per_tick"])
        for candidate in candidates(cfg, slots + triage):
            if queued >= slots:
                break
            problem = candidate.problem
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
                row.update(batch=batch.pk, result="queued" if created else "active")
            summary["queued"].append(row)
        return _save(summary, dry_run)
    finally:
        if not dry_run:
            cache.delete(LOCK_KEY)


def _save(summary, dry_run):
    if not dry_run:
        cache.set(STATUS_KEY, summary, 7 * 24 * 3600)
    return summary
