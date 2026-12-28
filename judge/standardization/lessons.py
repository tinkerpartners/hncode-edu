"""What past runs teach: measured outcomes, not model self-assessment.

Everything here is read-only and computed from durable records (runs,
proposals, judge verifications, human decisions, audit samples, the cost
ledger). Two uses:

* people read ``collect()`` to decide on prompts, models and policies;
* the autopilot asks ``sol_enabled()`` so a fallback model that has stopped
  rescuing failed drafts no longer costs money on every run.

Prompts are never rewritten automatically: a prompt change must carry a new
version of that group in ``prompts`` so calibration, dedupe and policies
stay meaningful.
"""

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import Count, Sum
from django.utils import timezone

from judge.models.standardization import (
    StandardizationAuditSample,
    StandardizationBatch,
    StandardizationDecision,
    StandardizationDisposition,
    StandardizationProposal,
)
from judge.standardization.budget import standardization_ledger
from judge.standardization.enums import (
    ActorKind,
    DecisionAction,
    FieldGroup,
    VerificationLevel,
)
from judge.standardization.steps import (
    GUIDED_LUNA,
    GUIDED_REFERENCE,
    GUIDED_REPAIR,
    GUIDED_SOL,
)

PASSED = (
    VerificationLevel.CURRENT_TESTS_PASSED,
    VerificationLevel.ADDITIONAL_CHECKS_PASSED,
)
CACHE_KEY = "standardization:lessons:v1:{days}"
SOL_MIN_ATTEMPTS = 10
SOL_MIN_RESCUE_RATE = 0.10
POLICY_MIN_REVIEWS = 30
POLICY_MIN_APPROVAL = 0.9


def _rate(part, whole):
    return round(part / whole, 3) if whole else None


def _judge_row(proposal):
    """Latest real judge outcome; reviews, certificates and imported history
    are evidence of other kinds and must not count as passes or failures."""
    rows = sorted(
        proposal.verifications.all(), key=lambda r: (r.created_at, r.pk), reverse=True
    )
    for row in rows:
        details = row.details_json or {}
        if (
            details.get("kind", "full_judge") == "full_judge"
            and details.get("reason") != "production_history"
            and row.level
            in (*PASSED, VerificationLevel.FAILED, VerificationLevel.UNKNOWN)
        ):
            return row
    return None


def _passed(proposal):
    row = _judge_row(proposal)
    return bool(row and row.level in PASSED)


def _failure(proposal):
    row = _judge_row(proposal)
    if not row or row.level in PASSED:
        return ""
    return (row.details_json or {}).get("reason") or row.level


OUTCOME_BY_STEP = {
    GUIDED_REFERENCE: "reference",
    GUIDED_LUNA: "first_pass",
    GUIDED_REPAIR: "rescued_by_repair",
    GUIDED_SOL: "rescued_by_sol",
}


def solution_funnel(since):
    """Per run: did the first draft pass, or which retry rescued it?"""
    attempts = defaultdict(list)
    for proposal in (
        StandardizationProposal.objects.filter(
            field_group=FieldGroup.SOLUTION,
            step__in=(GUIDED_REFERENCE, GUIDED_LUNA, GUIDED_REPAIR, GUIDED_SOL),
            created_at__gte=since,
            batch__isnull=False,
        )
        .order_by("batch_id", "created_at", "pk")
        .prefetch_related("verifications")
    ):
        attempts[proposal.batch_id].append(proposal)
    funnel = Counter()
    failures = Counter()
    by_model = defaultdict(Counter)
    for rows in attempts.values():
        funnel["runs"] += 1
        outcome = "unresolved"
        for proposal in rows:
            ok = _passed(proposal)
            stats = by_model[f"{proposal.step} · {proposal.model or 'rules'}"]
            stats["drafts"] += 1
            stats["passed"] += ok
            if not ok and _failure(proposal):
                failures[_failure(proposal)] += 1
            if ok:
                # By the kind of attempt, not its position: a first model
                # draft after a failed reference program is still a first pass.
                outcome = OUTCOME_BY_STEP.get(proposal.step, "rescued_by_repair")
                break
        funnel[outcome] += 1
        if any(p.step == GUIDED_SOL for p in rows):
            funnel["sol_attempts"] += 1
            funnel["sol_rescues"] += outcome == "rescued_by_sol"
        if any(p.step == GUIDED_REPAIR for p in rows):
            funnel["repair_attempts"] += 1
            funnel["repair_rescues"] += outcome == "rescued_by_repair"
    return funnel, failures, by_model


