"""Regressions from the second review of PR #206 (subtask task, autopilot, lessons)."""

from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from judge.models import Language
from judge.models.standardization import StandardizationProposal
from judge.models.submission import Submission
from judge.standardization import autopilot, guided, lessons, routing, verification
from judge.standardization.apply import review_proposal
from judge.standardization.enums import (
    DecisionAction,
    FieldGroup,
    ProposalStatus,
    VerificationLevel,
)
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


class SubtaskCheckSafetyTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_results_are_dropped_when_the_draft_changed_meanwhile(self):
        solution = self.draft()

        def apply_while_judging(*args, **kwargs):
            row = StandardizationProposal.objects.get(pk=solution.pk)
            StandardizationProposal.objects.filter(pk=row.pk).update(
                status=ProposalStatus.APPLIED,
                evidence_json={**row.evidence_json, "feedback_run": 99},
            )
            return partial(35)

        with mock.patch.object(
            verification,
            "check_candidate",
            side_effect=[apply_while_judging(), partial(70)],
        ):
            result = verification.check_subtask_programs(solution)
        self.assertIsNone(result)
        solution.refresh_from_db()
        self.assertNotIn("subtask_checks", solution.evidence_json)
        self.assertEqual(solution.evidence_json["feedback_run"], 99)  # kept

    def test_other_evidence_written_meanwhile_is_merged_not_lost(self):
        solution = self.draft()

        def mark_while_judging(*args, **kwargs):
            row = StandardizationProposal.objects.get(pk=solution.pk)
            StandardizationProposal.objects.filter(pk=row.pk).update(
                evidence_json={**row.evidence_json, "feedback_run": 7}
            )
            return partial(35)

        with mock.patch.object(
            verification,
            "check_candidate",
            side_effect=[mark_while_judging(), partial(70)],
        ):
            verification.check_subtask_programs(solution)
        solution.refresh_from_db()
        self.assertIn("subtask_checks", solution.evidence_json)
        self.assertEqual(solution.evidence_json["feedback_run"], 7)

    def test_unknown_share_without_batches_drops_the_program(self):
        solution = self.draft()
        payload = dict(solution.payload_json)
        structured = dict(payload["structured"])
        structured["subtask_guides"] = [
            {**g, "percent": None} for g in structured["subtask_guides"]
        ]
        payload["structured"] = structured
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            payload_json=payload
        )
        solution.refresh_from_db()
        self.judge(solution, [partial(2), partial(90)])
        checks = solution.evidence_json["subtask_checks"]
        self.assertEqual({c["rule"] for c in checks.values()}, {"share_unknown"})
        self.assertFalse(any(c["ok"] for c in checks.values()))
        self.assertNotIn("/*brute*/", solution.payload_json["content"])

    def test_timed_out_judge_run_is_aborted_and_deleted(self):
        solution = self.draft()
        pending = Submission.objects.create(
            problem=self.problem,
            user=self.actor,
            language=Language.objects.get(key="CPP17"),
            status="G",
        )
        timeout = (
            VerificationLevel.UNKNOWN,
            {"reason": "timeout", "submission_id": pending.pk, "kept_submission": True},
            {},
        )
        with mock.patch("judge.judgeapi.abort_submission") as abort:
            self.judge(solution, [timeout, partial(70)])
        abort.assert_called_once()
        self.assertFalse(Submission.objects.filter(pk=pending.pk).exists())
        # Too slow is a final "not passed" for that program only.
        checks = solution.evidence_json["subtask_checks"]
        self.assertEqual((checks["0"]["rule"], checks["0"]["ok"]), ("timeout", False))
        self.assertTrue(checks["1"]["ok"])

    def test_failures_are_recorded_and_stop_blocking_after_three(self):
        from judge.tasks.standardization import check_subtask_programs_task

        solution = self.draft()
        self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )
        self.enterContext(
            mock.patch.object(
                verification,
                "check_subtask_programs",
                side_effect=RuntimeError("judge down"),
            )
        )
        for attempt in (1, 2):
            result = check_subtask_programs_task(solution.pk)
            self.assertEqual(result["error"]["attempts"], attempt)
        check_subtask_programs_task(solution.pk)
        solution.refresh_from_db()
        # Given up for now: not stored as results, retried after a day, and
        # the editorial may be applied without subtask code meanwhile.
        self.assertNotIn("subtask_checks", solution.evidence_json)
        self.assertIn("subtask_checks_gave_up", solution.evidence_json)
        self.assertEqual(verification.subtask_checks_state(solution), "gave_up")
        self.assertTrue(verification.subtask_checks_settled(solution))
        self.assertFalse(verification.subtask_checks_needed(solution))
        self.assertNotIn("/*brute*/", verification.published_text(solution))

    def test_lock_outlives_the_slowest_run(self):
        from judge.tasks.standardization import check_subtask_programs_task

        solution = self.draft()
        with mock.patch.object(cache, "add", return_value=False) as add:
            result = check_subtask_programs_task(solution.pk)
        self.assertEqual(result["skipped"], "running")
        ttl = add.call_args.args[2]
        self.assertGreaterEqual(ttl, 2 * 600)  # two programs x 600 s

    def test_housekeeping_requeues_unrecorded_checks(self):
        from judge.tasks.standardization import standardization_housekeeping

        solution = self.draft()
        self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )
        with mock.patch(
            "judge.tasks.standardization.check_subtask_programs_task.apply_async"
        ) as queue, mock.patch.object(lessons, "refresh_cache") as refresh:
            result = standardization_housekeeping()
        self.assertEqual(result["subtask_checks_queued"], [solution.pk])
        queue.assert_called_once()
        refresh.assert_called_once()
        self.judge(solution, [partial(35), partial(70)])
        with mock.patch(
            "judge.tasks.standardization.check_subtask_programs_task.apply_async"
        ) as queue, mock.patch.object(lessons, "refresh_cache"):
            self.assertEqual(
                standardization_housekeeping()["subtask_checks_queued"], []
            )

    def test_pending_subtask_check_is_named_as_the_blocker(self):
        solution = self.draft()
        with mock.patch(
            "judge.standardization.verification.current_full_verification",
            return_value=True,
        ):
            self.assertEqual(
                routing._field_reason(solution), "subtask_programs_pending"
            )
            self.judge(solution, [partial(35), partial(70)])
            # Judged, but the prose still has no certificate.
            self.assertEqual(
                routing._field_reason(solution), "editorial_verification_required"
            )
            with mock.patch(
                "judge.standardization.verification.editorial_review_passes",
                return_value=True,
            ):
                self.assertEqual(
                    routing._field_reason(solution), "policy_not_evaluated"
                )
            with override_settings(STANDARDIZATION_INDEPENDENT_REVIEW=True):
                self.assertEqual(
                    routing._field_reason(solution), "policy_not_evaluated"
                )


