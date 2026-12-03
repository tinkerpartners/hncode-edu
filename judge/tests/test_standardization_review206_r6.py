"""Regressions from the sixth review of PR #206."""

import json
from datetime import timedelta
from hashlib import sha256
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationPolicy,
    StandardizationProposal,
)
from judge.standardization import (
    autopilot,
    guided,
    lessons,
    prompts,
    routing,
    steps,
    verification,
)
from judge.standardization.apply import review_proposal
from judge.standardization.enums import (
    BatchStatus,
    DecisionAction,
    FieldGroup,
    ProposalStatus,
    VerificationLevel,
)
from judge.standardization.hashing import compute_judge_hash
from judge.tasks import standardization as std_tasks
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial
from judge.tests import test_standardization_reconciliation as reconciliation
from llm_service.providers.base import LLMResponse, LLMUsage

partial = editorial.partial


def hashes(*values):
    """compute_judge_hash returning ``values`` in turn, then the last one."""
    values = list(values)

    def next_value(*args, **kwargs):
        return values.pop(0) if len(values) > 1 else values[0]

    return mock.patch.object(verification, "compute_judge_hash", side_effect=next_value)


class TestVersionAtStoreTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_results_judged_on_replaced_tests_are_dropped(self):
        solution = self.draft()
        cache.clear()
        with hashes("old-tests", "new-tests"):
            self.judge(solution, [partial(35), partial(70)])
            self.assertNotIn("subtask_checks", solution.evidence_json)
            self.assertEqual(verification.subtask_checks_state(solution), "missing")
            self.assertTrue(verification.subtask_checks_needed(solution))
            self.assertNotIn("/*brute*/", verification.published_text(solution))

    def test_results_are_labelled_with_the_tests_they_were_judged_on(self):
        solution = self.draft()
        # A stale cached version must not label fresh results.
        cache.set(f"standardization:subtask-test-hash:{solution.problem_id}", "stale")
        with hashes("judged"):
            self.judge(solution, [partial(35), partial(70)])
        self.assertEqual(solution.evidence_json["subtask_checks_test_hash"], "judged")
        with hashes("judged"):
            self.assertEqual(verification.subtask_checks_state(solution), "current")


def guide(number, percent, includes=None, code="int main(){}", full=False):
    item = {
        "title": f"Subtask {number}",
        "limits": "",
        "percent": percent,
        "idea": "",
        "complexity": "",
        "cpp_code": "" if full else code,
        "is_full": full,
    }
    if includes is not None:
        item["includes"] = includes
    return item


class RequiredShareTest(SimpleTestCase):
    def test_independent_subtask_needs_only_its_own_share(self):
        guides = [guide(1, 30, []), guide(2, 40, []), guide(3, 30, [1, 2], full=True)]
        self.assertAlmostEqual(verification._required_share(guides, 1), 0.40)

    def test_nested_subtasks_add_the_included_shares(self):
        guides = [guide(1, 30, []), guide(2, 40, [1]), guide(3, 30, [1, 2], full=True)]
        self.assertAlmostEqual(verification._required_share(guides, 1), 0.70)

    def test_inclusion_is_transitive(self):
        guides = [guide(1, 10, []), guide(2, 20, [1]), guide(3, 30, [2])]
        self.assertEqual(verification._covered_subtasks(guides, 2), {0, 1, 2})
        self.assertAlmostEqual(verification._required_share(guides, 2), 0.60)

    def test_drafts_without_includes_assume_nested(self):
        guides = [guide(1, 30), guide(2, 40), guide(3, 30, full=True)]
        self.assertAlmostEqual(verification._required_share(guides, 1), 0.70)

    def test_bad_numbers_are_ignored_and_missing_shares_unknown(self):
        guides = [guide(1, 30, [0, 9, "1", True]), guide(2, None, [])]
        self.assertAlmostEqual(verification._required_share(guides, 0), 0.30)
        self.assertIsNone(verification._required_share(guides, 1))
        self.assertIsNone(verification._required_share([guide(1, True, [])], 0))

    def test_schema_and_prompt_ask_for_includes(self):
        self.assertIn("includes", steps.SUBTASK_GUIDE["required"])
        self.assertIn("`includes`", prompts.GUIDED_SOLUTION_SYSTEM)


