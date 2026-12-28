"""What people read on the pages: keys, answers, blanks and places in words."""

from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import QuizPaperBankItem
from judge.tests.test_quiz_after_assign import AfterAssignCase
from judge.tests.test_quiz_bank_editor import QUESTION, paper
from judge.utils.quiz_paper_import import key_label, open_key_list, parse_markdown
from judge.views.quiz_paper import _answer_label, place_state, show_blanks

MATCH = {
    "id": "1",
    "kind": "MT",
    "points": "1",
    "body": "Ghép",
    "options": [{"id": "a", "text": "Việt Nam"}, {"id": "b", "text": "Pháp"}],
    "targets": [{"id": "x", "text": "Hà Nội"}, {"id": "y", "text": "Paris"}],
    "key": {"a": "x", "b": "y"},
}


class LabelTest(SimpleTestCase):
    def test_keys_are_shown_as_the_texts_themselves(self):
        for question, shown in (
            (MATCH, "Việt Nam → Hà Nội; Pháp → Paris"),
            ({"kind": "TG", "key": {"a": True, "b": False}}, "a) Đúng, b) Sai"),
            ({"kind": "NU", "key": "-2.5"}, "-2,5"),
            (
                {
                    "kind": "OR",
                    "options": [{"id": "a", "text": "2"}, {"id": "b", "text": "1"}],
                    "key": ["b", "a"],
                },
                "1 → 2",
            ),
            (QUESTION, "B"),
            ({"kind": "MC", "options": []}, ""),
        ):
            self.assertEqual(key_label(question), shown)

    def test_a_matching_answer_names_both_sides(self):
        variants = {"options": ["a", "b"]}
        self.assertEqual(
            _answer_label(MATCH, {"b": "x"}, variants),
            "Pháp → Hà Nội",
        )
        self.assertEqual(_answer_label(MATCH, {}, variants), "")

    def test_blanks_have_a_number_where_nothing_is_typed(self):
        self.assertEqual(
            show_blanks("<p>Là [[1]] và [[2]]</p>"), "<p>Là ____ (1) và ____ (2)</p>"
        )

    def test_a_place_says_whether_it_is_open(self):
        now = timezone.now()
        hour = timedelta(hours=1)

        def state(**values):
            row = {"open": True, "contest_id": None, "open_at": None, "close_at": None}
            return place_state(SimpleNamespace(**{**row, **values}), now)

        def contest(start, end):
            place = SimpleNamespace(start_time=start, end_time=end)
            return {"contest_id": 1, "contest": SimpleNamespace(contest=place)}

        self.assertEqual(state(), "Đang mở")
        self.assertEqual(state(open=False), "Ngừng giao")
        self.assertEqual(state(open_at=now + hour), "Chưa mở")
        self.assertEqual(state(close_at=now - hour), "Đã đóng")
        self.assertEqual(state(**contest(now + hour, now + 2 * hour)), "Chưa mở")
        self.assertEqual(state(**contest(now - hour, now + hour)), "Đang mở")
        self.assertEqual(state(**contest(now - 2 * hour, now - hour)), "Đã đóng")


