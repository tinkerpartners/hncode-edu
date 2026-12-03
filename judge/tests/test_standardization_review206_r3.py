"""Regressions from the third review of PR #206."""

from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from judge.models.standardization import (
    StandardizationDisposition as Route,
    StandardizationProposal,
)
from judge.standardization import (
    apply,
    autopilot,
    existing,
    guided,
    lessons,
    steps,
    verification,
)
from judge.standardization.apply import review_proposal
from judge.standardization.enums import DecisionAction, FieldGroup, ProposalStatus
from judge.tests import test_standardization_autonomy as autonomy
from judge.tests import test_standardization_editorial as editorial

partial = editorial.partial


class PublishedTextTest(editorial.SubtaskDraftMixin, autonomy.AutonomyBase):
    def current(self):
        return self.enterContext(
            mock.patch(
                "judge.standardization.verification.current_full_verification",
                return_value=True,
            )
        )

    def test_certificate_waits_for_checks_and_covers_published_text(self):
        solution = self.draft()
        self.current()
        with self.assertRaises(apply.StandardizationError):
            verification.record_editorial_review(solution, self.actor)
        self.judge(solution, [partial(35), partial(70)])
        draft_text = solution.payload_json["content"]
        verification.record_editorial_review(solution, self.actor)
        self.assertTrue(verification.editorial_review_passes(solution))
        # The draft is untouched; the certificate covers the published text.
        solution.refresh_from_db()
        self.assertEqual(solution.payload_json["content"], draft_text)
        self.assertIn("/*brute*/", verification.published_text(solution))

    @override_settings(STANDARDIZATION_SUBTASK_PROGRAMS_PER_TASK=None)
    def test_results_land_and_approval_waits_for_them(self):
        # Review 7: approval waits for the subtask checks (as certification
        # does), so the approved text is the published one.
        from judge.tasks.standardization import check_subtask_programs_task

        solution = self.draft()
        with self.assertRaises(apply.StandardizationError):
            review_proposal(solution, self.actor, DecisionAction.APPROVE)
        self.current()
        with mock.patch.object(
            verification, "check_candidate", side_effect=[partial(35), partial(70)]
        ):
            result = check_subtask_programs_task(solution.pk)
        self.assertEqual(result["kept"], 2)
        solution.refresh_from_db()
        review_proposal(solution, self.actor, DecisionAction.APPROVE)
        solution.refresh_from_db()
        self.assertEqual(solution.status, ProposalStatus.APPROVED)
        self.assertIn("/*brute*/", verification.published_text(solution))

    def test_apply_publishes_the_judged_programs_and_stays_machine_work(self):
        solution = self.draft()
        self.current()
        self.judge(solution, [partial(35), partial(70)])
        StandardizationProposal.objects.filter(pk=solution.pk).update(
            status=ProposalStatus.APPROVED
        )
        solution.refresh_from_db()
        apply.apply_proposal(solution, self.actor, policy_version="manual")
        self.problem.refresh_from_db()
        text = self.problem.solution.content
        self.assertIn("/*brute*/", text)
        # What apply wrote is recognised as automation's work, not a teacher's.
        self.assertNotIn(FieldGroup.SOLUTION, existing.human_groups(self.problem))

    def test_review_page_shows_the_text_that_will_be_published(self):
        solution = self.draft()
        self.judge(solution, [partial(35), partial(70)])
        self.client.force_login(self.user)
        page = self.client.get(
            reverse("internal_standardization_problem", args=[self.problem.pk])
        )
        self.assertContains(page, "/*brute*/")

    def test_enqueue_is_single_flight(self):
        from judge.tasks import standardization as tasks

        with mock.patch.object(tasks.check_subtask_programs_task, "apply_async") as run:
            self.assertTrue(tasks.enqueue_subtask_check(41))
            self.assertFalse(tasks.enqueue_subtask_check(41))
        run.assert_called_once()


class LanguageLabelTest(SimpleTestCase):
    def test_python_reference_is_labelled_python(self):
        payload = {**editorial.PAYLOAD, "language_key": "PY3", "subtask_guides": []}
        content = steps.render_guided_editorial(payload)
        self.assertIn("## 4. Mã nguồn\n", content)
        self.assertIn("### Lời giải đầy đủ (Python 3)\n```python", content)
        self.assertNotIn("```cpp", content)


