"""Owner's editorial template (std_prompts_v6): layout, judged subtask code,
staff references and the policy gate."""

import json
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from judge.models import Language, Problem
from judge.models.submission import Submission, SubmissionSource
from judge.standardization import existing, guided, prompts, steps, verification
from judge.standardization.enums import FieldGroup, VerificationLevel
from judge.tests import test_standardization_autonomy as autonomy

GUIDES = [
    {
        "title": "Subtask 1",
        "limits": "$n \\le 1000$",
        "percent": 30,
        "idea": "Duyệt mọi cặp.",
        "complexity": "$O(n^2)$ thời gian, $O(n)$ bộ nhớ.",
        "cpp_code": "int main(){/*brute*/}",
        "is_full": False,
        "includes": [],
    },
    {
        "title": "Subtask 2",
        "limits": "$n \\le 10^5$",
        "percent": 30,
        "idea": "Sắp xếp rồi hai con trỏ.",
        "complexity": "$O(n \\log n)$.",
        "cpp_code": "int main(){/*sort*/}",
        "is_full": False,
        "includes": [1],
    },
    {
        "title": "Subtask 3",
        "limits": "Không có ràng buộc thêm",
        "percent": 40,
        "idea": "Lời giải đầy đủ bên dưới.",
        "complexity": "$O(n)$.",
        "cpp_code": "",
        "is_full": True,
        "includes": [1, 2],
    },
]
PAYLOAD = {
    "summary": "Đếm số cặp $(i, j)$ có $a_i + a_j = S$.",
    "key_observations": ["Tổng cố định nên mỗi $a_i$ chỉ cần đếm $S - a_i$."],
    "algorithm": "Dùng bảng đếm khi duyệt từ trái sang phải.",
    "correctness": "Mỗi cặp được đếm đúng một lần tại chỉ số lớn hơn.",
    "complexity_time": "$O(n)$",
    "complexity_memory": "$O(n)$",
    "edge_cases": ["$S$ chẵn và $a_i = S/2$."],
    "subtask_guides": GUIDES,
    "language_key": "CPP17",
    "cpp_code": "int main(){/*full*/}",
    "rating": 1300,
    "rating_low": 1200,
    "rating_high": 1400,
    "rating_reasoning": "Cần nhận ra đếm bổ sung; duyệt cặp quá chậm với $n = 10^6$.",
    "tag_names": ["hashing"],
}


