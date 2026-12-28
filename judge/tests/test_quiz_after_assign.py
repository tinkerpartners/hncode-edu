"""Rules of a place, review time, extensions, corrections and statistics."""

import json
import re
from datetime import timedelta
from decimal import Decimal
from html import unescape
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    BestQuizAttempt,
    Contest,
    ContestParticipation,
    ContestProblem,
    ContestSubmission,
    Course,
    CourseLesson,
    CourseLessonPrerequisite,
    CourseLessonQuiz,
    CourseRole,
    Language,
    Notification,
    Organization,
    Problem,
    ProblemGroup,
    Profile,
    Quiz,
    QuizAttempt,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperRegrade,
    QuizPaperSession,
    Submission,
    SubmissionTestCase,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.course_prerequisites import get_lesson_lock_status
from judge.utils.grades_version import grades_version
from judge.utils.quiz_paper import PaperError, questions, score
from judge.utils.quiz_paper_sessions import finalize_locked, start_session
from judge.utils.quiz_rules import review_notice, review_rights


class AfterAssignCase(TestCase):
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


class AfterAssignTest(AfterAssignCase):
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
        QuizPaperDelivery.objects.update(close_at=timezone.now() - timedelta(minutes=1))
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
        CourseRole.objects.create(
            course=self.course, user=self.outside.profile, role="ST"
        )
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
        self.assertContains(page, "Chưa có đáp án nào thay đổi")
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
        self.assertEqual((change["before"], change["after"]), ("A", "B"))
        self.assertContains(
            self.client.get(self.route("manual", session.pk)), "Đã chấm lại 1 lần"
        )

    def test_correcting_a_key_does_not_turn_a_waiting_essay_into_a_zero(self):
        draft = self.set_key("B/B01", kind="ES", key=None)
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Tự luận",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        session = self.finish(
            self.start(self.assign()), {"A/A01": ["a"], "B/B01": "Bài viết"}
        )
        self.assertTrue(session.pending)
        self.set_key("A/A01", key=["b"])
        with self.captureOnCommitCallbacks(execute=True):
            self.regrade(**{"A/A01": "new"})
        session.refresh_from_db()
        self.assertEqual(len(session.results["grading_log"]), 1)
        self.assertFalse(BestQuizAttempt.objects.exists())

    def test_a_key_file_names_the_questions_it_leaves_alone(self):
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        response = self.client.post(
            self.route("import"),
            {
                "key_only": "1",
                "paper": json.dumps(draft.data),
                "key": SimpleUploadedFile("k.txt", b"A/A01 | B"),
            },
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(
            [q["key"] for key, _, q in questions(body["paper"]) if key == "A/A01"],
            [["b"]],
        )
        left = sum(1 for _ in questions(draft.data)) - 1
        self.assertIn(f"không có {left} câu", body["warnings"][-1])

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

    def test_accepting_both_again_keeps_the_older_answer(self):
        delivery = self.assign()
        one = self.finish(self.start(delivery), {"A/A01": ["a"]})
        self.set_key("A/A01", key=["b"])
        for _ in range(2):
            self.regrade(**{"A/A01": "both"})
            one.attempt.refresh_from_db()
            self.assertEqual(one.attempt.score, 5)
        found = {
            qid: q
            for qid, _, q in questions(
                QuizPaperDelivery.objects.get(pk=delivery.pk).version.data
            )
        }
        self.assertEqual(found["A/A01"]["alt_keys"], [["a"]])

    def test_a_reworded_question_does_not_block_the_others(self):
        old = self.assign()
        first = self.finish(self.start(old), {"A/A01": ["b"], "B/B01": "0,7"})
        # A second version words B01 differently; both versions stay in use.
        self.set_key("B/B01", body="Tính lại giá trị của biểu thức.")
        draft = self.quiz.paper_draft
        draft.refresh_from_db()
        self.post_json(
            "save",
            {
                "title": self.quiz.title,
                "action": "publish",
                "paper": draft.data,
                "revision": draft.revision,
            },
        )
        latest = self.quiz.paper_versions.first()
        self.assertNotEqual(latest.pk, old.version_id)
        practice = QuizPaperDelivery.objects.create(practice=self.quiz, version=latest)
        second = self.finish(self.start(practice), {"A/A01": ["b"], "B/B01": "0,7"})
        self.set_key("A/A01", key=["b"])
        self.set_key("B/B01", key="0,7")
        self.regrade(**{"A/A01": "new", "B/B01": "new"})
        for session, score in ((first, 5), (second, 10)):
            session.attempt.refresh_from_db()
            self.assertEqual(session.attempt.score, score)

    def test_assigning_again_does_not_change_the_clock_of_a_place_in_use(self):
        delivery = self.assign()
        self.start(delivery)
        close = timezone.localtime(timezone.now() + timedelta(hours=2))
        self.assign(close_at=close.strftime("%Y-%m-%dT%H:%M"))
        delivery.refresh_from_db()
        self.assertIsNone(delivery.close_at)

    def test_admin_can_delete_a_lesson_that_has_a_paper(self):
        delivery = self.assign()
        slot = delivery.lesson
        url = reverse("admin:judge_courselessonquiz_delete", args=[slot.pk])
        self.assertContains(self.client.get(url), 'name="post"')
        own = reverse("admin:judge_quizpaperdelivery_delete", args=[delivery.pk])
        self.assertEqual(self.client.get(own).status_code, 403)
        self.client.post(url, {"post": "yes"})
        self.assertFalse(QuizPaperDelivery.objects.filter(pk=delivery.pk).exists())

    def test_changed_shape_or_unknown_question_is_refused(self):
        delivery = self.assign()
        self.finish(self.start(delivery), {"A/A01": ["b"]})
        question = next(
            q for _, _, q in questions(delivery.version.data) if q["id"] == "A01"
        )
        options = question["options"] + [{"id": "z", "text": "thêm"}]
        self.set_key("A/A01", key=["z"], options=options)
        page = self.client.get(reverse("paper_regrade", args=[self.quiz.code]))
        self.assertContains(page, "Chưa có đáp án nào thay đổi")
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
        self.assertContains(page, "5,00 / 5,00")
        self.assertNotContains(page, "5,00 / 10,00")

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


class TeacherScreensTest(AfterAssignCase):
    """The shortened screens keep every road the longer ones had."""

    def archive(self, value=True):
        QuizPaperDraft.objects.filter(quiz=self.quiz).update(archived=value)

    def test_grading_tabs_stay_in_the_lesson(self):
        other = CourseLesson.objects.create(
            course=self.course, title="Bài khác", content="", points=10
        )
        delivery = self.assign()
        self.finish(self.start(delivery), {"A/A01": ["a"]})
        self.client.post(
            self.route("assign"),
            {
                "target": "lesson",
                "lesson": other.pk,
                "time_limit": 0,
                "points": 10,
                "max_attempts": 1,
            },
        )
        elsewhere = QuizPaperDelivery.objects.get(lesson__lesson=other)
        self.finish(self.start(elsewhere), {"A/A01": ["a"]})
        page = self.client.get(
            reverse("grading_dashboard"),
            {"quiz": self.quiz.code, "scope": "lesson", "lesson": self.lesson.pk},
        )
        self.assertEqual(page.context["status_counts"]["all"], 1)
        tabs = re.findall(r'<a href="(\?status=[^"]*)"', page.content.decode())
        self.assertEqual(len(tabs), 3)
        for tab in tabs:
            query = QueryDict(unescape(tab)[1:])
            self.assertEqual(query["lesson"], str(self.lesson.pk))
            self.assertEqual(query["scope"], "lesson")
        shown = self.client.get(reverse("grading_dashboard") + unescape(tabs[0]))
        self.assertEqual(len(shown.context["attempts"]), 1)

    def test_archived_papers_can_still_be_reached(self):
        library = reverse("paper_library")
        self.archive()
        page = self.client.get(library)
        self.assertNotContains(page, "quiz-onboarding")
        self.assertContains(page, "?status=archived")
        self.assertContains(
            self.client.get(library, {"status": "archived"}), self.quiz.title
        )

    def test_first_steps_only_for_an_empty_library(self):
        newcomer = User.objects.create_user("newcomer", password="x")
        Profile.objects.get_or_create(
            user=newcomer, defaults={"language": Language.objects.first()}
        )
        newcomer.user_permissions.add(Permission.objects.get(codename="add_quiz"))
        self.client.force_login(newcomer)
        page = self.client.get(reverse("paper_library"))
        self.assertContains(page, "quiz-onboarding-steps")
        self.client.force_login(self.author)
        page = self.client.get(reverse("paper_library"))
        self.assertNotContains(page, "quiz-onboarding-steps")

    def test_lesson_offers_quiz_only_to_people_who_can_make_one(self):
        lesson = reverse(
            "course_lesson_detail", args=[self.course.slug, self.lesson.pk]
        )
        road = f"{reverse('paper_library')}?lesson={self.lesson.pk}"
        self.assertTrue(self.author.has_perm("judge.add_quiz"))
        self.assertContains(self.client.get(lesson), road)
        CourseRole.objects.filter(course=self.course, user=self.student.profile).update(
            role="AS"
        )
        self.client.force_login(self.student)
        page = self.client.get(lesson)
        self.assertContains(page, "edit_lessons_new")
        self.assertNotContains(page, road)

    def test_waiting_essay_never_reads_as_zero(self):
        draft = self.set_key("A/A01", kind="ES", key=None)
        draft = self.set_key("B/B01", kind="ES", key=None)
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Tự luận",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        session = self.finish(
            self.start(self.assign()), {"A/A01": "Một", "B/B01": "Hai"}
        )
        marking = self.client.get(self.route("manual", session.pk))
        self.assertContains(marking, "Chờ chấm")
        self.assertNotContains(marking, "Phần đã chấm")
        self.client.force_login(self.student)
        page = self.client.get(self.route("result", session.pk))
        self.assertContains(page, "Đang chờ giáo viên chấm")
        self.assertNotContains(page, "0 / ")

    def test_edition_is_named_only_from_the_second_one(self):
        def give():
            return self.client.post(
                self.route("assign"),
                {
                    "target": "lesson",
                    "lesson": self.lesson.pk,
                    "time_limit": 0,
                    "points": 10,
                    "max_attempts": 1,
                },
                follow=True,
            )

        page = give()
        self.assertContains(page, "Đã giao đề.")
        self.assertNotContains(page, "bản 1")
        draft = self.set_key("A/A01", points="2")
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Đề",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        self.assertContains(give(), "Đã giao đề, bản 2.")


