"""Print what recent runs, judge results and reviewers say about the pipeline."""

import json

from django.core.management.base import BaseCommand, CommandError

from judge.standardization.lessons import collect


class Command(BaseCommand):
    help = "Measured outcomes and recommendations for the standardization pipeline."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30)

    def handle(self, *args, **options):
        if not 1 <= options["days"] <= 365:
            raise CommandError("--days must be between 1 and 365")
        report = collect(options["days"])
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, default=str))
