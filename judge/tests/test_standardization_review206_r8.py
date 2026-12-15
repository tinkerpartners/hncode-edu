"""Regressions from the eighth review of PR #206."""

import itertools
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from judge.models.problem import Solution
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationProposal,
    VerificationLevel,
)
from judge.standardization import (
    autopilot,
    existing,
    guided,
    lessons,
    policy,
    routing,
    verification,
)
from judge.standardization.apply import review_proposal
from judge.standardization.enums import (
    BatchStatus,
    DecisionAction,
    FieldGroup,
    ProposalStatus,
)
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


def ago(**delta):
    return timezone.now() - timedelta(**delta)


def judge_result(reason, level=VerificationLevel.FAILED):
    return mock.Mock(level=level, details_json={"reason": reason})


class SubtaskCounterTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    """The per-task program budget must count programs, not scores."""

    def setUp(self):
        super().setUp()
        self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )

    def judge_with_limit(self, solution, results, limit):
        with mock.patch.object(
            verification, "check_candidate", side_effect=results
        ) as judge, self.assertRaises(verification.SubtaskChecksContinue) as stop:
            verification.check_subtask_programs(solution, max_programs=limit)
        return judge, stop.exception

    def test_compile_error_still_uses_up_the_task_budget(self):
        solution = self.draft()
        judge, stop = self.judge_with_limit(
            solution, [partial(0, reason="CE"), partial(70)], 1
        )
        self.assertEqual(judge.call_count, 1)
        self.assertEqual(stop.args, (1,))

    def test_scored_programs_do_not_reset_the_count(self):
        solution = self.draft()
        # Two programs judged in one task when two are allowed; the count is
        # an int, not the last program's pass/fail flag.
        with mock.patch.object(
            verification, "check_candidate", side_effect=[partial(35), partial(70)]
        ) as judge:
            verification.check_subtask_programs(solution, max_programs=2)
        self.assertEqual(judge.call_count, 2)


@override_settings(
    STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON,
    STANDARDIZATION_REWORK_AUTORUN=True,
)
class SentNoteTest(autonomy.AutonomyBase):
    """A note the model already received buys no second run when the run
    dies afterwards."""

    def rework_run(self, status, *, sent):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        batch, created = guided.queue_run(self.problem, self.actor)
        self.assertTrue(created)
        counters = dict(batch.counters_json)
        if sent:
            counters["feedback_sent"] = True
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=status, created_at=ago(hours=3), counters_json=counters
        )
        return solution, batch

    def rework_candidates(self):
        return [
            c
            for c in autopilot.candidates(autopilot.config(), 5)
            if c.reason == "rework"
        ]

    def test_dead_run_keeps_a_note_the_model_received(self):
        solution, batch = self.rework_run(BatchStatus.RUNNING, sent=True)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        solution.refresh_from_db()
        self.assertEqual(solution.evidence_json.get("feedback_run"), batch.pk)
        self.assertEqual(guided.review_feedback(self.problem), "")
        self.assertEqual(self.rework_candidates(), [])

    def test_paused_run_keeps_a_note_the_model_received(self):
        solution, batch = self.rework_run(BatchStatus.PAUSED, sent=True)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        solution.refresh_from_db()
        self.assertEqual(solution.evidence_json.get("feedback_run"), batch.pk)
        self.assertEqual(self.rework_candidates(), [])

    def test_note_never_sent_is_still_given_back(self):
        solution, batch = self.rework_run(BatchStatus.RUNNING, sent=False)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        solution.refresh_from_db()
        self.assertNotIn("feedback_run", solution.evidence_json)
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))
        self.assertEqual(len(self.rework_candidates()), 1)

    def test_release_reads_the_flag_saved_by_the_run(self):
        # The caller's batch object may predate the step that sent the note.
        solution, batch = self.rework_run(BatchStatus.RUNNING, sent=False)
        stale = StandardizationBatch.objects.get(pk=batch.pk)
        guided.set_progress(batch, "guided_luna", feedback_sent=True)
        self.assertEqual(guided.release_feedback(stale), 0)
        solution.refresh_from_db()
        self.assertEqual(solution.evidence_json.get("feedback_run"), batch.pk)


