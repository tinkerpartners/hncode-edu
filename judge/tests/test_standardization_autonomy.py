"""Autopilot pacing, reviewer-feedback reruns, lessons and honest routing labels."""

import json
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from judge.models import Language, Problem, ProblemGroup, ProblemType, Profile
from judge.models.standardization import (
    StandardizationBatch,
    StandardizationDisposition as Route,
    StandardizationProposal,
    StandardizationVerification,
)
from judge.standardization import autopilot, guided, lessons, routing
from judge.standardization.apply import review_proposal
from judge.standardization.budget import BudgetExceeded
from judge.standardization.classify import classify_problem
from judge.standardization.enums import (
    BatchStatus,
    DecisionAction,
    FieldGroup,
    ProposalStatus,
    VerificationLevel,
)
from judge.standardization.steps import GUIDED_LUNA, GUIDED_REPAIR, GUIDED_SOL
from judge.tests import test_standardization_guided as guided_tests

AUTOPILOT_ON = {"enabled": True, "actor": "autonomy-admin", "per_tick": 5}


class AutonomyBase(TestCase):
    fixtures = ["language_small"]
    response = guided_tests.GuidedStandardizationTest.response

    def setUp(self):
        cache.clear()
        self.enterContext(
            mock.patch(
                "judge.standardization.readiness.test_data_issues", return_value=[]
            )
        )

    @classmethod
    def setUpTestData(cls):
        cls.language = Language.objects.get(key="CPP17")
        cls.user = get_user_model().objects.create_superuser(
            "autonomy-admin", "autonomy@example.com", "pw"
        )
        cls.actor = Profile.objects.create(user=cls.user, language=cls.language)
        cls.group = ProblemGroup.objects.create(name="autonomy", full_name="Autonomy")
        cls.problem = cls.make_problem("autonomy_one")
        ProblemType.objects.create(name="math", full_name="Math")

    @classmethod
    def make_problem(cls, code):
        return Problem.objects.create(
            code=code,
            name=f"Autonomy {code}",
            description="Tính tổng hai số nguyên.\n\n### Input\n- Hai số nguyên.\n\n"
            "### Output\n- Tổng hai số.\n\n### Example\n- Không có.",
            group=cls.group,
            time_limit=1,
            memory_limit=262144,
            points=1,
        )

    def provider(self):
        provider = mock.Mock(name="openrouter")
        provider.name = "openrouter"
        provider.complete.side_effect = self.response
        return provider

    def run_once(self, problem=None, judge_results=None):
        problem = problem or self.problem
        provider = self.provider()
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        batch, _ = guided.queue_run(problem, self.actor)
        with mock.patch.object(guided, "get_provider", return_value=provider):
            with mock.patch.object(
                guided, "judge_attempt", side_effect=judge_results or [passed]
            ):
                guided.run_queued(batch.pk)
        return batch, provider


