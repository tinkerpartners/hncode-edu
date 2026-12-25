"""Regressions from the seventh review of PR #206."""

import tempfile
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import Problem
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationProposal,
)
from judge.standardization import (
    apply,
    autopilot,
    guided,
    hashing,
    prompts,
    readiness,
    routing,
    verification,
)
from judge.standardization.apply import review_proposal
from judge.standardization.classify import classify_problem
from judge.standardization.enums import (
    BatchStatus,
    DecisionAction,
    FieldGroup,
    ProposalStatus,
)
from judge.tasks import standardization as std_tasks
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


def ago(**delta):
    return timezone.now() - timedelta(**delta)


def active_runs():
    return autopilot._runs().filter(status__in=guided.ACTIVE).count()


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class BudgetStopTest(autonomy.AutonomyBase):
    def run_capped(self, **queue):
        batch, _ = guided.queue_run(self.problem, self.actor, **queue)
        provider = self.provider()
        with mock.patch.object(guided, "get_provider", return_value=provider):
            guided.run_queued(batch.pk)
        batch.refresh_from_db()
        return batch, provider

    def whole_route(self):
        route = Route.objects.get(problem=self.problem, field_group="")
        return route.state, route.reason_code

    def test_run_capped_by_its_budget_ends_and_frees_its_slot(self):
        batch, provider = self.run_capped(budget_cap=Decimal("0"))
        provider.complete.assert_not_called()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(batch.counters_json["reason"], "budget:batch")
        self.assertEqual(active_runs(), 0)
        # A cap a person must raise is parked for review, not retried.
        self.assertEqual(
            self.whole_route(), (Route.State.DEFERRED_VERIFICATION, "budget:batch")
        )
        self.assertEqual(routing.issue_category("budget:batch"), "infrastructure")
        self.assertNotEqual(
            autopilot.tick(dry_run=True).get("skipped"), "concurrency_limit"
        )

    def test_daily_cap_is_retried_after_the_cool_down(self):
        with override_settings(STANDARDIZATION_BUDGET_USD_PER_DAY=0):
            batch, _ = self.run_capped()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(self.whole_route(), (Route.State.RETRY_INFRA, "budget:day"))
        Route.objects.filter(problem=self.problem, field_group="").update(
            updated_at=ago(hours=2)
        )
        reasons = [c.reason for c in autopilot.candidates(autopilot.config(), 5)]
        self.assertIn("retry", reasons)

    def test_note_comes_back_when_the_cap_stops_the_run_first(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        batch, _ = self.run_capped(budget_cap=Decimal("0"))
        self.assertIn("Sai biên.", batch.counters_json["options"]["review_feedback"])
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))

    def test_paused_run_left_by_older_code_is_ended(self):
        batch, _ = guided.queue_run(self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.PAUSED,
            created_at=ago(hours=3),
            counters_json={
                **batch.counters_json,
                "paused_reason": "day budget exceeded: spent 1 of 1 USD",
            },
        )
        self.assertEqual(active_runs(), 1)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(active_runs(), 0)
        self.assertEqual(self.whole_route(), (Route.State.RETRY_INFRA, "budget:day"))


