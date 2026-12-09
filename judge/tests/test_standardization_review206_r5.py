"""Regressions from the fifth review of PR #206."""

import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from judge.models import Solution
from judge.models.standardization import StandardizationProposal
from judge.standardization import existing, guided, steps, verification
from judge.standardization.apply import review_proposal
from judge.standardization.budget import BudgetExceeded
from judge.standardization.enums import (
    DecisionAction,
    FieldGroup,
    ProposalStatus,
    VerificationLevel,
)
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


class TestHashCostTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_test_tree_is_hashed_once_per_window(self):
        solution = self.draft()
        self.judge(solution, [partial(35), partial(70)])
        cache.clear()
        with mock.patch.object(
            verification, "compute_judge_hash", return_value="h1"
        ) as walk:
            for _ in range(5):
                verification.subtask_checks_state(solution)
                verification.published_text(solution)
        self.assertEqual(walk.call_count, 1)

    def test_unreadable_tests_are_unknown_not_an_error(self):
        solution = self.draft()
        self.judge(solution, [partial(35), partial(70)])
        cache.clear()
        with mock.patch.object(
            verification,
            "compute_judge_hash",
            side_effect=OSError("judge file changed during fingerprinting"),
        ):
            self.assertEqual(verification.subtask_checks_state(solution), "unknown")
            self.assertNotIn("/*brute*/", verification.published_text(solution))
            self.assertFalse(verification.subtask_checks_needed(solution))


class SlowAndPartialTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_outage_keeps_programs_already_judged(self):
        solution = self.draft()
        outage = partial(0, reason="judge_error", level=VerificationLevel.UNKNOWN)
        with self.assertRaises(verification.SubtaskJudgeUnavailable):
            self.judge(solution, [partial(35), outage])
        solution.refresh_from_db()
        self.assertIn("0", solution.evidence_json["subtask_checks_partial"])
        judge = self.judge(solution, [partial(70)])  # only program 2 again
        self.assertEqual(judge.call_count, 1)
        checks = solution.evidence_json["subtask_checks"]
        self.assertTrue(checks["0"]["ok"] and checks["1"]["ok"])
        self.assertNotIn("subtask_checks_partial", solution.evidence_json)


class GiveUpRetryTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_given_up_check_is_retried_after_a_day(self):
        solution = self.draft()
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            evidence_json={
                **solution.evidence_json,
                "subtask_checks_gave_up": timezone.now().isoformat(),
            }
        )
        solution.refresh_from_db()
        self.assertFalse(verification.subtask_checks_needed(solution))
        old = (timezone.now() - timedelta(days=2)).isoformat()
        solution.evidence_json["subtask_checks_gave_up"] = old
        self.assertTrue(verification.subtask_checks_needed(solution))
        # A later success replaces the give-up.
        self.judge(solution, [partial(35), partial(70)])
        self.assertNotIn("subtask_checks_gave_up", solution.evidence_json)
        self.assertEqual(verification.subtask_checks_state(solution), "current")


class FullSubtaskFlagTest(SimpleTestCase):
    def test_full_subtask_is_found_wherever_it_is_listed(self):
        guides = [
            {**editorial.GUIDES[2], "is_full": True},  # full limits listed first
            {**editorial.GUIDES[0], "is_full": False},
            {**editorial.GUIDES[1], "title": "Subtask 3", "is_full": False},
        ]
        self.assertEqual(steps.full_subtask_index(guides), 0)
        content = steps.render_guided_editorial(
            {**editorial.PAYLOAD, "subtask_guides": guides},
            {"1": {"ok": True}, "2": {"ok": True}},
        )
        self.assertIn("### Subtask 3", content)  # last one still explained
        self.assertIn("/*sort*/", content)  # and its program published
        self.assertEqual(
            steps.full_subtask_index([{"title": "a"}, {"title": "b"}]), 1
        )  # legacy drafts: last guide
        self.assertIsNone(
            steps.full_subtask_index([{"is_full": False}, {"is_full": False}])
        )