class EditorialLayoutTest(SimpleTestCase):
    def test_four_parts_in_owner_order(self):
        content = steps.render_guided_editorial(PAYLOAD)
        order = [
            "## 1. Tóm tắt đề bài",
            "| Subtask 1 | $n \\le 1000$ | 30% |",
            "## 2. Đánh giá độ khó",
            "Cần nhận ra đếm bổ sung",
            "## 3. Phân tích thuật toán",
            "### Subtask 1 (30%)",
            "### Lời giải đầy đủ",
            "#### Độ phức tạp",
            "## 4. Mã nguồn C++",
            "### Lời giải đầy đủ (C++17)",
        ]
        positions = [content.index(text) for text in order]
        self.assertEqual(positions, sorted(positions))
        # The full-limit subtask points to the full solution, never its own code.
        self.assertNotIn("### Subtask 3 (40%)", content)
        # Unjudged subtask programs are never printed; AI tags/rating headers
        # are not baked in either (the site shows the live values).
        self.assertNotIn("/*brute*/", content)
        self.assertNotIn("**Tags:**", content)
        self.assertNotIn("Độ khó (ước lượng", content)
        # The model's estimate is not printed: a reviewer may keep another
        # difficulty, which the problem page then shows.
        self.assertNotIn("1300", content)
        self.assertTrue(guided.complete_editorial(SimpleNamespace(content=content)))
        self.assertTrue(existing.editorial_is_complete(content))

    def test_judged_subtask_code_is_kept_only_when_it_passed(self):
        checks = {"0": {"ok": True}, "1": {"ok": False}}
        content = steps.render_guided_editorial(PAYLOAD, checks)
        self.assertIn("/*brute*/", content)
        self.assertNotIn("/*sort*/", content)
        self.assertNotIn("chưa chấm", content)
        self.assertIn("/*full*/", content)

    def test_teacher_difficulty_is_stated_when_kept(self):
        payload = {**PAYLOAD, "rating": 1500.0, "rating_source": "teacher"}
        content = steps.render_guided_editorial(payload)
        self.assertIn(
            "**1500** theo thang Codeforces (độ khó hiện tại của bài).", content
        )
        self.assertNotIn("ước lượng, khoảng", content)

    def test_easy_task_without_subtasks_has_one_program(self):
        payload = {**PAYLOAD, "subtask_guides": [], "key_observations": []}
        content = steps.render_guided_editorial(payload)
        self.assertEqual(content.count("```cpp"), 1)
        self.assertNotIn("| Subtask", content)
        self.assertNotIn("### Nhận xét chính", content)

    def test_guided_prompt_carries_the_template(self):
        # Only the editorial changed: guided SOLUTION drafts carry v7, every
        # other group and the legacy steps keep the version on main.
        self.assertEqual(
            prompts.prompt_version("solution", guided=True), "std_prompts_v7"
        )
        for group in ("content", "tags", "points", "config"):
            self.assertEqual(
                prompts.prompt_version(group, guided=True), "std_prompts_v5"
            )
        self.assertEqual(prompts.prompt_version("solution"), "std_prompts_v5")
        self.assertIn("EDITORIAL TEMPLATE", prompts.GUIDED_SOLUTION_SYSTEM)
        self.assertIn("cin.tie(nullptr)", prompts.GUIDED_SOLUTION_SYSTEM)
        # The legacy single-step prompt keeps its own contract.
        self.assertNotIn("EDITORIAL TEMPLATE", prompts.SOLUTION_SYSTEM)
        self.assertIn("TEACHING STYLE", prompts.SOLUTION_SYSTEM)


def partial(points, total=100, reason="partial_score", level=None, fields=None):
    return (
        level or VerificationLevel.FAILED,
        {"reason": reason, "case_points": points, "case_total": total},
        fields or {},
    )


class SubtaskDraftMixin:
    def guided_response(self, request):
        payload = json.loads(autonomy.AutonomyBase.response(self, request).text)
        payload.update(subtask_guides=GUIDES)
        response = autonomy.AutonomyBase.response(self, request)
        response.text = json.dumps(payload)
        return response

    def draft(self):
        provider = self.provider()
        provider.complete.side_effect = self.guided_response
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        batch, _ = guided.queue_run(self.problem, self.actor)
        with mock.patch.object(guided, "get_provider", return_value=provider):
            with mock.patch.object(guided, "judge_attempt", return_value=passed):
                guided.run_queued(batch.pk)
        return batch.proposals.get(field_group=FieldGroup.SOLUTION)

    def judge(self, solution, results):
        with mock.patch.object(
            verification, "check_candidate", side_effect=results
        ) as judge:
            verification.check_subtask_programs(solution)
        solution.refresh_from_db()
        return judge