class AppliedHistoryTest(autonomy.AutonomyBase):
    EDITORIAL = (
        "#### Thuật toán\nDuyệt mảng và cộng dồn từng phần tử vào tổng.\n\n"
        "#### Tính đúng\nMỗi phần tử được cộng đúng một lần nên tổng đúng.\n\n"
        "#### Độ phức tạp\nThời gian O(n), bộ nhớ O(1).\n\n" + "Giải thích. " * 40
    )

    def applied(self, group, *, payload, after=None, applied_at):
        batch, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.FINISHED
        )
        proposal = guided.rule_proposal(
            self.problem, batch, None, group, "rules", payload, {}, {}
        )
        StandardizationProposal.objects.filter(pk=proposal.pk).update(
            status=ProposalStatus.APPLIED,
            applied_at=applied_at,
            after_json=after or {},
            payload_json=payload,
        )
        return proposal

    def test_older_draft_applied_last_is_still_machine_work(self):
        older = self.EDITORIAL + "Bản cũ."
        newer = self.EDITORIAL + "Bản mới."
        # Created first, applied last: the Solution holds the older text.
        self.applied(
            FieldGroup.SOLUTION,
            payload={"content": older},
            after={"content": older},
            applied_at=ago(minutes=1),
        )
        self.applied(
            FieldGroup.SOLUTION,
            payload={"content": newer},
            after={"content": newer},
            applied_at=ago(hours=1),
        )
        Solution.objects.create(
            problem=self.problem, content=older, is_public=False, publish_on=ago()
        )
        self.problem.refresh_from_db()
        self.assertNotIn(FieldGroup.SOLUTION, existing.human_groups(self.problem))
        self.assertFalse(existing.human_group(self.problem, FieldGroup.SOLUTION))
        # Text no automation wrote is still a teacher's.
        self.problem.solution.content = self.EDITORIAL + "Giáo viên viết."
        self.problem.solution.save()
        self.problem.refresh_from_db()
        self.assertIn(FieldGroup.SOLUTION, existing.human_groups(self.problem))

    def set_points(self, value):
        # Bypasses the non-public points clamp in ``Problem.save``.
        type(self.problem).objects.filter(pk=self.problem.pk).update(points=value)
        self.problem.refresh_from_db()

    def test_points_history_and_rows_without_payload(self):
        self.applied(
            FieldGroup.POINTS,
            payload={"points": 1500},
            after=None,
            applied_at=ago(minutes=1),
        )
        # Rows without a usable value (rule rows, legacy shapes) are skipped.
        for payload in ({}, {"points": "n/a"}, ["legacy"]):
            self.applied(
                FieldGroup.POINTS,
                payload=payload,
                after=None,
                applied_at=ago(minutes=2),
            )
        self.set_points(1500)
        self.assertTrue(existing.points_on_difficulty_scale(self.problem.points))
        self.assertNotIn(FieldGroup.POINTS, existing.human_groups(self.problem))
        # An older applied value the problem still holds is machine work too.
        self.set_points(1200)
        self.applied(
            FieldGroup.POINTS,
            payload={"points": "1200"},
            after=None,
            applied_at=ago(hours=5),
        )
        self.assertFalse(existing.human_group(self.problem, FieldGroup.POINTS))
        self.set_points(1800)
        self.assertTrue(existing.human_group(self.problem, FieldGroup.POINTS))

    def test_policy_checks_only_the_group_of_its_proposal(self):
        proposal = self.applied(
            FieldGroup.POINTS,
            payload={"points": 1500},
            after=None,
            applied_at=ago(minutes=1),
        )
        ev = mock.Mock()
        with mock.patch.object(
            existing, "human_groups", side_effect=AssertionError("all groups")
        ), mock.patch.object(
            existing, "human_group", return_value=True
        ) as one, mock.patch.object(
            policy, "thresholds_for", return_value={}
        ):
            policy._cond_validators(ev, mock.Mock(), proposal, self.problem)
        one.assert_called_once_with(self.problem, FieldGroup.POINTS)
        ev.fail.assert_called_once_with("validators", "existing human work is kept")


