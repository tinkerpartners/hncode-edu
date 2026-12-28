"""Rearranging a course's lessons, and saving one lesson in the editor.

Prerequisites are stored by lesson order, so rearranging has to move them with
their lessons, and the Prerequisites tab must not save against an older order.
The editor posts a lesson, its problems and its quizzes in one form: either all
of it is saved or none of it is, with the reason shown.
"""

import json
from unittest import mock

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from reversion import revisions

from judge.models import (
    Course,
    CourseLesson,
    CourseLessonPrerequisite,
    CourseLessonProblem,
    CourseLessonProgress,
    CourseLessonQuiz,
    CourseRole,
    Language,
    Problem,
    ProblemGroup,
    Profile,
    Quiz,
)
from judge.utils.course_prerequisites import (
    get_lesson_lock_status,
    mark_course_for_recalculation,
)


class LessonEditingFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.language, _ = Language.objects.get_or_create(
            key="PY3",
            defaults={
                "name": "Python 3",
                "short_name": "PY3",
                "common_name": "Python",
                "ace": "python",
                "pygments": "python3",
                "template": "",
            },
        )
        cls.course = Course.objects.create(
            name="Editing", slug="lesson-editing", about="x", is_public=True
        )
        cls.teacher = cls.make_member("editing_teacher", "TE")
        cls.student = cls.make_member("editing_student", "ST")
        cls.lessons = [
            CourseLesson.objects.create(
                course=cls.course, title=f"L{i}", content="c", order=i, points=10
            )
            for i in range(1, 5)
        ]

    @classmethod
    def make_member(cls, username, role):
        user = User.objects.create_user(username, f"{username}@x.com", "pw")
        profile, _ = Profile.objects.get_or_create(
            user=user, defaults={"language": cls.language}
        )
        CourseRole.objects.create(course=cls.course, user=profile, role=role)
        return profile

    def setUp(self):
        self.client.force_login(self.teacher.user)

    def require(self, source, target, percentage=100):
        return CourseLessonPrerequisite.objects.create(
            course=self.course,
            source_order=source,
            target_order=target,
            required_percentage=percentage,
        )

    def reorder(self, *indexes, ids=None):
        ids = [self.lessons[i].id for i in indexes] if ids is None else ids
        response = self.client.post(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"action": "reorder_lessons", "order_data": json.dumps(ids)},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def edges(self):
        """Prerequisites as (source title, target title, percentage)."""
        titles = dict(self.course.lessons.values_list("order", "title"))
        return sorted(
            (
                titles.get(p.source_order, p.source_order),
                titles.get(p.target_order, p.target_order),
                p.required_percentage,
            )
            for p in CourseLessonPrerequisite.objects.filter(course=self.course)
        )