class ExtensionPeopleTest(AfterAssignCase):
    def extend(self, delivery, *names, **values):
        url = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        page = self.client.get(url)
        return self.client.post(
            url,
            {
                "action": "extend",
                "username": names,
                "mode": "add",
                "snapshot": page.context["extension_snapshot"],
                "minutes": 5,
                **values,
            },
            follow=True,
        )

    def test_the_class_is_offered_and_several_students_get_time_at_once(self):
        delivery = self.assign()
        second = self.outside.profile
        page = self.extend(delivery, self.student.username, second.user.username)
        self.assertContains(page, "không thuộc khóa học này")
        self.assertFalse(delivery.extensions.exists())
        self.assertNotIn(second.user.username, dict(page.context["people"]))
        CourseRole.objects.create(course=self.course, user=second, role="ST")
        page = self.extend(delivery, self.student.username, second.user.username)
        self.assertContains(page, "cho 2 học sinh")
        self.assertIn(second.user.username, dict(page.context["people"]))
        self.assertEqual(
            list(delivery.extensions.values_list("minutes", flat=True)), [5, 5]
        )
        self.assertContains(self.extend(delivery), "Chọn học sinh cần gia hạn.")
        CourseRole.objects.filter(user=second).update(role="AS")
        people = [p[0] for p in self.extend(delivery).context["people"]]
        self.assertEqual(people[-1], second.user.username)

    def test_a_whole_class_costs_a_few_queries_and_keeps_its_rows(self):
        delivery = self.assign()
        names = []
        for at in range(12):
            user = User.objects.create_user(f"lop{at:02}", first_name=f"Bạn {at}")
            profile, _ = Profile.objects.get_or_create(user=user)
            CourseRole.objects.create(course=self.course, user=profile, role="ST")
            names.append(user.username)
        session = self.start(delivery, profile.user)
        before = session.deadline
        self.assertContains(self.extend(delivery, *names), "cho 12 học sinh")
        session.refresh_from_db()
        self.assertAlmostEqual(
            session.deadline,
            before + timedelta(minutes=5),
            delta=timedelta(seconds=1),
        )
        rows = dict(delivery.extensions.values_list("user__user__username", "pk"))
        url = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        data = {"action": "extend", "mode": "add", "minutes": 5}
        counts = []
        for some in (names[:2], names):
            snapshot = self.client.get(url).context["extension_snapshot"]
            with CaptureQueriesContext(connection) as queries:
                self.client.post(url, {**data, "username": some, "snapshot": snapshot})
            counts.append(len(queries))
        self.assertLessEqual(counts[1] - counts[0], 3)
        after = delivery.extensions.values_list("user__user__username", "pk", "minutes")
        self.assertEqual({name: pk for name, pk, _ in after}, rows)
        self.assertEqual(sorted(m for _, _, m in after), [10] * 10 + [15] * 2)

    def test_a_large_class_is_searched_on_the_server(self):
        delivery = self.assign()
        rules = reverse("paper_delivery_rules", args=[self.quiz.code, delivery.pk])
        find = reverse("paper_delivery_people", args=[self.quiz.code, delivery.pk])
        self.assertNotContains(self.client.get(rules), "data-search-url")
        with patch("judge.views.quiz_paper_manage.PEOPLE", 1):
            page = self.client.get(rules)
        self.assertContains(page, f'data-search-url="{find}"')
        self.assertEqual(page.context["people"], [])
        found = self.client.get(find, {"term": "ánh"}).json()
        self.assertEqual([p["id"] for p in found["results"]], ["paperstudent"])
        self.assertFalse(found["pagination"]["more"])
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(find).status_code, 403)

    def test_an_invited_student_gets_listening_before_coming_in(self):
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 30}
        )
        delivery = QuizPaperDelivery.objects.get(contest__contest=self.contest)
        name = self.student.username
        page = self.extend(delivery, name, plays=2)
        self.assertContains(page, "không thuộc kỳ thi này")
        self.contest.is_private = True
        self.contest.save(update_fields=["is_private"])
        self.contest.private_contestants.add(self.student.profile)
        self.assertContains(self.extend(delivery, name, plays=2), "Đã cấp thêm cho")
        self.assertEqual(delivery.extensions.get().plays, 2)
        Contest.objects.filter(pk=self.contest.pk).update(
            is_private=False, is_organization_private=True
        )
        self.assertIn(name, dict(self.extend(delivery).context["people"]))
        delivery.extensions.all().delete()
        self.assertNotIn(name, dict(self.extend(delivery).context["people"]))
        group = Organization.objects.create(
            name="Nhóm", slug="nhom", short_name="N", registrant=self.author.profile
        )
        self.contest.organizations.add(group)
        self.student.profile.organizations.add(group)
        self.assertIn(name, dict(self.extend(delivery).context["people"]))