INDEPENDENT = [
    {**editorial.GUIDES[0], "limits": "$n \\le 10$", "includes": []},
    {**editorial.GUIDES[1], "limits": "mọi $a_i$ bằng nhau", "includes": []},
    editorial.GUIDES[2],
]


class IndependentSubtasksTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def guided_response(self, request):
        response = super().guided_response(request)
        payload = json.loads(response.text)
        payload["subtask_guides"] = INDEPENDENT
        response.text = json.dumps(payload)
        return response

    def test_program_for_an_independent_subtask_is_kept(self):
        solution = self.draft()
        # Program 2 earns 35%: enough for its own 30%, not for 30% + 30%.
        self.judge(solution, [partial(30), partial(35)])
        checks = solution.evidence_json["subtask_checks"]
        self.assertTrue(checks["1"]["ok"])
        self.assertEqual(checks["1"]["rule"], "share")
        self.assertAlmostEqual(checks["1"]["need"], 0.30)


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class DispatchFailureTest(autonomy.AutonomyBase):
    def test_failed_dispatch_is_retried_after_the_cool_down(self):
        batch, _ = guided.queue_run(self.problem, self.actor)
        # In production the send runs after the run row is committed.
        with self.captureOnCommitCallbacks() as callbacks:
            guided.dispatch_run(batch)
        with mock.patch(
            "judge.tasks.standardization.run_guided.delay",
            side_effect=RuntimeError("broker down"),
        ), self.assertRaises(RuntimeError):
            callbacks[0]()
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(batch.counters_json["reason"], "dispatch_failed")
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(
            (route.state, route.reason_code),
            (Route.State.RETRY_INFRA, "dispatch_failed"),
        )
        # Before the cool-down nothing; after it the problem is a retry, not
        # lost between the "new" and "retry" steps.
        self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])
        Route.objects.filter(pk=route.pk).update(
            updated_at=timezone.now() - timedelta(hours=2)
        )
        picked = autopilot.candidates(autopilot.config(), 5)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "retry")]
        )

    def test_dispatch_failure_label_is_infrastructure(self):
        self.assertEqual(routing.issue_category("dispatch_failed"), "infrastructure")
        from judge.views.standardization import REASONS

        self.assertIn("dispatch_failed", REASONS)


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class ReworkSwitchTest(autonomy.AutonomyBase):
    def note(self):
        batch, _ = self.run_once()
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")

    def test_autopilot_leaves_notes_alone_when_rework_runs_are_off(self):
        self.note()
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=False):
            picked = autopilot.candidates(autopilot.config(), 5)
        self.assertNotIn("rework", [c.reason for c in picked])
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))  # kept

    def test_autopilot_takes_notes_when_rework_runs_are_on(self):
        self.note()
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=True):
            picked = autopilot.candidates(autopilot.config(), 5)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "rework")]
        )