class SharedRulesTest(SimpleTestCase):
    def test_reusable_editorial_shares_the_parser(self):
        text = (
            "## 3. Thuật toán\nCộng hai số rồi in.\n"
            "## 4. Tính đúng\nPhép cộng cho đúng tổng.\n"
            "## 5. Độ phức tạp\nO(1) thời gian bộ nhớ.\n"
        )
        self.assertTrue(existing.reusable_editorial(text))
        self.assertFalse(
            existing.reusable_editorial(text.replace("Tính đúng", "Ghi chú"))
        )
        self.assertTrue(
            guided.complete_editorial(mock.Mock(content=text))
        )  # one implementation


class ImageWordingTest(autonomy.AutonomyBase):
    form = autonomy.StatementFormTest.form

    def test_ordinary_phrases_are_not_pointers(self):
        long_text = "Cho dãy số nguyên. " * 30
        for text in (
            "In ra theo hình thức sau.",
            "Tính diện tích như hình chữ nhật.",
            "Yếu tố ở ảnh hưởng tới kết quả.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    self.form("MARKDOWN", ("MARKDOWN", "IMAGE"), long_text + text), []
                )

    def test_short_statement_with_input_and_output_keeps_its_picture(self):
        from judge.standardization.classify import Classification
        from judge.standardization.readiness import statement_form_issues

        def issues(headings):
            classification = Classification(
                source_kinds=["MARKDOWN", "IMAGE"],
                primary_source="MARKDOWN",
                extracted_text="Tính tổng hai số.",
                inventory={"headings": headings},
            )
            return statement_form_issues(classification, "Tính tổng hai số.")

        self.assertEqual(issues({"input": True, "output": True}), [])
        self.assertEqual(issues({}), ["statement_needs_image"])


@override_settings(
    STANDARDIZATION_AUTOPILOT={
        **autonomy.AUTOPILOT_ON,
        "per_tick": 1,
        "triage_per_tick": 3,
    }
)
class CursorAndVersionTest(autonomy.AutonomyBase):
    def test_new_cursor_does_not_skip_unexamined_problems(self):
        others = [self.make_problem(f"seq_{i}") for i in range(3)]
        order = [self.problem] + others
        queued = []
        with mock.patch("judge.tasks.standardization.run_guided.delay"):
            for _ in range(4):
                with self.captureOnCommitCallbacks(execute=True):
                    summary = autopilot.tick()
                queued += [
                    r["code"] for r in summary["queued"] if r["result"] == "queued"
                ]
                from judge.models.standardization import StandardizationBatch

                StandardizationBatch.objects.update(status="finished")
        self.assertEqual(queued, [p.code for p in order])

    def test_parked_problems_are_retriaged_after_a_rules_change(self):
        from judge.standardization.readiness import fingerprint, source_readiness

        Route.objects.create(
            problem=self.problem,
            field_group="",
            state=Route.State.DEFERRED_SOURCE,
            reason_code="pdf_statement_only",
            fingerprint=fingerprint(self.problem),
            details_json={"readiness_version": "readiness_v2|pdf_text=0"},
        )
        from judge.models.standardization import StandardizationBatch

        StandardizationBatch.objects.create(
            name="old",
            kind="ai_pipeline",
            config_version=guided.VERSION,
            id_from=self.problem.pk,
            id_through=self.problem.pk,
            status="finished",
        )
        report = source_readiness(self.problem)
        self.assertFalse(report.reused_parking)  # old verdict is not reused
        picked = autopilot.candidates(autopilot.config(), 5)
        self.assertEqual(
            [(c.problem.pk, c.reason) for c in picked], [(self.problem.pk, "changed")]
        )


class LessonsSingleFlightTest(autonomy.AutonomyBase):
    def test_cold_cache_schedules_one_refresh(self):
        cache.clear()
        with mock.patch(
            "judge.tasks.standardization.standardization_housekeeping.delay"
        ) as schedule:
            self.assertIsNone(lessons.cached())
            self.assertIsNone(lessons.cached())
        schedule.assert_called_once()