class PageTest(AfterAssignCase):
    def test_assigned_places_come_before_the_form(self):
        page = self.client.get(self.route("edit"))
        self.assertContains(page, "Giao đề này cho")
        self.assertNotContains(page, "Giao thêm nơi khác")
        self.assign()
        body = self.client.get(self.route("edit")).content.decode()
        self.assertLess(body.index("Đã giao ("), body.index("Giao thêm nơi khác"))

    def test_the_bank_list_names_the_kind_and_says_when_it_is_cut(self):
        data = paper(QUESTION)
        QuizPaperBankItem.objects.bulk_create(
            QuizPaperBankItem(
                owner=self.author.profile, title=f"Câu {i}", kind="MC", data=data
            )
            for i in range(100)
        )
        shown = self.client.get(self.route("bank")).json()
        self.assertEqual((len(shown["items"]), shown["more"]), (100, False))
        self.assertEqual(shown["items"][0]["kind"], "Chọn một đáp án")
        QuizPaperBankItem.objects.create(
            owner=self.author.profile, title="Câu nữa", kind="", data=data
        )
        shown = self.client.get(self.route("bank")).json()
        self.assertEqual((len(shown["items"]), shown["more"]), (100, True))
        # The list only takes questions; removing one belongs to the bank itself.
        item = QuizPaperBankItem.objects.first()
        self.post_json("bank", {"action": "remove", "source": "paper", "id": item.pk})
        self.assertTrue(QuizPaperBankItem.objects.filter(pk=item.pk).exists())

    def test_the_correction_log_uses_the_number_of_the_question(self):
        delivery = self.assign()
        self.finish(self.start(delivery), {"A/A01": ["b"]})
        draft = self.set_key("A/A01", key=["b"])
        page = self.client.post(
            reverse("paper_regrade", args=[self.quiz.code]),
            {
                "action": "apply",
                "reason": "nhập nhầm",
                "revision": draft.revision,
                "question": ["A/A01"],
                "mode_A/A01": "new",
            },
            follow=True,
        )
        self.assertContains(page, "câu 1: A → B")
        self.assertNotContains(page, "câu A/A01")

    def test_stopping_a_lesson_place_says_what_happens_to_the_marks(self):
        delivery = self.assign()
        session = self.finish(self.start(delivery), {"A/A01": ["a"]})
        self.assertContains(
            self.client.get(self.route("edit")), "điểm không tính vào sổ"
        )
        state = reverse("paper_delivery_state", args=[self.quiz.code, delivery.pk])
        result = self.route("result", session.pk)
        self.client.post(state, {"state": "stop"})
        self.client.force_login(self.student)
        self.assertContains(self.client.get(result), "Đề đang ngừng giao")
        self.client.force_login(self.author)
        self.client.post(state, {"state": "open"})
        self.client.force_login(self.student)
        page = self.client.get(result)
        self.assertNotContains(page, "Đề đang ngừng giao")
        self.assertContains(page, "5,00 / 10,00 điểm")


class AnswerListAtTheEndTest(SimpleTestCase):
    """A list of answers never ends up inside a choice that students read."""

    exam = "Câu 1. 2+3=?\nA. 4\nB. 5\nCâu 2. 2+4=?\nA. 6\nB. 7\n"

    def read(self, text):
        data = parse_markdown(text)
        return [
            q for s in data["sections"] for g in s["groups"] for q in g["questions"]
        ]

    def test_heading_and_answers_on_one_line(self):
        for tail in (
            "Bảng đáp án: 1B 2A",
            "**BẢNG ĐÁP ÁN:** 1.B 2.A",
            "Bảng đáp án\n1B 2A",
            "Đáp án: 1B 2A",
            "Đáp án 1-B, 2-A",
            "Answer key: 1.B 2.A",
            "Answer key\n1.B 2.A",
            "Hướng dẫn chấm\n1B 2A",
        ):
            with self.subTest(tail=tail):
                found = self.read(self.exam + tail)
                self.assertEqual([q["key"] for q in found], [["b"], ["a"]])
                self.assertEqual([o["text"] for o in found[1]["options"]], ["6", "7"])

    def test_answer_of_the_last_question_stays_its_own(self):
        text = (
            "Câu 1. 2+3=?\nA. 4\nB. 5\nĐáp án: B\n"
            "Câu 2. Ghép cặp\nLoại: Ghép cặp\nA. một\nB. hai\n"
            "Đích X: 1\nĐích Y: 2\nĐáp án: a=x, b=y"
        )
        self.assertEqual(self.read(text)[1]["key"], {"a": "x", "b": "y"})
        partial = "Đáp án: 1B 2A 3C"
        self.assertEqual(open_key_list(self.exam + partial), self.exam + partial)