def human_reviews(since):
    rows = StandardizationDecision.objects.filter(
        created_at__gte=since,
        actor_kind=ActorKind.HUMAN,
        action__in=(
            DecisionAction.APPROVE,
            DecisionAction.REJECT,
            DecisionAction.REWORK,
        ),
    )
    groups = defaultdict(Counter)
    for group, action, n in rows.values_list(
        "proposal__field_group", "action"
    ).annotate(n=Count("pk")):
        groups[group][str(action)] += n
    notes = [
        {
            "problem": code,
            "group": group,
            "action": action,
            "note": (note or "")[:240],
        }
        for code, group, action, note in rows.filter(
            action__in=(DecisionAction.REJECT, DecisionAction.REWORK)
        )
        .exclude(note="")
        .order_by("-created_at")
        .values_list(
            "proposal__problem__code", "proposal__field_group", "action", "note"
        )[:8]
    ]
    return groups, notes


def collect(days=30):
    since = timezone.now() - timedelta(days=days)
    from judge.standardization.guided import VERSION

    runs = StandardizationBatch.objects.filter(
        config_version=VERSION, created_at__gte=since
    )
    phases = Counter()
    for counters in runs.values_list("counters_json", flat=True):
        counters = counters or {}
        phases[
            f"{counters.get('phase', '?')}:{counters.get('reason', '')}".rstrip(":")
        ] += 1
    funnel, failures, by_model = solution_funnel(since)
    groups, notes = human_reviews(since)
    ledger = standardization_ledger().filter(created_at__gte=since)
    cost_by_model = {
        model: str(total or 0)
        for model, total in ledger.values_list("model")
        .annotate(total=Sum("cost_usd"))
        .order_by("-total")
    }
    total_cost = ledger.aggregate(s=Sum("cost_usd"))["s"] or Decimal(0)
    solved = sum(
        funnel[key]
        for key in ("reference", "first_pass", "rescued_by_repair", "rescued_by_sol")
    )
    audits = Counter(
        StandardizationAuditSample.objects.filter(created_at__gte=since).values_list(
            "verdict", flat=True
        )
    )
    routes = dict(
        StandardizationDisposition.objects.filter(field_group="")
        .values_list("state")
        .annotate(n=Count("pk"))
    )
    report = {
        "days": days,
        "runs": runs.count(),
        "run_outcomes": dict(phases.most_common(12)),
        "solution_funnel": dict(funnel),
        "first_pass_rate": _rate(funnel["first_pass"], funnel["runs"]),
        "repair_rescue_rate": _rate(
            funnel["repair_rescues"], funnel["repair_attempts"]
        ),
        "sol_rescue_rate": _rate(funnel["sol_rescues"], funnel["sol_attempts"]),
        "judge_failures": dict(failures.most_common(8)),
        "drafts_by_step_model": {
            key: {**stats, "pass_rate": _rate(stats["passed"], stats["drafts"])}
            for key, stats in sorted(by_model.items())
        },
        "cost_usd": str(total_cost),
        "cost_by_model": cost_by_model,
        "cost_per_verified_solution": (
            str((total_cost / solved).quantize(Decimal("0.000001"))) if solved else None
        ),
        "human_reviews": {
            group: {
                **counts,
                "approval_rate": _rate(
                    counts["approve"],
                    counts["approve"] + counts["reject"] + counts["rework"],
                ),
            }
            for group, counts in groups.items()
        },
        "recent_review_notes": notes,
        "audits": dict(audits),
        "routes": routes,
    }
    report["recommendations"] = recommend(report)
    return report


