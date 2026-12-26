"""Work run by a worker, practice runs of contests, and listening on phones."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    ContestParticipation,
    ContestProblem,
    Course,
    CourseLesson,
    CourseLessonQuiz,
    CourseRole,
    ExamPaper,
    ExamSeries,
    QuizPaperDelivery,
    QuizPaperDraft,
    QuizPaperExtension,
    QuizPaperJob,
)
from judge.models.course import RoleInCourse
from judge.tests import test_quiz_paper as paper_tests
from judge.tests.test_quiz_ai import Fake, solved
from judge.utils import quiz_ai
from judge.utils.exam_library import create_mock_contest, start_mock
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_sessions import start_session
from judge.views.quiz_paper import _save_audio, _visible, run_job
from judge.tasks.quiz_paper import close_expired_quiz_papers


def run_now(args, **options):
    run_job(args[0])


@override_settings(OPENROUTER_API_KEY="k", QUIZ_AI_ENABLED=True, QUIZ_JOBS_ASYNC=True)
class QuizJobTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        cache.clear()
        self.client.force_login(self.author)
        self.publish()
        self.body = {
            "action": "ai",
            "task": "review",
            "question": {
                "id": "1",
                "kind": "MC",
                "points": "1",
                "body": "2 + 3 = ?",
                "options": [{"id": "a", "text": "4"}, {"id": "b", "text": "5"}],
                "key": ["b"],
                "explanation": "",
            },
        }

    def poll(self, job):
        return self.post_json("save", {"action": "job", "id": job})

    def test_ai_is_queued_and_its_answer_fetched_once(self):
        with patch("judge.tasks.quiz_paper.run_quiz_job.apply_async") as queue:
            with self.captureOnCommitCallbacks(execute=True):
                job = self.post_json("save", self.body).json()["job"]
        queue.assert_called_once()
        self.assertEqual(self.poll(job).json()["state"], "queued")
        with patch.object(quiz_ai, "get_provider", return_value=Fake(solved("B"))):
            run_job(job)
        done = self.poll(job)
        self.assertEqual(done.json().get("verdict"), "agree", done.content[:300])
        self.assertEqual(self.poll(job).status_code, 404)

    def test_errors_owner_and_limits(self):
        with patch("judge.tasks.quiz_paper.run_quiz_job.apply_async", run_now):
            with patch.object(
                quiz_ai, "get_provider", return_value=Fake(PaperError("x"))
            ):
                with self.captureOnCommitCallbacks(execute=True):
                    job = self.post_json("save", self.body).json()["job"]
        failed = self.poll(job)
        self.assertEqual(failed.status_code, 400)
        self.assertIn("error", failed.json())
        with patch("judge.tasks.quiz_paper.run_quiz_job.apply_async"):
            with self.captureOnCommitCallbacks(execute=True):
                job = self.post_json("save", self.body).json()["job"]
            self.quiz.curators.add(self.outside.profile)
            self.client.force_login(self.outside)
            self.assertEqual(self.poll(job).status_code, 404)
            self.assertEqual(self.poll("not-a-uuid").status_code, 404)
            self.quiz.curators.remove(self.outside.profile)
            self.client.force_login(self.author)
            for _ in range(5):
                self.post_json("save", self.body)
            self.assertEqual(self.post_json("save", self.body).status_code, 400)
        # A teacher who lost the paper before the worker started gets nothing.
        QuizPaperJob.objects.filter(pk=job).update(
            state="queued", owner=self.outside.profile
        )
        run_job(job)
        self.quiz.curators.add(self.outside.profile)
        self.client.force_login(self.outside)
        self.assertIn("quyền", self.poll(job).json()["error"])

    def test_tex_download_stays_in_the_request_and_old_jobs_are_cleared(self):
        response = self.post_json(
            "save",
            {
                "action": "print",
                "want": "tex",
                "title": "Đề",
                "paper": QuizPaperDraft.objects.get(quiz=self.quiz).data,
                "options": {},
            },
        )
        self.assertIn("zip", response.json())
        QuizPaperJob.objects.create(
            owner=self.author.profile, quiz=self.quiz, action="ai", payload=b"x"
        )
        QuizPaperJob.objects.update(created=timezone.now() - timedelta(hours=2))
        close_expired_quiz_papers()
        self.assertFalse(QuizPaperJob.objects.exists())

    def test_ai_needs_permission_before_queueing(self):
        self.client.force_login(self.outside)
        self.quiz.curators.add(self.outside.profile)
        with patch("judge.tasks.quiz_paper.run_quiz_job.apply_async") as queue:
            self.assertEqual(self.post_json("save", self.body).status_code, 403)
        queue.assert_not_called()


class PracticeRunTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        self.client.force_login(self.author)
        self.publish()

    def test_virtual_participation_takes_the_paper_and_sees_its_own_result(self):
        self.client.post(
            self.route("attach"), {"contest": self.contest.pk, "points": 10}
        )
        place = QuizPaperDelivery.objects.get(contest__isnull=False)
        self.contest.start_time = timezone.now() - timedelta(days=3)
        self.contest.end_time = timezone.now() - timedelta(days=2)
        self.contest.save()
        participation = ContestParticipation.objects.create(
            contest=self.contest,
            user=self.student.profile,
            real_start=timezone.now(),
            virtual=1,
        )
        session = start_session(self.quiz, participation, delivery=place)
        self.assertEqual(session.deadline, participation.end_time)
        request = SimpleNamespace(user=self.student, in_contest=False)
        self.assertFalse(_visible(request, self.quiz, session))
        ContestParticipation.objects.filter(pk=participation.pk).update(
            real_start=timezone.now() - timedelta(days=2)
        )
        session.attempt.contest_participation.refresh_from_db()
        session.attempt.contest_participation.__dict__.pop("end_time", None)
        ContestProblem.objects.filter(pk=place.contest_id).update(
            is_result_hidden=False
        )
        self.assertTrue(_visible(request, self.quiz, session))
        spectator = ContestParticipation.objects.create(
            contest=self.contest,
            user=self.outside.profile,
            real_start=timezone.now(),
            virtual=ContestParticipation.SPECTATE,
        )
        with self.assertRaises(PaperError):
            start_session(self.quiz, spectator, delivery=place)

    def test_library_practice_run_carries_the_paper(self):
        course = Course.objects.create(name="Thư viện", slug="lib-quiz", is_open=True)
        CourseRole.objects.create(
            course=course, user=self.student.profile, role=RoleInCourse.STUDENT
        )
        lesson = CourseLesson.objects.create(
            course=course, title="Đề 2025", content="", points=100
        )
        slot = CourseLessonQuiz.objects.create(lesson=lesson, quiz=self.quiz, points=40)
        series = ExamSeries.objects.create(
            title="Đề thử",
            slug="de-thu",
            category="HSG",
            level="THCS",
            is_published=True,
        )
        paper = ExamPaper.objects.create(
            series=series,
            title="2025",
            slug="y2025",
            year=2025,
            lesson=lesson,
            mock_minutes=60,
            mock_delayed=True,
            is_published=True,
        )
        mock = create_mock_contest(paper, self.author.profile)
        row = ContestProblem.objects.get(contest=mock)
        self.assertEqual((row.quiz_id, row.points), (self.quiz.pk, 40))
        self.assertEqual(row.paper_delivery.version_id, slot.paper_delivery.version_id)
        self.assertTrue(row.is_result_hidden)

        request = SimpleNamespace(user=self.student, profile=self.student.profile)
        mock_session = start_mock(request, paper)
        session = start_session(
            self.quiz, mock_session.participation, delivery=row.paper_delivery
        )
        self.assertFalse(_visible(request, self.quiz, session, slot=row))
        ContestParticipation.objects.filter(pk=mock_session.participation_id).update(
            library_deadline=timezone.now() - timedelta(seconds=1)
        )
        session.attempt.contest_participation.refresh_from_db()
        self.assertTrue(_visible(request, self.quiz, session, slot=row))


@override_settings(QUIZ_JOBS_ASYNC=False)
class ListeningTest(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def setUp(self):
        self.client.force_login(self.author)
        self.publish()
        self.token = _save_audio(self.quiz, b"ID3" + bytes(2000))
        draft = QuizPaperDraft.objects.get(quiz=self.quiz)
        draft.data["sections"][0]["groups"][0]["audio"] = {
            "asset": self.token,
            "plays": 1,
        }
        draft.save()
        draft.refresh_from_db()
        body = {
            "action": "publish",
            "revision": draft.revision,
            "title": "Nghe",
            "paper": draft.data,
            "settings": {},
        }
        self.assertEqual(self.post_json("save", body).status_code, 200)
        self.client.post(self.route("assign"), {"target": "practice", "time_limit": 10})
        self.delivery = QuizPaperDelivery.objects.get(practice=self.quiz)
        self.session = start_session(
            self.quiz, delivery=self.delivery, profile=self.student.profile
        )
        self.key = self.session.version.data["sections"][0]["id"] + "/"
        self.key += self.session.version.data["sections"][0]["groups"][0]["id"]

    def play(self):
        return self.post_json("work", {"play": self.key}, self.session.pk)

    def test_teacher_grants_more_listening(self):
        self.client.force_login(self.student)
        self.assertEqual(self.play().json()["left"], 0)
        self.assertEqual(self.play().status_code, 403)
        self.client.force_login(self.author)
        self.client.post(
            reverse("paper_delivery_rules", args=[self.quiz.code, self.delivery.pk]),
            {"action": "extend", "username": self.student.username, "plays": 2},
        )
        self.assertEqual(QuizPaperExtension.objects.get().plays, 2)
        self.client.force_login(self.student)
        page = self.client.get(self.route("take", self.session.pk))
        self.assertContains(page, 'data-left="2"')
        self.assertEqual(self.play().json()["left"], 1)

    def test_recording_answers_ranges(self):
        self.client.force_login(self.student)
        url = (
            reverse("paper_asset", args=[self.quiz.code, self.token[6:]])
            + f"?work={self.session.pk}"
        )
        whole = self.client.get(url)
        self.assertEqual((whole.status_code, whole["Accept-Ranges"]), (200, "bytes"))
        part = self.client.get(url, HTTP_RANGE="bytes=0-9")
        self.assertEqual(part.status_code, 206)
        self.assertEqual(part["Content-Range"], "bytes 0-9/2003")
        self.assertEqual(len(part.content), 10)
        tail = self.client.get(url, HTTP_RANGE="bytes=-3")
        self.assertEqual(tail["Content-Range"], "bytes 2000-2002/2003")
        self.assertEqual(
            self.client.get(url, HTTP_RANGE="bytes=5000-").status_code, 416
        )