class ReviewFeedbackTest(AutonomyBase):
    def test_rework_note_reaches_the_next_run_and_is_then_answered(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(
            solution,
            self.actor,
            DecisionAction.REWORK,
            note="Thiếu phần chứng minh tính đúng.",
        )
        self.assertIn("Thiếu phần chứng minh", guided.review_feedback(self.problem))
        second, provider = self.run_once()
        self.assertNotEqual(first.pk, second.pk)
        prompt = provider.complete.call_args.args[0].user
        self.assertIn("REVIEWER FEEDBACK", prompt)
        self.assertIn("Thiếu phần chứng minh tính đúng.", prompt)
        redrafted = second.proposals.get(field_group=FieldGroup.SOLUTION)
        self.assertEqual(redrafted.status, ProposalStatus.PENDING_REVIEW)
        # A newer draft answers the note; it is not sent again.
        self.assertEqual(guided.review_feedback(self.problem), "")

    def test_rework_without_note_or_on_statement_adds_nothing(self):
        first, _ = self.run_once()
        tags = first.proposals.get(field_group=FieldGroup.TAGS)
        review_proposal(tags, self.actor, DecisionAction.REWORK, note="")
        self.assertEqual(guided.review_feedback(self.problem), "")
        self.assertEqual(guided.with_review_feedback("x", ""), "x")

    def test_rework_autorun_is_opt_in_and_dispatches_once(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        self.assertEqual(
            guided.requeue_after_rework(solution, self.actor), (None, False)
        )
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=True):
            with mock.patch("judge.tasks.standardization.run_guided.delay") as delay:
                with self.captureOnCommitCallbacks(execute=True):
                    batch, created = guided.requeue_after_rework(solution, self.actor)
                with self.captureOnCommitCallbacks(execute=True):
                    again, again_created = guided.requeue_after_rework(
                        solution, self.actor
                    )
        self.assertTrue(created)
        delay.assert_called_once_with(batch.pk)
        self.assertEqual((again.pk, again_created), (batch.pk, False))
        options = batch.counters_json["options"]
        self.assertIn("Sai biên.", options["review_feedback"])
        self.assertFalse(options["content"])
        self.assertFalse(options["config"])
        # Queuing consumed the note: no second paid run for it.
        self.assertEqual(guided.review_feedback(self.problem), "")

    def test_note_given_while_a_run_is_active_waits_for_the_next_run(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        active, _ = guided.queue_run(self.problem, self.actor)
        self.client.force_login(self.user)
        url = reverse("internal_standardization_action", args=[solution.pk, "rework"])
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=True):
            response = self.client.post(url, {"note": "Sai biên."})
        from django.contrib.messages import get_messages

        self.assertIn(
            "góp ý được giữ lại cho lượt kế tiếp",
            " ".join(str(m) for m in get_messages(response.wsgi_request)),
        )
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))
        StandardizationBatch.objects.filter(pk=active.pk).update(
            status=BatchStatus.FINISHED
        )
        nxt, created = guided.queue_run(self.problem, self.actor)
        self.assertTrue(created)
        self.assertIn("Sai biên.", nxt.counters_json["options"]["review_feedback"])

    def test_statement_and_config_notes_never_queue_runs(self):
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
        review_proposal(content, self.actor, DecisionAction.REWORK, note="Sửa đề.")
        self.assertEqual(guided.review_feedback(self.problem), "")
        with override_settings(STANDARDIZATION_AUTOPILOT=AUTOPILOT_ON):
            reasons = [c.reason for c in autopilot.candidates(autopilot.config(), 5)]
        self.assertNotIn("rework", reasons)

    def test_rework_button_starts_run_only_when_enabled(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        self.client.force_login(self.user)
        url = reverse("internal_standardization_action", args=[solution.pk, "rework"])
        with override_settings(STANDARDIZATION_REWORK_AUTORUN=True):
            with mock.patch("judge.tasks.standardization.run_guided.delay") as delay:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(url, {"note": "Giải thích lại DP."})
        self.assertEqual(response.status_code, 302)
        delay.assert_called_once()
        solution.refresh_from_db()
        self.assertEqual(solution.status, ProposalStatus.REWORK)


class RoutingLabelTest(AutonomyBase):
    def proposal(self, group, evidence, payload=None, status=None):
        batch, _ = guided.queue_run(self.problem, self.actor)
        proposal = guided.rule_proposal(
            self.problem,
            batch,
            classify_problem(self.problem),
            group,
            f"test_{group}_{len(evidence)}_{bool(payload)}",
            payload or {"x": 1},
            {},
            evidence,
        )
        if status:
            StandardizationProposal.objects.filter(pk=proposal.pk).update(status=status)
            proposal.refresh_from_db()
        StandardizationBatch.objects.filter(pk=batch.pk).update(
            status=BatchStatus.FINISHED
        )
        return proposal

    def test_proven_statement_without_policy_is_waiting_for_policy(self):
        proposal = self.proposal(
            FieldGroup.CONTENT,
            {
                "preservation": {"kind": "deterministic_preservation_v1"},
                "validation": "STRICT_OK",
            },
        )
        reason = routing._field_reason(proposal)
        self.assertEqual(reason, "policy_not_evaluated")
        self.assertEqual(routing.issue_category(reason, "content"), "policy")

    def test_recorded_blockers_keep_the_specific_reason(self):
        cases = [
            (FieldGroup.CONTENT, {"deferred_reason": "preservation_unproven"}, None),
            (FieldGroup.CONTENT, {"validation": "HEADINGS_ONLY"}, None),
            (FieldGroup.TAGS, {"unresolved": ["dp"]}, {"type_ids": [1]}),
            (FieldGroup.TAGS, {}, {"type_ids": []}),
            (FieldGroup.POINTS, {"insufficient_evidence": True}, {"points": 800}),
            (FieldGroup.SOLUTION, {}, {"cpp_code": "int main(){}"}),
        ]
        for group, evidence, payload in cases:
            with self.subTest(group=group, evidence=evidence):
                proposal = self.proposal(group, evidence, payload)
                self.assertEqual(
                    routing._field_reason(proposal), routing.GROUP_REASONS[group]
                )

    def test_non_applicable_status_is_never_called_waiting(self):
        proposal = self.proposal(
            FieldGroup.CONTENT,
            {"validation": "STRICT_OK"},
            status=ProposalStatus.NEEDS_CLARIFICATION,
        )
        self.assertEqual(
            routing._field_reason(proposal), "content_preservation_unproven"
        )

    def test_evaluated_policy_failures_still_win(self):
        proposal = self.proposal(FieldGroup.CONTENT, {"validation": "STRICT_OK"})
        evidence = {
            **proposal.evidence_json,
            "auto_apply": {
                "conditions": {
                    "policy": {"ok": True},
                    "validators": {"ok": False, "detail": "no example"},
                }
            },
        }
        StandardizationProposal.objects.filter(pk=proposal.pk).update(
            evidence_json=evidence
        )
        proposal.refresh_from_db()
        self.assertEqual(
            routing._field_reason(proposal), "content_preservation_unproven"
        )

    def test_refresh_routes_counts_unevaluated_drafts_under_policy(self):
        self.proposal(FieldGroup.CONTENT, {"validation": "STRICT_OK"})
        routing.refresh_routes(self.problem)
        route = Route.objects.get(problem=self.problem, field_group="content")
        self.assertEqual(route.reason_code, "policy_not_evaluated")
        self.assertEqual(route.details_json["category"], "policy")
        whole = Route.objects.get(problem=self.problem, field_group="")
        self.assertIn("content", whole.details_json["policy_groups"])
        self.assertNotIn("content", whole.details_json["review_groups"])

    def test_parked_list_names_groups_instead_of_empty_reason(self):
        Route.objects.create(
            problem=self.problem,
            field_group="",
            state=Route.State.DEFERRED_VERIFICATION,
            fingerprint="a" * 64,
            reason_code="",
            details_json={"review_groups": ["content", "tags"]},
        )
        self.client.force_login(self.user)
        page = self.client.get(
            reverse("internal_standardization_queue") + "?route=all&status="
        ).content.decode()
        self.assertIn("Phần cần xem: Đề, Tag", page)
        self.assertNotIn("<small>()</small>", page)


@override_settings(STANDARDIZATION_AUTOPILOT=AUTOPILOT_ON)
class AutopilotTest(AutonomyBase):
    def test_disabled_by_default(self):
        with override_settings(STANDARDIZATION_AUTOPILOT={"enabled": False}):
            self.assertEqual(autopilot.tick()["skipped"], "disabled")
        self.assertFalse(StandardizationBatch.objects.exists())

    def test_dry_run_plans_without_writing(self):
        summary = autopilot.tick(dry_run=True)
        self.assertEqual(
            [(r["code"], r["reason"], r["result"]) for r in summary["queued"]],
            [(self.problem.code, "new", "would_queue")],
        )
        self.assertFalse(StandardizationBatch.objects.exists())

    def test_tick_queues_new_problems_once_and_respects_concurrency(self):
        second = self.make_problem("autonomy_two")
        with mock.patch("judge.tasks.standardization.run_guided.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                summary = autopilot.tick()
        self.assertEqual(
            {r["code"] for r in summary["queued"]}, {self.problem.code, second.code}
        )
        self.assertEqual(delay.call_count, 2)
        self.assertEqual(autopilot.status()["queued"], summary["queued"])
        with override_settings(
            STANDARDIZATION_AUTOPILOT={**AUTOPILOT_ON, "max_active": 2}
        ):
            self.assertEqual(autopilot.tick()["skipped"], "concurrency_limit")

    def test_finished_problem_is_not_requeued_but_changed_parked_one_is(self):
        batch, _ = self.run_once()
        self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])
        whole = Route.objects.get(problem=self.problem, field_group="")
        Route.objects.filter(pk=whole.pk).update(
            state=Route.State.DEFERRED_SOURCE, reason_code="statement_missing"
        )
        self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])
        Route.objects.filter(pk=whole.pk).update(fingerprint="0" * 64)
        picked = autopilot.candidates(autopilot.config(), 5)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "changed")]
        )
        with override_settings(
            STANDARDIZATION_AUTOPILOT={**AUTOPILOT_ON, "max_retries_per_day": 1}
        ):
            self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])

    @override_settings(STANDARDIZATION_REWORK_AUTORUN=True)
    def test_rework_note_has_priority(self):
        batch, _ = self.run_once()
        self.make_problem("autonomy_new")
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Thêm ví dụ.")
        picked = autopilot.candidates(autopilot.config(), 1)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "rework")]
        )

    def test_rework_respects_the_daily_limit(self):
        batch, _ = self.run_once()
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Thêm ví dụ.")
        with override_settings(
            STANDARDIZATION_AUTOPILOT={**AUTOPILOT_ON, "max_retries_per_day": 1}
        ):
            self.assertEqual(autopilot.candidates(autopilot.config(), 5), [])

    def test_ready_route_without_a_run_is_still_new(self):
        Route.objects.create(
            problem=self.problem,
            field_group="",
            state=Route.State.READY,
            fingerprint="a" * 64,
        )
        picked = autopilot.candidates(autopilot.config(), 5)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "new")]
        )

    def test_parked_recheck_walks_the_whole_list(self):
        from judge.standardization.readiness import fingerprint

        problems = [self.problem] + [self.make_problem(f"parked_{i}") for i in range(4)]
        for problem in problems:
            StandardizationBatch.objects.create(
                name="old",
                kind="ai_pipeline",
                config_version=guided.VERSION,
                id_from=problem.pk,
                id_through=problem.pk,
                status=BatchStatus.FINISHED,
            )
            Route.objects.create(
                problem=problem,
                field_group="",
                state=Route.State.DEFERRED_SOURCE,
                fingerprint=fingerprint(problem),
            )
        last = problems[-1]
        Route.objects.filter(problem=last).update(fingerprint="0" * 64)
        cfg = {**autopilot.config(), "recheck_parked": 2}
        seen = []
        for _ in range(3):
            seen += [
                c.problem.pk for c in autopilot.candidates(cfg, 5, record_cursor=True)
            ]
        self.assertIn(last.pk, seen)

    def test_budget_and_actor_guards(self):
        with mock.patch(
            "judge.standardization.autopilot.check_budget",
            side_effect=BudgetExceeded("day", 100, 100),
        ):
            self.assertEqual(autopilot.tick()["skipped"], "budget:day")
        with override_settings(
            STANDARDIZATION_AUTOPILOT={**AUTOPILOT_ON, "actor": "nobody"}
        ):
            self.assertEqual(
                autopilot.tick()["skipped"],
                "actor_missing_or_without_review_permission",
            )
        self.assertFalse(StandardizationBatch.objects.exists())

    def test_command_is_dry_run_unless_executed(self):
        out = StringIO()
        call_command("standardize_autopilot", "tick", stdout=out)
        self.assertEqual(
            json.loads(out.getvalue())["queued"][0]["result"], "would_queue"
        )
        self.assertFalse(StandardizationBatch.objects.exists())