class SubtaskJudgingTest(SubtaskDraftMixin, autonomy.AutonomyBase):
    def test_draft_never_contains_unjudged_subtask_code(self):
        solution = self.draft()
        self.assertNotIn("/*brute*/", solution.payload_json["content"])
        self.assertNotIn("subtask_checks", solution.evidence_json)

    def test_cumulative_share_is_required_without_matching_batches(self):
        # Subtask 2 is worth 30% but its program must also cover subtask 1:
        # 30% overall means it only solved subtask 1's tests.
        solution = self.draft()
        judge = self.judge(solution, [partial(35), partial(30)])
        self.assertEqual(judge.call_count, 2)  # the full-limit subtask is not judged
        self.assertEqual(judge.call_args.kwargs["timeout_seconds"], 600)
        checks = solution.evidence_json["subtask_checks"]
        self.assertEqual((checks["0"]["ok"], checks["0"]["need"]), (True, 0.3))
        self.assertEqual((checks["1"]["ok"], checks["1"]["need"]), (False, 0.6))
        # The draft text is never rewritten; the published text adds the
        # passing program.
        self.assertNotIn("/*brute*/", solution.payload_json["content"])
        published = steps.editorial_with_subtasks(
            solution.payload_json, solution.evidence_json
        )
        self.assertIn("/*brute*/", published)
        self.assertNotIn("/*sort*/", published)

    def test_matching_batches_check_each_subtask_exactly(self):
        from judge.models import ProblemTestCase
        from judge.models.submission import SubmissionTestCase

        for order in range(3):
            ProblemTestCase.objects.create(
                dataset=self.problem, order=order, type="S", is_pretest=False
            )

        def submission(passing):
            sub = Submission.objects.create(
                problem=self.problem,
                user=self.actor,
                language=Language.objects.get(key="CPP17"),
                status="D",
                result="WA",
            )
            for batch in (1, 2, 3):
                SubmissionTestCase.objects.create(
                    submission=sub,
                    case=batch,
                    batch=batch,
                    status="AC" if batch in passing else "WA",
                    points=1,
                    total=1,
                )
            return {"submission": sub}

        # An independent subtask 2 program passes batch 2 only (33% overall),
        # which the cumulative rule would reject.
        solution = self.draft()
        self.judge(
            solution,
            [
                partial(33, fields=submission({1})),
                partial(33, fields=submission({2})),
            ],
        )
        checks = solution.evidence_json["subtask_checks"]
        self.assertEqual(
            [(checks[i]["rule"], checks[i]["ok"]) for i in ("0", "1")],
            [("batch", True), ("batch", True)],
        )
        self.assertFalse(Submission.objects.exists())  # judge runs cleaned up

    def test_wrong_batch_fails_even_with_enough_points(self):
        from judge.models import ProblemTestCase
        from judge.models.submission import SubmissionTestCase

        for order in range(3):
            ProblemTestCase.objects.create(
                dataset=self.problem, order=order, type="S", is_pretest=False
            )
        sub = Submission.objects.create(
            problem=self.problem,
            user=self.actor,
            language=Language.objects.get(key="CPP17"),
            status="D",
            result="WA",
        )
        for batch in (1, 2, 3):
            SubmissionTestCase.objects.create(
                submission=sub,
                case=batch,
                batch=batch,
                status="AC" if batch == 3 else "WA",
                points=1,
                total=1,
            )
        solution = self.draft()
        self.judge(solution, [partial(40, fields={"submission": sub}), partial(0)])
        self.assertFalse(solution.evidence_json["subtask_checks"]["0"]["ok"])

    def test_compile_errors_are_final_failures(self):
        solution = self.draft()
        self.judge(solution, [partial(0, reason="CE"), partial(0, reason="CE")])
        self.assertEqual(
            {k: v["ok"] for k, v in solution.evidence_json["subtask_checks"].items()},
            {"0": False, "1": False},
        )
        self.assertNotIn(
            "/*brute*/",
            steps.editorial_with_subtasks(
                solution.payload_json, solution.evidence_json
            ),
        )

    def test_judge_outages_are_retried_not_recorded(self):
        solution = self.draft()
        for result in (
            partial(0, reason="judge_error", level=VerificationLevel.UNKNOWN),
            partial(0, reason="judge_unavailable", level=VerificationLevel.UNKNOWN),
            partial(0, reason="tests_changed"),
        ):
            with self.subTest(reason=result[1]["reason"]):
                with self.assertRaises(verification.SubtaskJudgeUnavailable):
                    self.judge(solution, [result])
                self.assertNotIn("subtask_checks", solution.evidence_json)

    def test_policy_waits_for_subtask_judging_unless_disabled(self):
        from judge.standardization import policy

        solution = self.draft()
        self.enterContext(mock.patch.object(policy, "thresholds_for", return_value={}))
        ev = policy.Evaluation("v", solution.pk, solution.field_group)
        policy._cond_validators(ev, mock.Mock(), solution, self.problem)
        self.assertEqual(
            ev.conditions["validators"], (False, "subtask programs not judged yet")
        )
        with override_settings(STANDARDIZATION_VERIFY_SUBTASK_CODE=False):
            judge = self.judge(solution, [])
        judge.assert_not_called()
        self.assertEqual(solution.evidence_json["subtask_checks"], {})
        self.assertEqual(solution.evidence_json["subtask_checks_skipped"], "disabled")
        self.assertNotIn("/*brute*/", solution.payload_json["content"])
        ev = policy.Evaluation("v", solution.pk, solution.field_group)
        policy._cond_validators(ev, mock.Mock(), solution, self.problem)
        self.assertNotEqual(
            ev.conditions.get("validators"), (False, "subtask programs not judged yet")
        )

    def test_any_full_score_record_schedules_the_subtask_check_once(self):
        solution = self.draft()
        full = {"reason": "full_score", "case_points": 1, "case_total": 1}
        with mock.patch("judge.tasks.standardization.enqueue_subtask_check") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                verification.record_candidate(
                    solution, VerificationLevel.CURRENT_TESTS_PASSED, full, {}
                )
            delay.assert_called_once_with(solution.pk)
            self.judge(solution, [partial(35), partial(70)])
            with self.captureOnCommitCallbacks(execute=True):
                verification.record_candidate(
                    solution, VerificationLevel.CURRENT_TESTS_PASSED, full, {}
                )
            delay.assert_called_once()  # already checked: not scheduled again

    @override_settings(STANDARDIZATION_SUBTASK_PROGRAMS_PER_TASK=None)
    def test_task_skips_when_full_program_is_not_current(self):
        from judge.tasks.standardization import check_subtask_programs_task

        solution = self.draft()
        result = check_subtask_programs_task(solution.pk)
        self.assertEqual(result["skipped"], "full_program_not_current")
        with mock.patch(
            "judge.standardization.verification.current_full_verification",
            return_value=True,
        ), mock.patch.object(
            verification, "check_candidate", side_effect=[partial(35), partial(70)]
        ):
            result = check_subtask_programs_task(solution.pk)
        self.assertEqual(result["kept"], 2)
        self.assertEqual(check_subtask_programs_task(solution.pk)["skipped"], "done")


