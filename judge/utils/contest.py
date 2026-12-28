from django.db import transaction
from judge.tasks import rescore_contest
from judge.models import (
    Contest,
)
from judge.utils.quiz_rules import refresh_contest_sessions


def maybe_trigger_contest_rescore(form, contest, force_rescore=False):
    if {"start_time", "end_time", "time_limit"} & set(form.changed_data):
        # Papers in progress keep their own deadline: move it with the contest.
        refresh_contest_sessions(contest)

    if (
        any(
            f in form.changed_data
            for f in (
                "start_time",
                "end_time",
                "time_limit",
                "format_config",
                "format_name",
                "freeze_after",
            )
        )
        or force_rescore
    ):
        transaction.on_commit(rescore_contest.s(contest.key).delay)

    if any(
        f in form.changed_data
        for f in (
            "authors",
            "curators",
            "testers",
        )
    ):
        Contest._author_ids.dirty(contest)
        Contest._curator_ids.dirty(contest)
        Contest._tester_ids.dirty(contest)
