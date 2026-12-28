"""Papers are the working unit; the bank and other papers are sources to copy from."""

import json
from copy import deepcopy

from django.test import TestCase
from django.urls import reverse

from judge.models import (
    Quiz,
    QuizPaperAsset,
    QuizPaperBankItem,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperSession,
    QuizQuestion,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_paper_import import parse_markdown
from judge.tests.test_quiz_text import png
from judge.views.quiz_paper import _save_image

SOURCE = """Phần I. Đọc
Ngữ liệu: Bài đọc về con voi
Câu 1. Con gì?
*A. Voi
B. Mèo
Câu 2. Màu gì?
*A. Xám
B. Đỏ
Hết ngữ liệu
Câu 3. Tính một cộng một
Đáp án: 2
"""


class PaperFirstTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    setUp = paper_tests.PaperContestTest.setUp
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def other(self, owner=None):
        quiz = Quiz.objects.create(
            code="other_paper", title="Đề nguồn", is_sectioned=True
        )
        quiz.authors.add(owner or self.quiz.authors.first())
        data = parse_markdown(SOURCE)
        image = _save_image(quiz, png())
        data["sections"][0]["groups"][0]["prompt"] += f"\n![x]({image})"
        data["sections"][0]["groups"][1]["questions"][0]["source"] = {"file": "a.tex"}
        QuizPaperDraft.objects.create(quiz=quiz, data=data)
        return quiz, image

    def get(self, **query):
        return self.client.get(self.route("bank"), {"from": "papers", **query})

    def test_lists_papers_by_title_or_by_the_text_of_a_question(self):
        self.other()
        for q in ("", "Đề nguồn", "con voi", "một cộng"):
            found = [p["code"] for p in self.get(q=q).json()["papers"]]
            self.assertEqual(found, ["other_paper"], q)
        self.assertEqual(self.get(q="không có").json()["papers"], [])

    def test_lists_clusters_and_single_questions_of_one_paper(self):
        self.other()
        shown = self.get(paper="other_paper").json()
        self.assertEqual(
            [(g["label"], g["kind"]) for g in shown["groups"]],
            [("Câu 1–2", "Cụm 2 câu"), ("Câu 3", "Trả lời ngắn")],
        )
        self.assertEqual(
            len(self.get(paper="other_paper", q="cộng").json()["groups"]), 1
        )

    def test_takes_a_copy_with_its_own_pictures(self):
        source, image = self.other()
        before = QuizPaperAsset.objects.filter(quiz=self.quiz).count()
        body = {"action": "load", "source": "draft", "paper": source.code}
        group = self.post_json("bank", {**body, "at": [0, 0]}).json()["group"]
        self.assertEqual(len(group["questions"]), 2)
        self.assertNotIn(image, group["prompt"])
        self.assertEqual(
            QuizPaperAsset.objects.filter(quiz=self.quiz).count(), before + 1
        )
        single = self.post_json("bank", {**body, "at": [0, 1]}).json()["group"]
        self.assertNotIn("source", single["questions"][0])
        self.assertEqual(
            self.post_json("bank", {**body, "at": [0, 9]}).status_code, 400
        )

    def test_other_peoples_papers_stay_hidden(self):
        source, _ = self.other(owner=self.outside.profile)
        self.author.is_superuser = False
        self.author.save()
        self.client.force_login(self.author)
        self.assertEqual(self.get().json()["papers"], [])
        self.assertEqual(self.get(paper=source.code).status_code, 404)
        response = self.post_json(
            "bank",
            {"action": "load", "source": "draft", "paper": source.code, "at": [0, 0]},
        )
        self.assertEqual(response.status_code, 404)

    def test_broken_draft_does_not_break_the_list(self):
        source, _ = self.other()
        source.paper_draft.data = {"sections": [None, {"groups": ["x", {}]}]}
        source.paper_draft.save()
        self.assertEqual(self.get(paper=source.code).json()["groups"], [])
        self.assertEqual(self.get(q="voi").json()["papers"], [])

    def test_bank_is_one_list(self):
        profile = self.quiz.authors.first()
        question = QuizQuestion.objects.create(
            title="Câu lẻ", question_type="SA", content="x"
        )
        question.authors.add(profile)
        for owner, title in ((profile, "Cụm của tôi"), (self.outside.profile, "Kín")):
            QuizPaperBankItem.objects.create(owner=owner, title=title, data={}, kind="")
        url = reverse("question_bank_list")
        page = self.client.get(url)
        self.assertContains(page, "Câu lẻ")
        self.assertContains(page, "Cụm của tôi")
        self.assertNotContains(page, "Kín")
        only = self.client.get(url, {"type": "group"})
        self.assertContains(only, "Cụm của tôi")
        self.assertNotContains(only, "Câu lẻ")
        single = self.client.get(url, {"type": "SA"})
        self.assertContains(single, "Câu lẻ")
        self.assertNotContains(single, "Cụm của tôi")
        self.assertNotContains(self.client.get(url, {"public": "true"}), "Cụm của tôi")
        self.assertContains(self.client.get(url, {"search": "cụm"}), "Cụm của tôi")

    def finished(self, settings):
        draft = parse_markdown(SOURCE)
        group = draft["sections"][0]["groups"][0]
        group["prompt"] += f"\n![x]({_save_image(self.quiz, png())})"
        group["questions"][0]["explanation"] = "Vì có vòi"
        saved = self.post_json(
            "save",
            {
                "action": "prepare",
                "revision": self.quiz.paper_draft.revision,
                "title": self.quiz.title,
                "description": "",
                "settings": settings,
                "paper": deepcopy(draft),
            },
        ).json()
        self.client.post(
            reverse("paper_assign", args=[self.quiz.code]),
            {"target": "practice", "time_limit": 0, "version_id": saved["version_id"]},
        )
        delivery = QuizPaperDelivery.objects.get(practice=self.quiz)
        self.client.post(
            reverse("paper_delivery_begin", args=[self.quiz.code, delivery.pk])
        )
        session = QuizPaperSession.objects.get()
        self.client.post(
            reverse("paper_work", args=[self.quiz.code, session.pk]),
            json.dumps(
                {
                    "revision": 0,
                    "answers": {"I/1": ["b"], "I/2": ["a"]},
                    "submit": True,
                }
            ),
            content_type="application/json",
        )
        return self.client.get(
            reverse("paper_result", args=[self.quiz.code, session.pk])
        )

    def test_result_shows_the_question_the_answer_and_the_key(self):
        page = self.finished({"answers": True, "correctness": True})
        for expected in ("Con gì?", "Bạn chọn", "✓ Đáp án", "Vì có vòi", "bỏ trống"):
            self.assertContains(page, expected)
        url = page.content.decode().split('src="')
        image = next(u.split('"')[0] for u in url if "?review=" in u.split('"')[0])
        self.assertEqual(self.client.get(image).status_code, 200)

    def test_result_without_answers_shows_no_key_or_solution(self):
        page = self.finished({"answers": False, "correctness": True})
        self.assertContains(page, "Con gì?")
        self.assertContains(page, "Chưa đúng")
        for secret in ("✓ Đáp án", "Vì có vòi", 'is-right"><span'):
            self.assertNotContains(page, secret)

    def test_result_hides_everything_when_review_is_off(self):
        page = self.finished({"answers": False, "correctness": False})
        self.assertNotContains(page, "Con gì?")