class FeedbackDuringRunTest(autonomy.AutonomyBase):
    def newer_draft(self, source, batch):
        skip = {
            "id",
            "created_at",
            "updated_at",
            "dedupe_key",
            "reviewed_by",
            "reviewed_at",
            "review_note",
            "status",
            "batch",
            "evidence_json",
        }
        data = {
            f.name: getattr(source, f.name)
            for f in source._meta.concrete_fields
            if f.name not in skip
        }
        return StandardizationProposal.objects.create(
            **data,
            batch=batch,
            dedupe_key=uuid.uuid4().hex,
            status=ProposalStatus.PENDING_REVIEW,
            evidence_json={"guided": True},
        )

    def test_draft_of_the_run_active_when_the_note_was_given_keeps_it(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        active, _ = guided.queue_run(self.problem, self.actor)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        # The active run, which never saw the note, writes its own draft.
        later = self.newer_draft(solution, active)
        self.assertGreater(later.created_at, solution.created_at)
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))
        StandardizationBatch.objects.filter(pk=active.pk).update(
            status=BatchStatus.FINISHED
        )
        nxt, created = guided.queue_run(self.problem, self.actor)
        self.assertTrue(created)
        self.assertIn("Sai biên.", nxt.counters_json["options"]["review_feedback"])

    def test_a_decided_newer_draft_still_supersedes_the_note(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        active, _ = guided.queue_run(self.problem, self.actor)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        later = self.newer_draft(solution, active)
        review_proposal(later, self.actor, DecisionAction.APPROVE)
        self.assertEqual(guided.review_feedback(self.problem), "")

    def test_draft_without_a_run_supersedes_the_note(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        self.newer_draft(solution, None)
        self.assertEqual(guided.review_feedback(self.problem), "")


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class ParkedRecheckTest(autonomy.AutonomyBase):
    def park(self):
        return Route.objects.create(
            problem=self.problem,
            field_group="",
            state=Route.State.DEFERRED_SOURCE,
            reason_code="statement_missing",
            fingerprint="old",
        )

    def test_recheck_stops_at_the_tick_deadline(self):
        self.park()
        cfg = autopilot.config()
        with mock.patch.object(readiness, "parked_data_changed") as fp:
            picked = autopilot.candidates(
                cfg, 5, record_cursor=True, deadline=time.monotonic() - 1
            )
        fp.assert_not_called()
        self.assertNotIn("changed", [c.reason for c in picked])
        self.assertIsNone(cache.get(autopilot.PARKED_CURSOR_KEY))
        with mock.patch.object(
            readiness, "parked_data_changed", return_value=True
        ) as quick, mock.patch.object(readiness, "fingerprint") as full:
            picked = autopilot.candidates(
                cfg, 5, record_cursor=True, deadline=time.monotonic() + 60
            )
        self.assertIn("changed", [c.reason for c in picked])
        # The autopilot asks the cheap check; it never hashes tests itself.
        quick.assert_called_once()
        full.assert_not_called()

    def test_tick_passes_its_deadline(self):
        with mock.patch.object(autopilot, "candidates", return_value=[]) as found:
            autopilot.tick(dry_run=True)
        self.assertIsNotNone(found.call_args.kwargs["deadline"])

    def test_unchanged_parked_problem_is_rechecked_without_reading_tests(self):
        with tempfile.TemporaryDirectory() as root:
            data = Path(root, "1.in")
            data.write_text("1 2")
            self.enterContext(
                mock.patch.object(
                    hashing.problem_data_storage, "path", return_value=root
                )
            )
            route = self.park()
            Route.objects.filter(pk=route.pk).update(
                fingerprint=readiness.fingerprint(self.problem)
            )
            route.refresh_from_db()
            with mock.patch.object(
                readiness, "fingerprint", wraps=readiness.fingerprint
            ) as full:
                self.assertFalse(readiness.parked_data_changed(route))
                self.assertFalse(readiness.parked_data_changed(route))
                self.assertEqual(full.call_count, 1)  # the second check read nothing
                data.write_text("1 3")
                self.assertTrue(readiness.parked_data_changed(route))
                self.assertEqual(full.call_count, 2)

    def test_revisions_only_hash_reads_no_file(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "1.in").write_text("1 2")
            with mock.patch.object(
                hashing.problem_data_storage, "path", return_value=root
            ), mock.patch.object(Path, "open") as opened:
                hashing.compute_judge_hash(
                    self.problem, self.language, read_files=False
                )
        opened.assert_not_called()

    def test_triage_classifies_a_set_aside_problem_once(self):
        Problem.objects.filter(pk=self.problem.pk).update(description="")
        self.problem.refresh_from_db()
        with mock.patch.object(
            readiness, "source_readiness", wraps=readiness.source_readiness
        ) as check:
            self.assertTrue(autopilot._triage(self.problem, dry_run=False))
        self.assertEqual(check.call_count, 1)
        self.assertEqual(
            Route.objects.get(problem=self.problem, field_group="").state,
            Route.State.DEFERRED_SOURCE,
        )


class FrozenSectionTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def setUp(self):
        super().setUp()
        self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )

    def give_up(self, solution):
        for _ in range(verification.SUBTASK_CHECK_MAX_ATTEMPTS):
            verification.record_subtask_check_error(solution, "judge down")
        solution.refresh_from_db()
        self.assertEqual(verification.subtask_checks_state(solution), "gave_up")

    def test_certified_text_survives_results_judged_after_certifying(self):
        solution = self.draft()
        self.give_up(solution)
        verification.record_editorial_review(solution, self.actor)
        solution.refresh_from_db()
        self.assertTrue(verification.editorial_review_passes(solution))
        # Nothing judged now could join the certified text: no retry, even
        # once the give-up delay has passed.
        evidence = dict(solution.evidence_json)
        evidence["subtask_checks_gave_up"] = ago(days=2).isoformat()
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            evidence_json=evidence
        )
        solution.refresh_from_db()
        self.assertFalse(verification.subtask_checks_needed(solution))
        self.judge(solution, [partial(35), partial(70)])  # one already queued
        self.assertIn("subtask_checks", solution.evidence_json)
        self.assertTrue(verification.editorial_review_passes(solution))
        self.assertNotIn("/*brute*/", verification.published_text(solution))

    def test_apply_publishes_the_text_that_was_approved(self):
        solution = self.draft()
        self.give_up(solution)
        review_proposal(solution, self.actor, DecisionAction.APPROVE)
        self.judge(solution, [partial(35), partial(70)])
        apply.apply_proposal(solution, self.actor, policy_version="manual")
        self.problem.refresh_from_db()
        self.assertNotIn("/*brute*/", self.problem.solution.content)

    def test_approval_waits_while_subtask_programs_are_judged(self):
        solution = self.draft()
        with self.assertRaises(apply.StandardizationError):
            review_proposal(solution, self.actor, DecisionAction.APPROVE)
        solution.refresh_from_db()
        self.assertEqual(solution.status, ProposalStatus.PENDING_REVIEW)

    def test_later_results_can_only_drop_reviewed_programs(self):
        solution = self.draft()
        self.judge(solution, [partial(35), partial(30)])  # only the brute force
        review_proposal(solution, self.actor, DecisionAction.APPROVE)
        solution.refresh_from_db()
        self.assertEqual(solution.evidence_json["subtask_reviewed"], ["0"])
        evidence = solution.evidence_json
        evidence["subtask_checks"] = {
            key: {**check, "ok": True}
            for key, check in evidence["subtask_checks"].items()
        }
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            evidence_json=evidence
        )
        solution.refresh_from_db()
        text = verification.published_text(solution)
        self.assertIn("/*brute*/", text)
        self.assertNotIn("/*sort*/", text)
        # Certifying afterwards cannot widen what was approved either.
        verification.record_editorial_review(solution, self.actor)
        solution.refresh_from_db()
        self.assertEqual(solution.evidence_json["subtask_reviewed"], ["0"])
        self.assertTrue(verification.editorial_review_passes(solution))