class LessonsTest(AutonomyBase):
    def verify(self, proposal, passed):
        StandardizationVerification.objects.create(
            proposal=proposal,
            level=(
                VerificationLevel.CURRENT_TESTS_PASSED
                if passed
                else VerificationLevel.FAILED
            ),
            details_json={"reason": "full_score" if passed else "WA"},
        )

    def test_funnel_measures_which_attempt_rescued_the_run(self):
        failed = mock.Mock(
            level=VerificationLevel.FAILED, details_json={"reason": "WA"}
        )
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        batch, _ = self.run_once(judge_results=[failed, failed, passed])
        steps = {
            p.step: p for p in batch.proposals.filter(field_group=FieldGroup.SOLUTION)
        }
        self.assertEqual(set(steps), {GUIDED_LUNA, GUIDED_REPAIR, GUIDED_SOL})
        self.verify(steps[GUIDED_LUNA], False)
        self.verify(steps[GUIDED_REPAIR], False)
        self.verify(steps[GUIDED_SOL], True)
        report = lessons.collect(30)
        funnel = report["solution_funnel"]
        self.assertEqual(funnel["runs"], 1)
        self.assertEqual(funnel["rescued_by_sol"], 1)
        self.assertEqual(report["sol_rescue_rate"], 1.0)
        self.assertEqual(report["judge_failures"], {"WA": 2})
        lessons.refresh_cache(30)
        self.assertTrue(lessons.sol_enabled())

    def test_reviews_and_imported_history_are_not_judge_results(self):
        batch, _ = self.run_once()
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        self.verify(solution, True)
        for details in (
            {
                "kind": "independent_reference_review",
                "reason": "independent_review_recorded",
            },
            {"reason": "production_history"},
        ):
            StandardizationVerification.objects.create(
                proposal=solution, level=VerificationLevel.UNKNOWN, details_json=details
            )
        report = lessons.collect(30)
        self.assertEqual(report["solution_funnel"]["first_pass"], 1)
        self.assertEqual(report["judge_failures"], {})

    def test_low_sol_yield_turns_sol_off_only_in_auto_mode(self):
        report = {
            "solution_funnel": {"sol_attempts": 12, "sol_rescues": 0},
            "sol_rescue_rate": 0.0,
        }
        cache.set(lessons.CACHE_KEY.format(days=30), report)
        with mock.patch.object(lessons, "cached", return_value=report):
            self.assertFalse(lessons.sol_enabled())
            with override_settings(STANDARDIZATION_AUTOPILOT={"allow_sol": True}):
                self.assertTrue(lessons.sol_enabled())
        tips = lessons.recommend(
            {
                **report,
                "human_reviews": {
                    "tags": {
                        "approve": 30,
                        "reject": 1,
                        "rework": 0,
                        "approval_rate": 0.968,
                    }
                },
                "judge_failures": {},
                "routes": {},
                "audits": {},
            }
        )
        self.assertEqual(
            [tip["code"] for tip in tips], ["sol_low_yield", "policy_candidate"]
        )

    def test_dashboard_and_command_show_lessons(self):
        self.run_once()
        out = StringIO()
        call_command("standardize_lessons", "--days", "7", stdout=out)
        self.assertEqual(json.loads(out.getvalue())["runs"], 1)
        self.client.force_login(self.user)
        page = self.client.get(reverse("internal_standardization_queue"))
        self.assertContains(page, "Tự vận hành và kinh nghiệm rút ra")


