"""Regressions from the fourth review of PR #206."""

import itertools
import json
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from judge.models import Language
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
)
from judge.models.submission import Submission, SubmissionTestCase
from judge.standardization import (
    autopilot,
    existing,
    guided,
    lessons,
    policy,
    readiness,
    verification,
)
from judge.standardization.apply import review_proposal
from judge.standardization.enums import DecisionAction, FieldGroup, VerificationLevel
from judge.standardization.steps import StepResult
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


class SubtaskTestVersionTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_results_judged_on_replaced_tests_are_not_used(self):
        solution = self.draft()
        self.judge(solution, [partial(35), partial(70)])
        self.assertTrue(verification.subtask_checks_current(solution))
        self.assertIn("/*brute*/", verification.published_text(solution))
        with mock.patch.object(
            verification, "subtask_test_hash", return_value="new-tests"
        ):
            self.assertFalse(verification.subtask_checks_current(solution))
            self.assertNotIn("/*brute*/", verification.published_text(solution))
            self.enterContext(
                mock.patch.object(policy, "thresholds_for", return_value={})
            )
            ev = policy.Evaluation("v", solution.pk, solution.field_group)
            policy._cond_validators(ev, mock.Mock(), solution, self.problem)
            self.assertEqual(
                ev.conditions["validators"], (False, "subtask programs not judged yet")
            )
            full = {"reason": "full_score", "case_points": 1, "case_total": 1}
            with mock.patch(
                "judge.tasks.standardization.enqueue_subtask_check"
            ) as enqueue, self.captureOnCommitCallbacks(execute=True):
                verification.record_candidate(
                    solution, VerificationLevel.CURRENT_TESTS_PASSED, full, {}
                )
            enqueue.assert_called_once_with(solution.pk)

    def test_missing_batch_rows_never_shift_the_mapping(self):
        sub = Submission.objects.create(
            problem=self.problem,
            user=self.actor,
            language=Language.objects.get(key="CPP17"),
            status="D",
            result="WA",
        )
        for batch in (1, 3):  # nothing recorded for batch 2
            SubmissionTestCase.objects.create(
                submission=sub, case=batch, batch=batch, status="AC", points=1, total=1
            )
        self.assertTrue(verification._batch_passed(sub, 0))
        self.assertFalse(verification._batch_passed(sub, 1))
        self.assertTrue(verification._batch_passed(sub, 2))


class ParkedVersionTest(autonomy.AutonomyBase):
    def route(self, state, reason="statement_missing", details=None):
        return Route(
            problem=self.problem,
            field_group="",
            state=state,
            reason_code=reason,
            fingerprint="x",
            details_json=details or {},
        )

    def test_only_recorded_older_rules_or_pdf_flag_reopen_a_parked_problem(self):
        stale = readiness.parked_verdict_stale
        source = Route.State.DEFERRED_SOURCE
        self.assertFalse(stale(self.route(source)))  # written before versions
        self.assertFalse(
            stale(
                self.route(
                    source, details={"readiness_version": readiness.READINESS_VERSION}
                )
            )
        )
        self.assertTrue(
            stale(self.route(source, details={"readiness_version": "readiness_v1"}))
        )
        self.assertFalse(
            stale(
                self.route(
                    Route.State.DEFERRED_VERIFICATION,
                    details={"readiness_version": "readiness_v1"},
                )
            )
        )
        with override_settings(STANDARDIZATION_PDF_TEXT_SOURCE=True):
            self.assertTrue(stale(self.route(source, reason="pdf_statement_only")))
            self.assertFalse(stale(self.route(source, reason="statement_missing")))

    @override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
    def test_deploy_does_not_rerun_existing_parked_problems(self):
        from judge.standardization.readiness import fingerprint

        StandardizationBatch.objects.create(
            name="old",
            kind="ai_pipeline",
            config_version=guided.VERSION,
            id_from=self.problem.pk,
            id_through=self.problem.pk,
            status="finished",
        )
        for state in (Route.State.DEFERRED_SOURCE, Route.State.DEFERRED_VERIFICATION):
            Route.objects.update_or_create(
                problem=self.problem,
                field_group="",
                defaults={
                    "state": state,
                    "fingerprint": fingerprint(self.problem),
                    "details_json": {},  # pre-deploy route
                },
            )
            self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])