class ContestFormatQuizTest(AfterAssignCase):
    """Every format counts a paper, whatever else the contest holds."""

    def test_a_paper_counts_in_amoj_and_vnoj(self):
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 30}
        )
        delivery = QuizPaperDelivery.objects.get(contest__contest=self.contest)
        row = delivery.contest
        now = timezone.now()
        group = ProblemGroup.objects.create(name="fmt", full_name="fmt")
        problem = Problem.objects.create(
            code="fmtcode",
            name="Code",
            group=group,
            time_limit=1,
            memory_limit=65536,
            points=100,
        )
        code = ContestProblem.objects.create(
            contest=self.contest, problem=problem, points=100, order=9, partial=True
        )
        Contest.objects.filter(pk=self.contest.pk).update(
            start_time=now - timedelta(minutes=30)
        )
        entry = ContestParticipation.objects.create(
            contest=self.contest,
            user=self.student.profile,
            real_start=now - timedelta(minutes=30),
        )
        attempt = QuizAttempt.objects.create(
            quiz=self.quiz,
            user=self.student.profile,
            contest_participation=entry,
            is_submitted=True,
            score=5,
            max_score=10,
        )
        QuizAttempt.objects.filter(pk=attempt.pk).update(
            end_time=now - timedelta(minutes=20)
        )
        language = Language.objects.first()
        for minutes, points, result in ((25, 40, "WA"), (15, 100, "AC")):
            sent = Submission.objects.create(
                user=self.student.profile,
                problem=problem,
                language=language,
                status="D",
                result=result,
                points=points,
                case_points=points,
                case_total=100,
            )
            Submission.objects.filter(pk=sent.pk).update(
                date=now - timedelta(minutes=minutes)
            )
            ContestSubmission.objects.create(
                submission=sent, problem=code, participation=entry, points=points
            )
            SubmissionTestCase.objects.create(
                submission=sent, case=1, status=result, points=points, total=100
            )
        minute = 60
        for name, config, cumtime in (
            ("vnoj", None, (10 + 15 + 5) * minute),
            ("amoj", None, (10 + 15 + 5) * minute),
            ("amoj", {"scoreRule": "ioi"}, (10 + 15 + 5) * minute),
            # The last submission counts; its own try is not a penalty.
            ("amoj", {"scoreRule": "ultimate"}, (10 + 15) * minute),
            ("amoj", {"cumtime": False}, 0),
        ):
            with self.subTest(format=name, config=config):
                Contest.objects.filter(pk=self.contest.pk).update(
                    format_name=name, format_config=config
                )
                for hidden in (True, False):
                    ContestProblem.objects.filter(pk=row.pk).update(
                        is_result_hidden=hidden
                    )
                    entry = ContestParticipation.objects.get(pk=entry.pk)
                    entry.recompute_results()
                    entry.refresh_from_db()
                    self.assertEqual(entry.score, 100 if hidden else 115)
                    self.assertEqual(entry.score_final, 115)
                self.assertAlmostEqual(entry.cumtime, cumtime, delta=3)
                cell = entry.contest.format.display_user_problem(entry, row)
                self.assertIn(">15<", cell)
                self.assertIn(f"/{self.quiz.pk}/", cell)
                cell = entry.contest.format.display_user_problem(entry, code)
                self.assertIn(
                    ">100<", cell.replace(" ", "").replace("100<small", "100<")
                )


