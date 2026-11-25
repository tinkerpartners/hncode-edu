"""AI help: blind solving, safe proposals, limits. No network is used."""

import io
import json
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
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


def judged(verdict, answer=""):
    return {
        "reasoning": "j",
        "verdict": verdict,
        "correct_answer": answer,
        "issues": [],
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


@override_settings(OPENROUTER_API_KEY="test", QUIZ_AI_USD_PER_DAY=5)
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

    def test_disagreement_goes_to_the_stronger_model(self):
        fake = Fake(solved("C"), judged("key_wrong", "C"))
        result = self.review(fake, question())
        self.assertEqual((result["verdict"], result["answer"]), ("key_wrong", "C"))
        self.assertEqual(fake.requests[1].model, "openai/gpt-6-sol")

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

    def tidy(self, answer, q):
        return self.run_with(Fake(answer), quiz_ai.tidy, q)

    def test_tidy_must_keep_pictures_blanks_and_choices(self):
        token = "![Hình](asset:11111111-1111-1111-1111-111111111111)"
        q = question(body=f"a {token} [[1]]")
        good = {
            "body": f"A {token} [[1]]",
            "options": list("4567"),
            "explanation": "",
            "notes": [],
        }
        self.assertFalse(self.tidy(good, q)["numbers_changed"])
        for bad in (
            {**good, "body": "A [[1]]"},
            {**good, "body": f"A {token}"},
            {**good, "options": ["4"]},
            {**good, "body": ""},
        ):
            with self.assertRaises(PaperError):
                self.tidy(bad, q)
        changed = {**good, "body": f"A 12 {token} [[1]]"}
        self.assertTrue(self.tidy(changed, q)["numbers_changed"])

    def mend(self, answer, text, *args):
        fake = Fake({"text": answer, "notes": []})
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
        self.assertEqual(len(fake.requests[0].user), 1)
