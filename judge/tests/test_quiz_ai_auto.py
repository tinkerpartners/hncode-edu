"""Automatic edits are draft-only, replayable, logged and revision protected."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from judge.tests import test_quiz_paper as paper_tests
from judge.tests.test_quiz_ai import Fake, judged, question, solved
from judge.utils import quiz_ai, quiz_ai_auto as auto
from judge.utils.quiz_paper import PaperError


def prepared(key, kind="MC", labels=(), **extra):
    return {
        "kind": kind,
        "key_json": json.dumps(key),
        "labels": list(labels),
        "reason": "Cấu trúc đáp án theo nguồn.",
        "confidence": "high",
        "issues": [],
        **extra,
    }


@override_settings(
    OPENROUTER_API_KEY="test",
    QUIZ_AI_ENABLED=True,
    QUIZ_AI_USD_PER_DAY=5,
    QUIZ_JOBS_ASYNC=False,
)
class QuizAutoTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json

    def setUp(self):
        cache.clear()
        self.client.force_login(self.author)
        self.request = SimpleNamespace(user=self.author, profile=self.author.profile)
        self.put(question(key=None))

    def put(self, q):
        self.q = deepcopy(q)
        self.draft = self.quiz.paper_draft
        self.draft.data = {
            "sections": [
                {
                    "id": "I",
                    "title": "I",
                    "instructions": "",
                    "groups": [{"id": "g1", "prompt": "", "questions": [q]}],
                }
            ]
        }
        self.draft.save()

    def process(self, fake, **extra):
        self.draft.refresh_from_db()
        with patch.object(quiz_ai, "get_provider", return_value=fake):
            return auto.process(
                self.request,
                self.quiz,
                {
                    "ref": "I/1",
                    "revision": self.draft.revision,
                    "run": "test-run",
                    **extra,
                },
            )

    def test_fills_missing_key_and_logs_original_and_new_values_atomically(self):
        before = deepcopy(self.draft.data)
        result = self.process(Fake(prepared(["b"]), solved("B")))
        self.assertEqual(result["question"]["key"], ["b"])
        self.assertEqual(result["question"]["body"], self.q["body"])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["changed"], ["key"])
        self.assertFalse(self.quiz.paper_versions.exists())
        log = auto.history(self.quiz)[0]
        self.assertEqual(log["changed"]["key"], {"before": None, "after": ["b"]})
        self.assertEqual(
            log["before"], before["sections"][0]["groups"][0]["questions"][0]
        )
        self.assertEqual(log["user"], self.author.username)
        self.assertEqual(log["result"]["cost"], "0.002")
        self.assertNotIn("test", str(log["result"].get("api_key", "")))

    def test_repeat_is_free_and_shared_context_edit_requires_recheck(self):
        self.process(Fake(prepared(["b"]), solved("B")))
        fake = Fake()
        self.assertTrue(self.process(fake)["skipped"])
        self.assertFalse(fake.requests)
        self.draft.refresh_from_db()
        self.draft.data["sections"][0]["instructions"] = "New condition"
        self.draft.revision += 1
        self.draft.save()
        result = self.process(Fake(prepared(["b"]), solved("B")))
        self.assertNotIn("skipped", result)
        self.assertEqual(len(auto.history(self.quiz)), 2)

    def test_multipart_becomes_blanks_without_rewriting_original_problem(self):
        body = "Tính:\n- **(a)** 2 + 3\n- **(b)** 3 + 4"
        self.put(
            question("SA", options=[], key=None, body=body, import_issues=["Rà nguồn"])
        )
        result = self.process(
            Fake(
                prepared([["5"], ["7"]], "FB", ["(a) Kết quả", "(b) Kết quả"]),
                solved("5", "7"),
            )
        )
        q = result["question"]
        self.assertEqual(q["kind"], "FB")
        self.assertEqual(q["key"], [["5"], ["7"]])
        self.assertTrue(q["body"].startswith(body + "\n\n"))
        self.assertIn("[[1]]", q["body"])
        self.assertIn("[[2]]", q["body"])
        self.assertEqual(q["points"], "1")
        self.assertEqual(q["import_issues"], ["Rà nguồn"])
        self.assertNotIn("review", q)

    def test_does_not_apply_a_prepared_key_that_independent_review_rejects(self):
        review = {
            "verdict": "key_wrong",
            "issues": [],
            "reasoning": "Wrong",
            "cost": "0.001",
            "model": "m",
        }
        with patch.object(
            quiz_ai, "get_provider", return_value=Fake(prepared(["a"]))
        ), patch.object(quiz_ai, "review", return_value=review):
            result = auto.process(
                self.request, self.quiz, {"ref": "I/1", "revision": 0}
            )
        self.assertIsNone(result["question"]["key"])
        self.assertFalse(result["changed"])
        self.assertEqual(auto.history(self.quiz)[0]["result"]["verdict"], "key_wrong")

    def test_ambiguous_source_stays_unchanged_but_is_logged(self):
        result = self.process(
            Fake(
                prepared(
                    None,
                    confidence="low",
                    issues=[
                        {
                            "field": "body",
                            "severity": "error",
                            "message": "Mâu thuẫn nguồn",
                            "suggestion": "Kiểm tra",
                        }
                    ],
                )
            )
        )
        self.assertIsNone(result["question"]["key"])
        self.assertEqual(result["result"]["verdict"], "unclear")
        self.assertFalse(auto.history(self.quiz)[0]["changed"])

    def test_missing_images_or_audio_are_logged_without_paid_calls(self):
        self.put(
            question(
                key=None, body="![Hình](asset:11111111-1111-1111-1111-111111111111)"
            )
        )
        fake = Fake()
        result = self.process(fake)
        self.assertEqual(result["result"]["cost"], "0")
        self.assertFalse(fake.requests)
        self.assertEqual(len(auto.history(self.quiz)), 1)

    def test_provider_failure_is_logged_and_can_be_retried(self):
        with patch.object(
            auto, "prepare", side_effect=PaperError("Khóa AI không hợp lệ")
        ):
            result = auto.process(
                self.request, self.quiz, {"ref": "I/1", "revision": 0}
            )
        self.assertTrue(result["result"]["error"])
        self.assertFalse(result["question"]["ai_auto"]["fingerprint"])
        self.assertFalse(auto.history(self.quiz)[0]["changed"])
        result = self.process(Fake(prepared(["b"]), solved("B")))
        self.assertEqual(result["question"]["key"], ["b"])

    def test_cached_results_are_invalidated_when_model_configuration_changes(self):
        self.process(Fake(prepared(["b"]), solved("B")))
        with override_settings(QUIZ_AI_MODEL="another-model"):
            result = self.process(Fake(prepared(["b"]), solved("B")))
        self.assertNotIn("skipped", result)

    def test_existing_published_versions_and_deliveries_are_untouched(self):
        from judge.models import QuizPaperVersion, QuizPaperDelivery
        from judge.utils.quiz_paper import normalize_paper

        base = deepcopy(self.draft.data)
        base["sections"][0]["groups"][0]["questions"][0]["key"] = ["a"]
        normalized, count, total = normalize_paper(base)
        version = QuizPaperVersion.objects.create(
            quiz=self.quiz, number=1, data=normalized, question_count=count, total=total
        )
        delivery = QuizPaperDelivery.objects.create(version=version, practice=self.quiz)
        self.process(Fake(prepared(["b"]), solved("B")))
        version.refresh_from_db()
        delivery.refresh_from_db()
        self.assertEqual(version.data, normalized)
        self.assertEqual(delivery.version_id, version.pk)
        self.assertEqual(self.quiz.paper_versions.count(), 1)

    def test_existing_wrong_key_can_be_replaced_and_source_value_is_in_log(self):
        self.put(question(key=["a"]))
        fake = Fake(solved("B"), judged("key_wrong", "B", ["B"]))
        result = self.process(fake)
        self.assertEqual(result["question"]["key"], ["b"])
        self.assertEqual(result["result"]["verdict"], "agree")
        self.assertIn("Đáp án cũ: A. Đáp án mới: B.", result["result"]["preparation"])
        self.assertEqual(len({r.model for r in fake.requests}), 2)
        self.assertEqual(auto.history(self.quiz)[0]["changed"]["key"]["before"], ["a"])

    def test_right_key_costs_one_call_and_is_never_replaced_by_one_model(self):
        self.put(question(key=["b"]))
        fake = Fake(solved("B"))
        self.assertFalse(self.process(fake)["changed"])
        self.assertEqual(len(fake.requests), 1)
        for second in (judged("key_correct"), judged("key_wrong", "D", ["D"])):
            result = self.process(Fake(solved("C"), second), force=True)
            self.assertEqual(result["question"]["key"], ["b"])
            self.assertFalse(result["changed"])

    def test_essay_is_read_once_and_keeps_its_content(self):
        self.put(question("ES", key=None, options=[]))
        fake = Fake(solved())
        result = self.process(fake)
        self.assertEqual(result["result"]["verdict"], "none")
        self.assertEqual(len(fake.requests), 1)

    def test_answers_in_a_slightly_different_shape_are_accepted(self):
        for kind, given, stored in (
            ("MC", "b", ["b"]),
            ("TF", True, ["true"]),
            ("NU", 5, "5"),
            ("NU", ["5"], "5"),
            ("SA", "T5", [["T5"]]),
            ("SA", ["Hà Nội", "Hanoi"], [["Hà Nội", "Hanoi"]]),
            ("FB", ["5", ["7"]], [["5"], ["7"]]),
        ):
            with self.subTest(kind=kind, given=given):
                self.assertEqual(auto._shaped(kind, given), stored)
        raw = question("SA", key=None, options=[])
        bare = auto._candidate(raw, prepared(None, "SA", key_json="T5"))
        self.assertEqual(bare["key"], [["T5"]])

    def two(self):
        self.put(question(key=None))
        self.draft.data["sections"][0]["groups"][0]["questions"].append(
            question(id="2", key=None)
        )
        self.draft.save()

    def test_questions_of_one_run_may_finish_in_any_order(self):
        self.two()
        inner = {}

        def slow(raw, prompt, load, **kw):
            if raw["id"] == "1" and not inner:
                # Question 2 of the same run starts and ends in the meantime.
                inner["second"] = self.process(Fake(), ref="I/2")
            return {**raw, "key": ["b"]}, {"cost": "0", "verdict": "agree"}

        with patch.object(auto, "prepare", side_effect=slow):
            first = self.process(Fake())
        self.assertEqual((inner["second"]["revision"], first["revision"]), (1, 2))
        self.draft.refresh_from_db()
        saved = [q["key"] for _, _, _, q in auto.entries(self.draft.data)]
        self.assertEqual(saved, [["b"], ["b"]])
        # The browser still holds revision 0 for its third request of the run.
        with patch.object(auto, "prepare", side_effect=slow):
            again = auto.process(
                self.request,
                self.quiz,
                {"ref": "I/2", "revision": 0, "run": "test-run", "force": True},
            )
            self.assertEqual(again["revision"], 3)
            with self.assertRaises(PaperError):
                auto.process(
                    self.request,
                    self.quiz,
                    {"ref": "I/2", "revision": 0, "run": "other", "force": True},
                )

    def test_teacher_save_between_two_questions_of_a_run_stops_the_second(self):
        self.two()

        def edited(raw, prompt, load, **kw):
            draft = self.quiz.paper_draft
            draft.refresh_from_db()
            draft.revision += 1
            draft.save()
            return {**raw, "key": ["b"]}, {"cost": "0", "verdict": "agree"}

        with patch.object(auto, "prepare", side_effect=edited), self.assertRaises(
            PaperError
        ):
            self.process(Fake())
        self.draft.refresh_from_db()
        self.assertIsNone(next(auto.entries(self.draft.data))[3]["key"])

    def test_unexpected_type_changes_bad_keys_and_bad_labels_are_rejected(self):
        for answer in (
            prepared(["b"], "MA"),
            prepared(["z"]),
            prepared(["b"], labels=["extra"]),
            prepared(["a", "b"]),
        ):
            with self.subTest(answer=answer), self.assertRaises(PaperError):
                auto._candidate(self.q, answer)
        raw = question("SA", key=None, options=[])
        for answer in (
            prepared([["1"]], "FB", ["a"]),
            prepared([["1"], ["2"]], "FB", ["[[99]]", "b"]),
        ):
            with self.assertRaises(PaperError):
                auto._candidate(raw, answer)

    def test_revision_conflict_prevents_writes_or_log_for_unapplied_changes(self):
        def concurrent(raw, prompt, load, **kw):
            draft = self.quiz.paper_draft
            draft.revision = 1
            draft.data["sections"][0]["groups"][0]["questions"][0][
                "body"
            ] = "Teacher changed"
            draft.save()
            return {**raw, "key": ["b"]}, {"cost": "0", "verdict": "agree"}

        with patch.object(
            auto, "prepare", side_effect=concurrent
        ), self.assertRaisesMessage(PaperError, "Không ghi đè"):
            auto.process(self.request, self.quiz, {"ref": "I/1", "revision": 0})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.revision, 1)
        self.assertEqual(
            self.draft.data["sections"][0]["groups"][0]["questions"][0]["body"],
            "Teacher changed",
        )
        self.assertFalse(LogEntry.objects.exists())

    def test_stale_revision_is_rejected_before_api_and_logs_are_server_owned(self):
        with patch.object(
            auto, "prepare", side_effect=AssertionError("No API")
        ), self.assertRaises(PaperError):
            auto.process(
                self.request,
                self.quiz,
                {"ref": "I/1", "revision": 999, "question": question(key=["b"])},
            )
        with patch.object(
            auto, "_record", side_effect=RuntimeError("log unavailable")
        ), self.assertRaises(RuntimeError):
            self.process(Fake(prepared(["b"]), solved("B")))
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.revision, 0)
        self.assertIsNone(
            self.draft.data["sections"][0]["groups"][0]["questions"][0]["key"]
        )

    def test_whole_confirmation_clears_conversion_flags_once_without_publishing(self):
        self.put(question(import_issues=["Rà nguồn"]))
        result = auto.finalize(self.request, self.quiz, 0)
        q = result["paper"]["sections"][0]["groups"][0]["questions"][0]
        self.assertNotIn("import_issues", q)
        self.assertEqual(result["paper"]["_ai_review"]["user"], self.author.username)
        self.assertFalse(self.quiz.paper_versions.exists())
        self.assertEqual(
            auto.history(self.quiz)[0]["source_issues_acknowledged"][0]["ref"], "I/1"
        )

    def test_confirmation_keeps_valid_ai_results_after_acknowledging_source_flags(self):
        self.put(question(key=None, import_issues=["Rà nguồn"]))
        self.process(Fake(prepared(["b"]), solved("B")))
        result = auto.finalize(self.request, self.quiz, 1)
        _, section, group, q = next(auto.entries(result["paper"]))
        self.assertEqual(q["ai_auto"]["face"], auto.client_face(q, section, group))
        self.assertEqual(
            q["ai_auto"]["fingerprint"], auto.question_digest(q, section, group)
        )

    def test_client_face_ignores_database_json_object_key_order(self):
        q = question("TG", key={"a": True, "b": False, "c": True, "d": False})
        section = {"instructions": ""}
        group = {"prompt": ""}
        before = auto.client_face(q, section, group)
        q["key"] = dict(reversed(list(q["key"].items())))
        q["options"] = [dict(reversed(list(o.items()))) for o in q["options"]]
        self.assertEqual(before, auto.client_face(q, section, group))

    def test_existing_blanks_do_not_get_appended_again(self):
        raw = question("FB", key=[["5"], ["7"]], body="a [[1]], b [[2]]", options=[])
        result = auto._candidate(raw, prepared([["5"], ["7"]], "FB", ["a", "b"]))
        self.assertEqual(result["body"], raw["body"])

    def test_cache_display_upgrade_does_not_call_ai(self):
        self.process(Fake(prepared(["b"]), solved("B")))
        self.draft.refresh_from_db()
        self.draft.data["sections"][0]["groups"][0]["questions"][0]["ai_auto"][
            "face"
        ] = "old-checksum"
        self.draft.save()
        result = self.process(Fake())
        self.assertTrue(result["skipped"])
        self.assertNotEqual(result["question"]["ai_auto"]["face"], "old-checksum")
        self.assertEqual(len(auto.history(self.quiz)), 1)

    def test_whole_confirmation_still_requires_machine_graded_key(self):
        with self.assertRaises(PaperError):
            auto.finalize(self.request, self.quiz, 0)
        self.assertFalse(auto.history(self.quiz))

    def test_auto_draft_must_have_whole_confirmation_before_release(self):
        self.process(Fake(prepared(["b"]), solved("B")))
        self.draft.refresh_from_db()

        def release(data, revision):
            return self.post_json(
                "save",
                {
                    "action": "prepare",
                    "revision": revision,
                    "title": self.quiz.title,
                    "description": "",
                    "paper": data,
                },
            )

        forged = deepcopy(self.draft.data)
        forged["_ai_review"] = {
            "fingerprint": auto.content_digest(forged),
            "user": "fake",
        }
        self.assertEqual(release(forged, 1).status_code, 400)
        reviewed = auto.finalize(self.request, self.quiz, 1)
        response = release(reviewed["paper"], reviewed["revision"])
        self.assertEqual(response.status_code, 200, response.content)
        self.draft.refresh_from_db()
        altered = deepcopy(self.draft.data)
        altered["sections"][0]["groups"][0]["questions"][0][
            "body"
        ] = "Edited after approval"
        self.assertEqual(release(altered, self.draft.revision).status_code, 400)

    def test_editors_only_can_run_read_log_and_confirm(self):
        with patch.object(
            quiz_ai, "get_provider", return_value=Fake(prepared(["b"]), solved("B"))
        ):
            response = self.post_json(
                "save", {"action": "ai", "task": "auto", "ref": "I/1", "revision": 0}
            )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            self.post_json("save", {"action": "ai_history"}).json()["entries"][0][
                "changed"
            ]["key"]["after"],
            ["b"],
        )
        self.assertEqual(
            self.post_json(
                "save", {"action": "ai_finalize", "revision": 1}
            ).status_code,
            200,
        )
        self.client.force_login(self.student)
        for payload in (
            {"action": "ai_history"},
            {"action": "ai_finalize", "revision": 2},
            {"action": "ai", "task": "auto", "ref": "I/1", "revision": 2},
        ):
            self.assertEqual(self.post_json("save", payload).status_code, 403)

    def test_upload_view_and_preview_do_not_require_or_call_ai(self):
        from judge.models import Quiz
        from judge.utils.quiz_templates import template_file

        for kind in ("md", "docx", "tex"):
            with self.subTest(kind=kind), patch.object(
                quiz_ai, "get_provider", side_effect=AssertionError("AI must be opt-in")
            ):
                raw, name, _ = template_file("independent", kind)
                response = self.client.post(
                    reverse("paper_upload"),
                    {
                        "source": SimpleUploadedFile(name, raw),
                        "title": "Optional AI " + kind,
                    },
                )
                self.assertEqual(response.status_code, 302)
                quiz = Quiz.objects.get(title="Optional AI " + kind)
                self.assertFalse(
                    any(
                        q.get("ai_auto")
                        for _, _, _, q in auto.entries(quiz.paper_draft.data)
                    )
                )
                self.assertContains(
                    self.client.get(reverse("paper_edit", args=[quiz.code])),
                    'id="paper-ai-review"',
                )
                self.assertEqual(
                    self.client.post(
                        reverse("paper_save", args=[quiz.code]),
                        {
                            "action": "preview",
                            "title": quiz.title,
                            "description": "",
                            "paper": quiz.paper_draft.data,
                        },
                        content_type="application/json",
                    ).status_code,
                    200,
                )