@override_settings(
    STANDARDIZATION_AUTOPILOT={
        **autonomy.AUTOPILOT_ON,
        "per_tick": 1,
        "triage_per_tick": 1,
    }
)
class AutopilotCursorTest(autonomy.AutonomyBase):
    def test_unpermitted_low_ids_cannot_stall_new_problems(self):
        blocked = {self.problem.pk} | {
            self.make_problem(f"blocked_{i}").pk for i in range(3)
        }
        target = self.make_problem("reachable")
        allowed = lambda user, problem: problem.pk not in blocked  # noqa: E731
        queued = []
        with mock.patch.object(
            autopilot.permissions, "can_view_problem_source", side_effect=allowed
        ), mock.patch("judge.tasks.standardization.run_guided.delay"):
            for _ in range(6):
                with self.captureOnCommitCallbacks(execute=True):
                    summary = autopilot.tick()
                queued += [
                    r["code"] for r in summary["queued"] if r.get("result") == "queued"
                ]
        self.assertIn(target.code, queued)


class FeedbackOutcomeTest(autonomy.AutonomyBase):
    def test_note_on_a_teacher_finished_problem_is_reported_unused(self):
        first, _ = self.run_once()
        tags = first.proposals.get(field_group=FieldGroup.TAGS)
        review_proposal(tags, self.actor, DecisionAction.REWORK, note="Thêm tag dp.")
        human = autonomy.ExistingWorkTest.make_human
        human(self, self.problem, points=1500)
        batch, provider = self.run_once()
        provider.complete.assert_not_called()
        batch.refresh_from_db()
        self.assertEqual(batch.counters_json["feedback_unused"], "human_standardized")
        tags.refresh_from_db()
        self.assertEqual(
            tags.evidence_json["feedback_outcome"], "not_used:human_standardized"
        )


class LessonsOffRequestTest(autonomy.AutonomyBase):
    def test_dashboard_never_computes_the_report(self):
        from django.urls import reverse

        self.client.force_login(self.user)
        with mock.patch.object(lessons, "collect") as collect, mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ) as schedule:
            page = self.client.get(reverse("internal_standardization_queue"))
        collect.assert_not_called()
        schedule.assert_called_once()
        self.assertContains(page, "Báo cáo đang được tính ở nền")

    def test_report_follows_the_current_workflow_version(self):
        self.run_once()
        with mock.patch.object(guided, "VERSION", "guided_solution_v2"):
            self.assertEqual(lessons.collect(30)["runs"], 0)
        self.assertEqual(lessons.collect(30)["runs"], 1)


class ImagePointerTest(autonomy.AutonomyBase):
    form = autonomy.StatementFormTest.form

    def test_words_containing_hinh_are_not_figure_pointers(self):
        long_text = "Cho dãy số nguyên. " * 30
        for text in (
            "Xét mô hình sau đây.",
            "Địa hình trên bản đồ.",
            "Một hình 3 chiều.",
            "Mô hình vẽ lại bằng cây.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), long_text + text), []
                )
        for text in ("Trong hình vẽ, A nối B.", "Hình 1: đồ thị.", "Như hình 2."):
            with self.subTest(text=text):
                self.assertEqual(
                    self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), long_text + text),
                    ["statement_needs_image"],
                )