HUMAN_EDITORIAL = """## 1. Tóm tắt đề bài
Cho hai số, in tổng.

## 2. Nhận xét
Phép cộng trực tiếp.

## 3. Thuật toán
Đọc hai số rồi in tổng của chúng.

## 4. Độ phức tạp
O(1) thời gian và bộ nhớ.

## 5. Code mẫu
```cpp
int main(){}
```
"""


class ExistingWorkTest(AutonomyBase):
    def make_human(self, problem=None, points=1500):
        from django.utils import timezone

        from judge.models import Solution

        problem = problem or self.problem
        Solution.objects.create(
            problem=problem,
            content=HUMAN_EDITORIAL,
            publish_on=timezone.now(),
            is_public=False,
        )
        problem.types.add(ProblemType.objects.get(name="math"))
        Problem.objects.filter(pk=problem.pk).update(points=points)
        problem.refresh_from_db()
        return problem

    def test_numbered_teacher_editorial_is_recognised(self):
        from judge.standardization import existing

        self.assertTrue(existing.editorial_is_complete(HUMAN_EDITORIAL))
        self.assertFalse(
            existing.editorial_is_complete(HUMAN_EDITORIAL.split("## 5.")[0])
        )
        self.assertFalse(existing.editorial_is_complete("Cộng hai số."))
        self.assertTrue(existing.points_on_difficulty_scale(1500))
        for value in (1, 100, 750, 1550, 3600):
            self.assertFalse(existing.points_on_difficulty_scale(value))

    def test_human_groups_exclude_values_written_by_automation(self):
        from judge.standardization import existing

        problem = self.make_human()
        self.assertEqual(
            existing.human_groups(problem),
            {FieldGroup.SOLUTION, FieldGroup.TAGS, FieldGroup.POINTS},
        )
        Problem.objects.filter(pk=problem.pk).update(points=100)
        problem.refresh_from_db()
        self.assertNotIn(FieldGroup.POINTS, existing.human_groups(problem))
        batch, _ = guided.queue_run(problem, self.actor)
        applied = guided.rule_proposal(
            problem,
            batch,
            classify_problem(problem),
            FieldGroup.SOLUTION,
            "test_applied",
            {"content": HUMAN_EDITORIAL},
            {},
            {},
        )
        StandardizationProposal.objects.filter(pk=applied.pk).update(
            status=ProposalStatus.APPLIED
        )
        self.assertNotIn(FieldGroup.SOLUTION, existing.human_groups(problem))

    def test_fully_human_problem_spends_no_ai_and_is_shown_done(self):
        problem = self.make_human()
        batch, provider = self.run_once(problem)
        provider.complete.assert_not_called()
        batch.refresh_from_db()
        self.assertEqual(batch.counters_json["phase"], "existing_solution")
        self.assertEqual(batch.counters_json["reason"], "human_standardized")
        routing.refresh_routes(problem, batch)
        for group in ("solution", "tags", "points"):
            route = Route.objects.get(problem=problem, field_group=group)
            self.assertEqual(
                (route.state, route.reason_code),
                (Route.State.AUTO_DONE, "human_standardized"),
            )
        whole = Route.objects.get(problem=problem, field_group="")
        self.assertEqual(
            sorted(whole.details_json["human_groups"]), ["points", "solution", "tags"]
        )
        self.assertNotIn("solution", whole.details_json["applied_groups"])

    def test_partial_human_problem_still_drafts_but_policy_keeps_editorial(self):
        from judge.standardization import policy

        problem = self.make_human(points=1)  # legacy grading points
        batch, provider = self.run_once(problem)
        provider.complete.assert_called_once()
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        pol = mock.Mock()
        self.enterContext(mock.patch.object(policy, "thresholds_for", return_value={}))
        ev = policy.Evaluation("v", solution.pk, solution.field_group)
        policy._cond_validators(ev, pol, solution, problem)
        self.assertEqual(
            ev.conditions["validators"], (False, "existing human work is kept")
        )
        with override_settings(STANDARDIZATION_KEEP_HUMAN_WORK=False):
            ev = policy.Evaluation("v", solution.pk, solution.field_group)
            policy._cond_validators(ev, pol, solution, problem)
            self.assertNotEqual(
                ev.conditions.get("validators"),
                (False, "existing human work is kept"),
            )


