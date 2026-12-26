"""AI help: blind solving, safe proposals, limits. No network is used."""

import io
import json
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from PIL import Image

from judge.models import LLMUsageLedger
from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_ai
from judge.utils.quiz_paper import PaperError
from judge.views.quiz_paper import _save_image
from llm_service.providers.base import LLMProviderError, LLMResponse, LLMUsage


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(
            text=json.dumps(answer),
            provider="openrouter",
            model=request.model,
            usage=LLMUsage(10, 5),
            cost_usd=Decimal("0.001"),
        )


def solved(*answers, confidence="high", issues=()):
    return {
        "reasoning": "r",
        "answers": list(answers),
        "confidence": confidence,
        "issues": list(issues),
    }


def judged(verdict, answer="", answers=(), issues=()):
    return {
        "reasoning": "j",
        "answers": list(answers),
        "verdict": verdict,
        "correct_answer": answer,
        "issues": list(issues),
    }


def question(kind="MC", **extra):
    base = {
        "id": "1",
        "kind": kind,
        "points": "1",
        "body": "2 + 3 = ?",
        "options": [{"id": x, "text": t} for x, t in zip("abcd", "4567")],
        "key": ["b"],
        "explanation": "",
    }
    return {**base, **extra}


@override_settings(
    OPENROUTER_API_KEY="test", QUIZ_AI_ENABLED=True, QUIZ_AI_USD_PER_DAY=5
)
@override_settings(QUIZ_JOBS_ASYNC=False)
class QuizAITest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def setUp(self):
        cache.clear()
        self.client.force_login(self.author)

    def run_with(self, fake, call, *args):
        with patch.object(quiz_ai, "get_provider", return_value=fake):
            return call(*args)

    def review(self, fake, q, load=lambda token: None):
        return self.run_with(fake, quiz_ai.review, q, "", load)

    def test_solver_never_sees_key_or_solution(self):
        q = question("SA", key=[["BIMAT"]], options=[], explanation="BIMAT " * 30)
        fake = Fake(solved("BIMAT"), judged("key_correct"))
        result = self.review(fake, q)
        first = json.dumps(fake.requests[0].user, ensure_ascii=False)
        self.assertNotIn("BIMAT", first + fake.requests[0].system)
        self.assertIn("BIMAT", json.dumps(fake.requests[1].user))
        self.assertEqual(result["verdict"], "agree")

    def test_agreement_costs_one_call(self):
        fake = Fake(solved("B"))
        self.assertEqual(self.review(fake, question())["verdict"], "agree")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(LLMUsageLedger.objects.get().step, "quiz_review")

    def test_wrong_nested_schema_never_reaches_comparison(self):
        for change in (
            {"answers": "B"},
            {"confidence": "certain"},
            {"issues": [{"message": "x"}]},
            {"extra": True},
        ):
            with self.subTest(change=change), self.assertRaisesMessage(
                PaperError, "sai cấu trúc"
            ):
                self.review(Fake({**solved("B"), **change}), question())

    def test_answer_contract_rejects_prose_unknown_boolean_and_bad_counts(self):
        samples = [
            (question(), ["The answer is B"]),
            (question(), ["A", "B"]),
            (question("TF", key=["false"]), ["unknown"]),
            (question("TF", key=["false"]), ["Sai", "Đúng"]),
            (question("OR", key=list("abcd")), ["0", "1", "2", "3"]),
            (question("OR", key=list("abcd")), ["1", "1", "2", "3"]),
            (question("SA", key=[["a"]], options=[]), ["a", "b"]),
            (question("FB", key=[["a"], ["b"]], body="[[1]] [[2]]", options=[]), ["a"]),
        ]
        for q, values in samples:
            with self.subTest(kind=q["kind"], values=values):
                self.assertIsNone(quiz_ai._student(q, values))
                self.assertFalse(quiz_ai._agrees(q, values))

    def test_unclear_second_verdict_is_never_green(self):
        q = question(explanation="Lời giải cần kiểm tra. " * 10)
        result = self.review(Fake(solved("B"), judged("unclear")), q)
        self.assertEqual(result["verdict"], "unclear")

    def test_missing_key_proposal_is_checked_without_exposing_first_answer(self):
        q = question(key=None)
        fake = Fake(solved("B"), solved("B"))
        result = self.review(fake, q)
        self.assertEqual(result["verdict"], "proposed")
        self.assertEqual(result["proposal_key"], ["b"])
        self.assertIsNone(q["key"])
        self.assertNotIn("Người giải độc lập", str(fake.requests[1].user))
        self.assertEqual(fake.requests[1].model, "openai/gpt-6-sol")

    def test_missing_key_disagreement_does_not_propose(self):
        result = self.review(Fake(solved("B"), solved("C")), question(key=None))
        self.assertEqual(result["verdict"], "unclear")
        self.assertIsNone(result["proposal_key"])

    def test_missing_answer_proposals_validate_all_machine_graded_kinds(self):
        options = [{"id": x, "text": x.upper()} for x in "abcd"]
        cases = [
            (question("MC", key=None), ["B"], ["b"]),
            (question("MA", key=None), ["A", "C"], ["a", "c"]),
            (question("TF", key=None), ["Sai"], ["false"]),
            (
                question("TG", options=options, key=None),
                ["Đúng", "Sai", "Đúng", "Sai"],
                dict(zip("abcd", [True, False, True, False])),
            ),
            (
                question(
                    "MT",
                    options=options[:2],
                    targets=[{"id": "x", "text": "One"}, {"id": "y", "text": "Two"}],
                    key=None,
                ),
                ["A", "B"],
                {"a": "x", "b": "y"},
            ),
            (question("SA", options=[], key=None), ["Hà Nội"], [["Hà Nội"]]),
            (
                question("FB", options=[], body="[[1]] và [[2]]", key=None),
                ["3", "4"],
                [["3"], ["4"]],
            ),
            (question("NU", options=[], key=None, decimals=2), ["0.50"], "0.50"),
        ]
        order = question("OR", options=options, key=None)
        shown = [o["id"] for o in quiz_ai._orders(order, "1")[0]]
        cases.append((order, [str(shown.index(x) + 1) for x in "abcd"], list("abcd")))
        for q, answers, expected in cases:
            with self.subTest(kind=q["kind"]):
                if q["kind"] == "MT":
                    left, right = quiz_ai._orders(q, q["id"])
                    ids = [item["id"] for item in right]
                    answers = [
                        quiz_ai.LETTERS[ids.index(expected[item["id"]])]
                        for item in left
                    ]
                result = self.review(Fake(solved(*answers), solved(*answers)), q)
                self.assertEqual(result["verdict"], "proposed")
                self.assertEqual(result["proposal_key"], expected)
                self.assertIsNone(q["key"])

    def test_free_audit_groups_missing_conversion_and_structure(self):
        q = question(
            "SA",
            key=None,
            body="- **(a)** X\n- **(b)** Y",
            import_issues=["Đối chiếu nguồn"],
        )
        with patch.object(
            quiz_ai, "get_provider", side_effect=AssertionError("No API")
        ):
            self.assertEqual(
                {i["code"] for i in quiz_ai.audit(q)},
                {"missing", "source", "multipart"},
            )
            draft = self.quiz.paper_draft
            draft.data = {
                "sections": [
                    {
                        "id": "I",
                        "title": "I",
                        "groups": [{"id": "g1", "questions": [q]}],
                    }
                ]
            }
            draft.save()
            response = self.client.get(self.route("import_review"))
            self.assertContains(response, "Xem và sửa đề")
            self.assertEqual(response.context_data["autocheck"]["missing"], 1)

    def test_multiple_parts_cannot_be_squeezed_into_one_short_answer(self):
        q = question("SA", options=[], key=None, body="Tính:\n(a) 2+3\n(b) 3+4")
        fake = Fake(solved("5; 7"))
        result = self.review(fake, q)
        self.assertEqual(result["verdict"], "unclear")
        self.assertNotIn("proposal_key", result)
        self.assertEqual(len(fake.requests), 0)
        self.assertEqual(result["cost"], "0")
        q["body"] = "Tính:\n- **(a)** 2+3\n- **(b)** 3+4"
        self.assertEqual(self.review(Fake(), q)["verdict"], "unclear")

    def test_unavailable_picture_or_audio_cannot_be_approved(self):
        token = "11111111-1111-1111-1111-111111111111"
        for body in (
            f"Xem ![H](asset:{token})",
            "Xem ![H](https://example.com/x.png)",
            "Xem [HÌNH TIKZ 1]",
        ):
            result = self.review(Fake(solved("B")), question(body=body))
            self.assertEqual(result["verdict"], "unclear")
        with patch.object(quiz_ai, "get_provider", return_value=Fake(solved("B"))):
            result = quiz_ai.review(
                question(), "Listening", lambda _: None, audio_missing=True
            )
        self.assertEqual(result["verdict"], "unclear")

    def test_model_reported_error_prevents_agreement(self):
        issue = {
            "field": "body",
            "severity": "error",
            "message": "Thiếu dữ kiện",
            "suggestion": "Bổ sung",
        }
        result = self.review(
            Fake(solved("B", issues=[issue]), judged("unclear")), question()
        )
        self.assertEqual(result["verdict"], "unclear")

    def test_specialist_can_reject_a_false_alarm_from_first_model(self):
        issue = {
            "field": "body",
            "severity": "error",
            "message": "Thiếu dữ kiện",
            "suggestion": "Bổ sung",
        }
        fake = Fake(solved("B", issues=[issue]), judged("key_correct"))
        result = self.review(fake, question())
        self.assertEqual(result["verdict"], "key_ok")
        self.assertFalse(result["issues"])
        self.assertEqual(result["reasoning"], "j")
        self.assertEqual(fake.requests[1].model, "openai/gpt-6-sol")

    def test_format_safe_flag_detects_changed_math_and_question_shape(self):
        source = "Câu 1. Tính $-2 + 3$\nLoại: Đáp số\nĐáp án: 1\nĐiểm: 2"
        self.assertTrue(self.mend(source, source)[0]["safe"])
        for changed in (
            source.replace("-2", "2"),
            source.replace("+", "-"),
            source.replace("Điểm: 2", "Điểm: 3"),
            source.replace("Câu 1", "Câu 2"),
        ):
            self.assertFalse(self.mend(changed, source)[0]["safe"])

    def test_notes_or_unparsed_source_are_not_bulk_safe(self):
        fake = Fake(
            {
                "text": "Câu 1. Tính 1\nLoại: Đáp số\nĐáp án: 1",
                "notes": ["Cần xác minh nguồn"],
            },
            {
                "text": "Câu 1. Tính 1\nLoại: Đáp số\nĐáp án: 1",
                "notes": ["Cần xác minh nguồn"],
            },
        )
        result = self.run_with(fake, quiz_ai.mend, "đề chưa đọc được")
        self.assertFalse(result["safe"])

    def test_formatter_retries_once_from_original_when_checks_fail(self):
        source = "Câu 1. Tính $-2+3$\nA. 0\nB. 1\nĐáp án: B"
        wrong = source.replace("B. 1", "B. 9")
        fake = Fake({"text": wrong, "notes": []}, {"text": source, "notes": []})
        result = self.run_with(fake, quiz_ai.mend, source)
        self.assertTrue(result["safe"])
        self.assertTrue(result["retried"])
        self.assertEqual(result["text"], source)
        self.assertEqual(result["cost"], "0.002")
        self.assertIn(source, fake.requests[1].user)
        self.assertNotIn("B. 9", fake.requests[1].user)
        self.assertEqual(len(fake.requests), 2)

    def test_failed_retry_keeps_original_warning_and_never_becomes_bulk_safe(self):
        source = "Câu 1. Chọn\nA. 0\nB. 1\nĐáp án: B"
        fake = Fake(
            {"text": source.replace("Đáp án: B", "Đáp án: A"), "notes": []},
            LLMProviderError("quota", "limit"),
        )
        result = self.run_with(fake, quiz_ai.mend, source)
        self.assertFalse(result["safe"])
        self.assertTrue(any("Đáp án khác" in w for w in result["warnings"]))
        self.assertTrue(any("Chưa tự sửa lại" in w for w in result["warnings"]))

    def test_format_cannot_drop_shared_passage_while_retaining_questions(self):
        source = "Ngữ liệu: Lan goes to school by bus.\nCâu 1. How does Lan go to school?\nA. Bike\nB. Bus\nĐáp án: B\nHết ngữ liệu"
        changed = source.replace("Ngữ liệu: Lan goes to school by bus.\n", "").replace(
            "\nHết ngữ liệu", ""
        )
        result, _ = self.mend(changed, source)
        self.assertFalse(result["safe"])
        self.assertTrue(any("Ngữ liệu" in w for w in result["warnings"]))

    def test_disagreement_goes_to_the_stronger_model(self):
        fake = Fake(solved("C"), judged("key_wrong", "C"))
        result = self.review(fake, question())
        self.assertEqual((result["verdict"], result["answer"]), ("key_wrong", "C"))
        self.assertEqual(fake.requests[1].model, "openai/gpt-6-sol")

    def test_wrong_key_is_named_and_the_new_key_needs_both_models(self):
        said = {
            "field": "answer",
            "severity": "error",
            "message": "Đáp án của đề sai",
            "suggestion": "",
        }
        fake = Fake(solved("C"), judged("key_wrong", "C", ["C"], [said]))
        result = self.review(fake, question())
        self.assertEqual(result["verdict"], "key_wrong")
        self.assertEqual(result["proposal_key"], ["c"])
        self.assertEqual((result["answer"], result["issues"]), ("C", []))
        # The second model solved it differently: nothing is proposed.
        other = self.review(
            Fake(solved("C"), judged("key_wrong", "D", ["D"])), question()
        )
        self.assertNotIn("proposal_key", other)
        # A real flaw of the question still blocks the new key.
        flaw = {**said, "field": "options", "message": "Hai phương án đúng"}
        blocked = self.review(
            Fake(solved("C"), judged("key_wrong", "C", ["C"], [flaw])), question()
        )
        self.assertEqual(blocked["verdict"], "unclear")
        self.assertNotIn("proposal_key", blocked)

    def test_blanks_that_were_right_keep_their_other_forms(self):
        q = question(
            "FB",
            options=[],
            body="[[1]] [[2]]",
            key=[["is"], ["has lived", "has been living"]],
        )
        fake = Fake(
            solved("was", "has lived"),
            judged("key_wrong", answers=["was", "has lived / has been living"]),
        )
        self.assertEqual(
            self.review(fake, q)["proposal_key"],
            [["was"], ["has lived", "has been living"]],
        )

    def test_answers_listed_in_one_string_or_with_labels_are_read(self):
        items = [{"id": x, "text": x} for x in "abcd"]
        order = question("OR", options=items, key=list("abcd"))
        ids = [o["id"] for o in quiz_ai._orders(order, "1")[0]]
        for text in ("2, 1, 4, 3", "2 – 1 – 4 – 3", "2 1 4 3"):
            with self.subTest(text=text):
                self.assertEqual(
                    quiz_ai._student(order, [text]), [ids[i] for i in (1, 0, 3, 2)]
                )
        many = question("MA", key=["a", "b"])
        self.assertEqual(quiz_ai._student(many, ["A, B"]), ["a", "b"])
        self.assertIsNone(quiz_ai._student(many, ["A and B are right"]))
        truth = question("TG", options=items, key=dict.fromkeys("abcd", True))
        self.assertEqual(
            quiz_ai._student(truth, ["a) Đúng", "b) Sai", "c) Đúng", "d) Sai"]),
            {"a": True, "b": False, "c": True, "d": False},
        )
        self.assertIsNone(
            quiz_ai._student(truth, ["b) Đúng", "a) Sai", "c) Đúng", "d) Sai"])
        )

    def test_a_blocked_model_is_not_reported_as_a_bad_key(self):
        blocked = LLMProviderError(
            "credentials", "This model is not available in your region."
        )
        with self.assertRaisesMessage(PaperError, "khu vực đặt máy chủ"):
            self.review(Fake(blocked), question())
        with self.assertRaisesMessage(PaperError, "không còn"):
            self.review(Fake(LLMProviderError("provider", "http 404")), question())

    def test_check_command_asks_both_models_from_this_server(self):
        fake = Fake(solved("2"), solved("3"))
        out = io.StringIO()
        with patch.object(quiz_ai, "get_provider", return_value=fake):
            with self.assertRaises(CommandError):
                call_command("quiz_ai_check", stdout=out)
        self.assertIn("gpt-6-luna · dùng được", out.getvalue())
        self.assertIn("gpt-6-sol · gọi được nhưng đọc hình sai", out.getvalue())
        self.assertTrue(fake.requests[0].user[1]["image_url"]["url"])
        with override_settings(QUIZ_AI_ENABLED=False), self.assertRaises(CommandError):
            call_command("quiz_ai_check", stdout=out)

    def test_answer_list_at_the_end_is_checked_instead_of_warned_about(self):
        source = (
            "SỞ GD&ĐT    ĐỀ KIỂM TRA 15 PHÚT\nTrang 1/2\n"
            "Câu 1. 2 + 3 = ? A. 4 B. 5\nCâu 2. 2 + 4 = ? A. 6 B. 7\n"
            "Bảng đáp án: 1B 2A"
        )
        good = (
            "Câu 1. 2 + 3 = ?\nLoại: Chọn một\nA. 4\nB. 5\nĐáp án: B\n"
            "Câu 2. 2 + 4 = ?\nLoại: Chọn một\nA. 6\nB. 7\nĐáp án: A"
        )
        result, fake = self.mend(good, source)
        self.assertEqual(result["warnings"], [])
        self.assertTrue(result["safe"])
        self.assertEqual(len(fake.requests), 1)
        result, fake = self.mend(good.replace("Đáp án: A", "Đáp án: B"), source)
        self.assertIn("Đáp án khác bảng đáp án cuối đề ở câu: 2", result["warnings"])
        self.assertFalse(result["safe"])
        self.assertEqual(len(fake.requests), 2)

    def test_empty_first_answer_is_asked_again_from_the_other_model(self):
        source = "Câu 1. Chọn\nA. 0\nB. 1\nĐáp án: B"
        fake = Fake({"text": "", "notes": []}, {"text": source, "notes": []})
        self.assertTrue(self.run_with(fake, quiz_ai.mend, source)["safe"])
        self.assertEqual(
            [r.model for r in fake.requests], ["openai/gpt-6-luna", "openai/gpt-6-sol"]
        )
        empty = {"text": "", "notes": []}
        with self.assertRaisesMessage(PaperError, "kết quả trống"):
            self.run_with(Fake(empty, empty), quiz_ai.mend, source)

    def test_new_answers_ask_the_teacher_without_a_second_paid_try(self):
        source = "Câu 1. Tính 2 + 3. ĐS: 5"
        result, fake = self.mend("Câu 1. Tính 2 + 3.\nLoại: Đáp số\nĐáp án: 5", source)
        self.assertFalse(result["safe"])
        self.assertTrue(any("Đáp án mới thêm" in w for w in result["warnings"]))
        self.assertEqual(len(fake.requests), 1)

    def test_same_value_in_another_form_is_not_an_error(self):
        q = question("NU", key="0.5", options=[])
        self.assertEqual(self.review(Fake(solved("0,50")), q)["verdict"], "agree")
        fake = Fake(solved("1/2"), judged("key_correct"))
        self.assertEqual(self.review(fake, q)["verdict"], "key_ok")

    def test_every_kind_is_compared_in_shown_order(self):
        items = [{"id": f"i{n}", "text": f"m{n}"} for n in range(4)]
        order = question("OR", options=items, key=[i["id"] for i in items])
        shown = [o["id"] for o in quiz_ai._orders(order, "1")[0]]
        right = [str(shown.index(f"i{n}") + 1) for n in range(4)]
        self.assertEqual(self.review(Fake(solved(*right)), order)["verdict"], "agree")
        truth = question(
            "TG", options=items, key={"i0": True, "i1": False, "i2": True, "i3": False}
        )
        fake = Fake(solved("Đúng", "Sai", "Đúng", "Sai"))
        self.assertEqual(self.review(fake, truth)["verdict"], "agree")
        blanks = question("FB", options=[], body="[[1]] [[2]]", key=[["3"], ["6"]])
        fake = Fake(solved("3", "5"), judged("key_correct"))
        self.assertEqual(self.review(fake, blanks)["verdict"], "key_ok")

    def test_pictures_are_attached(self):
        out = io.BytesIO()
        Image.new("RGBA", (9, 9)).save(out, "PNG")
        token = "11111111-1111-1111-1111-111111111111"
        fake = Fake(solved("B"))
        self.review(
            fake,
            question(body=f"Xem ![Hình](asset:{token})"),
            lambda t: out.getvalue() if t == token else None,
        )
        parts = fake.requests[0].user
        self.assertIn("[Ảnh 1]", parts[0]["text"])
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg"))

    def mend(self, answer, text, *args):
        fake = Fake({"text": answer, "notes": []}, {"text": answer, "notes": []})
        return self.run_with(fake, quiz_ai.mend, text, *args), fake

    def test_mend_is_read_back_and_lists_every_risky_change(self):
        source = "Câu 1. 2 + 3 = ?\nA. 4\n*B. 5\nC. 6"
        result, fake = self.mend(source, source, "all", "", "", True)
        self.assertEqual((result["same"], result["warnings"]), (True, []))
        self.assertIn("không thêm dòng Phần", fake.requests[0].system)
        other, _ = self.mend(source.replace("*B", "B").replace("A. 4", "*A. 4"), source)
        self.assertIn("Đáp án khác bản trước ở câu: 1", other["warnings"])
        plain = source.replace("*", "")
        added, _ = self.mend(source, plain)
        self.assertIn("Đáp án mới thêm", added["warnings"][0])
        self.assertEqual(self.mend(source, plain, "key", "", "1B")[0]["warnings"], [])
        moved, _ = self.mend(source.replace("2 + 3", "3 + 2"), plain, "key", "", "1B")
        self.assertIn("Nội dung đề bị đổi ở câu: 1", moved["warnings"])
        lost, _ = self.mend("Câu 2. Khác\nA. 1\nB. 2", source)
        self.assertTrue(any("Mất câu: 1" in w for w in lost["warnings"]))
        self.assertTrue(any("Số không còn" in w for w in lost["warnings"]))
        broken, _ = self.mend("khong co gi", "bai 1 hoi gi")
        self.assertIn("Chưa đúng mẫu", broken["warnings"][-1])
        for target, text in (("xoa", source), ("all", " "), ("all", "x" * 20001)):
            with self.assertRaises(PaperError):
                self.mend(source, text, target)

    def test_mend_keeps_the_request_outside_the_exam_text(self):
        _, fake = self.mend("Câu 1. A", "Câu 1. A", "all", "đổi sang LaTeX", "1 | B")
        user = fake.requests[0].user
        self.assertLess(user.index("đổi sang LaTeX"), user.index("<de>"))
        self.assertIn("<dap_an_rieng>\n1 | B", user)
        body = {"action": "ai", "task": "mend", "text": "Câu 1. A", "target": "all"}
        answer = Fake({"text": "Câu 1. A", "notes": []})
        with patch.object(quiz_ai, "get_provider", return_value=answer):
            self.assertEqual(self.post_json("save", body).status_code, 200)
            self.assertEqual(
                self.post_json("save", {**body, "target": "x"}).status_code, 400
            )

    def test_daily_cap_and_plain_errors(self):
        for code, text in (("credentials", "Khóa AI"), ("quota", "hạn mức")):
            with self.assertRaisesMessage(PaperError, text):
                self.review(Fake(LLMProviderError(code, "secret detail")), question())
        relay = LLMProviderError("invalid_request", "Request path cannot be relayed")
        with self.assertRaisesMessage(PaperError, "Cổng OpenRouter"):
            self.review(Fake(relay), question())
        LLMUsageLedger.objects.create(
            provider="x", model="x", step="quiz_review", cost_usd=Decimal(6)
        )
        fake = Fake()
        with self.assertRaisesMessage(PaperError, "hạn mức AI"):
            self.review(fake, question())
        self.assertFalse(fake.requests)

    def test_view_needs_editor_permission_and_key(self):
        body = {"action": "ai", "task": "review", "question": question()}
        with patch.object(quiz_ai, "get_provider", return_value=Fake(solved("B"))):
            response = self.post_json("save", body)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["verdict"], "agree")
        with override_settings(OPENROUTER_API_KEY=None):
            self.assertEqual(self.post_json("save", body).status_code, 400)
        with override_settings(QUIZ_AI_ENABLED=False):
            self.assertEqual(self.post_json("save", body).status_code, 400)
            self.assertNotContains(self.client.get(self.route("edit")), "data-ai=")
        # A LaTeX build never takes the place of an AI question.
        for i in range(2):
            cache.set(f"quiz-heavy:{i}", 1, 60)
        with patch.object(quiz_ai, "get_provider", return_value=Fake(solved("B"))):
            self.assertEqual(self.post_json("save", body).status_code, 200)
        for i in range(6):
            cache.set(f"quiz-ai-slot:{i}", 1, 60)
        busy = self.post_json("save", body)
        cache.clear()
        self.assertEqual(busy.status_code, 400)
        self.assertIn("đang bận", busy.json()["error"])
        with patch("judge.views.quiz_paper.can_use_ai_features", return_value=False):
            self.assertEqual(self.post_json("save", body).status_code, 403)
        self.client.force_login(self.outside)
        self.assertEqual(self.post_json("save", body).status_code, 403)

    def test_pictures_of_another_paper_are_not_sent(self):
        other = paper_tests.Quiz.objects.create(
            code="foreign", title="x", is_sectioned=True
        )
        out = io.BytesIO()
        Image.new("RGB", (4, 4)).save(out, "PNG")
        token = _save_image(other, out.getvalue())
        fake = Fake(solved("B"))
        with patch.object(quiz_ai, "get_provider", return_value=fake):
            self.post_json(
                "save",
                {
                    "action": "ai",
                    "task": "review",
                    "question": question(body=f"Xem ![H]({token})"),
                },
            )
        self.assertFalse(fake.requests)