class ReworkGateTest(autonomy.AutonomyBase):
    def note(self):
        first, _ = self.run_once()
        solution = first.proposals.get(field_group=FieldGroup.SOLUTION)
        review_proposal(solution, self.actor, DecisionAction.REWORK, note="Sai biên.")
        solution.refresh_from_db()
        return solution

    def test_notes_from_before_the_feature_never_run(self):
        solution = self.note()
        evidence = dict(solution.evidence_json)
        evidence.pop("feedback_eligible")
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            evidence_json=evidence
        )
        self.assertEqual(guided.review_feedback(self.problem), "")

    def test_a_newer_draft_supersedes_the_note(self):
        solution = self.note()
        StandardizationProposal.objects.create(
            snapshot=solution.snapshot,
            batch=solution.batch,
            problem=self.problem,
            field_group=FieldGroup.SOLUTION,
            step=solution.step,
            prompt_version=solution.prompt_version,
            dedupe_key="newer-draft",
            status=ProposalStatus.APPLIED,
            payload_json={},
            evidence_json={},
        )
        self.assertEqual(guided.review_feedback(self.problem), "")

    @override_settings(STANDARDIZATION_REWORK_AUTORUN=True)
    def test_autorun_respects_budget_limit_and_broker(self):
        solution = self.note()
        with mock.patch(
            "judge.standardization.budget.check_budget",
            side_effect=BudgetExceeded("day", 1, 1),
        ):
            self.assertEqual(
                guided.requeue_after_rework(solution, self.actor), (None, False)
            )
        with override_settings(
            STANDARDIZATION_AUTOPILOT={
                **autonomy.AUTOPILOT_ON,
                "max_retries_per_day": 1,
            }
        ):
            self.assertEqual(
                guided.requeue_after_rework(solution, self.actor), (None, False)
            )
        with mock.patch(
            "judge.tasks.standardization.run_guided.delay",
            side_effect=RuntimeError("broker down"),
        ), mock.patch(
            "django.db.transaction.on_commit",
            side_effect=lambda func, using=None, robust=False: func(),
        ):
            self.assertEqual(
                guided.requeue_after_rework(solution, self.actor), (None, False)
            )
        self.assertIn("Sai biên.", guided.review_feedback(self.problem))  # kept


class TeacherFormatsTest(autonomy.AutonomyBase):
    def protected(self, content):
        Solution.objects.update_or_create(
            problem=self.problem,
            defaults={
                "content": content,
                "publish_on": timezone.now(),
                "is_public": False,
            },
        )
        self.problem.refresh_from_db()
        return FieldGroup.SOLUTION in existing.human_groups(self.problem)

    def test_common_teacher_formats_are_protected(self):
        prose = "Nhận xét rằng tổng các phần tử có thể tính dần. " * 10
        for content in (
            "**Thuật toán**\nDuyệt mảng.\n**Độ phức tạp:**\nO(n).\n```java\nclass A{}\n```",
            "<h3>Thuật toán</h3><p>Duyệt.</p><h3>Độ phức tạp</h3><p>O(n)</p><pre>x</pre>",
            "## Thuật toán\nDuyệt.\n## Độ phức tạp\nO(n).\n~~~pascal\nbegin end.\n~~~",
            prose,  # complete prose editorial without code
        ):
            with self.subTest(content=content[:30]):
                self.assertTrue(self.protected(content))
        self.assertFalse(self.protected("Cộng hai số."))


class SurveyStorageTest(autonomy.AutonomyBase):
    def test_no_storage_never_hashes_tests(self):
        with mock.patch(
            "judge.standardization.readiness.fingerprint"
        ) as walk, mock.patch(
            "judge.standardization.readiness.test_data_issues", return_value=[]
        ) as storage:
            out = StringIO()
            call_command("standardize_autopilot", "survey", "--no-storage", stdout=out)
        walk.assert_not_called()
        storage.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["problems"], 1)


class HousekeepingCursorTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_old_drafts_are_reached_behind_many_newer_ones(self):
        from judge.tasks.standardization import standardization_housekeeping

        oldest = self.draft()
        for i in range(8):
            clone = StandardizationProposal.objects.get(pk=oldest.pk)
            clone.pk = None
            clone.dedupe_key = f"clone-{i}"
            clone.save()
        needed = lambda p, problem=None: p.pk == oldest.pk  # noqa: E731
        queued = []
        with mock.patch.object(
            verification, "subtask_checks_needed", side_effect=needed
        ), mock.patch.object(
            verification, "current_full_verification", return_value=True
        ), mock.patch(
            "judge.tasks.standardization.enqueue_subtask_check", return_value=True
        ), mock.patch(
            "judge.standardization.lessons.refresh_cache"
        ):
            for _ in range(3):
                queued += standardization_housekeeping(limit=1)["subtask_checks_queued"]
        self.assertIn(oldest.pk, queued)