class ReorderLessonsTests(LessonEditingFixture):
    def titles(self):
        return list(self.course.lessons.order_by("order").values_list("title", "order"))

    def test_prerequisites_follow_their_lessons(self):
        self.require(1, 2, 60)
        self.require(1, 4, 70)
        self.require(2, 4, 80)
        before = self.edges()
        self.assertTrue(self.reorder(2, 0, 1, 3)["success"])
        self.assertEqual(self.titles(), [("L3", 1), ("L1", 2), ("L2", 3), ("L4", 4)])
        self.assertEqual(self.edges(), before)

    def test_swapping_pairs_does_not_collide_with_the_unique_constraint(self):
        self.require(1, 3, 50)
        self.require(2, 4, 60)
        before = self.edges()
        self.assertTrue(self.reorder(1, 0, 3, 2)["success"])
        self.assertEqual(self.edges(), before)

    def test_order_against_a_prerequisite_is_refused_and_nothing_changes(self):
        self.require(1, 2)
        result = self.reorder(1, 0, 3, 2)
        self.assertFalse(result["success"])
        self.assertIn("L1", result["error"])
        self.assertIn("L2", result["error"])
        self.assertEqual(self.titles(), [("L1", 1), ("L2", 2), ("L3", 3), ("L4", 4)])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_an_incomplete_repeated_or_foreign_list_is_refused(self):
        other = Course.objects.create(name="Other", slug="other-editing", about="x")
        foreign = CourseLesson.objects.create(
            course=other, title="F", content="c", order=1, points=1
        )
        ids = [lesson.id for lesson in self.lessons]
        for bad in (
            ids[:3],
            ids[:3] + [ids[0]],
            ids[:3] + [foreign.id],
            ids + [foreign.id],
        ):
            with self.subTest(bad=bad):
                self.assertFalse(self.reorder(ids=bad)["success"])
        self.assertFalse(self.reorder(ids=["x"])["success"])
        self.assertEqual(self.titles(), [("L1", 1), ("L2", 2), ("L3", 3), ("L4", 4)])

    def test_a_dead_prerequisite_does_not_attach_to_another_lesson(self):
        CourseLesson.objects.filter(pk=self.lessons[3].pk).update(order=6)
        self.require(1, 4)  # No lesson has order 4: it has no effect.
        self.assertTrue(self.reorder(0, 1, 2, 3)["success"])
        self.assertEqual(self.titles()[-1], ("L4", 4))
        self.assertEqual(self.edges(), [])

    def test_lessons_sharing_an_order_keep_their_prerequisites(self):
        CourseLesson.objects.filter(pk=self.lessons[2].pk).update(order=2)
        self.require(1, 2)
        self.assertTrue(self.reorder(0, 3, 1, 2)["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0), ("L1", "L3", 100.0)])

    def test_the_same_lesson_stays_locked_for_a_student(self):
        self.require(1, 2)
        locked = self.lessons[1].id
        self.assertTrue(get_lesson_lock_status(self.student, self.course)[locked])
        CourseLessonProgress.objects.filter(
            user=self.student, lesson=self.lessons[2]
        ).update(percentage=100)
        self.assertTrue(self.reorder(2, 0, 3, 1)["success"])
        self.client.force_login(self.student.user)
        self.client.get(reverse("course_detail", args=[self.course.slug]))
        status = get_lesson_lock_status(self.student, self.course)
        self.assertEqual([pk for pk in status if status[pk]], [locked])

    def test_students_cannot_reorder(self):
        self.client.force_login(self.student.user)
        response = self.client.post(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"action": "reorder_lessons", "order_data": "[]"},
        )
        self.assertEqual(response.status_code, 404)


class PrerequisitesTabTests(LessonEditingFixture):
    def post(self, action, rows, **extra):
        return self.client.post(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"action": action, "prerequisites_json": json.dumps(rows), **extra},
        )

    def add(self, *rows):
        """Rows as (source index, target index, percentage)."""
        ids = [lesson.id for lesson in self.lessons]
        response = self.post("add_prereqs", [[ids[a], ids[b], p] for a, b, p in rows])
        self.assertEqual(response.status_code, 200)
        return response.json()

    def open_page(self):
        """What the bulk editor posts along with its rows."""
        response = self.client.get(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"tab": "prerequisites"},
        )
        self.assertEqual(response.status_code, 200)
        return {
            "seen_orders": json.dumps(
                {str(lesson.id): lesson.order for lesson in response.context["lessons"]}
            ),
            "seen_prerequisites": json.dumps(
                [
                    [p.source_order, p.target_order, p.required_percentage]
                    for p in response.context["prerequisites"]
                ]
            ),
        }

    def replace(self, rows, page):
        response = self.post("bulk_update_prereqs", rows, **page)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def needs_recalculation(self):
        return CourseRole.objects.get(
            course=self.course, user=self.student
        ).needs_progress_recalculation

    def test_page_posts_lesson_ids(self):
        response = self.client.get(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"tab": "prerequisites"},
        )
        for lesson in self.lessons:
            self.assertContains(
                response,
                f'<option value="{lesson.id}" data-order="{lesson.order}"',
                count=2,
            )
            self.assertContains(response, f'"{lesson.id}": {lesson.order}')

    def test_rows_from_a_page_opened_before_a_reorder_reach_the_right_lessons(self):
        self.require(1, 2)
        self.assertTrue(self.reorder(2, 0, 1, 3)["success"])
        self.assertTrue(self.add((0, 3, 50))["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0), ("L1", "L4", 50.0)])

    def test_row_the_new_order_contradicts_is_refused(self):
        self.assertTrue(self.reorder(1, 0, 2, 3)["success"])
        self.assertFalse(self.add((2, 3, 50), (0, 1, 50))["success"])
        self.assertEqual(self.edges(), [])

    def test_two_teachers_adding_from_the_same_page_keep_both(self):
        self.require(1, 2)
        self.assertTrue(self.add((0, 2, 60))["success"])
        self.assertTrue(self.add((0, 3, 70))["success"])
        self.assertEqual(
            self.edges(),
            [("L1", "L2", 100.0), ("L1", "L3", 60.0), ("L1", "L4", 70.0)],
        )

    def test_adding_an_existing_pair_does_not_change_it(self):
        self.require(1, 2, 80)
        response = self.add((2, 3, 10), (0, 1, 10))
        self.assertFalse(response["success"])
        for name in ('"L1"', '"L2"'):
            self.assertIn(name, response["error"])
        self.assertEqual(self.edges(), [("L1", "L2", 80.0)])

    def test_deleted_or_foreign_lesson_is_refused(self):
        other = Course.objects.create(name="Other", slug="other-tab", about="x")
        foreign = CourseLesson.objects.create(
            course=other, title="F", content="c", order=9, points=1
        )
        gone = self.lessons[3].id
        self.lessons[3].delete()
        for target in (foreign.id, gone):
            with self.subTest(target=target):
                response = self.post("add_prereqs", [[self.lessons[0].id, target, 5]])
                self.assertFalse(response.json()["success"])
        self.assertFalse(CourseLessonPrerequisite.objects.exists())

    def test_adding_asks_for_recalculation(self):
        CourseRole.objects.update(needs_progress_recalculation=False)
        self.assertTrue(self.add((0, 1, 50))["success"])
        self.assertTrue(self.needs_recalculation())

    def test_bulk_editor_replaces_what_its_page_showed(self):
        self.require(1, 2)
        self.require(2, 3, 66.5)
        CourseRole.objects.update(needs_progress_recalculation=False)
        self.assertTrue(self.replace([[1, 4, 30]], self.open_page())["success"])
        self.assertEqual(self.edges(), [("L1", "L4", 30.0)])
        self.assertTrue(self.needs_recalculation())
        self.assertTrue(self.replace([], self.open_page())["success"])
        self.assertEqual(self.edges(), [])

    def test_bulk_editor_refuses_a_page_older_than_a_reorder(self):
        self.require(1, 2)
        page = self.open_page()
        self.assertTrue(self.reorder(2, 0, 1, 3)["success"])
        self.assertFalse(self.replace([[1, 2, 100], [3, 4, 5]], page)["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_bulk_editor_refuses_to_overwrite_someone_elses_change(self):
        self.require(1, 2)
        page = self.open_page()
        self.assertTrue(self.add((0, 2, 60))["success"])
        self.assertFalse(self.replace([[1, 2, 90]], page)["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0), ("L1", "L3", 60.0)])

    def test_bulk_editor_page_from_before_this_version_is_refused(self):
        self.require(1, 2)
        self.assertFalse(self.replace([[1, 3, 5]], {})["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_invalid_rows_change_nothing(self):
        self.require(1, 2)
        page = self.open_page()
        for bad in (
            [1, 77, 5],
            [1, 99999999999, 5],
            [2, 1, 5],
            [2, 2, 5],
            [1, 3, 101],
            [1, 3, -1],
            [1, 3, None],
            [1, 3, float("nan")],
            [1, float("inf"), 5],
            [1, 3],
            ["a", 3, 5],
            "row",
            [1, 2, 5],  # Repeats the first row below.
        ):
            with self.subTest(bad=bad):
                self.assertFalse(self.replace([[1, 2, 40], bad], page)["success"])
                self.assertEqual(self.edges(), [("L1", "L2", 100.0)])
        for bad in ({}, 5, None):
            with self.subTest(bad=bad):
                self.assertFalse(self.replace(bad, page)["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_failure_while_saving_keeps_the_old_prerequisites(self):
        self.require(1, 2)
        page = self.open_page()
        with mock.patch(
            "judge.utils.course_prerequisites._create_prerequisites",
            side_effect=RuntimeError,
        ), self.assertRaises(RuntimeError):
            self.replace([[1, 3, 5]], page)
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_percentage_edit(self):
        prereq = self.require(1, 2)
        url = reverse("edit_course_lessons", args=[self.course.slug])
        for value, saved in (("nan", 100.0), ("55", 55.0), ("55", 55.0)):
            response = self.client.post(
                url,
                {
                    "action": "update_prereq_percentage",
                    "prerequisite_id": prereq.id,
                    "required_percentage": value,
                },
            )
            self.assertEqual(response.json()["success"], value != "nan")
            self.assertEqual(self.edges(), [("L1", "L2", saved)])

    def edit_row(self, action, prereq_id, **extra):
        response = self.client.post(
            reverse("edit_course_lessons", args=[self.course.slug]),
            {"action": action, "prerequisite_id": prereq_id, **extra},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_remove(self):
        prereq = self.require(1, 2)
        self.require(1, 3)
        CourseRole.objects.update(needs_progress_recalculation=False)
        self.assertTrue(self.edit_row("remove_prereq", prereq.id)["success"])
        self.assertEqual(self.edges(), [("L1", "L3", 100.0)])
        self.assertTrue(self.needs_recalculation())
        self.assertFalse(self.edit_row("remove_prereq", prereq.id)["success"])

    def test_percentage_edit_asks_for_recalculation(self):
        prereq = self.require(1, 2)
        CourseRole.objects.update(needs_progress_recalculation=False)
        self.assertTrue(
            self.edit_row(
                "update_prereq_percentage", prereq.id, required_percentage="55"
            )["success"]
        )
        self.assertTrue(self.needs_recalculation())

    def test_row_replaced_by_a_reorder_is_not_reported_as_changed(self):
        prereq = self.require(1, 2)
        self.assertTrue(self.reorder(2, 0, 1, 3)["success"])
        for action in ("remove_prereq", "update_prereq_percentage"):
            with self.subTest(action=action):
                response = self.edit_row(action, prereq.id, required_percentage="5")
                self.assertFalse(response["success"])
                self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_row_of_another_course_is_refused(self):
        other = Course.objects.create(name="Other", slug="other-row", about="x")
        prereq = CourseLessonPrerequisite.objects.create(
            course=other, source_order=1, target_order=2, required_percentage=70
        )
        for action in ("remove_prereq", "update_prereq_percentage"):
            with self.subTest(action=action):
                response = self.edit_row(action, prereq.id, required_percentage="5")
                self.assertFalse(response["success"])
        prereq.refresh_from_db()
        self.assertEqual(prereq.required_percentage, 70)

    @skipUnlessDBFeature("has_select_for_update")
    def test_row_is_read_under_the_course_lock(self):
        prereq = self.require(1, 2)
        for action in ("update_prereq_percentage", "remove_prereq"):
            with self.subTest(action=action):
                with CaptureQueriesContext(connection) as queries:
                    self.edit_row(action, prereq.id, required_percentage="55")
                sql = [query["sql"] for query in queries]
                lock = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q)
                self.assertIn(Course._meta.db_table, sql[lock])
                table = CourseLessonPrerequisite._meta.db_table
                self.assertLess(lock, next(i for i, q in enumerate(sql) if table in q))

    def test_malformed_json_is_reported(self):
        self.require(1, 2)
        url = reverse("edit_course_lessons", args=[self.course.slug])
        for action in ("add_prereqs", "bulk_update_prereqs"):
            for text in ("[", "9" * 5000, "[" * 200000):
                with self.subTest(action=action, text=text[:5]):
                    response = self.client.post(
                        url, {"action": action, "prerequisites_json": text}
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertFalse(response.json()["success"])
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])

    def test_students_cannot_change_prerequisites(self):
        prereq = self.require(1, 2)
        self.client.force_login(self.student.user)
        for action in ("add_prereqs", "bulk_update_prereqs"):
            self.assertEqual(self.post(action, []).status_code, 404)
        for action in ("remove_prereq", "update_prereq_percentage"):
            response = self.client.post(
                reverse("edit_course_lessons", args=[self.course.slug]),
                {"action": action, "prerequisite_id": prereq.id},
            )
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.edges(), [("L1", "L2", 100.0)])


class RecalculationFlagTests(LessonEditingFixture):
    COMPUTE = "judge.utils.course_prerequisites.update_lesson_unlock_states"

    def setUp(self):
        self.client.force_login(self.student.user)
        self.role = CourseRole.objects.get(course=self.course, user=self.student)
        self.url = reverse("course_detail", args=[self.course.slug])

    def flag(self):
        self.role.refresh_from_db()
        return self.role.needs_progress_recalculation

    def test_visit_clears_the_flag(self):
        self.assertTrue(self.flag())
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertFalse(self.flag())

    def test_change_made_while_computing_is_kept(self):
        def compute(profile, course):
            mark_course_for_recalculation(course)

        with mock.patch(self.COMPUTE, side_effect=compute) as computed:
            self.assertEqual(self.client.get(self.url).status_code, 200)
        computed.assert_called_once()
        self.assertTrue(self.flag())

    def test_failure_while_computing_keeps_the_flag(self):
        with mock.patch(self.COMPUTE, side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.get(self.url)
        self.assertTrue(self.flag())


class DeleteLessonTests(LessonEditingFixture):
    def setUp(self):
        super().setUp()
        self.require(1, 2, 50)
        self.require(2, 4, 60)
        self.require(3, 4, 70)

    def delete_last_in_editor(self):
        lesson = self.lessons[3]
        response = self.client.post(
            reverse("edit_course_lessons_new", args=[self.course.slug, lesson.id]),
            {
                "title": "x",
                "content": "x",
                "points": 1,
                "order": 4,
                "delete_lesson": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(CourseLesson.objects.filter(pk=lesson.pk).exists())

    def assert_new_lesson_is_free(self, title):
        lesson = self.course.lessons.get(title=title)
        self.assertEqual(lesson.order, 4)
        self.assertEqual(self.edges(), [("L1", "L2", 50.0)])
        self.assertFalse(get_lesson_lock_status(self.student, self.course)[lesson.id])

    def test_a_lesson_created_after_a_delete_has_no_prerequisites(self):
        self.delete_last_in_editor()
        response = self.client.post(
            reverse("course_lesson_create", args=[self.course.slug]),
            {"title": "New", "content": "c", "points": 10, "order": 0},
        )
        self.assertEqual(response.status_code, 302)
        self.assert_new_lesson_is_free("New")

    def test_a_lesson_cloned_after_a_delete_has_no_prerequisites(self):
        self.delete_last_in_editor()
        response = self.client.post(
            reverse("clone_course_lesson", args=[self.course.slug, self.lessons[0].id]),
            {"title": "Clone", "course": self.course.slug},
        )
        self.assertEqual(response.status_code, 302)
        self.assert_new_lesson_is_free("Clone")

    def test_queryset_delete_drops_them_and_marks_the_students(self):
        roles = CourseRole.objects.filter(course=self.course)
        roles.update(needs_progress_recalculation=False)
        self.course.lessons.filter(order__in=(3, 4)).delete()
        self.assertEqual(self.edges(), [("L1", "L2", 50.0)])
        self.assertFalse(roles.filter(needs_progress_recalculation=False).exists())

    def test_the_order_is_read_at_the_time_of_the_delete(self):
        stale = CourseLesson.objects.get(pk=self.lessons[3].pk)
        CourseLesson.objects.filter(pk=stale.pk).update(order=5)
        CourseLesson.objects.filter(pk=self.lessons[2].pk).update(order=4)
        stale.delete()
        # L3 has order 4 now, so what refers to 4 is about L3.
        self.assertEqual(self.course.lesson_prerequisites.count(), 3)

    def test_another_lesson_with_the_same_order_keeps_them(self):
        CourseLesson.objects.filter(pk=self.lessons[2].pk).update(order=4)
        self.lessons[3].delete()
        self.assertEqual(self.course.lesson_prerequisites.count(), 3)
        self.lessons[2].delete()
        self.assertEqual(self.edges(), [("L1", "L2", 50.0)])

    def test_deleting_two_lessons_that_share_an_order_drops_them(self):
        CourseLesson.objects.filter(pk=self.lessons[2].pk).update(order=4)
        self.course.lessons.filter(order=4).delete()
        self.assertEqual(self.edges(), [("L1", "L2", 50.0)])

    def test_other_courses_keep_theirs(self):
        other = Course.objects.create(name="Other", slug="other-editing", about="x")
        CourseLessonPrerequisite.objects.create(
            course=other, source_order=1, target_order=4, required_percentage=10
        )
        self.lessons[3].delete()
        self.assertTrue(other.lesson_prerequisites.exists())

    def test_the_whole_course_can_be_deleted(self):
        pk = self.course.pk
        Course.objects.filter(pk=pk).delete()
        self.assertFalse(CourseLesson.objects.filter(course_id=pk).exists())
        self.assertFalse(CourseLessonPrerequisite.objects.filter(course_id=pk).exists())


class LessonEditorSaveTests(LessonEditingFixture):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        group = ProblemGroup.objects.create(name="editing", full_name="editing")
        cls.problems = [
            Problem.objects.create(
                code=f"editing{i}",
                name=f"Editing {i}",
                group=group,
                time_limit=1,
                memory_limit=65536,
                points=1,
                is_public=True,
            )
            for i in range(2)
        ]
        cls.quiz = Quiz.objects.create(code="editingquiz", title="Editing quiz")
        cls.lesson = cls.lessons[0]
        cls.row = CourseLessonProblem.objects.create(
            lesson=cls.lesson, problem=cls.problems[0], order=1, score=10
        )
        cls.quiz_row = CourseLessonQuiz.objects.create(
            lesson=cls.lesson, quiz=cls.quiz, order=1, points=5
        )

    def payload(self, **changes):
        problems, quizzes = f"problems_{self.lesson.id}", f"quizzes_{self.lesson.id}"
        data = {
            "title": "New title",
            "content": "New content",
            "points": 20,
            "order": 1,
            "is_visible": "on",
            f"{problems}-TOTAL_FORMS": 1,
            f"{problems}-INITIAL_FORMS": 1,
            f"{problems}-0-id": self.row.id,
            f"{problems}-0-lesson": self.lesson.id,
            f"{problems}-0-problem": self.problems[0].id,
            f"{problems}-0-order": 1,
            f"{problems}-0-score": 30,
            f"{quizzes}-TOTAL_FORMS": 1,
            f"{quizzes}-INITIAL_FORMS": 1,
            f"{quizzes}-0-id": self.quiz_row.id,
            f"{quizzes}-0-lesson": self.lesson.id,
            f"{quizzes}-0-quiz": self.quiz.id,
            f"{quizzes}-0-order": 1,
            f"{quizzes}-0-points": 7,
            f"{quizzes}-0-max_attempts": 0,
            f"{quizzes}-0-is_visible": "on",
        }
        for key, value in changes.items():
            data[key.replace("problems", problems).replace("quizzes", quizzes)] = value
        return data

    def save(self, **changes):
        return self.client.post(
            reverse("edit_course_lessons_new", args=[self.course.slug, self.lesson.id]),
            self.payload(**{k.replace("__", "-"): v for k, v in changes.items()}),
        )

    def assert_untouched(self):
        self.lesson.refresh_from_db()
        self.row.refresh_from_db()
        self.quiz_row.refresh_from_db()
        self.assertEqual((self.lesson.title, self.lesson.points), ("L1", 10))
        self.assertEqual((self.row.score, self.quiz_row.points), (10, 5))

    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["has_form_errors"])
        self.assertContains(response, "New title")
        self.assertContains(response, "New content")
        self.assert_untouched()

    def test_valid_save_writes_all_three_parts(self):
        response = self.save()
        self.assertRedirects(
            response,
            reverse("edit_course_lessons", args=[self.course.slug]),
            fetch_redirect_response=False,
        )
        self.lesson.refresh_from_db()
        self.row.refresh_from_db()
        self.quiz_row.refresh_from_db()
        self.assertEqual((self.lesson.title, self.lesson.points), ("New title", 20))
        self.assertEqual((self.row.score, self.quiz_row.points), (30, 7))

    def test_invalid_problem_score_saves_nothing_and_is_shown(self):
        response = self.save(problems__0__score=-1)
        self.assert_rejected(response)
        self.assertContains(response, 'value="-1"')
        self.assertContains(response, "field-error")

    def test_invalid_quiz_points_save_nothing(self):
        self.assert_rejected(self.save(quizzes__0__points=-1))

    def test_invalid_lesson_keeps_the_typed_problem_row(self):
        response = self.save(points=-5, problems__0__score=42)
        self.assert_rejected(response)
        self.assertContains(response, 'value="42"')

    def test_duplicate_problem_is_reported(self):
        self.assert_rejected(
            self.save(
                problems__TOTAL_FORMS=2,
                problems__1__lesson=self.lesson.id,
                problems__1__problem=self.problems[0].id,
                problems__1__order=2,
                problems__1__score=5,
            )
        )

    def test_row_added_meanwhile_rolls_the_lesson_back(self):
        CourseLessonProblem.objects.create(
            lesson=self.lesson, problem=self.problems[1], order=2, score=1
        )
        self.assert_rejected(
            self.save(
                problems__TOTAL_FORMS=2,
                problems__1__lesson=self.lesson.id,
                problems__1__problem=self.problems[1].id,
                problems__1__order=2,
                problems__1__score=5,
            )
        )

    def test_missing_formset_is_reported(self):
        data = {k: v for k, v in self.payload().items() if "quizzes_" not in k}
        response = self.client.post(
            reverse("edit_course_lessons_new", args=[self.course.slug, self.lesson.id]),
            data,
        )
        self.assert_rejected(response)
        self.assertTrue(response.context["form_errors"])

    def test_page_opened_before_a_reorder_does_not_undo_it(self):
        CourseLesson.objects.filter(pk=self.lesson.pk).update(order=4)
        CourseLesson.objects.filter(pk=self.lessons[3].pk).update(order=1)
        self.assertEqual(self.save(order=1).status_code, 302)
        self.lesson.refresh_from_db()
        self.assertEqual((self.lesson.title, self.lesson.order), ("New title", 4))

    def test_lesson_deleted_during_the_save_is_not_found(self):
        create_revision = revisions.create_revision

        def delete_first(*args, **kwargs):
            CourseLesson.objects.filter(pk=self.lesson.pk).delete()
            return create_revision(*args, **kwargs)

        with mock.patch(
            "judge.views.course.revisions.create_revision", side_effect=delete_first
        ):
            self.assertEqual(self.save().status_code, 404)
        self.assertFalse(CourseLesson.objects.filter(pk=self.lesson.pk).exists())

    def test_teacher_can_still_delete_the_lesson(self):
        self.assertEqual(self.save(delete_lesson="").status_code, 302)
        self.assertFalse(CourseLesson.objects.filter(pk=self.lesson.pk).exists())