class HumanOpenDraftTest(autonomy.AutonomyBase):
    make_human = autonomy.ExistingWorkTest.make_human

    def test_open_ai_draft_over_teacher_work_stays_visible(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        self.assertIn(solution.status, routing.OPEN_DRAFT_STATUSES)
        self.make_human()
        whole = routing.refresh_routes(self.problem)
        route = Route.objects.get(problem=self.problem, field_group="solution")
        self.assertEqual(route.reason_code, "human_work_open_draft")
        self.assertIn("solution", whole.details_json["review_groups"])
        self.assertNotIn("solution", whole.details_json["human_groups"])
        review_proposal(solution, self.actor, DecisionAction.REJECT)
        whole = routing.refresh_routes(self.problem)
        route.refresh_from_db()
        self.assertEqual(route.reason_code, "human_standardized")
        self.assertIn("solution", whole.details_json["human_groups"])


class SubtaskChunkTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_one_program_per_task_then_a_follow_up_task(self):
        solution = self.draft()
        self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )
        with mock.patch.object(
            verification, "check_candidate", side_effect=[partial(35)]
        ) as judge, mock.patch.object(
            std_tasks.check_subtask_programs_task, "apply_async"
        ) as again:
            result = std_tasks.check_subtask_programs_task(solution.pk)
        self.assertEqual(judge.call_count, 1)
        self.assertTrue(result["continues"])
        self.assertTrue(result["requeued"])
        again.assert_called_once()
        solution.refresh_from_db()
        self.assertNotIn("subtask_checks", solution.evidence_json)
        self.assertEqual(set(solution.evidence_json["subtask_checks_partial"]), {"0"})
        with mock.patch.object(
            verification, "check_candidate", side_effect=[partial(70)]
        ) as judge:
            result = std_tasks.check_subtask_programs_task(solution.pk)
        self.assertEqual(judge.call_count, 1)
        self.assertEqual(result["kept"], 2)


class ReworkMessageTest(autonomy.AutonomyBase):
    def post_rework(self, proposal, note):
        self.client.force_login(self.user)
        url = reverse("internal_standardization_action", args=[proposal.pk, "rework"])
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=True):
            response = self.client.post(url, {"note": note})
        return " ".join(str(m) for m in get_messages(response.wsgi_request))

    def test_statement_note_is_not_reported_as_kept_for_the_model(self):
        batch, _ = guided.queue_run(self.problem, self.actor)
        content = guided.rule_proposal(
            self.problem,
            batch,
            classify_problem(self.problem),
            FieldGroup.CONTENT,
            "rules",
            {"description": "x"},
            {},
            {},
        )
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.FINISHED
        )
        text = self.post_rework(content, "Sửa đề.")
        self.assertIn("không được gửi cho mô hình", text)
        self.assertNotIn("giữ lại", text)

    def test_empty_note_is_not_reported_as_kept(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        text = self.post_rework(solution, "")
        self.assertIn("Không có ghi chú", text)
        self.assertNotIn("giữ lại", text)


class RatingPromptTest(autonomy.AutonomyBase):
    def test_editorial_prompt_keeps_the_number_out_of_the_text(self):
        self.assertIn("Do not write the numeric rating", prompts.GUIDED_EDITORIAL_STYLE)
        self.assertNotIn("from rating, rating_low/high", prompts.GUIDED_EDITORIAL_STYLE)
