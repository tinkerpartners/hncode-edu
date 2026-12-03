"""Inspect, survey or run one autopilot tick by hand.

``survey`` is read-only: it reports, for a range of problems, which would be
set aside (and why), which groups people already finished, and which would
spend AI. Run it on production before enabling the autopilot.
"""

import json
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from judge.models import Problem
from judge.standardization import autopilot


def survey(problems, *, read_storage=True):
    from judge.standardization import existing, format_v1
    from judge.standardization.readiness import source_readiness

    totals = Counter()
    reasons = Counter()
    human = Counter()
    rows = []
    for problem in problems:
        report = source_readiness(
            problem,
            use_parking=False,
            require_tests=read_storage,
            with_fingerprint=read_storage,
        )
        groups = sorted(existing.human_groups(problem))
        strict = format_v1.validate(problem.description or "").label == "STRICT_OK"
        if not report.ready:
            outcome = "set_aside"
            reasons[report.reason] += 1
        elif set(existing.HUMAN_GROUPS) <= set(groups):
            outcome = "human_done" if strict else "human_done_format_only"
        else:
            outcome = "needs_ai"
        totals[outcome] += 1
        for group in groups:
            human[group] += 1
        rows.append(
            {
                "id": problem.pk,
                "code": problem.code,
                "outcome": outcome,
                "issues": report.issues,
                "human_groups": groups,
                "statement_strict": strict,
            }
        )
    return {
        "problems": len(rows),
        "outcomes": dict(totals),
        "set_aside_reasons": dict(reasons.most_common()),
        "human_groups": dict(human),
    }, rows


class Command(BaseCommand):
    help = (
        "Show status, survey a range read-only, or run one tick (dry-run by default)."
    )

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("status", "tick", "survey"))
        parser.add_argument(
            "--execute",
            action="store_true",
            help="tick: queue runs for real (otherwise only list what would be queued)",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="tick: run even when STANDARDIZATION_AUTOPILOT['enabled'] is False",
        )
        parser.add_argument("--from-id", type=int, default=1)
        parser.add_argument("--through-id", type=int, default=0)
        parser.add_argument("--limit", type=int, default=2000)
        parser.add_argument(
            "--rows", help="survey: also write one JSON line per problem to this file"
        )
        parser.add_argument(
            "--no-storage",
            action="store_true",
            help="survey: skip test-data/init.yml reads (statement checks only); "
            "use on a live server, run the full survey on a copy or off-hours",
        )

    def handle(self, *args, **options):
        if options["action"] == "status":
            from judge.standardization.policy import prompt_version_gaps

            result = {
                "config": autopilot.config(),
                "last_tick": autopilot.status(),
                "policy_prompt_version_gaps": prompt_version_gaps(),
            }
        elif options["action"] == "tick":
            result = autopilot.tick(
                dry_run=not options["execute"], force=options["force"]
            )
        else:
            if not 1 <= options["limit"] <= 25000:
                raise CommandError("--limit must be between 1 and 25000")
            problems = Problem.objects.filter(pk__gte=options["from_id"])
            if options["through_id"]:
                problems = problems.filter(pk__lte=options["through_id"])
            problems = problems.order_by("pk")[: options["limit"]]
            result, rows = survey(
                problems.select_related("solution"),
                read_storage=not options["no_storage"],
            )
            if options["rows"]:
                with open(options["rows"], "w", encoding="utf-8") as fh:
                    for row in rows:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