class FeedbackReleaseTest(autonomy.AutonomyBase):
    def note(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        return solution

    def test_budget_stop_before_the_model_gives_the_note_back(self):
        self.note()
        batch, _ = guided.queue_run(self.problem, self.actor)
        self.assertEqual(guided.review_feedback(self.problem), "")  # consumed
        with mock.patch.object(
            guided,
            "run_step",
            return_value=StepResult(guided.GUIDED_LUNA, error="budget:day"),
        ), mock.patch.object(guided, "get_provider"):
            guided.run_queued(batch.pk)
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))

    def test_a_sent_note_stays_consumed(self):
        self.note()
        self.run_once()
        self.assertEqual(guided.review_feedback(self.problem), "")

    @override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
    @override_settings(STANDARDIZATION_REWORK_AUTORUN=True)
    def test_broker_failure_is_one_row_and_keeps_the_note(self):
        self.note()
        second = self.make_problem("after_broken")
        # Production runs on_commit when the tick's atomic block closes,
        # i.e. inside the per-run try; reproduce that directly.
        with mock.patch(
            "judge.tasks.standardization.run_guided.delay",
            side_effect=[RuntimeError("broker down"), None],
        ), mock.patch(
            "django.db.transaction.on_commit",
            side_effect=lambda func, using=None, robust=False: func(),
        ):
            summary = autopilot.tick()
        results = {r["code"]: r["result"] for r in summary["queued"]}
        self.assertEqual(results[self.problem.code], "dispatch_failed")
        self.assertEqual(results[second.code], "queued")  # tick went on
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))
        self.assertEqual(autopilot.status()["queued"], summary["queued"])


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class TickLockTest(autonomy.AutonomyBase):
    def test_tick_never_releases_a_lock_it_no_longer_holds(self):
        real = autopilot.candidates

        def taken_over(*args, **kwargs):
            cache.set(autopilot.LOCK_KEY, "other-tick", 60)
            return real(*args, **kwargs)

        with mock.patch.object(
            autopilot, "candidates", side_effect=taken_over
        ), mock.patch(
            "judge.tasks.standardization.run_guided.delay"
        ), self.captureOnCommitCallbacks(
            execute=True
        ):
            autopilot.tick()
        self.assertEqual(cache.get(autopilot.LOCK_KEY), "other-tick")

    def test_time_budget_stops_examining(self):
        self.make_problem("late_one")
        # Never runs out, whatever number of reads the tick makes.
        clock = itertools.chain([0], itertools.repeat(10_000))
        with mock.patch.object(
            autopilot.time, "monotonic", side_effect=lambda: next(clock)
        ):
            summary = autopilot.tick()
        self.assertEqual(summary["stopped"], "time_budget")
        self.assertEqual(summary["queued"], [])


class FenceTest(SimpleTestCase):
    def test_comments_in_code_are_not_headings(self):
        text = (
            "## Thuật toán\nDuyệt mảng và cộng dồn từng phần tử.\n"
            "## Tính đúng\nMỗi phần tử được cộng đúng một lần.\n"
            "## Độ phức tạp\nThời gian O(n), bộ nhớ O(1).\n"
            "```python\n# Độ phức tạp O(n)\nprint(sum(a))\n```\n"
        )
        self.assertTrue(existing.reusable_editorial(text))
        code_only = "```python\n# solution\n# complexity\nprint(1)\n```\n"
        self.assertFalse(existing.editorial_is_complete(code_only))


class LessonsAndSurveyTest(autonomy.AutonomyBase):
    def test_sol_enabled_reads_the_cache_and_tolerates_none_setting(self):
        # Round 8: the tick never computes the 30-day report itself.
        cache.clear()
        with override_settings(STANDARDIZATION_AUTOPILOT=None), mock.patch.object(
            lessons, "collect", wraps=lessons.collect
        ) as collect, mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ) as schedule:
            self.assertFalse(lessons.sol_enabled())
            self.assertFalse(lessons.sol_enabled())
            collect.assert_not_called()
            schedule.assert_called_once()
            lessons.refresh_cache(30)
            self.assertTrue(lessons.sol_enabled())

    def test_survey_can_skip_storage_reads(self):
        with mock.patch(
            "judge.standardization.readiness.test_data_issues", return_value=[]
        ) as storage:
            out = StringIO()
            call_command("standardize_autopilot", "survey", "--no-storage", stdout=out)
        storage.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["problems"], 1)


class StaffAccessTest(autonomy.AutonomyBase):
    def test_staff_references_are_opt_in(self):
        self.assertFalse(list(guided.staff_submissions(self.problem, actor=self.actor)))
        from django.conf import settings

        self.assertFalse(settings.STANDARDIZATION_STAFF_SUBMISSION_REFERENCES)

    @override_settings(STANDARDIZATION_STAFF_SUBMISSION_REFERENCES=True)
    def test_staff_reference_needs_access_for_the_actor(self):
        from judge.models.submission import SubmissionSource

        sub = Submission.objects.create(
            problem=self.problem,
            user=self.actor,
            language=Language.objects.get(key="CPP17"),
            status="D",
            result="AC",
            points=1,
            case_points=1,
            case_total=1,
        )
        SubmissionSource.objects.create(submission=sub, source="int main(){}")
        self.assertEqual(
            [r.id for r in guided.staff_submissions(self.problem, actor=self.actor)],
            [sub.pk],
        )
        with mock.patch.object(Submission, "is_accessible_by", return_value=False):
            self.assertEqual(
                list(guided.staff_submissions(self.problem, actor=self.actor)), []
            )