@override_settings(STANDARDIZATION_STAFF_SUBMISSION_REFERENCES=True)
class StaffReferenceTest(autonomy.AutonomyBase):
    def submit(self, profile, source):
        language = Language.objects.get(key="CPP17")
        submission = Submission.objects.create(
            problem=self.problem,
            user=profile,
            language=language,
            status="D",
            result="AC",
            points=1,
            case_points=1,
            case_total=1,
        )
        SubmissionSource.objects.create(submission=submission, source=source)
        return submission

    def test_admin_code_is_a_reference_but_student_code_is_not(self):
        from django.contrib.auth import get_user_model

        from judge.models import Profile

        student_user = get_user_model().objects.create_user(
            "student-x", "s@x.com", "pw"
        )
        student = Profile.objects.create(
            user=student_user, language=Language.objects.get(key="CPP17")
        )
        self.submit(student, "int main(){/*student*/}")
        admin = self.submit(self.actor, "int main(){/*admin*/}")
        found = list(guided.staff_submissions(self.problem))
        self.assertEqual(
            [(r.kind, r.id) for r in found], [("staff_submission", admin.pk)]
        )
        with override_settings(STANDARDIZATION_STAFF_SUBMISSION_REFERENCES=False):
            self.assertEqual(list(guided.staff_submissions(self.problem)), [])
        self.assertIn(
            admin.pk,
            [r.id for r in guided.references(self.problem, None, self.actor)],
        )

    def test_problem_author_counts_as_staff(self):
        from django.contrib.auth import get_user_model

        from judge.models import Profile

        user = get_user_model().objects.create_user("author-x", "a@x.com", "pw")
        author = Profile.objects.create(
            user=user, language=Language.objects.get(key="CPP17")
        )
        Problem.objects.get(pk=self.problem.pk).authors.add(author)
        mine = self.submit(author, "int main(){/*author*/}")
        self.assertEqual(
            [r.id for r in guided.staff_submissions(self.problem)], [mine.pk]
        )