class PromptVersionTest(autonomy.AutonomyBase):
    def test_only_guided_solution_drafts_carry_the_new_version(self):
        batch, _ = self.run_once()
        versions = dict(batch.proposals.values_list("field_group", "prompt_version"))
        self.assertEqual(versions[FieldGroup.SOLUTION], "std_prompts_v7")
        self.assertEqual(versions[FieldGroup.TAGS], prompts.PROMPT_VERSION)
        self.assertEqual(versions[FieldGroup.POINTS], prompts.PROMPT_VERSION)
        self.assertEqual(prompts.PROMPT_VERSION, "std_prompts_v5")  # as on main

    def test_call_key_changes_when_any_group_prompt_changes(self):
        guided_groups = steps.STEP_GROUPS[steps.GUIDED_LUNA]
        self.assertEqual(
            prompts.request_version(guided_groups, guided=True),
            "std_prompts_v5+std_prompts_v7",
        )
        self.assertEqual(
            prompts.request_version(steps.STEP_GROUPS[steps.STEP_SOLUTION]),
            "std_prompts_v5",
        )

    def policy(self, **fields):
        return StandardizationPolicy.objects.create(
            **{
                "version": f"p{StandardizationPolicy.objects.count()}",
                "name": "Pilot",
                "is_enabled": True,
                "groups_json": ["solution", "tags"],
                "prompt_versions_json": [prompts.PROMPT_VERSION, guided.VERSION],
                **fields,
            }
        )

    def test_policy_missing_the_new_solution_version_is_reported(self):
        from judge.standardization.policy import prompt_version_gaps

        self.policy()
        self.policy(is_enabled=False)
        self.policy(steps_json=[steps.STEP_SOLUTION])  # legacy step: v5 is right
        gaps = prompt_version_gaps()
        self.assertEqual(
            [(g["group"], g["versions"]) for g in gaps],
            [("solution", ["std_prompts_v7"])],
        )
        StandardizationPolicy.objects.filter(is_enabled=True).update(
            prompt_versions_json=[
                prompts.PROMPT_VERSION,
                "std_prompts_v7",
                guided.VERSION,
            ]
        )
        self.assertEqual(prompt_version_gaps(), [])

    def test_gap_is_shown_on_the_dashboard_and_in_status(self):
        self.policy()
        self.client.force_login(self.user)
        page = self.client.get(reverse("internal_standardization_queue"))
        self.assertContains(page, "Policy chưa nhận phiên bản prompt hiện hành")
        self.assertContains(page, "std_prompts_v7")
        out = StringIO()
        call_command("standardize_autopilot", "status", stdout=out)
        gaps = json.loads(out.getvalue())["policy_prompt_version_gaps"]
        self.assertEqual(gaps[0]["versions"], ["std_prompts_v7"])


class BrokerAfterPassTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_enqueue_never_raises_and_frees_the_marker(self):
        with mock.patch.object(
            std_tasks.check_subtask_programs_task,
            "apply_async",
            side_effect=RuntimeError("broker down"),
        ):
            self.assertFalse(std_tasks.enqueue_subtask_check(4242))
        self.assertIsNone(cache.get(std_tasks.SUBTASK_QUEUED_KEY.format(4242)))

    def test_passed_verification_survives_a_broker_error(self):
        solution = self.draft()
        language = verification._language_for(solution)
        with mock.patch.object(
            std_tasks.check_subtask_programs_task,
            "apply_async",
            side_effect=RuntimeError("broker down"),
        ), self.captureOnCommitCallbacks(execute=True):
            row = verification.record_candidate(
                solution,
                VerificationLevel.CURRENT_TESTS_PASSED,
                {
                    "reason": "full_score",
                    "source_hash": sha256(
                        solution.payload_json["cpp_code"].encode()
                    ).hexdigest(),
                },
                {"test_config_hash": compute_judge_hash(solution.problem, language)},
            )
        self.assertEqual(row.level, VerificationLevel.CURRENT_TESTS_PASSED)


class AlreadyStrictContentTest(autonomy.AutonomyBase):
    def content_draft(self, status):
        drafted = StandardizationProposal.objects.filter(problem=self.problem).first()
        if drafted is None:
            self.run_once()
            drafted = StandardizationProposal.objects.filter(
                problem=self.problem
            ).first()
        return StandardizationProposal.objects.create(
            problem=self.problem,
            batch=drafted.batch,
            snapshot=drafted.snapshot,
            field_group=FieldGroup.CONTENT,
            step="content",
            dedupe_key=f"content-{status}",
            status=status,
        )

    def content_route(self):
        strict = mock.Mock(label="STRICT_OK")
        with mock.patch.object(routing.format_v1, "validate", return_value=strict):
            routing.refresh_routes(self.problem)
        return Route.objects.get(problem=self.problem, field_group="content")

    def test_closed_draft_does_not_block_a_strict_statement(self):
        for status in (
            ProposalStatus.REJECTED,
            ProposalStatus.REWORK,
            ProposalStatus.STALE,
            ProposalStatus.ERROR,
        ):
            with self.subTest(status=status):
                StandardizationProposal.objects.filter(
                    field_group=FieldGroup.CONTENT
                ).delete()
                self.content_draft(status)
                route = self.content_route()
                self.assertEqual(
                    (route.state, route.reason_code),
                    (Route.State.AUTO_DONE, "already_standard"),
                )

    def test_open_or_unclear_draft_still_blocks(self):
        for status in (
            ProposalStatus.PENDING_REVIEW,
            ProposalStatus.APPROVED,
            ProposalStatus.NEEDS_CLARIFICATION,
        ):
            with self.subTest(status=status):
                StandardizationProposal.objects.filter(
                    field_group=FieldGroup.CONTENT
                ).delete()
                self.content_draft(status)
                self.assertNotEqual(
                    self.content_route().reason_code, "already_standard"
                )