class AssignFromLessonTest(AfterAssignCase):
    """A lesson leads to its paper, and one paper goes to several lessons."""

    def lessons(self, *titles, **extra):
        return [
            CourseLesson.objects.create(
                course=self.course, title=title, content="", points=10, **extra
            )
            for title in titles
        ]

    def give(self, *lessons, **extra):
        return self.client.post(
            self.route("assign"),
            {
                "target": "lesson",
                "lesson": [item.pk for item in lessons],
                "time_limit": 30,
                "points": 7,
                "max_attempts": 2,
                **extra,
            },
            follow=True,
        )

    def as_teacher(self):
        """The sample author is an administrator, who manages every course."""
        self.outside.user_permissions.add(Permission.objects.get(codename="add_quiz"))
        self.quiz.authors.add(self.outside.profile)
        CourseRole.objects.create(
            course=self.course, user=self.outside.profile, role="TE"
        )
        self.client.force_login(self.outside)

    def test_one_paper_goes_to_several_lessons(self):
        two, three = self.lessons("Hai", "Ba")
        self.assertContains(self.give(self.lesson, two, three), "cho 3 bài học")
        rows = QuizPaperDelivery.objects.filter(lesson__quiz=self.quiz)
        self.assertEqual(rows.count(), 3)
        self.assertEqual(set(rows.values_list("time_limit", flat=True)), {30})
        # A lesson in use keeps its rules and does not hold back the others.
        self.start(rows.get(lesson__lesson=two))
        page = self.give(two, three, time_limit=45)
        self.assertContains(page, "Chưa giao Hai:")
        self.assertEqual(rows.get(lesson__lesson=two).time_limit, 30)
        self.assertEqual(rows.get(lesson__lesson=three).time_limit, 45)

    def test_a_lesson_of_another_course_stops_the_whole_assignment(self):
        self.as_teacher()
        other = Course.objects.create(slug="khac", name="Khác", about="QA")
        foreign = CourseLesson.objects.create(
            course=other, title="Lạ", content="", points=10
        )
        hidden = self.lessons("Ẩn", is_visible=False)[0]
        self.assertEqual(self.give(self.lesson, foreign).status_code, 403)
        self.assertEqual(self.give(self.lesson, hidden).status_code, 404)
        self.assertContains(self.give(), "Chọn ít nhất một bài học.")
        self.assertFalse(CourseLessonQuiz.objects.exists())

    def test_a_paper_made_from_a_lesson_is_ready_for_it(self):
        library = reverse("paper_library") + f"?lesson={self.lesson.pk}"
        self.assertContains(self.client.get(library), "để giao vào bài học")
        page = self.client.post(library, {"title": "Đề cho bài"}, follow=True)
        self.assertEqual(page.context["planned_lesson"], self.lesson)
        self.assertContains(page, f'value="{self.lesson.pk}" selected')
        page = self.client.get(self.route("edit") + f"?lesson={self.lesson.pk}")
        self.assertEqual(page.context["planned_lesson"], self.lesson)
        self.assertIsNone(self.give(self.lesson).context["planned_lesson"])
        self.client.force_login(self.student)
        self.assertNotEqual(self.client.get(library).status_code, 500)

    def test_a_lesson_of_another_teacher_is_not_revealed(self):
        self.as_teacher()
        other = Course.objects.create(slug="khac", name="Khác", about="QA")
        foreign = CourseLesson.objects.create(
            course=other, title="Tên bài kín", content="", points=10
        )
        for url in (reverse("paper_library"), self.route("edit")):
            page = self.client.get(f"{url}?lesson={foreign.pk}")
            self.assertNotContains(page, "Tên bài kín")


