"""Regressions from the ninth review of PR #206."""

from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from judge.models import ProblemType
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationProposal,
    VerificationLevel,
)
from judge.standardization import autopilot, guided, routing
from judge.standardization.apply import (
    apply_proposal,
    restore_proposal,
    review_proposal,
)
from judge.standardization.classify import classify_problem
from judge.standardization.enums import (
    BatchStatus,
    DecisionAction,
    FieldGroup,
    ProposalStatus,
)
from judge.tests import test_standardization_autonomy as autonomy


def ago(**delta):
    return timezone.now() - timedelta(**delta)


def wrong_answer():
    return mock.Mock(level=VerificationLevel.FAILED, details_json={"reason": "WA"})


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class OwnApplyTest(autonomy.AutonomyBase):
    """Applying the pipeline's own draft is not a data fix for a parked run."""

    def setUp(self):
        super().setUp()
        self.problem.types.set(ProblemType.objects.filter(name="math"))

    def parked_run(self):
        batch, _ = self.run_once(judge_results=[wrong_answer()] * 3)
        route = self.whole()
        self.assertEqual(route.state, Route.State.DEFERRED_VERIFICATION)
        return batch

    def whole(self):
        return Route.objects.get(problem=self.problem, field_group="")

    def picked(self):
        return {
            c.reason
            for c in autopilot.candidates(autopilot.config(), 5)
            if c.problem.pk == self.problem.pk
        }

    def content_draft(self, batch, description):
        proposal = guided.rule_proposal(
            self.problem,
            batch,
            classify_problem(self.problem),
            FieldGroup.CONTENT,
            "rules",
            {"description": description},
            {},
            {},
        )
        StandardizationProposal.objects.filter(pk=proposal.pk).update(
            status=ProposalStatus.APPROVED
        )
        return proposal

    def statement(self):
        return self.problem.description + "\n\nGhi chú: số nguyên không âm."

    def test_applying_its_own_draft_does_not_rerun(self):
        batch = self.parked_run()
        statement = self.statement()
        draft = self.content_draft(batch, statement)
        apply_proposal(draft, actor=self.actor)
        self.problem.refresh_from_db()
        self.assertEqual(self.problem.description, statement)
        routing.refresh_routes(self.problem, batch)
        self.assertNotIn("changed", self.picked())
        route = self.whole()
        self.assertEqual(route.state, Route.State.DEFERRED_VERIFICATION)
        self.assertEqual(route.reason_code, "WA")

    def test_apply_alone_moves_the_parked_fingerprint(self):
        # A policy sweep may apply without refreshing routes afterwards.
        batch = self.parked_run()
        apply_proposal(self.content_draft(batch, self.statement()), actor=self.actor)
        self.assertNotIn("changed", self.picked())

    def test_restoring_it_does_not_rerun_either(self):
        batch = self.parked_run()
        draft = self.content_draft(batch, self.statement())
        apply_proposal(draft, actor=self.actor)
        restore_proposal(StandardizationProposal.objects.get(pk=draft.pk), self.actor)
        routing.refresh_routes(self.problem)
        self.assertNotIn("changed", self.picked())

    def test_a_teacher_fix_before_the_apply_is_still_noticed(self):
        batch = self.parked_run()
        draft = self.content_draft(batch, self.statement())
        # The teacher raises the time limit, then the draft is applied.
        type(self.problem).objects.filter(pk=self.problem.pk).update(time_limit=2)
        self.problem.refresh_from_db()
        apply_proposal(draft, actor=self.actor)
        routing.refresh_routes(self.problem)
        self.assertIn("changed", self.picked())

    def test_a_teacher_fix_after_the_apply_is_still_noticed(self):
        batch = self.parked_run()
        apply_proposal(self.content_draft(batch, self.statement()), actor=self.actor)
        type(self.problem).objects.filter(pk=self.problem.pk).update(time_limit=2)
        self.problem.refresh_from_db()
        routing.refresh_routes(self.problem)
        self.assertIn("changed", self.picked())


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class OutcomeWindowTest(autonomy.AutonomyBase):
    def test_refresh_while_the_run_is_still_running_keeps_its_outcome(self):
        self.run_once()  # an older finished run
        batch, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.RUNNING
        )
        batch.refresh_from_db()
        guided.set_progress(batch, "needs_review", reason="judge_error")
        batch.refresh_from_db()
        routing.record_run_outcome(batch)
        # A reviewer action lands before the run leaves RUNNING.
        routing.refresh_routes(self.problem)
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(route.details_json["run_outcome"]["batch_id"], batch.pk)
        self.assertEqual(
            (route.state, route.reason_code), (Route.State.RETRY_INFRA, "judge_error")
        )

    def test_first_run_still_running_keeps_its_outcome(self):
        batch, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.RUNNING
        )
        batch.refresh_from_db()
        guided.set_progress(batch, "needs_review", reason="judge_error")
        batch.refresh_from_db()
        routing.record_run_outcome(batch)
        routing.refresh_routes(self.problem)
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(route.reason_code, "judge_error")


@override_settings(
    STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON,
    STANDARDIZATION_REWORK_AUTORUN=True,
)
class UsedNoteRouteTest(autonomy.AutonomyBase):
    def dead_rework_run(self, *, sent):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        batch, _ = guided.queue_run(self.problem, self.actor)
        counters = dict(batch.counters_json)
        if sent:
            counters["feedback_sent"] = True
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.RUNNING, created_at=ago(hours=3), counters_json=counters
        )
        Route.objects.filter(problem=self.problem, field_group="").delete()
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        return batch

    def test_used_note_leaves_a_visible_route_and_no_retry(self):
        batch = self.dead_rework_run(sent=True)
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(route.state, Route.State.DEFERRED_VERIFICATION)
        self.assertEqual(route.reason_code, "rework_note_used")
        self.assertEqual(route.details_json["run_reason"], "workflow_error")
        self.assertEqual(route.batch_id, batch.pk)
        reasons = {c.reason for c in autopilot.candidates(autopilot.config(), 5)}
        self.assertFalse(reasons & {"retry", "rework"})

    def test_unsent_note_goes_back_to_the_rework_step(self):
        self.dead_rework_run(sent=False)
        self.assertFalse(
            Route.objects.filter(problem=self.problem, field_group="").exists()
        )
        reasons = {c.reason for c in autopilot.candidates(autopilot.config(), 5)}
        self.assertIn("rework", reasons)