class ConfigReasonTest(autonomy.AutonomyBase):
    def config_draft(self):
        batch, _ = self.run_once()
        return StandardizationProposal.objects.create(
            problem=self.problem,
            batch=batch,
            snapshot=batch.proposals.first().snapshot,
            field_group=FieldGroup.CONFIG,
            step=guided.VERSION,
            dedupe_key="config-draft",
            status=ProposalStatus.PENDING_REVIEW,
            diff_json={"time_limit": [1, 2]},
        )

    def reason(self, proposal, plan=None, error=None):
        from judge.standardization import config_profile

        with mock.patch.object(
            config_profile,
            "resolve_context",
            side_effect=error,
            return_value=mock.Mock(),
        ), mock.patch.object(config_profile, "plan_config", return_value=plan):
            return routing._field_reason(proposal)

    def plan(self, diff, noop=False):
        return mock.Mock(is_noop=mock.Mock(return_value=noop), to_json=lambda: diff)

    def test_current_config_draft_waits_for_a_policy(self):
        draft = self.config_draft()
        self.assertEqual(
            self.reason(draft, self.plan({"time_limit": [1, 2]})),
            "policy_not_evaluated",
        )

    def test_outdated_or_unresolvable_config_draft_is_unresolved(self):
        from judge.standardization.config_profile import ProfileResolutionError

        draft = self.config_draft()
        self.assertEqual(
            self.reason(draft, self.plan({"time_limit": [1, 3]})), "config_unresolved"
        )
        self.assertEqual(
            self.reason(draft, self.plan({}, noop=True)), "config_unresolved"
        )
        self.assertEqual(
            self.reason(draft, error=ProfileResolutionError("no judge")),
            "config_unresolved",
        )


class FunnelByStepTest(autonomy.AutonomyBase):
    def test_first_model_draft_after_a_failed_reference_is_a_first_pass(self):
        since = timezone.now() - timedelta(minutes=1)
        batch, _ = guided.queue_run(self.problem, self.actor)
        snapshot = steps.ensure_snapshot(self.problem, "x" * 64, batch)
        for index, step in enumerate((steps.GUIDED_REFERENCE, steps.GUIDED_LUNA)):
            StandardizationProposal.objects.create(
                problem=self.problem,
                batch=batch,
                snapshot=snapshot,
                field_group=FieldGroup.SOLUTION,
                step=step,
                dedupe_key=f"funnel-{index}",
                status=ProposalStatus.PENDING_REVIEW,
            )
        with mock.patch.object(
            lessons, "_passed", side_effect=lambda p: p.step == steps.GUIDED_LUNA
        ), mock.patch.object(lessons, "_failure", return_value=""):
            funnel, _, _ = lessons.solution_funnel(since)
        self.assertEqual(funnel["first_pass"], 1)
        self.assertEqual(funnel["rescued_by_repair"], 0)


class ResumedRepairFeedbackTest(TestCase):
    fixtures = ["language_small"]
    response = reconciliation.LateVerificationTest.response
    setUp = reconciliation.LateVerificationTest.setUp
    record = reconciliation.LateVerificationTest.record

    @classmethod
    def setUpTestData(cls):
        reconciliation.guided_tests.GuidedStandardizationTest.setUpTestData.__func__(
            cls
        )

    def test_resumed_repair_still_carries_the_reviewer_note(self):
        self.record("timeout", submission_id=123)
        row = self.record("WA", submission_id=123)
        self.assertTrue(guided.resume_after_verification(row))
        self.batch.refresh_from_db()
        options = self.batch.counters_json["options"]
        options["review_feedback"] = "Sai biên."
        self.batch.save(update_fields=["counters_json"])
        provider = mock.Mock()
        provider.name = "openrouter"
        provider.complete.side_effect = self.response
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        with mock.patch.object(
            guided, "get_provider", return_value=provider
        ), mock.patch.object(guided, "judge_attempt", return_value=passed):
            guided.run_queued(self.batch.pk)
        prompt = provider.complete.call_args.args[0].user
        self.assertIn("REVIEWER FEEDBACK", prompt)
        self.assertIn("Sai biên.", prompt)