class CourseGradesTest(AfterAssignCase):
    """What a sectioned Quiz tells the course: grades, unlocking and graders."""

    def essay(self):
        draft = self.set_key("B/B01", kind="ES", key=None)
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Tự <b>luận</b>",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)

    def cell(self, person, name="course_grades_lesson"):
        self.client.force_login(person)
        page = self.client.get(reverse(name, args=[self.course.slug, self.lesson.pk]))
        self.assertEqual(page.status_code, 200)
        return page.context["grades"][self.student.profile], page

    def popup(self, person, delivery):
        self.client.force_login(person)
        return self.client.get(
            reverse(
                "course_lesson_user_quiz_attempts_ajax",
                args=[
                    self.course.slug,
                    self.lesson.pk,
                    self.student.username,
                    delivery.lesson_id,
                ],
            )
        )

    def result_link(self, session):
        return reverse(
            "lesson_quiz_result",
            args=[
                self.course.slug,
                self.lesson.pk,
                self.quiz.code,
                session.attempt_id,
            ],
        )

    def grade(self, session, mark):
        self.client.force_login(self.author)
        session.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.route("manual", session.pk),
                {"revision": session.revision, "B/B01": mark},
            )
        self.assertEqual(response.status_code, 302)

    def test_table_tells_who_has_not_started_who_works_and_what_waits(self):
        self.essay()
        delivery = self.assign()
        key = f"quiz_{delivery.lesson_id}"
        seen = [grades_version(self.course, [self.lesson])]

        def look(state, label):
            row, page = self.cell(self.author)
            self.assertEqual(row[key]["state"], state)
            self.assertContains(page, label)
            return page

        self.assertNotContains(look("new", "Chưa làm"), "status=needs_grading")
        session = self.start(delivery)
        seen.append(grades_version(self.course, [self.lesson]))
        look("working", "Đang làm")
        self.finish(session, {"B/B01": "Bài viết"})
        seen.append(grades_version(self.course, [self.lesson]))
        page = look("submitted", "Chấm 1 bài")
        self.assertContains(page, f"lesson={self.lesson.pk}&amp;status=needs_grading")
        self.assertEqual(len(set(seen)), 3)
        _row, page = self.cell(self.student)
        self.assertNotContains(page, "status=needs_grading")

    def test_score_reaches_every_grade_page_and_unlocks_the_next_lesson(self):
        following = CourseLesson.objects.create(
            course=self.course, title="Bài sau", content="", points=10, order=2
        )
        CourseLesson.objects.filter(pk=self.lesson.pk).update(order=1)
        CourseLessonPrerequisite.objects.create(
            course=self.course, source_order=1, target_order=2, required_percentage=50
        )
        delivery = self.assign()
        profile = self.student.profile
        overview = reverse("course_grades", args=[self.course.slug])

        def locked():
            self.client.force_login(self.student)
            self.client.get(reverse("course_detail", args=[self.course.slug]))
            return get_lesson_lock_status(profile, self.course)[following.pk]

        self.assertTrue(locked())
        self.finish(self.start(delivery), {"A/A01": ["a"], "B/B01": "x"})
        best = BestQuizAttempt.objects.get()
        self.assertGreater(best.score, 0)
        percent = float(best.score / best.max_score * 100)
        grades, _ = self.cell(self.author)
        self.assertAlmostEqual(grades["total"]["percentage"], percent)
        page = self.client.get(overview)
        value = page.context["grade_lessons"][profile][self.lesson.pk]
        self.assertAlmostEqual(value["percentage"], percent)
        self.assertGreaterEqual(percent, 50)
        self.assertFalse(locked())

    def test_waiting_essay_is_labelled_until_it_is_marked(self):
        self.essay()
        delivery = self.assign()
        before = grades_version(self.course, [self.lesson])
        session = self.finish(
            self.start(delivery), {"A/A01": ["a"], "B/B01": "Bài viết"}
        )
        self.assertNotEqual(before, grades_version(self.course, [self.lesson]))
        grades, page = self.cell(self.author)
        self.assertTrue(grades[f"quiz_{delivery.lesson_id}"]["pending"])
        self.assertContains(page, "Chờ chấm")
        self.assertEqual(
            self.client.get(
                reverse(
                    "course_grades_lesson_export",
                    args=[self.course.slug, self.lesson.pk],
                )
            ).status_code,
            200,
        )
        for person in (self.author, self.student):
            self.assertContains(self.popup(person, delivery), "Chờ chấm")
        self.client.force_login(self.student)
        self.assertContains(
            self.client.get(
                reverse("course_lesson_detail", args=[self.course.slug, self.lesson.pk])
            ),
            "Chờ chấm",
        )
        self.grade(session, "5")
        grades, page = self.cell(self.author)
        self.assertAlmostEqual(grades["total"]["percentage"], 100)
        self.assertNotContains(page, "Chờ chấm")
        self.assertContains(self.popup(self.author, delivery), "(100%)")
        # A later essay waits next to the score that already counts.
        self.finish(self.start(delivery), {"B/B01": "Bài khác"})
        grades, page = self.cell(self.author)
        self.assertAlmostEqual(grades["total"]["percentage"], 100)
        self.assertContains(page, "Chờ chấm")

    def test_result_link_leads_each_person_to_their_page(self):
        delivery = self.assign()
        session = self.finish(self.start(delivery), {"A/A01": ["a"]})
        link = self.result_link(session)
        teacher = paper_tests.User.objects.create_user("course-teacher")
        paper_tests.Profile.objects.get_or_create(user=teacher)
        classmate = paper_tests.User.objects.create_user("classmate")
        paper_tests.Profile.objects.get_or_create(user=classmate)
        for person, role in ((teacher, "TE"), (classmate, "ST")):
            CourseRole.objects.create(
                course=self.course, user=person.profile, role=role
            )
        for person, name in ((self.student, "result"), (teacher, "manual")):
            self.assertContains(self.popup(person, delivery), link)
            self.assertRedirects(self.client.get(link), self.route(name, session.pk))
        self.assertNotContains(self.popup(classmate, delivery), link)
        self.assertEqual(self.client.get(link).status_code, 404)

    def test_hidden_result_does_not_leak_through_the_grades(self):
        delivery = self.assign(hide_results="1")
        self.finish(self.start(delivery), {"A/A01": ["a"], "B/B01": "x"})
        key = f"quiz_{delivery.lesson_id}"
        grades, _ = self.cell(self.student)
        self.assertTrue(grades[key]["is_result_hidden"])
        self.assertEqual(grades[key]["achieved"], 0)
        self.assertEqual(grades["total"]["percentage"], 0)
        page = self.client.get(reverse("course_grades", args=[self.course.slug]))
        value = page.context["grade_lessons"][self.student.profile][self.lesson.pk]
        self.assertEqual(value["percentage"], 0)
        grades, _ = self.cell(self.author)
        self.assertGreater(grades["total"]["percentage"], 0)

    def test_graders_of_the_place_are_told_once_per_attempt(self):
        self.essay()
        delivery = self.assign()
        helper = paper_tests.User.objects.create_user("helper")
        paper_tests.Profile.objects.get_or_create(user=helper)
        CourseRole.objects.create(course=self.course, user=helper.profile, role="AS")
        self.finish(self.start(delivery), {"A/A01": ["a"]})
        # A blank essay is worth zero and waits for nobody.
        self.assertFalse(Notification.objects.exists())
        session = self.finish(self.start(delivery), {"B/B01": "Bài viết"})
        sent = Notification.objects.filter(category="quiz_needs_grading")
        self.assertEqual(
            set(sent.values_list("owner", flat=True)),
            {self.author.profile.pk, helper.profile.pk},
        )
        link = sent.first().html_link
        self.assertIn(self.route("manual", session.pk), link)
        self.assertNotIn("<b>", link)
        self.client.force_login(helper)
        self.assertEqual(
            self.client.get(self.route("manual", session.pk)).status_code, 200
        )

    def test_contest_popup_and_graders(self):
        self.essay()
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        place = QuizPaperDelivery.objects.get(contest__isnull=False)
        self.contest.start_time = timezone.now() - timedelta(minutes=5)
        self.contest.save(update_fields=["start_time"])
        entry, _ = ContestParticipation.objects.get_or_create(
            contest=self.contest,
            user=self.student.profile,
            virtual=0,
            defaults={"real_start": timezone.now()},
        )
        session = start_session(self.quiz, entry, delivery=place)
        session = self.finish(session, {"A/A01": ["a"], "B/B01": "Bài viết"})
        self.assertEqual(
            set(Notification.objects.values_list("owner", flat=True)),
            set(self.contest.editor_ids),
        )
        self.client.force_login(self.author)
        page = self.client.get(
            reverse(
                "contest_quiz_attempts_ajax",
                args=[self.contest.key, entry.pk, self.quiz.pk],
            )
        )
        self.assertContains(page, "Chờ chấm")
        link = reverse("quiz_result", args=[self.quiz.code, session.attempt_id])
        self.assertContains(page, link)
        self.assertRedirects(self.client.get(link), self.route("manual", session.pk))


