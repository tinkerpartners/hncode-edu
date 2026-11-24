"""Management regressions: immutable used assignments, import review and scoped lists."""

import io
from copy import deepcopy
from decimal import Decimal
from zipfile import ZipFile

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    ContestProblem,
    Course,
    CourseLesson,
    CourseLessonQuiz,
    CourseRole,
    QuizPaperDelivery,
    QuizAttempt,
    QuizPaperVersion,
)
from judge.tests import test_quiz_paper as paper_tests
from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_import import parse_markdown
from judge.utils.quiz_import_review import update_import_question
from judge.utils.quiz_paper_sessions import start_session


class QuizManagementTests(TestCase):
    setUpTestData = classmethod(paper_tests.PaperContestTest.setUpTestData.__func__)
    setUp = paper_tests.PaperContestTest.setUp
    route = paper_tests.PaperContestTest.route
    post_json = paper_tests.PaperContestTest.post_json
    publish = paper_tests.PaperContestTest.publish

    def lesson(self):
        course = Course.objects.create(slug="management", name="Management", about="QA")
        CourseRole.objects.create(course=course, user=self.author.profile, role="TE")
        CourseRole.objects.create(course=course, user=self.student.profile, role="ST")
        return CourseLesson.objects.create(
            course=course, title="Lesson", content="QA", points=10
        )

    def assign_lesson(self, lesson, **settings):
        return self.client.post(
            self.route("assign"),
            {
                "target": "lesson",
                "lesson": lesson.pk,
                "time_limit": 20,
                "points": 50,
                "max_attempts": 2,
                "hide_results": "1",
                **settings,
            },
        )

    def test_unused_lesson_assignment_updates_in_place_with_order_and_snapshot(self):
        self.publish()
        lesson = self.lesson()
        self.assign_lesson(lesson)
        slot = CourseLessonQuiz.objects.get(lesson=lesson, quiz=self.quiz)
        first_id = slot.pk
        self.assertEqual(slot.order, 1)
        version = self.quiz.paper_versions.first()
        second = QuizPaperVersion.objects.create(
            quiz=self.quiz,
            number=2,
            data=version.data,
            total=version.total,
            question_count=version.question_count,
        )
        self.assign_lesson(
            lesson,
            version_id=second.pk,
            points=100,
            time_limit=40,
            max_attempts=3,
            hide_results="0",
        )
        slot.refresh_from_db()
        self.assertEqual(slot.pk, first_id)
        self.assertEqual(
            (slot.points, slot.max_attempts, slot.is_result_hidden), (100, 3, False)
        )
        self.assertEqual(slot.paper_delivery.version_id, second.pk)
        self.assertEqual(slot.paper_delivery.time_limit, 40)
        self.assertEqual(QuizPaperDelivery.objects.filter(lesson=slot).count(), 1)

    def test_used_lesson_keeps_version_points_time_and_visibility(self):
        self.publish()
        lesson = self.lesson()
        self.assign_lesson(lesson)
        slot = lesson.lesson_quizzes.get()
        session = start_session(
            self.quiz, delivery=slot.paper_delivery, profile=self.student.profile
        )
        before = (slot.paper_delivery.version_id, session.deadline)
        response = self.assign_lesson(
            lesson, points=100, time_limit=60, hide_results="0"
        )
        self.assertEqual(response.status_code, 302)
        slot.refresh_from_db()
        self.assertEqual(
            (slot.points, slot.max_attempts, slot.is_result_hidden), (50, 2, True)
        )
        self.assertEqual(slot.paper_delivery.time_limit, 20)
        session.refresh_from_db()
        self.assertEqual((session.version_id, session.deadline), before)
        self.assertContains(
            self.client.get(self.route("edit")), "Nơi giao này đã có lượt làm"
        )

    def test_repeated_assignment_is_idempotent_even_after_attempt(self):
        self.publish()
        self.client.post(self.route("assign"), {"target": "practice", "time_limit": 15})
        delivery = self.quiz.practice_delivery
        start_session(self.quiz, delivery=delivery, profile=self.student.profile)
        response = self.client.post(
            self.route("assign"), {"target": "practice", "time_limit": 15}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            QuizPaperDelivery.objects.filter(practice=self.quiz).count(), 1
        )
        self.assertNotContains(
            self.client.get(self.route("edit")), "Nơi giao này đã có lượt làm"
        )
        self.client.post(self.route("assign"), {"target": "practice", "time_limit": 30})
        delivery.refresh_from_db()
        self.assertEqual(delivery.time_limit, 15)

    def test_start_reloads_configuration_resolved_before_assignment_change(self):
        self.publish()
        lesson = self.lesson()
        self.assign_lesson(lesson)
        stale = QuizPaperDelivery.objects.select_related("lesson", "version").get(
            lesson__lesson=lesson
        )
        self.assign_lesson(lesson, time_limit=35, max_attempts=4)
        session = start_session(self.quiz, delivery=stale, profile=self.student.profile)
        self.assertAlmostEqual(
            (session.deadline - session.attempt.start_time).total_seconds(),
            35 * 60,
            delta=3,
        )

    def test_contest_assignment_updates_existing_slot_and_rejects_started_contest(self):
        self.publish()
        url = self.route("attach")
        for points in (10, 20):
            self.client.post(url, {"contest": self.contest.pk, "points": points})
        slot = ContestProblem.objects.get(contest=self.contest, quiz=self.quiz)
        self.assertEqual(slot.points, 20)
        self.assertEqual(QuizPaperDelivery.objects.filter(contest=slot).count(), 1)
        self.contest.start_time = timezone.now() - timezone.timedelta(minutes=1)
        self.contest.save(update_fields=["start_time"])
        self.client.post(url, {"contest": self.contest.pk, "points": 30})
        slot.refresh_from_db()
        self.assertEqual(slot.points, 20)

    def test_question_review_edits_content_options_and_explanation_atomically(self):
        raw = parse_markdown("Câu 1. Chọn.\nA. Một\nB. Hai\nĐáp án: A")
        draft = self.quiz.paper_draft
        draft.data = raw
        draft.save()
        url = self.route("import_review")
        data = {
            "reference": "0.0.0",
            "revision": 0,
            "kind": "MC",
            "points": 3,
            "answer": "B",
            "body": "Chọn số chẵn $x$.",
            "option_text": ["Một mới", "Hai mới"],
            "explanation": "Hai là số chẵn.",
        }
        self.client.post(url, data)
        draft.refresh_from_db()
        question = draft.data["sections"][0]["groups"][0]["questions"][0]
        self.assertEqual(question["body"], data["body"])
        self.assertEqual(question["options"][1]["text"], "Hai mới")
        self.assertEqual(question["explanation"], data["explanation"])
        self.assertEqual(question["key"], ["b"])
        stored = deepcopy(draft.data)
        self.client.post(
            url, {**data, "revision": 1, "answer": "invalid", "body": "Bad"}
        )
        draft.refresh_from_db()
        self.assertEqual(draft.data, stored)
        self.assertEqual(draft.revision, 1)
        self.client.post(url, {**data, "revision": 0, "body": "Stale"})
        draft.refresh_from_db()
        self.assertEqual(draft.data, stored)

    def test_import_warning_requires_explicit_review_and_valid_structure(self):
        paper = parse_markdown("Câu 1. Chọn.\nA. Một\nB. Hai\nĐáp án: A")
        question = paper["sections"][0]["groups"][0]["questions"][0]
        question["import_issues"] = ["Unsupported environment"]
        with self.assertRaises(PaperError):
            update_import_question(paper, "0.0.0", "1", "a", "MC")
        with self.assertRaises(PaperError):
            update_import_question(paper, "0.0.0", "1", "missing", "MC", reviewed=True)
        self.assertIn("import_issues", question)
        update_import_question(paper, "0.0.0", "1", "a", "MC", reviewed=True)
        self.assertNotIn("import_issues", question)

    def test_bank_project_import_uses_selected_main_file(self):
        output = io.BytesIO()
        with ZipFile(output, "w") as archive:
            for name, word in [("a.tex", "Alpha"), ("b.tex", "Beta")]:
                archive.writestr(
                    name,
                    r"\begin{document}\question "
                    + word
                    + r"\begin{choices}\CorrectChoice Yes\choice No\end{choices}\end{document}",
                )
        response = self.client.post(
            reverse("paper_bank_import"),
            {
                "source": SimpleUploadedFile("p.zip", output.getvalue()),
                "main_file": "b.tex",
            },
        )
        self.assertContains(response, "Beta")
        staged = self.client.session["quiz_bank_import_preview"]["paper"]
        self.assertEqual(staged["_source"]["main"], "b.tex")

    def test_management_tables_and_status_filters_do_not_disclose_foreign_drafts(self):
        url = reverse("paper_library")
        self.assertContains(self.client.get(url, {"status": "draft"}), self.quiz.title)
        self.publish()
        self.assertNotContains(
            self.client.get(url, {"status": "draft"}), 'class="quiz-workspace-name"'
        )
        self.assertContains(self.client.get(url, {"status": "ready"}), self.quiz.title)
        self.client.post(self.route("assign"), {"target": "practice"})
        response = self.client.get(url, {"status": "assigned"})
        self.assertContains(response, self.quiz.title)
        self.assertContains(response, '<th scope="col">Thao tác</th>', html=True)
        self.assertContains(
            self.client.get(url, {"copy": self.quiz.code}), "Bản sao " + self.quiz.title
        )
        self.assertContains(
            self.client.get(self.route("edit")), "data-configure-delivery"
        )
        self.client.force_login(self.outside)
        self.assertNotContains(
            self.client.get(url, {"copy": self.quiz.code}), self.quiz.title
        )

    def test_target_selectors_and_post_recheck_source_permissions(self):
        lesson = self.lesson()
        self.publish()
        # A content author does not inherit control of someone else's class/Contest.
        self.quiz.authors.add(self.outside.profile)
        self.outside.user_permissions.add(
            Permission.objects.get(codename="change_quiz")
        )
        self.client.force_login(self.outside)
        lesson_url = reverse("course_lesson_select2")
        self.assertEqual(
            self.client.get(lesson_url, {"visible": "1"}).json()["results"], []
        )
        contest_url = reverse("contest_select2")
        self.assertEqual(
            self.client.get(contest_url, {"editable": "1", "upcoming": "1"}).json()[
                "results"
            ],
            [],
        )
        self.assertEqual(self.assign_lesson(lesson).status_code, 403)
        self.assertEqual(
            self.client.post(
                self.route("attach"), {"contest": self.contest.pk}
            ).status_code,
            403,
        )
        CourseRole.objects.create(
            course=lesson.course, user=self.outside.profile, role="TE"
        )
        self.contest.authors.add(self.outside.profile)
        self.assertEqual(
            len(
                self.client.get(
                    lesson_url, {"visible": "1", "term": "Management"}
                ).json()["results"]
            ),
            1,
        )
        self.assertEqual(
            len(
                self.client.get(contest_url, {"editable": "1", "upcoming": "1"}).json()[
                    "results"
                ]
            ),
            1,
        )
        self.assertEqual(self.assign_lesson(lesson).status_code, 302)

    def test_grading_source_filter_does_not_expand_permission_scope(self):
        self.publish()
        lesson = self.lesson()
        self.assign_lesson(lesson)
        slot = lesson.lesson_quizzes.get()
        session = start_session(
            self.quiz, delivery=slot.paper_delivery, profile=self.student.profile
        )
        session.attempt.is_submitted = True
        session.attempt.score = Decimal("5")
        session.attempt.save(update_fields=["is_submitted", "score"])
        session.finished_at = timezone.now()
        session.save(update_fields=["finished_at"])
        url = reverse("grading_dashboard")
        self.assertContains(
            self.client.get(url, {"scope": "lesson", "lesson": lesson.pk}),
            self.quiz.title,
        )
        self.assertEqual(
            list(self.client.get(url, {"scope": "practice"}).context_data["attempts"]),
            [],
        )
        self.client.force_login(self.outside)
        self.assertNotContains(
            self.client.get(url, {"scope": "lesson", "lesson": lesson.pk}),
            self.quiz.title,
        )
        self.assertEqual(
            self.client.get(self.route("manual", session.pk)).status_code, 403
        )

    def test_legacy_attempt_also_locks_assignment_in_management_table(self):
        self.publish()
        lesson = self.lesson()
        self.assign_lesson(lesson)
        slot = lesson.lesson_quizzes.get()
        QuizAttempt.objects.create(
            quiz=self.quiz, user=self.student.profile, lesson_quiz=slot
        )
        response = self.client.get(self.route("edit"))
        config = next(
            row
            for row in response.context_data["delivery_configs"]
            if row["target"] == "lesson"
        )
        self.assertTrue(config["locked"])
        self.assertEqual(response.context_data["deliveries"][0].attempt_count, 1)