class SchemaRepairFeedbackTest(autonomy.AutonomyBase):
    def test_schema_repair_still_carries_the_reviewer_note(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        calls = []

        def respond(request):
            calls.append(request)
            if len(calls) == 1:
                return LLMResponse(
                    text="{}",
                    provider="openrouter",
                    model=request.model,
                    usage=LLMUsage(input_tokens=10, output_tokens=1),
                )
            return self.response(request)

        provider = self.provider()
        provider.complete.side_effect = respond
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        batch, _ = guided.queue_run(self.problem, self.actor)
        with mock.patch.object(
            guided, "get_provider", return_value=provider
        ), mock.patch.object(guided, "judge_attempt", return_value=passed):
            guided.run_queued(batch.pk)
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            batch.proposals.filter(field_group=FieldGroup.SOLUTION)
            .order_by("-pk")
            .first()
            .step,
            steps.GUIDED_REPAIR,
        )
        self.assertIn("Sai biên.", calls[1].user)


def ago(**delta):
    return timezone.now() - timedelta(**delta)


@override_settings(STANDARDIZATION_AUTOPILOT=autonomy.AUTOPILOT_ON)
class StaleRunTest(autonomy.AutonomyBase):
    def run_left(self, status, hours, problem=None, **counters):
        batch, _ = guided.queue_run(problem or self.problem, self.actor)
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=status,
            created_at=ago(hours=hours),
            counters_json={**batch.counters_json, **counters},
        )
        return batch

    def active(self):
        return autopilot._runs().filter(status__in=guided.ACTIVE).count()

    def test_dead_run_is_closed_and_frees_its_slot(self):
        batch = self.run_left(BatchStatus.RUNNING, 3)
        self.assertEqual(self.active(), 1)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FAILED)
        self.assertEqual(self.active(), 0)
        route = Route.objects.get(problem=self.problem, field_group="")
        self.assertEqual(
            (route.state, route.reason_code),
            (Route.State.RETRY_INFRA, "workflow_error"),
        )
        guided.run_queued(batch.pk)  # a late worker leaves it closed
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.FAILED)

    def test_recent_or_restarted_runs_are_kept(self):
        runs = [
            self.run_left(BatchStatus.RUNNING, 1),
            # An old run reopened by a late verdict a minute ago.
            self.run_left(
                BatchStatus.QUEUED,
                30,
                self.make_problem("stale_reopened"),
                active_since=timezone.now().isoformat(),
            ),
            # Waits for a person.
            self.run_left(BatchStatus.PAUSED, 30, self.make_problem("stale_paused")),
        ]
        self.assertEqual(len({run.pk for run in runs}), 3)
        self.assertEqual(guided.reap_stale_runs(), [])

    def test_dead_cancel_request_is_cancelled(self):
        batch = self.run_left(BatchStatus.CANCEL_REQUESTED, 3)
        self.assertEqual(guided.reap_stale_runs(), [batch.pk])
        batch.refresh_from_db()
        self.assertEqual(batch.status, BatchStatus.CANCELLED)

    def test_run_start_is_stamped(self):
        batch, _ = self.run_once()
        batch.refresh_from_db()
        self.assertIn("active_since", batch.counters_json)

    def test_housekeeping_closes_dead_runs(self):
        batch = self.run_left(BatchStatus.QUEUED, 3)
        result = std_tasks.standardization_housekeeping()
        self.assertEqual(result["stale_runs_closed"], [batch.pk])