class StatementFormTest(AutonomyBase):
    def form(self, primary="MARKDOWN", kinds=("MARKDOWN",), text="", plain=None):
        from judge.standardization.classify import Classification
        from judge.standardization.readiness import statement_form_issues

        classification = Classification(
            source_kinds=list(kinds), primary_source=primary, extracted_text=text
        )
        return statement_form_issues(
            classification, plain if plain is not None else text
        )

    def test_pdf_only_statement_is_set_aside_unless_allowed(self):
        self.assertEqual(
            self.form("PDF_TEXT", ("PDF_TEXT",), "x" * 500), ["pdf_statement_only"]
        )
        with override_settings(STANDARDIZATION_PDF_TEXT_SOURCE=True):
            self.assertEqual(self.form("PDF_TEXT", ("PDF_TEXT",), "x" * 500), [])
        # Markdown text with a PDF attached is read from the Markdown.
        self.assertEqual(self.form("MARKDOWN", ("MARKDOWN", "PDF_TEXT"), "x" * 500), [])

    def test_image_statements_are_set_aside(self):
        long_text = "Cho dãy số nguyên. " * 30
        self.assertEqual(self.form("", ("IMAGE",), ""), ["statement_needs_image"])
        self.assertEqual(
            self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), "Xem đề."),
            ["statement_needs_image"],
        )
        self.assertEqual(
            self.form(
                "MARKDOWN",
                ("MARKDOWN", "IMAGE"),
                long_text + " Đường đi như hình bên.",
            ),
            ["statement_needs_image"],
        )
        self.assertEqual(self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), long_text), [])
        geometry = long_text + " Đếm số điểm nằm trong hình chữ nhật đã cho."
        self.assertEqual(self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), geometry), [])
        for pointer in ("Xem hình 2.", "Đồ thị ở hình vẽ bên.", "See figure 1."):
            with self.subTest(pointer=pointer):
                self.assertEqual(
                    self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), long_text + pointer),
                    ["statement_needs_image"],
                )

    def test_garbled_encoding_is_unreadable(self):
        garbled = "Cho dÃ£y sá»‘ nguyÃªn, tÃ­nh tá»•ng cÃ¡c pháº§n tá»­. " * 6
        self.assertIn("statement_unreadable", self.form(text=garbled))
        self.assertEqual(self.form(text="Cho dãy số nguyên, tính tổng. " * 20), [])

    def test_title_between_rule_lines_is_still_missing(self):
        from judge.standardization.readiness import source_readiness

        Problem.objects.filter(pk=self.problem.pk).update(
            description="-------\r\n##Bài 4: Đổi chỗ chữ số\r\n------\r\n"
        )
        self.problem.refresh_from_db()
        self.assertEqual(source_readiness(self.problem).reason, "statement_missing")

    def test_readiness_reports_the_specific_reason_first(self):
        from judge.standardization.readiness import source_readiness

        Problem.objects.filter(pk=self.problem.pk).update(
            description="![đề](/media/de.png)"
        )
        self.problem.refresh_from_db()
        report = source_readiness(self.problem)
        self.assertFalse(report.ready)
        self.assertEqual(report.reason, "statement_needs_image")