def recommend(report):
    """Plain rules over measured numbers; each names the evidence it used."""
    tips = []
    funnel = report["solution_funnel"]
    sol_rate = report["sol_rescue_rate"]
    if funnel.get("sol_attempts", 0) >= SOL_MIN_ATTEMPTS and (
        sol_rate is not None and sol_rate < SOL_MIN_RESCUE_RATE
    ):
        tips.append(
            {
                "code": "sol_low_yield",
                "text": f"Sol cứu {funnel.get('sol_rescues', 0)}/{funnel['sol_attempts']} lượt; "
                "tự vận hành sẽ tạm bỏ Sol để tiết kiệm.",
            }
        )
    for group, stats in report["human_reviews"].items():
        reviewed = (
            stats.get("approve", 0) + stats.get("reject", 0) + stats.get("rework", 0)
        )
        if (
            reviewed >= POLICY_MIN_REVIEWS
            and (stats["approval_rate"] or 0) >= POLICY_MIN_APPROVAL
        ):
            tips.append(
                {
                    "code": "policy_candidate",
                    "text": f"Nhóm {group}: người duyệt chấp nhận {stats['approval_rate']:.0%} "
                    f"trên {reviewed} lượt. Có thể tạo policy tự áp dụng có giới hạn cho nhóm này.",
                }
            )
        elif reviewed >= 10 and (stats["approval_rate"] or 0) < 0.6:
            tips.append(
                {
                    "code": "prompt_review",
                    "text": f"Nhóm {group}: chỉ {stats['approval_rate']:.0%} được chấp nhận trên "
                    f"{reviewed} lượt. Xem các góp ý gần đây để sửa prompt (tăng phiên bản prompt của nhóm đó).",
                }
            )
    failures = report["judge_failures"]
    infra = sum(
        n
        for reason, n in failures.items()
        if reason in ("timeout", "judge_timeout", "judge_error", "unknown")
    )
    if infra and infra >= max(3, sum(failures.values()) // 3):
        tips.append(
            {
                "code": "judge_capacity",
                "text": f"{infra} lần chấm lỗi do máy chấm; kiểm tra judge trước khi tăng số bài mỗi lượt.",
            }
        )
    deferred = report["routes"].get("deferred_source", 0)
    if deferred:
        tips.append(
            {
                "code": "sources_missing",
                "text": f"{deferred} bài thiếu đề/căn cứ: cần giáo viên bổ sung; tự vận hành sẽ chạy lại khi dữ liệu đổi.",
            }
        )
    if report["audits"].get("wrong"):
        tips.append(
            {
                "code": "audit_wrong",
                "text": f"Hậu kiểm phát hiện {report['audits']['wrong']} mẫu sai; xem policy bị dừng trước khi mở rộng.",
            }
        )
    return tips


CACHE_SECONDS = 3600
REFRESH_FLIGHT_KEY = "standardization:lessons:refreshing"


def refresh_cache(days=30):
    """Compute and store the report (Celery beat; never on a web request)."""
    report = collect(days)
    cache.set(CACHE_KEY.format(days=days), report, CACHE_SECONDS)
    cache.delete(REFRESH_FLIGHT_KEY)
    return report


def cached(days=30):
    """The last computed report, or None. Missing reports are computed by the
    housekeeping task, so the dashboard request never scans proposals."""
    report = cache.get(CACHE_KEY.format(days=days))
    # Single flight: one refresh per cold cache, not one per page view.
    if report is None and cache.add(REFRESH_FLIGHT_KEY, 1, 600):
        try:
            from judge.tasks.standardization import standardization_housekeeping

            standardization_housekeeping.delay()
        except Exception:  # noqa: BLE001 - broker down: the beat will catch up
            pass
    return report


def sol_enabled(days=30):
    """False only when enough recent Sol retries show they rarely rescue."""
    from judge.standardization.autopilot import config

    configured = config()["allow_sol"]
    if configured != "auto":
        return bool(configured)
    # Asked by the autopilot tick, which must not spend its time budget and
    # lock on a 30-day scan: read the cached report only. On a miss the
    # refresh is queued (single flight, see ``cached``) and Sol stays off,
    # the cheaper choice, until the report exists.
    report = cached(days)
    if report is None:
        return False
    funnel = report["solution_funnel"]
    rate = report["sol_rescue_rate"]
    return not (
        funnel.get("sol_attempts", 0) >= SOL_MIN_ATTEMPTS
        and rate is not None
        and rate < SOL_MIN_RESCUE_RATE
    )