class BoldStepLineTest(autonomy.AutonomyBase):
    MACHINE = (
        "#### Thuật toán\n**Bước 1:**\nĐọc dữ liệu và sắp xếp mảng tăng dần.\n"
        "**Bước 2:**\nDuyệt hai con trỏ để đếm cặp.\n\n"
        "#### Tính đúng\nMọi cặp được xét đúng một lần.\n\n"
        "#### Độ phức tạp\nO(n log n) do sắp xếp.\n"
    )

    def test_bold_step_lines_do_not_cut_a_machine_section(self):
        self.assertTrue(existing.reusable_editorial(self.MACHINE))
        self.assertTrue(guided.complete_editorial(mock.Mock(content=self.MACHINE)))

    def test_bold_headings_still_protect_teacher_text(self):
        teacher = (
            "**Thuật toán:**\nSắp xếp rồi dùng hai con trỏ.\n\n"
            "**Độ phức tạp:**\nO(n log n).\n\n```cpp\nint main(){}\n```\n"
        )
        self.assertTrue(existing.editorial_is_complete(teacher))
        # ...but such text is not the shape automation may reuse.
        self.assertFalse(existing.reusable_editorial(teacher))


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class TickCostTest(autonomy.AutonomyBase):
    def test_tick_never_computes_the_lessons_report(self):
        with mock.patch.object(lessons, "collect") as collect, mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ), mock.patch.object(guided, "dispatch_run"):
            summary = autopilot.tick()
        collect.assert_not_called()
        self.assertFalse(summary["allow_sol"])

    def test_lock_is_released_after_a_normal_tick(self):
        with mock.patch.object(guided, "dispatch_run"), mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ):
            autopilot.tick()
        self.assertIsNone(cache.get(autopilot.LOCK_KEY))

    def test_overrunning_tick_leaves_the_lock_to_expire(self):
        # Past LOCK_SECONDS another tick may own the key: never delete it.
        clock = itertools.chain([0.0], itertools.repeat(float(autopilot.LOCK_SECONDS)))
        with mock.patch.object(
            autopilot.time, "monotonic", side_effect=lambda: next(clock)
        ), mock.patch.object(guided, "dispatch_run"), mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ):
            autopilot.tick()
        self.assertIsNotNone(cache.get(autopilot.LOCK_KEY))

    def test_wrapped_window_reaches_every_row(self):
        for code in ("w_a", "w_b", "w_c"):
            self.make_problem(code)
        qs = type(self.problem).objects.filter(code__startswith="w_")
        pks = sorted(qs.values_list("pk", flat=True))
        first = autopilot.wrapped_window(qs, 0, 2)
        self.assertEqual([p.pk for p in first], pks[:2])
        second = autopilot.wrapped_window(qs, first[-1].pk, 2)
        self.assertEqual([p.pk for p in second], [pks[2], pks[0]])

    def test_daily_limit_counts_the_same_runs_as_runs_today(self):
        for _ in range(2):
            batch, _ = guided.queue_run(self.problem, self.actor)
            StandardizationBatch.objects.filter(pk=batch.pk).update(
                status=BatchStatus.FAILED
            )
        Route.objects.create(
            problem=self.problem,
            field_group="",
            state=Route.State.RETRY_INFRA,
            reason_code="judge_error",
        )
        Route.objects.filter(problem=self.problem).update(updated_at=ago(days=1))
        with override_settings(
            STANDARDIZATION_AUTOPILOT={
                **autonomy.AUTOPILOT_ON,
                "max_retries_per_day": 2,
            }
        ):
            self.assertEqual(autopilot.runs_today(self.problem.pk), 2)
            picked = autopilot.candidates(autopilot.config(), 5)
        self.assertNotIn("retry", [c.reason for c in picked])


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class RunOutcomeTest(autonomy.AutonomyBase):
    """A finished run's outcome survives the route refresh that follows it."""

    def setUp(self):
        super().setUp()
        # A teacher already classified the problem: one group is complete,
        # which used to turn every run outcome into AUTO_PARTIAL.
        from judge.models import ProblemType

        self.problem.types.set(ProblemType.objects.filter(name="math"))

    def whole(self):
        return Route.objects.get(problem=self.problem, field_group="")

    def picked(self):
        Route.objects.filter(problem=self.problem, field_group="").update(
            updated_at=ago(days=1)
        )
        return {
            c.reason
            for c in autopilot.candidates(autopilot.config(), 5)
            if c.problem.pk == self.problem.pk
        }

    def test_judge_outage_is_retried_after_the_cool_down(self):
        batch, _ = self.run_once(judge_results=[judge_result("judge_error")])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FINISHED)
        route = self.whole()
        self.assertIn("tags", route.details_json["completed_groups"])
        self.assertEqual(
            (route.state, route.reason_code), (Route.State.RETRY_INFRA, "judge_error")
        )
        self.assertIn("retry", self.picked())

    def test_wrong_answer_is_parked_for_a_data_change(self):
        batch, _ = self.run_once(
            judge_results=[judge_result("WA"), judge_result("WA"), judge_result("WA")]
        )
        route = self.whole()
        self.assertEqual(route.state, Route.State.DEFERRED_VERIFICATION)
        self.assertEqual(route.reason_code, "WA")
        # A teacher fixes the tests: the parked recheck sees a new fingerprint.
        Route.objects.filter(pk=route.pk).update(fingerprint="before-the-fix")
        self.assertIn("changed", self.picked())

    def test_data_fixed_before_a_route_refresh_is_still_noticed(self):
        self.run_once(
            judge_results=[judge_result("WA"), judge_result("WA"), judge_result("WA")]
        )
        # A teacher fixes the data, then a reviewer action refreshes routes
        # before the autopilot looks: the parked fingerprint must stay the
        # one the run saw, or the fix is never noticed.
        type(self.problem).objects.filter(pk=self.problem.pk).update(time_limit=2)
        self.problem.refresh_from_db()
        routing.refresh_routes(self.problem)
        route = self.whole()
        self.assertEqual(route.state, Route.State.DEFERRED_VERIFICATION)
        self.assertIn("changed", self.picked())

    def test_outcome_of_an_older_run_is_dropped(self):
        first, _ = self.run_once(judge_results=[judge_result("judge_error")])
        # A newer run ends without an outcome of its own (cancelled).
        newer, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=newer.pk).update(
            status=BatchStatus.CANCELLED
        )
        routing.refresh_routes(self.problem)
        route = self.whole()
        self.assertNotEqual(route.state, Route.State.RETRY_INFRA)
        self.assertIsNone(route.details_json["run_outcome"])

    def test_reviewer_action_keeps_the_outcome(self):
        batch, _ = self.run_once(judge_results=[judge_result("judge_error")])
        tags = batch.proposals.get(field_group=FieldGroup.TAGS)
        review_proposal(tags, self.actor, DecisionAction.REJECT, note="")
        routing.refresh_routes(self.problem)
        route = self.whole()
        self.assertEqual(
            (route.state, route.reason_code), (Route.State.RETRY_INFRA, "judge_error")
        )

    def test_a_later_run_replaces_the_outcome(self):
        self.run_once(judge_results=[judge_result("judge_error")])
        self.run_once()
        route = self.whole()
        self.assertNotEqual(route.state, Route.State.RETRY_INFRA)
        self.assertEqual(route.reason_code, "")
        self.assertIsNone(route.details_json["run_outcome"])