class CloneTest(AfterAssignCase):
    """Cloned lessons and contests keep the paper, its version and its rules."""

    def newer_version(self):
        draft = self.set_key("A/A01", key=["b"])
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Bản mới",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        self.assertEqual(self.quiz.paper_versions.count(), 2)

    def clone_lesson(self):
        target = Course.objects.create(slug="next", name="Lớp sau", about="QA")
        for person, role in ((self.author, "TE"), (self.student, "ST")):
            CourseRole.objects.create(course=target, user=person.profile, role=role)
        page = self.client.post(
            reverse("clone_course_lesson", args=[self.course.slug, self.lesson.pk]),
            {"title": "Bài sao", "course": target.slug},
            follow=True,
        )
        self.assertEqual(page.status_code, 200)
        return CourseLesson.objects.get(course=target), page

    def clone_contest(self, **changes):
        for field, value in changes.items():
            setattr(self.contest, field, value)
        self.contest.save()
        page = self.client.post(
            reverse("contest_clone", args=[self.contest.key]),
            {"key": "copied", "target_type": "course", "course": self.course.pk},
            follow=True,
        )
        self.assertEqual(page.status_code, 200)
        self.clone_page = page
        return Contest.objects.get(key="copied").contest_problems.get(quiz=self.quiz)

    def test_lesson_keeps_version_and_rules_but_not_dates_or_people(self):
        delivery = self.assign(
            points=7,
            max_attempts=3,
            time_limit=25,
            hide_results="1",
            open_at=self.at(days=-3),
            close_at=self.at(days=30),
            review_what="answers",
            review_when="date",
            review_at=self.at(days=-1),
        )
        delivery.extensions.create(user=self.student.profile, minutes=15)
        self.finish(self.start(delivery), {"A/A01": ["a"]})
        plain = Quiz.objects.create(code="plainquiz", title="Quiz cũ")
        CourseLessonQuiz.objects.create(
            lesson=self.lesson, quiz=plain, points=4, order=9, is_visible=False
        )
        self.newer_version()
        copy, page = self.clone_lesson()
        self.assertContains(page, "Bản sao không giữ giờ mở")
        links = {link.quiz_id: link for link in copy.lesson_quizzes.all()}
        self.assertEqual(set(links), {self.quiz.pk, plain.pk})
        self.assertEqual((links[plain.pk].points, links[plain.pk].order), (4, 9))
        self.assertFalse(links[plain.pk].is_visible)
        link = links[self.quiz.pk]
        self.assertEqual((link.points, link.max_attempts), (7, 3))
        self.assertTrue(link.is_result_hidden)
        copied = link.paper_delivery
        self.assertNotEqual(copied.pk, delivery.pk)
        self.assertEqual(copied.version_id, delivery.version_id)
        self.assertEqual(copied.version.number, 1)
        self.assertEqual(copied.time_limit, 25)
        self.assertEqual((copied.review_what, copied.review_when), ("answers", "date"))
        self.assertIsNone(copied.open_at or copied.close_at or copied.review_at)
        self.assertFalse(copied.extensions.exists())
        self.assertFalse(link.best_attempts.exists())
        # The old review date has passed; the new class must still wait.
        session = self.finish(self.start(copied), {"A/A01": ["a"]})
        self.assertEqual(review_rights(session), (False, False))
        self.assertIn("chưa đặt ngày", review_notice(session))
        rules = reverse("paper_delivery_rules", args=[self.quiz.code, copied.pk])
        self.assertContains(page, f'<a href="{rules}">Bản mới</a>')
        # The source is left as it was.
        delivery.refresh_from_db()
        self.assertIsNotNone(delivery.review_at)
        self.assertEqual(self.lesson.lesson_quizzes.count(), 2)

    def test_lesson_without_dates_needs_no_notice(self):
        self.assign()
        _, page = self.clone_lesson()
        self.assertNotContains(page, "Bản sao không giữ")

    def attach(self, **extra):
        self.client.post(
            self.route("attach"),
            {"contest": self.contest.pk, "points": 30, **extra},
        )
        return QuizPaperDelivery.objects.get(contest__contest=self.contest)

    def test_contest_keeps_version_rules_and_attempt_limit(self):
        delivery = self.attach(
            review_what="marks", review_when="date", review_at=self.at(days=9)
        )
        self.newer_version()
        row = self.clone_contest()
        self.assertEqual((row.points, row.max_submissions), (30, 1))
        self.assertTrue(row.is_result_hidden)
        copied = row.paper_delivery
        self.assertNotEqual(copied.pk, delivery.pk)
        self.assertEqual(copied.version_id, delivery.version_id)
        self.assertEqual((copied.review_what, copied.review_when), ("marks", "date"))
        self.assertIsNone(copied.review_at)
        self.assertContains(self.clone_page, "Bản sao không giữ giờ mở")
        delivery.refresh_from_db()
        self.assertEqual(delivery.contest.contest_id, self.contest.pk)
        self.assertIsNotNone(delivery.review_at)

    def test_published_results_of_a_finished_contest_start_hidden(self):
        delivery = self.attach()
        delivery.contest.is_result_hidden = False
        delivery.contest.save()
        now = timezone.now()
        row = self.clone_contest(
            start_time=now - timedelta(hours=3), end_time=now - timedelta(hours=1)
        )
        self.assertTrue(row.is_result_hidden)
        delivery.contest.refresh_from_db()
        self.assertFalse(delivery.contest.is_result_hidden)

    def test_choice_made_before_the_contest_is_kept(self):
        delivery = self.attach()
        delivery.contest.is_result_hidden = False
        delivery.contest.save()
        self.assertFalse(self.clone_contest().is_result_hidden)
