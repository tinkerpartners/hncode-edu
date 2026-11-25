"""Rules of a place, review time, extensions, corrections and statistics."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    BestQuizAttempt,
    ContestParticipation,
    Course,
    CourseLesson,
    CourseRole,
    QuizPaperDelivery,
    QuizPaperRegrade,
    QuizPaperSession,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_paper import PaperError, questions, score
from judge.utils.quiz_paper_sessions import finalize_locked, start_session
from judge.utils.quiz_rules import review_rights


class AfterAssignTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        self.client.force_login(self.author)
        self.publish()
        self.course = Course.objects.create(slug="after", name="Lớp", about="QA")
        for person, role in ((self.author, "TE"), (self.student, "ST")):
            CourseRole.objects.create(
                course=self.course, user=person.profile, role=role
            )
        self.lesson = CourseLesson.objects.create(
            course=self.course, title="Bài", content="", points=10
        )

    def assign(self, **extra):
        self.client.post(
            self.route("assign"),
            {
                "target": "lesson",
                "lesson": self.lesson.pk,
                "time_limit": 20,
                "points": 10,
                "max_attempts": 2,
                **extra,
            },
        )
        return QuizPaperDelivery.objects.get(lesson__lesson=self.lesson)

    def start(self, delivery, person=None):
        return start_session(
            self.quiz, delivery=delivery, profile=(person or self.student).profile
        )

    def finish(self, session, answers=None):
        session.refresh_from_db()
        session.answers = answers or {}
        with self.captureOnCommitCallbacks(execute=True):
            finalize_locked(session, timezone.now())
        return session

    def rules(self, delivery, **values):
        return self.client.post(
            reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk]),
            {
                "action": "save",
                "time_limit": 20,
                "max_attempts": 2,
                "points": 10,
                "review_what": "answers",
                "review_when": "submit",
                **values,
            },
            follow=True,
        )

    @staticmethod
    def at(**delta):
        value = timezone.localtime(timezone.now() + timedelta(**delta))
        return value.strftime("%Y-%m-%dT%H:%M")

    def test_opening_and_closing_bound_an_attempt(self):
        delivery = self.assign(open_at=self.at(hours=1), close_at=self.at(hours=2))
        with self.assertRaisesMessage(PaperError, "Đề mở lúc"):
            self.start(delivery)
        intro = reverse("paper_delivery", args=[self.quiz.code, delivery.pk])
        self.client.force_login(self.student)
        self.assertContains(self.client.get(intro), "Đề mở lúc")
        self.client.force_login(self.author)
        self.rules(delivery, open_at="", close_at=self.at(minutes=5))
        delivery.refresh_from_db()
        session = self.start(delivery)
        self.assertEqual(session.deadline, delivery.close_at)
        self.rules(delivery, close_at=self.at(minutes=90))
        session.refresh_from_db()
        self.assertEqual(
            session.deadline, session.attempt.start_time + timedelta(minutes=20)
        )
        self.finish(session)
        QuizPaperDelivery.objects.update(
            close_at=timezone.now() - timedelta(minutes=1)
        )
        with self.assertRaisesMessage(PaperError, "Đề đã đóng"):
            self.start(delivery)
        for bad in (
            {"open_at": self.at(hours=2), "close_at": self.at(hours=1)},
            {"close_at": "hôm qua"},
            {"review_when": "date"},
            {"review_what": "x"},
            {"time_limit": "x"},
            {"max_attempts": "999"},
        ):
            before = QuizPaperDelivery.objects.values().get(pk=delivery.pk)
            self.rules(delivery, **bad)
            self.assertEqual(
                QuizPaperDelivery.objects.values().get(pk=delivery.pk), before, bad
            )

    def test_untimed_attempt_is_closed_at_the_end(self):
        delivery = self.assign(time_limit=0)
        session = self.start(delivery)
        self.assertIsNone(session.deadline)
        self.rules(delivery, time_limit=0, close_at=self.at(minutes=30))
        session.refresh_from_db()
        delivery.refresh_from_db()
        self.assertEqual(session.deadline, delivery.close_at)

    def test_more_time_reaches_attempts_in_progress_but_less_does_not(self):
        delivery = self.assign()
        session = self.start(delivery)
        began = session.attempt.start_time
        self.rules(delivery, time_limit=45)
        session.refresh_from_db()
        self.assertEqual(session.deadline, began + timedelta(minutes=45))
        self.rules(delivery, time_limit=5)
        session.refresh_from_db()
        self.assertEqual(session.deadline, began + timedelta(minutes=45))
        self.client.force_login(self.student)
        reply = self.post_json("work", {"revision": 0, "answers": {}}, session.pk)
        self.assertGreater(reply.json()["seconds"], 44 * 60)

    def test_personal_extension(self):
        delivery = self.assign(max_attempts=1, close_at=self.at(hours=1))
        session = self.start(delivery)
        began = session.attempt.start_time
        url = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        body = {
            "action": "extend",
            "username": self.student.username,
            "minutes": 15,
            "attempts": 1,
            "close_at": self.at(hours=3),
        }
        self.client.post(url, body)
        session.refresh_from_db()
        self.assertEqual(session.deadline, began + timedelta(minutes=35))
        self.finish(session)
        self.assertNotEqual(self.start(delivery).pk, session.pk)
        for bad in (
            {"username": "không-có"},
            {"minutes": 0, "attempts": 0, "close_at": ""},
            {"minutes": -1},
        ):
            self.client.post(url, {**body, **bad})
        self.assertEqual(delivery.extensions.get().minutes, 15)
        self.client.post(
            url, {"action": "unextend", "extension": delivery.extensions.get().pk}
        )
        self.assertFalse(delivery.extensions.exists())
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_review_opens_at_the_chosen_time(self):
        delivery = self.assign(review_what="answers", review_when="last")
        session = self.finish(self.start(delivery))
        fresh = lambda: QuizPaperSession.objects.get(pk=session.pk)
        self.assertEqual(review_rights(fresh()), (False, False))
        url = self.route("result", session.pk)
        self.client.force_login(self.student)
        page = self.client.get(url)
        self.assertContains(page, "Xem lại bài khi")
        self.assertContains(page, "Làm lại")
        self.assertNotContains(page, "✓ Đáp án")
        second = self.start(delivery)
        self.assertEqual(review_rights(fresh()), (False, False))
        self.finish(second)
        self.assertEqual(review_rights(fresh()), (True, True))
        page = self.client.get(url)
        self.assertContains(page, "✓ Đáp án")
        self.assertNotContains(page, "Làm lại")
        self.client.force_login(self.author)
        # Answers can be released or withheld after the class has finished.
        self.rules(delivery, review_what="score")
        self.assertEqual(review_rights(fresh()), (False, False))
        self.rules(delivery, review_what="marks", review_when="submit")
        self.assertEqual(review_rights(fresh()), (True, False))
        self.rules(delivery, review_when="date", review_at=self.at(hours=1))
        self.assertEqual(review_rights(fresh()), (False, False))
        self.assertEqual(
            review_rights(fresh(), timezone.now() + timedelta(hours=2)), (True, True)
        )

    def test_last_review_waits_for_extended_classmates(self):
        delivery = self.assign(
            max_attempts=0,
            review_what="answers",
            review_when="last",
            close_at=self.at(hours=1),
        )
        session = self.finish(self.start(delivery))
        self.client.post(
            reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk]),
            {
                "action": "extend",
                "username": self.outside.username,
                "close_at": self.at(hours=4),
            },
        )
        session = QuizPaperSession.objects.get(pk=session.pk)
        now = timezone.now()
        self.assertFalse(any(review_rights(session, now + timedelta(hours=2))))
        self.assertTrue(all(review_rights(session, now + timedelta(hours=5))))

    def test_old_deliveries_follow_their_version(self):
        delivery = self.assign()
        self.assertEqual(delivery.review_what, "")
        session = self.finish(self.start(delivery))
        review = session.version.data["review"]
        self.assertEqual(
            review_rights(session), (review["correctness"], review["answers"])
        )

    def set_key(self, qid, **fields):
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        for section in draft.data["sections"]:
            for group in section["groups"]:
                for q in group["questions"]:
                    if f"{section['id']}/{q['id']}" == qid:
                        q.update(fields)
        draft.revision += 1
        draft.save()
        return draft

    def regrade(self, action="apply", reason="nhập nhầm", revision=None, **modes):
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        body = {
            "action": action,
            "reason": reason,
            "revision": draft.revision if revision is None else revision,
            "question": list(modes),
            **{"mode_" + qid: mode for qid, mode in modes.items()},
        }
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("paper_regrade", args=[self.quiz.code]), body, follow=True
            )

    def test_wrong_key_is_corrected_with_preview_and_log(self):
        delivery = self.assign()
        session = self.finish(self.start(delivery), {"A/A01": ["b"], "B/B01": "0,5"})
        self.assertEqual(session.attempt.score, 5)
        page = self.client.get(reverse("paper_regrade", args=[self.quiz.code]))
        self.assertContains(page, "0 câu có đáp án")
        self.set_key("A/A01", key=["b"])
        page = self.regrade("preview", **{"A/A01": "new"})
        self.assertContains(page, "1/1 bài đổi điểm")
        session.refresh_from_db()
        self.assertEqual(session.results["questions"]["A/A01"], "0.00")
        self.regrade(reason="", **{"A/A01": "new"})
        self.regrade(revision=0, **{"A/A01": "new"})
        self.assertFalse(QuizPaperRegrade.objects.exists())
        self.regrade(**{"A/A01": "new"})
        session.refresh_from_db()
        session.attempt.refresh_from_db()
        self.assertEqual(session.attempt.score, 10)
        self.assertEqual(session.results["grading_log"][-1]["reason"], "nhập nhầm")
        self.assertEqual(BestQuizAttempt.objects.get().score, 10)
        entry = QuizPaperRegrade.objects.get()
        self.assertEqual((entry.attempts, entry.changed), (1, 1))
        change = entry.changes[0]["questions"][0]
        self.assertEqual((change["before"], change["after"]), ("a", "b"))
        self.assertContains(
            self.client.get(self.route("manual", session.pk)), "Đã chấm lại 1 lần"
        )

    def test_both_free_and_taking_it_back(self):
        delivery = self.assign()
        one = self.finish(self.start(delivery), {"A/A01": ["a"]})
        two = self.finish(self.start(delivery), {"A/A01": ["b"]})
        self.set_key("A/A01", key=["b"])

        def marks():
            return [
                QuizPaperSession.objects.get(pk=s.pk).attempt.score for s in (one, two)
            ]

        self.regrade(**{"A/A01": "both"})
        self.assertEqual(marks(), [5, 5])
        self.regrade(**{"A/A01": "new"})
        self.assertEqual(marks(), [0, 5])
        self.regrade(**{"B/B01": "free"})
        self.assertEqual(marks(), [5, 10])
        self.assertContains(
            self.client.get(reverse("paper_regrade", args=[self.quiz.code])),
            "Đang tính điểm cho mọi bài",
        )
        self.regrade(**{"B/B01": "new"})
        self.assertEqual(marks(), [0, 5])

    def test_changed_shape_or_unknown_question_is_refused(self):
        delivery = self.assign()
        self.finish(self.start(delivery), {"A/A01": ["b"]})
        question = next(
            q for _, _, q in questions(delivery.version.data) if q["id"] == "A01"
        )
        options = question["options"] + [{"id": "z", "text": "thêm"}]
        self.set_key("A/A01", key=["z"], options=options)
        page = self.client.get(reverse("paper_regrade", args=[self.quiz.code]))
        self.assertContains(page, "0 câu có đáp án")
        for modes in ({"A/A01": "new"}, {"X/1": "free"}, {"A/A01": "xyz"}, {}):
            self.regrade(**modes)
        self.assertFalse(QuizPaperRegrade.objects.exists())

    def test_contest_scores_follow_and_foreign_places_are_left_alone(self):
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        place = QuizPaperDelivery.objects.get(contest__isnull=False)
        self.contest.start_time = timezone.now() - timedelta(minutes=5)
        self.contest.save(update_fields=["start_time"])
        participation = ContestParticipation.objects.filter(
            contest=self.contest, virtual=0
        ).first() or ContestParticipation.objects.create(
            contest=self.contest,
            user=self.student.profile,
            real_start=timezone.now(),
            virtual=0,
        )
        session = start_session(self.quiz, participation, delivery=place)
        self.finish(session, {"A/A01": ["b"]})
        self.set_key("A/A01", key=["b"])
        with patch(
            "judge.models.ContestParticipation.recompute_results", autospec=True
        ) as recompute:
            self.regrade(**{"A/A01": "new"})
        self.assertEqual(recompute.call_count, 1)
        # A curator who cannot manage the contest may not touch its version.
        self.quiz.curators.add(self.outside.profile)
        self.client.force_login(self.outside)
        self.set_key("A/A01", key=["a"])
        page = self.regrade(**{"A/A01": "new"})
        self.assertContains(page, "không quản lý")
        self.assertEqual(QuizPaperRegrade.objects.count(), 1)
        stats = self.client.get(reverse("paper_stats", args=[self.quiz.code]))
        self.assertContains(stats, "Chưa có bài nộp")
        self.client.force_login(self.student)
        for name in ("paper_regrade", "paper_stats"):
            url = reverse(name, args=[self.quiz.code])
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_statistics_point_at_a_suspicious_key(self):
        delivery = self.assign(max_attempts=0)
        for i in range(6):
            self.finish(
                self.start(delivery), {"A/A01": ["b"] if i else ["a"], "B/B01": "0,5"}
            )
        url = reverse("paper_stats", args=[self.quiz.code])
        page = self.client.get(url, {"delivery": delivery.pk})
        rows = {r["qid"]: r for r in page.context_data["report"]["rows"]}
        self.assertTrue(rows["A/A01"]["suspect"])
        self.assertEqual(rows["A/A01"]["bars"][1]["count"], 5)
        self.assertFalse(rows["B/B01"]["suspect"])
        self.assertEqual(rows["B/B01"]["rate"], 100)
        self.assertEqual(page.context_data["report"]["mean"], Decimal("5.83"))
        hard = self.client.get(url, {"sort": "hard"}).context_data["report"]["rows"]
        self.assertEqual(hard[0]["qid"], "A/A01")
        self.assertEqual(self.client.get(url, {"delivery": "999"}).status_code, 404)

    def test_essay_waiting_shows_the_graded_part(self):
        draft = self.set_key("B/B01", kind="ES", key=None)
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Tự luận",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        delivery = self.assign()
        session = self.finish(
            self.start(delivery), {"A/A01": ["a"], "B/B01": "Bài viết"}
        )
        self.assertIsNone(session.attempt.score)
        self.client.force_login(self.student)
        page = self.client.get(self.route("result", session.pk))
        self.assertContains(page, "Phần đã chấm")
        self.assertContains(page, "5,00 / 10,00")

    def test_scoring_with_several_keys(self):
        q = {
            "kind": "SA",
            "points": "1",
            "key": [["2"]],
            "alt_keys": [[["3"]]],
            "case_sensitive": False,
            "partial": False,
        }
        self.assertEqual([score(q, v) for v in ("2", "3", "4")], [1, 1, 0])
        self.assertEqual(score({**q, "free": True}, None), 1)

    def test_version_stays_once_used_and_may_move_before(self):
        delivery = self.assign()
        draft = self.set_key("A/A01", body="Nội dung mới")
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Bản hai",
            "paper": draft.data,
            "settings": {},
        }
        self.post_json("save", body)
        session = self.start(delivery)
        self.rules(delivery, latest="1")
        delivery.refresh_from_db()
        self.assertEqual(delivery.version.number, 1)
        session.attempt.delete()
        self.rules(delivery, latest="1")
        delivery.refresh_from_db()
        self.assertEqual(delivery.version.number, 2)
