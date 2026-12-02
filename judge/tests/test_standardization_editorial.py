"""Owner's editorial template (std_prompts_v6): layout, judged subtask code,
staff references and the policy gate."""

import json
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from judge.models import Language, Problem
from judge.models.submission import Submission, SubmissionSource
from judge.standardization import existing, guided, prompts, steps, verification
from judge.standardization.enums import FieldGroup, ProposalStatus, VerificationLevel
from judge.tests import test_standardization_autonomy as autonomy

GUIDES = [
    {
        "title": "Subtask 1",
        "limits": "$n \\le 1000$",
        "percent": 30,
        "idea": "Duyệt mọi cặp.",
        "complexity": "$O(n^2)$ thời gian, $O(n)$ bộ nhớ.",
        "cpp_code": "int main(){/*brute*/}",
    },
    {
        "title": "Subtask 2",
        "limits": "$n \\le 10^5$",
        "percent": 30,
        "idea": "Sắp xếp rồi hai con trỏ.",
        "complexity": "$O(n \\log n)$.",
        "cpp_code": "int main(){/*sort*/}",
    },
    {
        "title": "Subtask 3",
        "limits": "Không có ràng buộc thêm",
        "percent": 40,
        "idea": "Lời giải đầy đủ bên dưới.",
        "complexity": "$O(n)$.",
        "cpp_code": "",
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
            "Khoảng **1300** theo thang Codeforces (ước lượng, khoảng 1200–1400).",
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
        self.assertIn("### Subtask 1 — chưa chấm", content)
        self.assertTrue(guided.complete_editorial(SimpleNamespace(content=content)))
        self.assertTrue(existing.editorial_is_complete(content))

    def test_judged_subtask_code_is_kept_only_when_it_passed(self):
        checks = {"0": {"ok": True}, "1": {"ok": False}}
        content = steps.render_guided_editorial(PAYLOAD, checks)
        self.assertIn("/*brute*/", content)
        self.assertNotIn("/*sort*/", content)
        self.assertNotIn("chưa chấm", content)
        self.assertIn("/*full*/", content)

    def test_easy_task_without_subtasks_has_one_program(self):
        payload = {**PAYLOAD, "subtask_guides": [], "key_observations": []}
        content = steps.render_guided_editorial(payload)
        self.assertEqual(content.count("```cpp"), 1)
        self.assertNotIn("| Subtask", content)
        self.assertNotIn("### Nhận xét chính", content)

    def test_guided_prompt_carries_the_template(self):
        self.assertEqual(prompts.PROMPT_VERSION, "std_prompts_v6")
        self.assertIn("EDITORIAL TEMPLATE", prompts.GUIDED_SOLUTION_SYSTEM)
        self.assertIn("cin.tie(nullptr)", prompts.GUIDED_SOLUTION_SYSTEM)
        # The legacy single-step prompt keeps its own contract.
        self.assertNotIn("EDITORIAL TEMPLATE", prompts.SOLUTION_SYSTEM)
        self.assertIn("TEACHING STYLE", prompts.SOLUTION_SYSTEM)


class SubtaskJudgingTest(autonomy.AutonomyBase):
    def guided_response(self, request):
        payload = json.loads(autonomy.AutonomyBase.response(self, request).text)
        payload.update(subtask_guides=GUIDES)
        response = autonomy.AutonomyBase.response(self, request)
        response.text = json.dumps(payload)
        return response

    def run_with_subtasks(self, subtask_results):
        provider = self.provider()
        provider.complete.side_effect = self.guided_response
        passed = mock.Mock(
            level=VerificationLevel.CURRENT_TESTS_PASSED,
            details_json={"reason": "full_score"},
        )
        batch, _ = guided.queue_run(self.problem, self.actor)
        with mock.patch.object(guided, "get_provider", return_value=provider):
            with mock.patch.object(guided, "judge_attempt", return_value=passed):
                with mock.patch.object(
                    verification, "check_candidate", side_effect=subtask_results
                ) as judge:
                    guided.run_queued(batch.pk)
        return batch, judge

    def test_only_programs_earning_their_share_are_published(self):
        partial = VerificationLevel.FAILED
        batch, judge = self.run_with_subtasks(
            [
                (
                    partial,
                    {"reason": "partial_score", "case_points": 35, "case_total": 100},
                    {},
                ),
                (
                    partial,
                    {"reason": "partial_score", "case_points": 20, "case_total": 100},
                    {},
                ),
            ]
        )
        self.assertEqual(judge.call_count, 2)  # the full-limit subtask is not judged
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        checks = solution.evidence_json["subtask_checks"]
        self.assertTrue(checks["0"]["ok"])
        self.assertFalse(checks["1"]["ok"])  # 20% < its stated 30%
        content = solution.payload_json["content"]
        self.assertIn("/*brute*/", content)
        self.assertNotIn("/*sort*/", content)
        self.assertEqual(solution.status, ProposalStatus.PENDING_REVIEW)

    def test_compile_errors_and_judge_outages_never_count(self):
        batch, _ = self.run_with_subtasks(
            [
                (VerificationLevel.FAILED, {"reason": "CE"}, {}),
                (VerificationLevel.UNKNOWN, {"reason": "timeout"}, {}),
            ]
        )
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        self.assertEqual(
            {k: v["ok"] for k, v in solution.evidence_json["subtask_checks"].items()},
            {"0": False, "1": False},
        )
        self.assertNotIn("/*brute*/", solution.payload_json["content"])

    def test_policy_waits_for_subtask_judging(self):
        from judge.standardization import policy

        batch, _ = self.run_with_subtasks(
            [
                (
                    VerificationLevel.FAILED,
                    {"reason": "partial_score", "case_points": 40, "case_total": 100},
                    {},
                ),
                (
                    VerificationLevel.FAILED,
                    {"reason": "partial_score", "case_points": 60, "case_total": 100},
                    {},
                ),
            ]
        )
        solution = batch.proposals.get(field_group=FieldGroup.SOLUTION)
        evidence = dict(solution.evidence_json)
        evidence.pop("subtask_checks")
        type(solution).objects.filter(pk=solution.pk).update(evidence_json=evidence)
        solution.refresh_from_db()
        self.enterContext(mock.patch.object(policy, "thresholds_for", return_value={}))
        ev = policy.Evaluation("v", solution.pk, solution.field_group)
        policy._cond_validators(ev, mock.Mock(), solution, self.problem)
        self.assertEqual(
            ev.conditions["validators"], (False, "subtask programs not judged yet")
        )

    def test_disabled_judging_leaves_programs_marked_unjudged(self):
        with override_settings(STANDARDIZATION_VERIFY_SUBTASK_CODE=False):
            batch, judge = self.run_with_subtasks([])
        judge.assert_not_called()
        content = batch.proposals.get(field_group=FieldGroup.SOLUTION).payload_json[
            "content"
        ]
        self.assertIn("— chưa chấm", content)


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