@override_settings(STANDARDIZATION_AUTOPILOT={**AUTOPILOT_ON, "per_tick": 1})
class AutopilotTriageTest(AutonomyBase):
    def test_unreadable_sources_are_parked_without_a_run_or_a_slot(self):
        missing = self.problem
        Problem.objects.filter(pk=missing.pk).update(description="")
        ready = self.make_problem("autonomy_ready")
        with mock.patch("judge.tasks.standardization.run_guided.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                summary = autopilot.tick()
        rows = {r["code"]: r for r in summary["queued"]}
        self.assertEqual(rows[missing.code]["result"], "set_aside")
        self.assertEqual(rows[missing.code]["issue"], "statement_missing")
        self.assertEqual(rows[ready.code]["result"], "queued")
        delay.assert_called_once()
        self.assertFalse(
            StandardizationBatch.objects.filter(id_from=missing.pk).exists()
        )
        route = Route.objects.get(problem=missing, field_group="")
        self.assertEqual(route.state, Route.State.DEFERRED_SOURCE)
        # Not offered again until its data changes.
        picked = autopilot.candidates(autopilot.config(), 5)
        self.assertNotIn(missing.pk, [c.problem.pk for c in picked])

    def test_dry_run_triage_writes_nothing(self):
        Problem.objects.filter(pk=self.problem.pk).update(description="")
        summary = autopilot.tick(dry_run=True)
        self.assertEqual(summary["queued"][0]["result"], "set_aside")
        self.assertFalse(Route.objects.exists())
