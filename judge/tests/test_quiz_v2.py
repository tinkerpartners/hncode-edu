"""Regressions found during the complete Quiz workflow audit."""

from copy import deepcopy
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse

from judge.models import QuizPaperBankItem, QuizPaperRegrade
from judge.tests import test_quiz_after_assign as after_tests
from judge.tests import test_quiz_paper as paper_tests
from judge.utils import quiz_regrade
from judge.utils.quiz_paper import PaperError


class QuizV2WorkflowTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish
    assign = after_tests.AfterAssignTest.assign
    start = after_tests.AfterAssignTest.start
    finish = after_tests.AfterAssignTest.finish
    set_key = after_tests.AfterAssignTest.set_key
    regrade = after_tests.AfterAssignTest.regrade
    rules = after_tests.AfterAssignTest.rules
    at = staticmethod(after_tests.AfterAssignTest.at)

    def setUp(self):
        after_tests.AfterAssignTest.setUp(self)
        self.quiz.paper_draft.refresh_from_db()

    def publish_draft(self):
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        response = self.post_json(
            "save",
            {
                "action": "publish",
                "revision": draft.revision,
                "title": "Phiên bản mới",
                "paper": draft.data,
                "settings": {},
            },
        )
        self.assertEqual(response.status_code, 200, response.content[:300])

    def test_regrade_rejects_swapped_choice_text_and_changed_context(self):
        delivery = self.assign()
        version = delivery.version
        original = self.quiz.paper_draft.data
        for changed in ("options", "body", "prompt", "instructions"):
            raw = deepcopy(original)
            section = raw["sections"][0]
            group = section["groups"][0]
            question = group["questions"][0]
            question["key"] = ["b"]
            if changed == "options":
                question["options"][0]["text"], question["options"][1]["text"] = (
                    question["options"][1]["text"],
                    question["options"][0]["text"],
                )
            elif changed == "body":
                question["body"] = "Khác đề đã phát"
            elif changed == "prompt":
                group["prompt"] = "Ngữ liệu khác"
            else:
                section["instructions"] = "Hướng dẫn khác"
            fresh = quiz_regrade.current_keys(raw)
            row = quiz_regrade.differences(version, fresh)[0]
            self.assertTrue(row["moved"], changed)
            self.assertFalse(row["changed"], changed)
            with self.assertRaisesMessage(PaperError, "Không thể áp đáp án mới"):
                quiz_regrade.corrected(version.data, {"A/A01": "new"}, fresh)

    def test_regrade_endpoint_never_applies_swapped_choices(self):
        delivery = self.assign()
        session = self.finish(self.start(delivery), {"A/A01": ["a"]})
        old_results = deepcopy(session.results)
        options = deepcopy(
            delivery.version.data["sections"][0]["groups"][0]["questions"][0]["options"]
        )
        options[0]["text"], options[1]["text"] = options[1]["text"], options[0]["text"]
        self.set_key("A/A01", key=["b"], options=options)
        self.regrade(**{"A/A01": "new"})
        session.refresh_from_db()
        self.assertEqual(session.results, old_results)
        self.assertFalse(QuizPaperRegrade.objects.exists())

    def test_statistics_keep_versions_and_sample_sizes_separate(self):
        delivery = self.assign(max_attempts=0)
        self.finish(self.start(delivery), {"A/A01": ["a"], "B/B01": "0,5"})
        first_version = delivery.version_id
        self.set_key("A/A01", points="10")
        self.publish_draft()
        # A different lesson receives the new version; the first keeps its snapshot.
        second = type(self.lesson).objects.create(
            course=self.course, title="Bài hai", points=15
        )
        self.client.post(
            self.route("assign"),
            {
                "target": "lesson",
                "lesson": second.pk,
                "points": 15,
                "time_limit": 20,
                "max_attempts": 0,
            },
        )
        from judge.models import QuizPaperDelivery

        second_delivery = QuizPaperDelivery.objects.get(lesson__lesson=second)
        self.finish(self.start(second_delivery), {"A/A01": ["a"], "B/B01": "0,5"})
        url = reverse("paper_stats", args=[self.quiz.code])
        for version, maximum in ((first_version, 10), (second_delivery.version_id, 15)):
            report = self.client.get(url, {"version": version}).context_data["report"]
            self.assertEqual(
                (report["total"], report["people"], report["maximum"]), (1, 1, maximum)
            )
            self.assertTrue(all(row["rate"] == 100 for row in report["rows"]))
            self.assertEqual(report["mean"], maximum)
        self.assertEqual(self.client.get(url, {"version": "999999"}).status_code, 404)
        self.assertEqual(
            self.client.get(
                url, {"delivery": delivery.pk, "version": second_delivery.version_id}
            ).status_code,
            404,
        )

    def extension_form(self, delivery):
        url = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        snapshot = self.client.get(url).context_data["extension_snapshot"]
        return url, {
            "action": "extend",
            "mode": "add",
            "snapshot": snapshot,
            "username": self.student.username,
            "minutes": 10,
            "attempts": 2,
        }

    def test_extensions_add_preserve_other_grants_and_reject_double_submit(self):
        delivery = self.assign()
        session = self.start(delivery)
        url, body = self.extension_form(delivery)
        self.client.post(url, body)
        self.client.post(url, body)
        extension = delivery.extensions.get()
        self.assertEqual((extension.minutes, extension.attempts), (10, 2))
        url, body = self.extension_form(delivery)
        self.client.post(url, {**body, "minutes": 5, "attempts": 0})
        extension.refresh_from_db()
        self.assertEqual((extension.minutes, extension.attempts), (15, 2))
        session.refresh_from_db()
        self.assertEqual(
            session.deadline, session.attempt.start_time + timedelta(minutes=35)
        )
        url, body = self.extension_form(delivery)
        self.client.post(url, {**body, "mode": "set", "minutes": 1, "attempts": 0})
        session.refresh_from_db()
        self.assertEqual(
            session.deadline, session.attempt.start_time + timedelta(minutes=35)
        )

    def test_unsigned_add_extension_does_not_write(self):
        delivery = self.assign()
        url, body = self.extension_form(delivery)
        body.pop("snapshot")
        self.client.post(url, body)
        self.assertFalse(delivery.extensions.exists())

    def test_manual_grading_refuses_stale_form_and_missing_revision(self):
        self.set_key("B/B01", kind="ES", key=None)
        self.publish_draft()
        session = self.finish(
            self.start(self.assign()), {"A/A01": ["a"], "B/B01": "Bài làm"}
        )
        url = self.route("manual", session.pk)
        revision = session.revision
        self.assertEqual(
            self.client.post(url, {"B/B01": "3", "revision": revision}).status_code, 302
        )
        for body in ({"B/B01": "1", "revision": revision}, {"B/B01": "0"}):
            response = self.client.post(url, body)
            self.assertContains(response, "Bài đã được chấm")
            session.refresh_from_db()
            self.assertEqual(session.results["questions"]["B/B01"], "3.00")

    def test_saved_bank_item_has_direct_content_edit_and_stale_guard(self):
        group = self.quiz.paper_draft.data["sections"][0]["groups"][0]
        result = self.post_json(
            "bank", {"action": "store", "title": "Câu ngân hàng", "group": group}
        )
        item = QuizPaperBankItem.objects.get(pk=result.json()["id"])
        url = reverse("paper_saved_group", args=[item.pk])
        page = self.client.get(url)
        self.assertContains(page, "Xem &amp; sửa")
        reference = page.context_data["rows"][0]["items"][0]["ref"]
        body = {
            "action": "update",
            "revision": item.updated_at.isoformat(),
            "reference": reference,
            "body": "Nội dung đã sửa",
            "points": "5",
            "answer": "b",
            "kind": "MC",
            "explanation": "Giải thích mới",
        }
        self.client.post(url, body)
        item.refresh_from_db()
        q = item.data["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual((q["body"], q["key"]), ("Nội dung đã sửa", ["b"]))
        stale = self.client.post(url, {**body, "body": "Ghi đè cũ"}, follow=True)
        self.assertContains(stale, "Mục ngân hàng vừa thay đổi")
        item.refresh_from_db()
        self.assertEqual(
            item.data["sections"][0]["groups"][0]["questions"][0]["body"],
            "Nội dung đã sửa",
        )
        self.quiz.paper_draft.refresh_from_db()
        self.assertNotEqual(
            self.quiz.paper_draft.data["sections"][0]["groups"][0]["questions"][0][
                "body"
            ],
            q["body"],
        )
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_class_manager_can_adjust_delivery_without_editing_source(self):
        from judge.models import CourseRole

        delivery = self.assign()
        CourseRole.objects.create(
            course=self.course, user=self.outside.profile, role="TE"
        )
        self.client.force_login(self.outside)
        url = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get(self.route("edit")).status_code, 403)
        self.assertEqual(self.client.post(url, {"latest": "1"}).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("paper_stats", args=[self.quiz.code])).status_code,
            200,
        )

    def test_answer_trial_does_not_create_or_change_attempts(self):
        from judge.models import QuizAttempt

        question = {
            "id": "trial",
            "kind": "SA",
            "points": "2",
            "body": "Một nửa?",
            "key": [["0,5"]],
        }
        before = QuizAttempt.objects.count()
        for answer, expected in (("0.50", "2.00"), ("0.6", "0.00")):
            result = self.post_json(
                "save", {"action": "try_answer", "question": question, "answer": answer}
            )
            self.assertEqual(result.json()["earned"], expected)
        self.assertEqual(QuizAttempt.objects.count(), before)
        self.client.force_login(self.student)
        self.assertEqual(
            self.post_json(
                "save", {"action": "try_answer", "question": question, "answer": "0.5"}
            ).status_code,
            403,
        )

    @override_settings(QUIZ_REGRADE_SYNC_LIMIT=0)
    def test_large_regrade_uses_worker_and_keeps_score_sync(self):
        from unittest.mock import patch
        from judge.models import QuizPaperJob
        from judge.views.quiz_paper import run_job

        session = self.finish(self.start(self.assign()), {"A/A01": ["b"]})
        self.set_key("A/A01", key=["b"])
        with patch("judge.tasks.quiz_paper.run_quiz_job.apply_async") as queue:
            response = self.regrade(**{"A/A01": "new"})
        job = QuizPaperJob.objects.get(action="regrade")
        self.assertContains(response, "quiz-regrade-job")
        self.assertEqual(queue.call_count, 1)
        with self.captureOnCommitCallbacks(execute=True):
            run_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.state, "done")
        session.refresh_from_db()
        self.assertEqual(session.results["questions"]["A/A01"], "5.00")
        self.assertEqual(QuizPaperRegrade.objects.count(), 1)