class ResumeBrokerTest(TestCase):
    fixtures = ["language_small"]
    response = reconciliation.LateVerificationTest.response
    setUp = reconciliation.LateVerificationTest.setUp
    record = reconciliation.LateVerificationTest.record

    @classmethod
    def setUpTestData(cls):
        reconciliation.guided_tests.GuidedStandardizationTest.setUpTestData.__func__(
            cls
        )

    def test_resumed_run_the_broker_refuses_is_closed_not_left_queued(self):
        self.record("timeout", submission_id=123)
        row = self.record("WA", submission_id=123)
        with self.captureOnCommitCallbacks() as callbacks:
            self.assertTrue(guided.resume_after_verification(row))
        with mock.patch(
            "judge.tasks.standardization.run_guided.delay",
            side_effect=RuntimeError("broker down"),
        ), self.assertRaises(RuntimeError):
            callbacks[-1]()
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, BatchStatus.FAILED)
        self.assertEqual(self.batch.counters_json["reason"], "dispatch_failed")


class ReworkDispatchTest(autonomy.AutonomyBase):
    def failed_rework_run(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        batch, _ = guided.queue_run(self.problem, self.actor)  # note only
        Route.objects.filter(problem=self.problem, field_group="").delete()
        guided.failed_dispatch(batch.pk)
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))  # back

    @override_settings(STANDARDIZATION_REWORK_AUTORUN=True)
    def test_rework_only_run_comes_back_as_rework_not_as_a_full_retry(self):
        self.failed_rework_run()
        self.assertFalse(
            Route.objects.filter(
                problem=self.problem, state=Route.State.RETRY_INFRA
            ).exists()
        )

    def test_without_rework_runs_it_is_retried(self):
        self.failed_rework_run()
        self.assertTrue(
            Route.objects.filter(
                problem=self.problem, field_group="", state=Route.State.RETRY_INFRA
            ).exists()
        )


class SelfReviewTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_config_check_does_not_depend_on_judges_being_online(self):
        from judge.standardization import config_profile

        proposal = mock.Mock(problem=self.problem, diff_json={"a": 1})
        plan = mock.Mock(
            is_noop=mock.Mock(return_value=False), to_json=lambda: {"a": 1}
        )
        with mock.patch.object(
            config_profile, "resolve_context", return_value=mock.Mock()
        ) as resolve, mock.patch.object(
            config_profile, "plan_config", return_value=plan
        ):
            self.assertTrue(routing._config_draft_current(proposal))
        resolve.assert_called_once_with(require_judge=False)

    def test_guided_only_policy_is_not_told_to_add_legacy_versions(self):
        from judge.standardization.policy import prompt_version_gaps

        StandardizationPolicy.objects.create(
            version="guided-only",
            name="Guided",
            is_enabled=True,
            groups_json=["solution", "tags", "content", "config"],
            prompt_versions_json=["std_prompts_v7", guided.VERSION],
        )
        gaps = {g["group"]: g["versions"] for g in prompt_version_gaps()}
        # Guided tags and content drafts carry v5; solution v7 is listed;
        # config is rules-only and never needs a prompt version.
        self.assertEqual(
            gaps, {"content": ["std_prompts_v5"], "tags": ["std_prompts_v5"]}
        )

    def test_boolean_is_not_a_subtask_number(self):
        guides = [guide(1, 30, []), guide(2, 40, [True])]
        self.assertEqual(verification._covered_subtasks(guides, 1), {1})

    def test_housekeeping_stops_at_a_broker_error_without_skipping(self):
        solution = self.draft()
        cache.delete(std_tasks.HOUSEKEEPING_CURSOR_KEY)
        with mock.patch.object(
            std_tasks, "enqueue_subtask_check", return_value=None
        ), mock.patch.object(
            verification, "current_full_verification", return_value=True
        ):
            result = std_tasks.standardization_housekeeping()
        self.assertEqual(result["subtask_checks_queued"], [])
        self.assertIsNone(cache.get(std_tasks.HOUSEKEEPING_CURSOR_KEY))
        with mock.patch.object(
            std_tasks, "enqueue_subtask_check", return_value=True
        ), mock.patch.object(
            verification, "current_full_verification", return_value=True
        ):
            result = std_tasks.standardization_housekeeping()
        self.assertEqual(result["subtask_checks_queued"], [solution.pk])
        self.assertEqual(cache.get(std_tasks.HOUSEKEEPING_CURSOR_KEY), solution.pk)