class RefreshLockTest(autonomy.AutonomyBase):
    def test_readiness_is_computed_once_outside_the_lock(self):
        from judge.standardization import readiness

        with mock.patch.object(
            readiness, "source_readiness", wraps=readiness.source_readiness
        ) as report, mock.patch.object(
            routing, "quick_fingerprint", side_effect=["a", "a"]
        ):
            routing.refresh_routes(self.problem)
        report.assert_called_once()

    def test_data_changed_while_waiting_for_the_lock_is_read_again(self):
        from judge.standardization import readiness

        with mock.patch.object(
            readiness, "source_readiness", wraps=readiness.source_readiness
        ) as report, mock.patch.object(
            routing, "quick_fingerprint", side_effect=["a", "b"]
        ):
            routing.refresh_routes(self.problem)
        self.assertEqual(report.call_count, 2)

    def test_subtask_hash_is_warmed_before_the_lock(self):
        calls = []
        real_lock = routing.Problem.objects.select_for_update

        def lock(*args, **kwargs):
            calls.append("lock")
            return real_lock(*args, **kwargs)

        with mock.patch.object(
            verification,
            "subtask_test_hash",
            side_effect=lambda *a, **k: calls.append("hash") or "h",
        ), mock.patch.object(routing.Problem.objects, "select_for_update", lock):
            routing.refresh_routes(self.problem)
        self.assertEqual(calls[:2], ["hash", "lock"])


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class QueuedRunTest(autonomy.AutonomyBase):
    def left_queued(self, hours, problem=None):
        batch, created = guided.queue_run(problem or self.problem, self.actor)
        self.assertTrue(created)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            created_at=ago(hours=hours)
        )
        return batch

    def test_run_waiting_in_a_backlog_is_not_reaped(self):
        batch = self.left_queued(3)
        self.assertEqual(guided.reap_stale_runs(), [])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.QUEUED)

    def test_run_nobody_took_for_a_day_is_closed_as_queue_stale(self):
        batch = self.left_queued(25)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(batch.counters_json["reason"], "queue_stale")
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(route.state, Route.State.RETRY_INFRA)
        self.assertEqual(routing.issue_category("queue_stale"), "infrastructure")

    @override_settings(STANDARDIZATION_STALE_QUEUED_SECONDS=3600)
    def test_started_runs_keep_the_short_limit(self):
        running, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=running.pk).update(
            status=BatchStatus.RUNNING, created_at=ago(hours=3)
        )
        # The queued limit never shortens below the started-run limit.
        queued = self.left_queued(1.5, self.make_problem("queued_other"))
        self.assertEqual(guided.reap_stale_runs(), [running.pk])
        queued.refresh_from_db()
        self.assertEqual(queued.status, BatchStatus.QUEUED)
