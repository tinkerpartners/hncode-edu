import re
from copy import deepcopy
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlencode
from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db.models import Count, Max, Sum, Q
from django.db import transaction
from django.forms import (
    inlineformset_factory,
    ModelForm,
    modelformset_factory,
)
from django.core.files.uploadedfile import UploadedFile
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import floatformat
from django.urls import reverse_lazy, reverse
from django.utils.html import escape, mark_safe
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.generic import ListView, DetailView, View, CreateView
from django.views.generic.edit import FormView
from reversion import revisions

from judge.forms import (
    LessonCloneForm,
    AddCourseForm,
    ParticipationSettingsForm,
)
from judge.models import (
    Course,
    Contest,
    CourseLesson,
    Profile,
    CourseLessonProblem,
    CourseContest,
    ContestProblem,
    ContestParticipation,
    CourseRole,
    CourseTag,
    Organization,
    CourseLessonQuiz,
    QuizAttempt,
    QuizPaperSession,
    BestSubmission,
    BestQuizAttempt,
    QuizQuestionAssignment,
    Problem,
    Submission,
)
from judge.models.course import (
    CourseJoinRequest,
    CourseVisit,
    RoleInCourse,
    EDITABLE_ROLES,
)
from judge.models.submission import (
    BEST_SUBMISSION_ORDER,
    best_submission_order_annotations,
)
from judge.utils.course_resume import pick_resume_lesson
from judge.utils.course_my_list import (
    filter_my_courses,
    order_my_courses,
    reset_my_course_order,
    save_my_course_order,
    set_course_hidden,
)
from judge.utils.course_order import (
    MAX_SORTED_COURSES,
    can_order_courses,
    exam_tag,
    order_courses,
    save_course_order,
)
from judge.utils.grades_version import cached_grades_version
from judge.utils.quiz_delivery import copied_dates_notice, copy_delivery
from judge.utils.quiz_paper_sessions import close_due_soon
from judge.utils.quiz_rules import settled_lesson_quizzes
from judge.utils.quiz_workspace import can_open_attempt
from judge.utils.grades_export import grades_workbook
from judge.utils.course_prerequisites import get_lesson_lock_status
from judge.utils.hidden_results import (
    exclude_hidden_result_submissions,
    hidden_result_submission_ids,
    mark_hidden_result_submissions,
    private_scoreboard_submission_ids,
)
from judge.utils.identity import SemanticIdentityModelFormSet, save_semantic_formset
from judge.widgets import (
    HeavyPreviewPageDownWidget,
    HeavySelect2MultipleWidget,
    HeavySelect2Widget,
    DateTimePickerWidget,
    Select2Widget,
)
from judge.widgets.direct_upload import DirectUploadImageWidget, DirectUploadFormMixin
from judge.forms import HTMLDisplayWidget
from judge.utils.diggpaginator import DiggPaginator
from judge.utils.ranker import ranker
from judge.utils.views import (
    SingleObjectFormView,
    TitleMixin,
    DiggPaginatorMixin,
    generic_message,
    paginate_query_context,
)
from judge.views.problem import ProblemDetail
from judge.views.ide import IDEContextMixin
from judge.utils.problem_navigation import mark_navigation_states
from judge.utils.problems import get_problem_file_io


def _set_problem_points(
    result, user_id, problem_id, case_points, case_total, is_result_hidden=False
):
    result.setdefault(user_id, {})[problem_id] = {
        "case_points": case_points or 0,
        "case_total": case_total or 0,
        "is_result_hidden": is_result_hidden,
    }


def bulk_max_case_points_per_problem(students, all_problems, viewer=None):
    """
    Fetch max case points for all students and problems using BestSubmission cache.
    Returns nested dict for O(1) lookups: {user_id: {problem_id: {case_points, case_total}}}

    This uses the BestSubmission table which caches the best submission per user/problem.
    When viewer is provided, hidden contest-result best submissions are excluded from
    the displayed score and replaced with the best visible submission for that pair.
    """
    if not students or not all_problems:
        return {}

    result = {}

    # Try to use BestSubmission cache first
    best_subs_qs = BestSubmission.objects.filter(
        user__in=students, problem__in=all_problems, case_total__gt=0
    )

    best_subs = list(
        best_subs_qs.values(
            "user_id", "problem_id", "points", "case_total", "submission_id"
        )
    )

    hidden_pairs = set()
    if viewer is not None:
        hidden_pairs = set(
            best_subs_qs.filter(
                Q(submission_id__in=hidden_result_submission_ids(viewer))
                | Q(submission_id__in=private_scoreboard_submission_ids(viewer))
            ).values_list("user_id", "problem_id")
        )

    for best_sub in best_subs:
        user_id = best_sub["user_id"]
        problem_id = best_sub["problem_id"]
        if viewer is not None and (user_id, problem_id) in hidden_pairs:
            continue

        _set_problem_points(
            result,
            user_id,
            problem_id,
            best_sub["points"],
            best_sub["case_total"],
        )

    if not hidden_pairs:
        return result

    hidden_user_ids = {user_id for user_id, _problem_id in hidden_pairs}
    hidden_problem_ids = {problem_id for _user_id, problem_id in hidden_pairs}

    fallback_submissions = (
        exclude_hidden_result_submissions(
            Submission.objects.filter(
                user_id__in=hidden_user_ids,
                problem_id__in=hidden_problem_ids,
                status="D",
                case_total__gt=0,
            ),
            viewer,
        )
        .exclude(pk__in=private_scoreboard_submission_ids(viewer))
        .annotate(**best_submission_order_annotations())
    )
    # Same ranking as BestSubmission.recalculate_for_user_problem -- this is the
    # fallback for pairs whose cached best submission is hidden, so it must agree
    # with the cache it stands in for.
    fallback_submissions = fallback_submissions.order_by(
        "user_id", "problem_id", *BEST_SUBMISSION_ORDER
    )

    for submission in fallback_submissions.values(
        "user_id", "problem_id", "case_points", "case_total"
    ):
        pair = (submission["user_id"], submission["problem_id"])
        if pair not in hidden_pairs:
            continue
        user_id, problem_id = pair
        if problem_id in result.get(user_id, {}):
            continue
        _set_problem_points(
            result,
            user_id,
            problem_id,
            submission["case_points"],
            submission["case_total"],
        )

    for user_id, problem_id in hidden_pairs:
        if problem_id not in result.get(user_id, {}):
            _set_problem_points(
                result, user_id, problem_id, 0, 0, is_result_hidden=True
            )

    return result


def _bulk_quiz_total_points(quiz_ids):
    if not quiz_ids:
        return {}
    return {
        row["quiz_id"]: row["total"] or 0
        for row in QuizQuestionAssignment.objects.filter(quiz_id__in=set(quiz_ids))
        .values("quiz_id")
        .annotate(total=Sum("points"))
    }


def _best_quiz_results(user_ids, lesson_quizzes, viewer=None):
    """Best (score, max score) per (user, lesson quiz), and the quizzes to mask.

    A sectioned Quiz has no question assignments: each attempt carries the total
    of the version it was given. Results hidden from the viewer are left out.
    """
    lesson_quizzes = list(lesson_quizzes)
    hidden = {
        lq.id
        for lq in lesson_quizzes
        if viewer is not None
        and lq.is_result_hidden
        and lq.quiz.is_sectioned
        and lq.quiz.should_hide_result(viewer, lesson_quiz=lq)
    }
    shown = {lq.id: lq.quiz for lq in lesson_quizzes if lq.id not in hidden}
    if not shown or not user_ids:
        return {}, hidden
    totals = _bulk_quiz_total_points(
        {quiz.id for quiz in shown.values() if not quiz.is_sectioned}
    )
    best = {}
    for user_id, lesson_quiz_id, score, max_score in BestQuizAttempt.objects.filter(
        user_id__in=user_ids, lesson_quiz_id__in=shown
    ).values_list("user_id", "lesson_quiz_id", "score", "max_score"):
        quiz = shown[lesson_quiz_id]
        total = max_score if quiz.is_sectioned else totals.get(quiz.id, 0)
        best[user_id, lesson_quiz_id] = (float(score or 0), float(total or 0))
    return best, hidden


def bulk_calculate_lessons_progress(
    students, lessons, bulk_problem_points, viewer=None, settled_quizzes=None
):
    """
    Calculate progress for all students and lessons using pre-fetched data.
    Includes both problem scores and quiz scores.

    Args:
        students: List of Profile objects
        lessons: QuerySet of CourseLesson objects (should be prefetched)
        bulk_problem_points: Dict from bulk_max_case_points_per_problem()
        viewer: User the numbers are shown to. Leave it out for unlocking, which
            counts every result.
        settled_quizzes: Ids of the lesson quizzes the student can no longer take.
            When given, each lesson also gets "resume_percentage", which counts
            them as done whatever their score.

    Returns:
        Dict: {student: lesson_progress_dict}
    """
    results = {}

    # Pre-fetch all lesson problems data to avoid repeated queries
    lessons = list(lessons)
    lesson_ids = [lesson.id for lesson in lessons]
    lesson_problems_data = {lesson_id: [] for lesson_id in lesson_ids}
    for row in (
        CourseLessonProblem.objects.filter(lesson_id__in=lesson_ids)
        .order_by("order", "id")
        .values("lesson_id", "problem_id", "score")
    ):
        lesson_problems_data[row["lesson_id"]].append(row)

    # Pre-fetch all lesson quizzes in a single query
    lesson_quizzes_data = {lesson.id: [] for lesson in lessons}
    all_lesson_quizzes = list(
        CourseLessonQuiz.objects.filter(
            lesson_id__in=lesson_ids, is_visible=True
        ).select_related("quiz")
    )
    for lq in all_lesson_quizzes:
        lesson_quizzes_data[lq.lesson_id].append({"id": lq.id, "points": lq.points})

    best_quizzes, _hidden = _best_quiz_results(
        [s.id for s in students], all_lesson_quizzes, viewer
    )

    for student in students:
        student_results = {}
        total_achieved_points = total_lesson_points = 0

        for lesson in lessons:
            achieved_points = total_points = settled_loss = 0

            # Calculate problem points
            student_points = bulk_problem_points.get(student.id, {})

            for lp_data in lesson_problems_data[lesson.id]:
                problem_data = student_points.get(lp_data["problem_id"])
                if problem_data and problem_data["case_total"]:
                    achieved_points += (
                        problem_data["case_points"]
                        / problem_data["case_total"]
                        * lp_data["score"]
                    )
                total_points += lp_data["score"]

            # Calculate quiz points
            for quiz_data in lesson_quizzes_data[lesson.id]:
                quiz_points = quiz_data["points"] or 0
                total_points += quiz_points

                score, max_score = best_quizzes.get(
                    (student.id, quiz_data["id"]), (0, 0)
                )
                quiz_achieved = score / max_score * quiz_points if max_score > 0 else 0
                achieved_points += quiz_achieved
                if settled_quizzes and quiz_data["id"] in settled_quizzes:
                    settled_loss += quiz_points - quiz_achieved

            student_results[lesson.id] = {
                "achieved_points": achieved_points,
                "total_points": total_points,
                "percentage": (
                    achieved_points / total_points * 100 if total_points else 0
                ),
            }

            if settled_quizzes is not None:
                student_results[lesson.id]["resume_percentage"] = (
                    (achieved_points + settled_loss) / total_points * 100
                    if total_points
                    else 0
                )

            if not lesson.exclude_from_grades:
                if total_points:
                    total_achieved_points += (
                        achieved_points / total_points * lesson.points
                    )
                total_lesson_points += lesson.points

        student_results["total"] = {
            "achieved_points": total_achieved_points,
            "total_points": total_lesson_points,
            "percentage": (
                total_achieved_points / total_lesson_points * 100
                if total_lesson_points
                else 0
            ),
        }
        results[student] = student_results

    return results


def bulk_calculate_contests_progress(students, course_contests):
    """
    Calculate contest progress for all students using bulk queries.
    Returns nested dict: {student: contest_progress_dict}
    """
    if not students or not course_contests:
        return {
            student: {
                "total": {"achieved_points": 0, "total_points": 0, "percentage": 0}
            }
            for student in students
        }

    # Get all contests from course_contests
    contests = [cc.contest for cc in course_contests]

    # Bulk query for all participations
    participations = ContestParticipation.objects.filter(
        contest__in=contests, user__in=students, virtual=0
    ).values("contest", "user", "score")

    # Build participation lookup: {(contest_id, user_id): score}
    participation_lookup = {}
    for p in participations:
        participation_lookup[(p["contest"], p["user"])] = p["score"]

    # Bulk query for contest total points
    contest_totals = (
        ContestProblem.objects.filter(contest__in=contests)
        .values("contest")
        .annotate(total_points=Sum("points"))
    )

    # Build contest totals lookup: {contest_id: total_points}
    contest_points_lookup = {}
    for ct in contest_totals:
        contest_points_lookup[ct["contest"]] = ct["total_points"] or 0

    # Calculate progress for all students
    results = {}
    for student in students:
        student_results = {}
        total_achieved_points = total_contest_points = 0

        for course_contest in course_contests:
            contest = course_contest.contest
            achieved_points = participation_lookup.get((contest.id, student.id), 0)
            total_points = contest_points_lookup.get(contest.id, 0)

            student_results[course_contest.id] = {
                "achieved_points": achieved_points,
                "total_points": total_points,
                "percentage": (
                    achieved_points / total_points * 100 if total_points else 0
                ),
            }

            if not course_contest.exclude_from_grades:
                if total_points:
                    total_achieved_points += (
                        achieved_points / total_points * course_contest.points
                    )
                total_contest_points += course_contest.points

        student_results["total"] = {
            "achieved_points": total_achieved_points,
            "total_points": total_contest_points,
            "percentage": (
                total_achieved_points / total_contest_points * 100
                if total_contest_points
                else 0
            ),
        }
        results[student] = student_results

    return results


def calculate_total_progress(lesson_progress, contest_progress):
    lesson_total = lesson_progress["total"]
    contest_total = contest_progress["total"]
    total_achieved_points = (
        lesson_total["achieved_points"] + contest_total["achieved_points"]
    )
    total_points = lesson_total["total_points"] + contest_total["total_points"]

    res = {
        "achieved_points": total_achieved_points,
        "total_points": total_points,
        "percentage": total_achieved_points / total_points * 100 if total_points else 0,
    }
    return res


def bulk_calculate_courses_total_progress(profile, courses, viewer=None):
    """
    Total progress of one user across several courses.

    Produces exactly the number CourseDetail shows under "Total achieved points",
    for a whole page of courses at once: the BestSubmission lookup -- the
    expensive part -- runs once over every problem on the page instead of once
    per course.

    Only courses the user is enrolled in as a student get an entry; progress is
    meaningless for the courses they teach.

    Returns: {course_id: {achieved_points, total_points, percentage}}
    """
    courses = list(courses)
    if not profile or not courses:
        return {}

    # Explicit id list, not `course__in=courses`: the caller hands us a paginated
    # (sliced) queryset, and MySQL cannot take a LIMIT subquery inside IN.
    student_course_ids = set(
        CourseRole.objects.filter(
            user=profile,
            course_id__in=[course.id for course in courses],
            role=RoleInCourse.STUDENT,
        ).values_list("course_id", flat=True)
    )
    courses = [course for course in courses if course.id in student_course_ids]
    if not courses:
        return {}

    students = [profile]
    course_ids = [course.id for course in courses]
    lessons = list(
        CourseLesson.objects.filter(
            course_id__in=course_ids, is_visible=True, exclude_from_grades=False
        ).order_by("order", "id")
    )
    contests = list(
        CourseContest.objects.filter(
            course_id__in=course_ids,
            contest__is_visible=True,
            exclude_from_grades=False,
        )
        .select_related("contest")
        .defer("contest__description")
        .order_by("order", "id")
    )
    lessons_by_course = {course_id: [] for course_id in course_ids}
    contests_by_course = {course_id: [] for course_id in course_ids}
    for lesson in lessons:
        lessons_by_course[lesson.course_id].append(lesson)
    for contest in contests:
        contests_by_course[contest.course_id].append(contest)
    problem_ids = set(
        CourseLessonProblem.objects.filter(lesson__in=lessons).values_list(
            "problem_id", flat=True
        )
    )
    bulk_problem_points = bulk_max_case_points_per_problem(
        students, problem_ids, viewer=viewer
    )
    # Both helpers read the entire page at once: quiz and participation queries
    # must not be repeated for every course card.
    lesson_grades = bulk_calculate_lessons_progress(
        students, lessons, bulk_problem_points, viewer
    )[profile]
    contest_grades = bulk_calculate_contests_progress(students, contests)[profile]

    def weighted_total(items, grades):
        achieved = total = 0
        for item in items:
            value = grades[item.id]
            if value["total_points"]:
                achieved += (
                    value["achieved_points"] / value["total_points"] * item.points
                )
            total += item.points
        return {"total": {"achieved_points": achieved, "total_points": total}}

    results = {}
    for course in courses:
        lesson_progress = weighted_total(lessons_by_course[course.id], lesson_grades)
        contest_progress = weighted_total(contests_by_course[course.id], contest_grades)
        results[course.id] = calculate_total_progress(lesson_progress, contest_progress)

    return results


class CoursePermissionMixin:
    """Mixin to handle course creation permissions and context"""

    def get_can_create_course(self):
        """Check if user can create courses"""
        if not self.request.user.is_authenticated:
            return False

        # Check if user is admin of any organization
        admin_org_ids = self.request.profile.get_admin_organization_ids()
        return bool(admin_org_ids)

    def get_course_context_data(self, context):
        """Add course-related context data"""
        context["can_create_course"] = self.get_can_create_course()
        return context


# Colours of the exam chips (chip-color-0..9 in course.scss).
CHIP_COLORS = 10
# How long the Featured tab shows each exam before moving to the next.
FEATURED_AUTOPLAY_MS = 5000
# Set by course-list.js on the viewer's device; the server reads it to fit more
# of the smaller cards on a page.
COMPACT_COOKIE = "course_list_compact"


class CourseList(CoursePermissionMixin, DiggPaginatorMixin, ListView):
    model = Course
    template_name = "course/list.html"
    # 9 = a full 3x3 grid at the desktop breakpoint
    paginate_by = 9
    # Without covers, eight rows take about the height of three.
    compact_paginate_by = 24
    context_object_name = "courses"
    # Views built on this list that pick their own courses turn the tag filter off.
    tag_filtering = True
    selected_tags = ()
    exam = None
    sorting = False
    my_list = False
    show_hidden = False
    compact = False

    def get(self, request, *args, **kwargs):
        default_tab = "my" if request.user.is_authenticated else "joinable"
        self.current_tab = request.GET.get("tab", default_tab)
        if self.current_tab == "interested" and not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        self.search_query = request.GET.get("search", "")
        self.role_filter = request.GET.get("role_filter", "")
        # One choice per kind of tag; a course must carry every chosen tag.
        self.tag_slugs = sorted(
            {slug.strip()[:100] for slug in request.GET.getlist("tag") if slug.strip()}
        )[:8]
        self.selected_tags = list(CourseTag.objects.filter(slug__in=self.tag_slugs))
        self.exam = exam_tag(self.selected_tags)
        self.compact = request.COOKIES.get(COMPACT_COOKIE) == "1"
        self.my_list = self.current_tab == "my" and request.user.is_authenticated
        self.show_hidden = self.my_list and request.GET.get("hidden") == "1"
        self.sorting = request.GET.get("sort") == "1" and self.can_arrange()
        return super().get(request, *args, **kwargs)

    # Tabs listed in the admins' order; My Courses has each member's own.
    ORDERED_TABS = ("featured", "all", "joinable")

    def can_arrange(self):
        if self.my_list:
            return not self.show_hidden
        return (
            self.tag_filtering
            and self.current_tab in self.ORDERED_TABS
            and can_order_courses(self.request.user)
        )

    def get_paginate_by(self, queryset):
        # Arranging needs every course of the list on one page.
        if self.sorting:
            return MAX_SORTED_COURSES
        return self.compact_paginate_by if self.compact else self.paginate_by

    def paginate_queryset(self, queryset, page_size):
        try:
            return super().paginate_queryset(queryset, page_size)
        except Http404:
            # The list got shorter than an open page or a shared link: a course
            # was hidden, or this device fits more cards on a page.
            page = str(
                self.kwargs.get(self.page_kwarg)
                or self.request.GET.get(self.page_kwarg)
            )
            if not page.isdecimal() or int(page) < 1:
                raise
            self.kwargs[self.page_kwarg] = "last"
            return super().paginate_queryset(queryset, page_size)

    def get_queryset(self):
        queryset = self.base_queryset()
        for tag in self.selected_tags:
            queryset = queryset.filter(tags=tag)
        if self.current_tab in self.ORDERED_TABS:
            queryset = order_courses(queryset, self.exam)
        elif self.my_list:
            queryset = order_my_courses(queryset, self.request.profile)
        else:
            queryset = queryset.order_by("-id")
        return queryset.prefetch_related("organizations")

    def base_queryset(self):
        """Courses of the tab, after the search but before the tags."""
        profile = self.request.profile if self.request.user.is_authenticated else None

        if self.current_tab == "my":
            if not profile:
                return Course.objects.none()
            queryset = filter_my_courses(
                Course.get_user_courses(profile), profile, hidden=self.show_hidden
            )

            # Apply role filter only for "my" courses tab
            if self.role_filter:
                if self.role_filter == "teaching":
                    # Filter for Teaching + Assistant roles
                    queryset = queryset.filter(
                        courserole__user=profile,
                        courserole__role__in=[
                            RoleInCourse.TEACHER,
                            RoleInCourse.ASSISTANT,
                        ],
                    )
                elif self.role_filter == "student":
                    # Filter for Student role
                    queryset = queryset.filter(
                        courserole__user=profile, courserole__role=RoleInCourse.STUDENT
                    )
        elif self.current_tab == "all":
            queryset = Course.get_visible_courses(profile)
        elif self.current_tab == "featured":
            queryset = Course.get_visible_courses(profile).filter(
                is_featured=True, pk__in=Course.active_courses()
            )
        elif self.current_tab == "interested":
            queryset = Course.get_visible_courses(profile).filter(
                interested_users=profile
            )
        else:  # Default to "joinable" tab
            queryset = Course.get_joinable_courses(profile)

        if self.search_query:
            queryset = queryset.filter(
                Q(name__icontains=self.search_query)
                | Q(slug__icontains=self.search_query)
            )
        return queryset

    def list_url(self, *tag_slugs, **extra):
        """This list with other tags; keeps the tab, search and role filter."""
        params = {"tab": self.current_tab}
        if self.search_query:
            params["search"] = self.search_query
        if self.role_filter:
            params["role_filter"] = self.role_filter
        if self.show_hidden:
            params["hidden"] = "1"
        if tag_slugs:
            params["tag"] = list(tag_slugs)
        params.update(extra)
        return "?" + urlencode(params, doseq=True)

    def tag_bar(self):
        """Exam tags with their course counts in this tab.

        Divisions and other kinds have no row of their own. A `?tag=` link to
        one still narrows the list, and the bar names it with a way to drop it.
        """
        courses = self.base_queryset().values("pk")
        tags = list(
            CourseTag.objects.filter(kind=CourseTag.Kind.EXAM, is_listed=True)
            .annotate(
                course_count=Count(
                    "courses", filter=Q(courses__in=courses), distinct=True
                )
            )
            .filter(course_count__gt=0)
            .order_by("order", "name")
        )
        # A chosen exam stays on the bar even when hidden or empty in this tab.
        if self.exam is not None and self.exam not in tags:
            self.exam.course_count = Course.objects.filter(
                pk__in=courses, tags=self.exam
            ).count()
            tags.insert(0, self.exam)
        # Colour by place among all listed exams, so an exam keeps its colour
        # on every tab; it only moves when admins reorder the tags.
        places = {
            pk: index
            for index, pk in enumerate(
                CourseTag.objects.filter(kind=CourseTag.Kind.EXAM, is_listed=True)
                .order_by("order", "name")
                .values_list("pk", flat=True)
            )
        }
        return {
            "exams": [
                {
                    "tag": tag,
                    "url": self.list_url(tag.slug),
                    "active": tag == self.exam,
                    "color": places.get(tag.pk, tag.pk) % CHIP_COLORS,
                }
                for tag in tags
            ],
            "all_exams_url": self.list_url(),
            # Chosen tags the exam row cannot show, each with a link without it.
            "filters": [
                {
                    "tag": tag,
                    "remove_url": self.list_url(
                        *(other.slug for other in self.selected_tags if other != tag)
                    ),
                }
                for tag in self.selected_tags
                if tag != self.exam
            ],
            # Featured, nothing chosen: the list walks through the exams.
            "autoplay_ms": (
                FEATURED_AUTOPLAY_MS
                if self.current_tab == "featured"
                and not self.selected_tags
                and not self.sorting
                else 0
            ),
        }

    def get_context_data(self, **kwargs):
        context = super(CourseList, self).get_context_data(**kwargs)
        context["title"] = {
            "featured": _("Featured courses"),
            "interested": _("Saved courses"),
        }.get(self.current_tab, _("Courses"))
        context["page_type"] = (
            self.current_tab
        )  # Set page_type to current tab for active styling
        context["current_tab"] = self.current_tab
        context["search_query"] = self.search_query
        context["role_filter"] = self.role_filter
        context["tag_bar"] = self.tag_bar() if self.tag_filtering else None
        context["selected_tag_slugs"] = {tag.slug for tag in self.selected_tags}
        tag_slugs = [tag.slug for tag in self.selected_tags]
        context["tag_query"] = urlencode({"tag": tag_slugs}, doseq=True)
        context["sorting"] = self.sorting
        context["compact"] = self.compact
        context["my_list"] = self.my_list
        context["show_hidden"] = self.show_hidden
        if self.my_list:
            context["hidden_count"] = filter_my_courses(
                Course.get_user_courses(self.request.profile),
                self.request.profile,
                hidden=True,
            ).count()
        paginator = context.get("paginator")
        # Page sizes differ, so switching reloads the list when it has more
        # courses than the smaller page holds.
        context["compact_reload_url"] = (
            self.list_url(*tag_slugs)
            if not self.sorting and paginator and paginator.count > self.paginate_by
            else ""
        )
        context["can_sort"] = (
            not self.sorting
            and self.can_arrange()
            # A member with one course has nothing to arrange.
            and not (self.my_list and paginator and paginator.count < 2)
        )
        if context["can_sort"] or self.sorting:
            context["sort_url"] = self.list_url(*tag_slugs, sort="1")
            context["unsorted_url"] = self.list_url(*tag_slugs)
            context["sort_exam"] = self.exam
        if self.sorting and context.get("paginator"):
            # Past the cap the rest cannot be moved here; say so.
            total = context["paginator"].count
            if total > MAX_SORTED_COURSES:
                context["sort_total"] = total
                context["sort_limit"] = MAX_SORTED_COURSES
        course_ids = [course.pk for course in context["courses"]]
        if self.request.profile and course_ids:
            context["interested_course_ids"] = set(
                self.request.profile.interested_courses.filter(
                    pk__in=course_ids
                ).values_list("pk", flat=True)
            )
        else:
            context["interested_course_ids"] = set()

        # Total achieved points per course, for the courses on this page the
        # viewer is a student of. Empty dict for everyone else, so the card just
        # omits the progress block.
        context["course_progress"] = (
            bulk_calculate_courses_total_progress(
                self.request.profile,
                context["courses"],
                viewer=self.request.user,
            )
            if self.request.user.is_authenticated
            else {}
        )

        # Of those, the courses where the viewer has opened a lesson.
        context["started_course_ids"] = (
            set(
                CourseVisit.objects.filter(
                    profile=self.request.profile,
                    course_id__in=list(context["course_progress"]),
                    last_lesson__isnull=False,
                ).values_list("course_id", flat=True)
            )
            if context["course_progress"]
            else set()
        )

        # Build URL parameters for pagination
        url_params = {}
        if self.current_tab:
            url_params["tab"] = self.current_tab
        if self.search_query:
            url_params["search"] = self.search_query
        if self.role_filter:
            url_params["role_filter"] = self.role_filter
        if self.show_hidden:
            url_params["hidden"] = "1"
        if self.selected_tags:
            url_params["tag"] = [tag.slug for tag in self.selected_tags]

        # Set pagination URLs that preserve tab, search and tag parameters
        if url_params:
            param_string = urlencode(url_params, doseq=True)
            context["first_page_href"] = f"?{param_string}"
            context["page_prefix"] = f"?{param_string}&page="
            context["page_suffix"] = ""
        else:
            context["first_page_href"] = "."
            context["page_prefix"] = "?page="
            context["page_suffix"] = ""

        # Add course permission context using mixin
        context = self.get_course_context_data(context)

        return context


def course_list_target(request):
    """Address of the list the form came from."""
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        target = reverse("course_list")
    return target


def redirect_to_course_list(request):
    return HttpResponseRedirect(course_list_target(request))


def posted_course_ids(request):
    """The arranged course ids, or None when the form is not usable."""
    try:
        course_ids = [int(raw) for raw in request.POST.getlist("course")]
    except ValueError:
        return None
    if not course_ids or len(course_ids) > MAX_SORTED_COURSES:
        return None
    return course_ids


class MyCoursesPostView(LoginRequiredMixin, View):
    http_method_names = ["post"]

    def handle_no_permission(self):
        # This address only takes POST, so after the login go to the list.
        return redirect_to_login(course_list_target(self.request))


class MyCourseOrderSave(MyCoursesPostView):
    """Save, or clear, the order a member arranged on their My Courses list."""

    def post(self, request):
        if request.POST.get("action") == "reset":
            reset_my_course_order(request.profile)
            messages.success(request, _("Your courses are listed newest first again."))
            return redirect_to_course_list(request)
        course_ids = posted_course_ids(request)
        if course_ids is None:
            return HttpResponseBadRequest()
        save_my_course_order(request.profile, course_ids)
        messages.success(request, _("The course order has been saved."))
        return redirect_to_course_list(request)


class CourseMyList(MyCoursesPostView):
    """Hide a course from the member's My Courses list, or show it again."""

    def post(self, request, slug):
        action = request.POST.get("action")
        if action not in ("hide", "show"):
            return HttpResponseBadRequest()
        course = get_object_or_404(Course, slug=slug)
        if not set_course_hidden(request.profile, course, action == "hide"):
            raise Http404()
        message = (
            _("%(course)s is hidden from My Courses. You are still in the course.")
            if action == "hide"
            else _("%(course)s is back in My Courses.")
        )
        messages.success(request, message % {"course": course.name})
        return redirect_to_course_list(request)


class CourseOrderSave(View):
    """Save the order an admin arranged on the course list, in one go."""

    http_method_names = ["post"]

    def post(self, request):
        if not can_order_courses(request.user):
            raise PermissionDenied()
        course_ids = posted_course_ids(request)
        if course_ids is None:
            return HttpResponseBadRequest()
        exam = None
        if request.POST.get("exam"):
            exam = get_object_or_404(
                CourseTag, slug=request.POST["exam"], kind=CourseTag.Kind.EXAM
            )
        save_course_order(course_ids, exam)
        messages.success(request, _("The course order has been saved."))
        return redirect_to_course_list(request)


class CourseAdd(CoursePermissionMixin, LoginRequiredMixin, TitleMixin, CreateView):
    model = Course
    template_name = "course/create.html"
    form_class = AddCourseForm

    def get_title(self):
        return _("Add Course")

    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())

        if request.user.is_superuser:
            return super().dispatch(request, *args, **kwargs)

        if not hasattr(request, "profile") or not request.profile:
            raise Http404()

        admin_org_ids = request.profile.get_admin_organization_ids()
        if not admin_org_ids:
            raise Http404()

        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_type"] = "add"

        admin_org_ids = self.request.profile.get_admin_organization_ids()
        if admin_org_ids:
            context["organizations"] = Organization.get_cached_instances(*admin_org_ids)
        else:
            context["organizations"] = []

        context = self.get_course_context_data(context)

        return context

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["request"] = self.request

        # Check for organization parameter in URL path (for organization-specific course creation)
        org_id = self.kwargs.get("org_id")
        if org_id:
            org = get_object_or_404(Organization, id=org_id)
            if (
                not org.is_admin(self.request.profile)
                and not self.request.user.is_superuser
            ):
                raise Http404()
            kwargs["organization"] = org
        else:
            # Check for organization parameter in query string (from organization course list)
            org_param = self.request.GET.get("organization")
            if org_param:
                try:
                    org = get_object_or_404(Organization, id=int(org_param))
                    if (
                        org.is_admin(self.request.profile)
                        or self.request.user.is_superuser
                    ):
                        kwargs["organization"] = org
                except (ValueError, TypeError):
                    # Invalid organization ID, ignore
                    pass

        return kwargs

    def form_valid(self, form):
        with revisions.create_revision():
            course = form.save()  # Form now handles organizations assignment

            # Add creator as teacher
            CourseRole.objects.create(
                course=course, user=self.request.profile, role=RoleInCourse.TEACHER
            )

            revisions.set_comment(_("Created course"))
            revisions.set_user(self.request.user)

            messages.success(self.request, _("Course created successfully."))
            return super().form_valid(form)

    def get_success_url(self):
        return reverse("course_detail", args=[self.object.slug])


class CourseDetailMixin(object):
    def setup_course(self, request):
        """Resolve the course and the requester's access flags.

        Idempotent, so permission mixins can call it before delegating to
        super().dispatch() without the work being repeated. A view that sets
        self.course itself must also set both flags.
        """
        if hasattr(self, "course"):
            return
        self.course = get_object_or_404(Course, slug=self.kwargs["slug"])
        if request.profile and request.profile.user.is_superuser:
            self.is_accessible = True
            self.is_editable = True
        elif request.profile:
            role = (
                CourseRole.objects.filter(course=self.course, user=request.profile)
                .values_list("role", flat=True)
                .first()
            )
            self.is_accessible = self.course.allows_role(role)
            self.is_editable = self.is_accessible and role in EDITABLE_ROLES
        else:
            self.is_accessible = False
            self.is_editable = False

    def dispatch(self, request, *args, **kwargs):
        self.setup_course(request)
        return super(CourseDetailMixin, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super(CourseDetailMixin, self).get_context_data(**kwargs)
        context["course"] = self.course
        context["is_editable"] = self.is_editable
        context["is_accessible"] = self.is_accessible
        return context


class CourseAccessibleMixin(CourseDetailMixin):
    """Requires the user to be enrolled in the course (any role)."""

    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        # Deny before super().dispatch() runs the request handler — checking
        # after would let a denied POST perform its side effects behind the 403.
        self.setup_course(request)
        if not self.is_accessible:
            return generic_message(
                request,
                _("Access denied"),
                _('You don\'t have permission to access "%s".') % request.path,
                status=403,
            )
        return super(CourseAccessibleMixin, self).dispatch(request, *args, **kwargs)


class CourseEditableMixin(CourseDetailMixin):
    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        # Deny before super().dispatch() runs the request handler — checking
        # after would let a denied POST perform its side effects behind the 404.
        self.setup_course(request)
        if not self.is_editable:
            raise Http404()
        return super(CourseEditableMixin, self).dispatch(request, *args, **kwargs)

    def get_user_role_in_course(self):
        """Get the current user's role in the course"""
        if self.request.user.is_superuser:
            return "ADMIN"
        try:
            course_role = CourseRole.objects.get(
                course=self.course, user=self.request.profile
            )
            return course_role.role
        except CourseRole.DoesNotExist:
            return None


class CourseAdminMixin(CourseDetailMixin):
    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        # Allow admins, teachers, and assistants only. This must run before
        # super().dispatch() executes the request handler, or a denied POST
        # would still perform its side effects behind the 404.
        self.setup_course(request)
        current_role = self.get_user_role_in_course()
        if not self.is_editable or current_role not in [
            "ADMIN",
            RoleInCourse.TEACHER,
            RoleInCourse.ASSISTANT,
        ]:
            raise Http404()

        return super(CourseAdminMixin, self).dispatch(request, *args, **kwargs)

    def get_user_role_in_course(self):
        """Get the current user's role in the course"""
        if self.request.user.is_superuser:
            return "ADMIN"
        try:
            course_role = CourseRole.objects.get(
                course=self.course, user=self.request.profile
            )
            return course_role.role
        except CourseRole.DoesNotExist:
            return None

    def user_can_manage_user(self, target_user_current_role):
        """Check if current user can manage users with the target_user_current_role"""
        current_role = self.get_user_role_in_course()

        # Admins can manage anyone
        if current_role == "ADMIN":
            return True

        # Teachers can manage assistants and students, but not other teachers
        if current_role == RoleInCourse.TEACHER:
            return target_user_current_role in [
                RoleInCourse.ASSISTANT,
                RoleInCourse.STUDENT,
            ]

        # Assistants can only manage students
        if current_role == RoleInCourse.ASSISTANT:
            return target_user_current_role == RoleInCourse.STUDENT

        # Students and non-members cannot manage anyone
        return False

    def user_can_assign_role(self, new_role):
        """Check if current user can assign the new_role to someone"""
        current_role = self.get_user_role_in_course()

        # Admins can assign any role
        if current_role == "ADMIN":
            return True

        # Teachers can assign any role (when they can manage the target user)
        if current_role == RoleInCourse.TEACHER:
            return True

        # Assistants can only assign assistant or student roles
        if current_role == RoleInCourse.ASSISTANT:
            return new_role in [RoleInCourse.ASSISTANT, RoleInCourse.STUDENT]

        # Students and non-members cannot assign roles
        return False


def get_student_lessons_progress(lessons, profile, viewer):
    """One student's progress in each lesson, as listed on the course page."""
    all_problems = []
    for lesson in lessons:
        all_problems.extend(lesson.get_problems())

    # Use bulk functions for single user (still more efficient due to better queries)
    bulk_problem_points = bulk_max_case_points_per_problem(
        [profile], all_problems, viewer=viewer
    )
    settled_quizzes = settled_lesson_quizzes(
        profile,
        CourseLessonQuiz.objects.filter(
            lesson_id__in=[lesson.id for lesson in lessons], is_visible=True
        ).select_related("paper_delivery"),
    )
    return bulk_calculate_lessons_progress(
        [profile], lessons, bulk_problem_points, viewer, settled_quizzes
    )[profile]


def refresh_lesson_unlocks(course, course_role):
    """Lazy recalculation: if the user needs progress recalculation, do it now."""
    if course_role and course_role.needs_progress_recalculation:
        from judge.utils.course_prerequisites import update_lesson_unlock_states

        update_lesson_unlock_states(course_role.user, course)
        course_role.needs_progress_recalculation = False
        course_role.save(update_fields=["needs_progress_recalculation"])


def get_course_resume(course, profile, lessons, lesson_progress, lock_status):
    """The lesson a student should go on with, or None.

    Returns: {"lesson": CourseLesson, "is_started": bool}
    """
    last_lesson_id = (
        CourseVisit.objects.filter(profile=profile, course=course)
        .values_list("last_lesson_id", flat=True)
        .first()
    )
    lesson = pick_resume_lesson(lessons, lesson_progress, lock_status, last_lesson_id)
    if lesson is None:
        return None
    return {
        "lesson": lesson,
        "is_started": last_lesson_id is not None
        or any(lesson_progress[row.id]["achieved_points"] > 0 for row in lessons),
    }


class CourseContinue(CourseDetailMixin, View):
    """Send a student to the lesson they should go on with.

    Course cards link here, so the course list does not have to work out the
    lesson of every course on it. Without a lesson to open, and for everyone who
    is not a student, the course page says what can be done.
    """

    def get(self, request, *args, **kwargs):
        if self.is_accessible and not self.is_editable:
            profile = request.profile
            refresh_lesson_unlocks(
                self.course,
                CourseRole.objects.filter(course=self.course, user=profile).first(),
            )
            lessons = list(self.course.get_lessons())
            resume = get_course_resume(
                self.course,
                profile,
                lessons,
                get_student_lessons_progress(lessons, profile, request.user),
                get_lesson_lock_status(profile, self.course),
            )
            if resume:
                return redirect(
                    "course_lesson_detail", self.course.slug, resume["lesson"].id
                )
            messages.info(
                request, _("There is no lesson for you to continue with right now.")
            )
        return redirect("course_detail", self.course.slug)


class CourseDetail(CourseDetailMixin, DetailView):
    model = Course
    template_name = "course/course.html"

    def dispatch(self, request, *args, **kwargs):
        # Non-enrolled visitors get the enrolment page only for a course they
        # could find in a list (A05): a private or other-group course must not
        # reveal its name and description to anyone who guesses the slug.
        self.setup_course(request)
        if not self.is_accessible and not self.course.is_visible_to(request.profile):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            return generic_message(
                request,
                _("No such course"),
                _("Could not find such course."),
                status=404,
            )
        return super().dispatch(request, *args, **kwargs)

    def get_object(self):
        return self.course

    def get_template_names(self):
        if not self.is_accessible:
            return ["course/enrollment_required.html"]
        return [self.template_name]

    def get_context_data(self, **kwargs):
        context = super(CourseDetail, self).get_context_data(**kwargs)
        context["course_interested"] = bool(
            self.request.profile
            and self.course.interested_users.filter(pk=self.request.profile.pk).exists()
        )

        # If user doesn't have access, show enrollment message
        if not self.is_accessible:
            context["title"] = self.course.name
            context["page_type"] = "enrollment_required"

            # Check if user can join this course
            can_apply = self.course.can_apply(self.request.profile)
            context["can_join"] = can_apply and self.course.is_open
            context["can_request_join"] = can_apply and not self.course.is_open
            if context["can_request_join"]:
                context["join_request"] = self.course.join_requests.filter(
                    user=self.request.profile
                ).first()

            return context

        lessons = self.course.get_lessons()
        contests = self.course.get_contests()

        lesson_progress = get_student_lessons_progress(
            lessons, self.request.profile, self.request.user
        )
        contest_progress_bulk = bulk_calculate_contests_progress(
            [self.request.profile], contests
        )

        # Get user's role in the course
        user_role = None
        course_role = None
        if self.request.user.is_authenticated:
            try:
                course_role = CourseRole.objects.get(
                    course=self.course, user=self.request.profile
                )
                user_role = course_role.role
            except CourseRole.DoesNotExist:
                pass

        refresh_lesson_unlocks(self.course, course_role)

        context["title"] = self.course.name
        context["page_type"] = "home"
        context["lessons"] = lessons
        context["lesson_progress"] = lesson_progress
        context["course_contests"] = contests
        context["contest_progress"] = contest_progress_bulk[self.request.profile]
        context["user_role"] = user_role

        context["total_progress"] = calculate_total_progress(
            context["lesson_progress"],
            context["contest_progress"],
        )

        # Add lesson lock status for prerequisites feature
        from judge.utils.course_prerequisites import (
            get_lesson_lock_status,
            get_lesson_prerequisites_info,
        )

        # Teachers/Assistants bypass lock
        if Course.is_editable_by(self.course, self.request.profile):
            context["lesson_lock_status"] = {lesson.id: False for lesson in lessons}
            context["lesson_prerequisites_info"] = {}
        else:
            context["lesson_lock_status"] = get_lesson_lock_status(
                self.request.profile, self.course
            )
            # Get prerequisites info for displaying what's needed
            prereq_info_by_order = get_lesson_prerequisites_info(self.course)

            # Convert to lesson_id based dict for template
            lesson_prerequisites_info = {}
            for lesson in lessons:
                if lesson.order in prereq_info_by_order:
                    lesson_prerequisites_info[lesson.id] = prereq_info_by_order[
                        lesson.order
                    ]
            context["lesson_prerequisites_info"] = lesson_prerequisites_info
            context["resume"] = get_course_resume(
                self.course,
                self.request.profile,
                lessons,
                lesson_progress,
                context["lesson_lock_status"],
            )

        return context


def get_lesson_problem_progress(lesson, profile, viewer=None):
    """Per-problem score and solved/attempted state for one user in one lesson.

    Shared by the lesson page and the in-lesson problem page so the two render
    the same icons and scores from the same source.
    """
    problems = lesson.get_problems()
    problem_points = bulk_max_case_points_per_problem(
        [profile], problems, viewer=viewer
    ).get(profile.id, {})

    completed_problem_ids = set()
    attempted_problem_ids = set()
    for problem_id, points in problem_points.items():
        if not points.get("case_total"):
            continue
        if points.get("case_points", 0) >= points["case_total"]:
            completed_problem_ids.add(problem_id)
        else:
            attempted_problem_ids.add(problem_id)

    return {
        "problem_points": problem_points,
        "completed_problem_ids": completed_problem_ids,
        "attempted_problem_ids": attempted_problem_ids,
        "lesson_problems": [
            {"problem": p, "score": ps["score"]}
            for p, ps in zip(problems, lesson.get_problems_and_scores())
        ],
    }


class CourseInterest(LoginRequiredMixin, View):
    def post(self, request, slug):
        course = get_object_or_404(Course, slug=slug)
        if not course.is_visible_to(request.profile):
            raise Http404()
        action = request.POST.get("action")
        if action == "save":
            course.interested_users.add(request.profile)
        elif action == "remove":
            course.interested_users.remove(request.profile)
        else:
            return HttpResponse(status=400)
        next_url = request.POST.get("next")
        if url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect(course)


class CourseLessonDetail(CourseDetailMixin, DetailView):
    model = CourseLesson
    template_name = "course/lesson.html"

    def get_object(self):
        try:
            self.lesson = CourseLesson.objects.get(
                course=self.course, id=self.kwargs["id"]
            )

            if not Course.is_accessible_by(self.course, self.request.profile):
                raise Http404()

            # Check if lesson is locked for this user (unless they're a teacher/assistant)
            if not self.is_lesson_unlocked_for_user(self.lesson, self.request.profile):
                raise PermissionDenied(
                    _("This lesson is locked. Complete prerequisites first.")
                )

            self.request.course_lesson_id = self.lesson.id
            return self.lesson
        except ObjectDoesNotExist:
            raise Http404()

    def is_lesson_unlocked_for_user(self, lesson, profile):
        """Check if lesson is unlocked for the user."""
        # Teachers/Assistants/Admins bypass lock
        if Course.is_editable_by(self.course, profile):
            return True

        lock_status = get_lesson_lock_status(profile, self.course)
        is_locked = lock_status.get(lesson.id, False)
        return not is_locked

    def get_profile(self):
        return self.request.profile

    def get_context_data(self, **kwargs):
        context = super(CourseLessonDetail, self).get_context_data(**kwargs)
        profile = self.get_profile()

        context["profile"] = profile
        problem_ids = [
            row["problem_id"] for row in self.lesson.get_problems_and_scores()
        ]
        Problem.prefetch_cache_types_name(*problem_ids)
        context["problem_file_io"] = get_problem_file_io(problem_ids)
        context["title"] = self.lesson.title
        context["lesson"] = self.lesson
        context.update(
            get_lesson_problem_progress(self.lesson, profile, viewer=self.request.user)
        )

        # Get quizzes for this lesson
        lesson_quizzes = (
            self.lesson.lesson_quizzes.filter(is_visible=True)
            .select_related("quiz", "paper_delivery__version")
            .defer("paper_delivery__version__data")
        )

        # Get quiz data with user's best scores and attempt info
        # Show best score from ALL attempts (not just lesson-linked)
        quiz_data = []
        for lesson_quiz in lesson_quizzes:
            quiz = lesson_quiz.quiz

            # Get best attempt from lesson-scoped attempts only
            best_attempt = (
                QuizAttempt.objects.filter(
                    quiz=quiz,
                    user=profile,
                    lesson_quiz=lesson_quiz,
                    is_submitted=True,
                )
                .order_by("-score")
                .first()
            )

            # Count lesson-linked attempts (for max_attempts enforcement)
            attempts_count = QuizAttempt.objects.filter(
                quiz=quiz,
                user=profile,
                lesson_quiz=lesson_quiz,
                is_submitted=True,
            ).count()

            # Check if user can make more attempts
            can_attempt = lesson_quiz.can_attempt(profile.user)
            result_hidden = quiz.should_hide_result(
                self.request.user, lesson_quiz=lesson_quiz
            )

            quiz_data.append(
                {
                    "lesson_quiz": lesson_quiz,
                    "quiz": quiz,
                    "best_score": (
                        best_attempt.score
                        if best_attempt and not result_hidden
                        else None
                    ),
                    "result_hidden": result_hidden,
                    "pending": best_attempt is not None and best_attempt.score is None,
                    "max_score": (
                        lesson_quiz.paper_delivery.version.total
                        if hasattr(lesson_quiz, "paper_delivery")
                        else quiz.get_total_points()
                    ),
                    "attempts_count": attempts_count,
                    "max_attempts": lesson_quiz.max_attempts,
                    "can_attempt": can_attempt,
                    "points": lesson_quiz.points,
                }
            )

        context["lesson_quizzes"] = quiz_data

        context["sidebar_lessons"] = _get_unlocked_lessons(
            self.course, self.request.profile, self.is_editable
        )
        return context


class CourseLessonProblemDetail(ProblemDetail):
    """A lesson's problem, served at /course/<slug>/lesson/<id>/problem/<code>.

    Identical to the standalone problem page, plus a left column listing every
    problem in the lesson, so a student can move between them without going
    back to the lesson. Access mirrors CourseLessonDetail: enrolled users only,
    and the lesson must be unlocked for them.
    """

    template_name = "problem/problem_in_lesson.html"

    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())

        self.course = get_object_or_404(Course, slug=self.kwargs["slug"])
        if not Course.is_accessible_by(self.course, request.profile):
            raise Http404()

        self.lesson = get_object_or_404(
            CourseLesson, id=self.kwargs["lesson_id"], course=self.course
        )

        # Teachers/assistants/admins bypass the prerequisite lock.
        if not Course.is_editable_by(self.course, request.profile):
            lock_status = get_lesson_lock_status(request.profile, self.course)
            if lock_status.get(self.lesson.id, False):
                raise PermissionDenied(
                    _("This lesson is locked. Complete prerequisites first.")
                )

        request.course_lesson_id = self.lesson.id
        return super().dispatch(request, *args, **kwargs)

    def get_object(self, queryset=None):
        problem = super().get_object(queryset)
        if not CourseLessonProblem.objects.filter(
            lesson=self.lesson, problem=problem
        ).exists():
            raise Http404()
        return problem

    def hides_types(self, contest_problem):
        # Types give the method away; lessons keep them for teachers.
        return not Course.is_editable_by(self.course, self.request.profile)

    def get_sidebar_problems(self, progress):
        problem_points = progress["problem_points"]
        sidebar_problems = []
        for entry in progress["lesson_problems"]:
            problem = entry["problem"]
            points = problem_points.get(problem.id)
            is_result_hidden = bool(points and points.get("is_result_hidden"))
            if points and points.get("case_total") and not is_result_hidden:
                earned = points["case_points"] / points["case_total"] * entry["score"]
            else:
                earned = 0
            sidebar_problems.append(
                {
                    "problem": problem,
                    "score": entry["score"],
                    "earned": earned,
                    "is_result_hidden": is_result_hidden,
                    "is_completed": problem.id in progress["completed_problem_ids"],
                    "is_attempted": problem.id in progress["attempted_problem_ids"],
                    "is_current": problem.id == self.object.id,
                    "url": reverse(
                        "course_lesson_problem_detail",
                        args=(self.course.slug, self.lesson.id, problem.code),
                    ),
                }
            )
        return mark_navigation_states(
            sidebar_problems, self.request.profile, self.request.user
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        progress = get_lesson_problem_progress(
            self.lesson, self.request.profile, viewer=self.request.user
        )
        context["course"] = self.course
        context["lesson"] = self.lesson
        context["lesson_sidebar_problems"] = self.get_sidebar_problems(progress)
        # ProblemDetail sets title to the problem name; name the lesson too, so
        # the heading and the browser tab both say which lesson this is part of.
        context["title"] = f"{self.lesson.title} - {context['title']}"
        return context


class CourseLessonProblemIDE(IDEContextMixin, CourseLessonProblemDetail):
    template_name = "problem/ide.html"

    def get_back_url(self):
        return reverse("course_lesson_detail", args=(self.course.slug, self.lesson.id))


class CourseLessonForm(forms.ModelForm):
    class Meta:
        model = CourseLesson
        fields = [
            "title",
            "is_visible",
            "exclude_from_grades",
            "hide_testcases",
            "points",
            "content",
            "order",
        ]
        labels = {"exclude_from_grades": "Không tính vào sổ điểm của khóa"}
        widgets = {
            "title": forms.TextInput(),
            "content": HeavyPreviewPageDownWidget(preview=reverse_lazy("blog_preview")),
            "problems": HeavySelect2MultipleWidget(data_view="problem_select2"),
            "order": forms.HiddenInput(),
        }


CourseLessonFormSet = inlineformset_factory(
    Course, CourseLesson, form=CourseLessonForm, extra=1, can_delete=True
)


class CourseLessonProblemForm(ModelForm):
    class Meta:
        model = CourseLessonProblem
        fields = ["order", "problem", "score", "lesson"]
        widgets = {
            "problem": HeavySelect2Widget(
                data_view="problem_select2", attrs={"style": "width: 100%"}
            ),
            "lesson": forms.HiddenInput(),
        }


class CourseLessonProblemModelFormSet(SemanticIdentityModelFormSet):
    semantic_identity_fields = ("problem",)


CourseLessonProblemFormSet = modelformset_factory(
    CourseLessonProblem,
    form=CourseLessonProblemForm,
    formset=CourseLessonProblemModelFormSet,
    extra=0,
    can_delete=True,
)


class CourseLessonQuizForm(ModelForm):
    class Meta:
        model = CourseLessonQuiz
        fields = ["order", "quiz", "points", "max_attempts", "is_visible", "lesson"]
        widgets = {
            "quiz": HeavySelect2Widget(
                data_view="quiz_select2", attrs={"style": "width: 100%"}
            ),
            "lesson": forms.HiddenInput(),
        }


class CourseLessonQuizModelFormSet(SemanticIdentityModelFormSet):
    semantic_identity_fields = ("quiz",)


CourseLessonQuizFormSet = modelformset_factory(
    CourseLessonQuiz,
    form=CourseLessonQuizForm,
    formset=CourseLessonQuizModelFormSet,
    extra=0,
    can_delete=True,
)


class CreateCourseLesson(CourseEditableMixin, FormView):
    template_name = "course/create_lesson.html"
    form_class = CourseLessonFormSet
    other_form = CourseLessonForm
    model = CourseLesson

    def get_context_data(self, **kwargs):
        context = super(CreateCourseLesson, self).get_context_data(**kwargs)

        context["problem_formsets"] = CourseLessonProblemFormSet()
        context["title"] = _("Edit lessons for %(course_name)s") % {
            "course_name": self.course.name
        }
        context["content_title"] = mark_safe(
            _("Edit lessons for <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "edit_lesson_new"
        context["lesson_field"] = CourseLessonForm()

        return context

    def post(self, request, *args, **kwargs):
        form = self.get_form(form_class=CourseLessonForm)  # Get the CourseLessonForm

        if form.is_valid():
            with revisions.create_revision():
                form.instance.course_id = self.course.id
                self.lesson = form.save()
                formset = CourseLessonProblemFormSet(
                    data=self.request.POST,
                    prefix=f"problems_{self.lesson.id}" if self.lesson else "problems",
                    queryset=CourseLessonProblem.objects.filter(
                        lesson=self.lesson
                    ).order_by("order"),
                )
                if formset.is_valid():
                    save_semantic_formset(
                        formset,
                        parent_field="lesson",
                        parent=self.lesson,
                        identity_fields=("problem",),
                    )

                # Add revision tracking details
                revisions.set_comment(
                    _("Created lesson '{}' in course {}").format(
                        form.cleaned_data["title"], self.course.name
                    )
                )
                revisions.set_user(request.user)

            return self.form_valid(form)
        else:
            return self.form_invalid(form)

    def form_valid(self, form):
        return super().form_valid(form)

    def form_invalid(self, form):
        return self.render_to_response(self.get_context_data(form=form))

    def get_success_url(self):
        return reverse(
            "edit_course_lessons",
            args=[self.course.slug],
        )


class EditCourseLessonsViewNewWindow(CourseEditableMixin, FormView):
    template_name = "course/edit_lesson_new_window.html"
    form_class = CourseLessonFormSet
    other_form = CourseLessonForm
    model = CourseLesson

    def dispatch(self, request, *args, **kwargs):
        # Auth-required route: anonymous users go to login (project convention).
        # This view bypasses CourseEditableMixin.dispatch (see super() call below),
        # so the anonymous redirect must be repeated here.
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        # First, set up the course from CourseDetailMixin without calling FormView dispatch.
        # Since self.course is set here, setup_course() will not recompute the
        # flags — both must be set alongside it.
        self.course = get_object_or_404(Course, slug=kwargs["slug"])
        if not Course.is_accessible_by(self.course, request.profile):
            raise Http404()
        self.is_accessible = True
        self.is_editable = Course.is_editable_by(self.course, request.profile)

        # Check if user can edit (from CourseEditableMixin)
        if not self.is_editable:
            raise Http404()

        # Now fetch and validate the lesson belongs to this course
        try:
            lesson_id = kwargs.get("id")
            if not lesson_id:
                raise Http404("No lesson ID provided in URL")

            # Security: Ensure lesson belongs to the current course
            self.lesson = CourseLesson.objects.get(id=lesson_id, course=self.course)

        except CourseLesson.DoesNotExist:
            # More detailed error for debugging
            lesson_exists = CourseLesson.objects.filter(id=lesson_id).exists()
            if lesson_exists:
                actual_lesson = CourseLesson.objects.get(id=lesson_id)
                raise Http404(
                    f"Lesson {lesson_id} exists but belongs to course '{actual_lesson.course.slug}', not '{self.course.slug}'"
                )
            else:
                raise Http404(f"Lesson {lesson_id} does not exist")
        except Exception as e:
            raise Http404(f"Error accessing lesson: {e}")

        # Redirect if lesson doesn't have an ID (shouldn't happen but keeping original logic)
        if not self.lesson or not self.lesson.id:
            return HttpResponseRedirect(
                reverse(
                    "edit_course_lessons",
                    args=[self.course.slug],
                )
            )

        # Now that everything is set up, call the FormView dispatch
        return super(CourseEditableMixin, self).dispatch(request, *args, **kwargs)

    def get_user_role_in_course(self):
        """Get the current user's role in the course"""
        if self.request.user.is_superuser:
            return "ADMIN"
        try:
            course_role = CourseRole.objects.get(
                course=self.course, user=self.request.profile
            )
            return course_role.role
        except CourseRole.DoesNotExist:
            return None

    def get(self, request, *args, **kwargs):
        # Lesson is already validated and fetched in dispatch method
        return super().get(request, *args, **kwargs)

    def get_problem_formset(self, post=False, lesson=None):
        # Use the passed lesson parameter or fall back to self.lesson
        target_lesson = lesson if lesson is not None else self.lesson

        # Safety check
        if not target_lesson:
            raise ValueError("No lesson specified for problem formset")

        formset = CourseLessonProblemFormSet(
            data=self.request.POST if post else None,
            prefix=f"problems_{target_lesson.id}",
            queryset=CourseLessonProblem.objects.filter(lesson=target_lesson).order_by(
                "order"
            ),
        )
        formset.lesson = target_lesson
        for form in formset:
            form.fields["lesson"].initial = target_lesson
        # Also set the lesson for the empty_form (used as template for new rows)
        formset.empty_form.fields["lesson"].initial = target_lesson
        return formset

    def get_quiz_formset(self, post=False, lesson=None):
        # Use the passed lesson parameter or fall back to self.lesson
        target_lesson = lesson if lesson is not None else self.lesson

        # Safety check
        if not target_lesson:
            raise ValueError("No lesson specified for quiz formset")

        formset = CourseLessonQuizFormSet(
            data=self.request.POST if post else None,
            prefix=f"quizzes_{target_lesson.id}",
            queryset=CourseLessonQuiz.objects.filter(lesson=target_lesson).order_by(
                "order"
            ),
        )
        formset.lesson = target_lesson
        for form in formset:
            form.fields["lesson"].initial = target_lesson
        # Also set the lesson for the empty_form (used as template for new rows)
        formset.empty_form.fields["lesson"].initial = target_lesson
        return formset

    def get_context_data(self, **kwargs):
        context = super(EditCourseLessonsViewNewWindow, self).get_context_data(**kwargs)

        # Always provide formset for the template (needed for both GET and form_invalid)
        context["formset"] = self.form_class(
            instance=self.course, queryset=self.course.lessons.order_by("order")
        )
        # Create problem formset only for the current lesson
        context["problem_formsets"] = {
            self.lesson.id: self.get_problem_formset(post=False, lesson=self.lesson)
        }
        # Create quiz formset for the current lesson
        context["quiz_formset"] = self.get_quiz_formset(post=False, lesson=self.lesson)

        context["title"] = _("Edit lessons for %(course_name)s") % {
            "course_name": self.course.name
        }
        context["content_title"] = mark_safe(
            _("Edit lessons for <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "edit_lesson_new"

        # Use form from kwargs if provided (for form_invalid), otherwise create new one
        if "form" in kwargs:
            context["lesson_field"] = kwargs["form"]
        else:
            context["lesson_field"] = CourseLessonForm(instance=self.lesson)

        context["lesson"] = self.lesson
        context["current_user_role"] = self.get_user_role_in_course()

        return context

    def post(self, request, *args, **kwargs):
        form = self.get_form(form_class=CourseLessonForm)  # Get the CourseLessonForm
        # Set course_id and pk BEFORE validation so clean() can check for duplicates
        form.instance.course_id = self.course.id
        form.instance.pk = self.lesson.id
        if form.is_valid():
            with revisions.create_revision():
                if "delete_lesson" in request.POST:
                    # Check if user has permission to delete lessons
                    current_role = self.get_user_role_in_course()
                    if current_role == RoleInCourse.ASSISTANT:
                        messages.error(request, _("Assistants cannot delete lessons."))
                        return HttpResponseRedirect(
                            reverse(
                                "edit_course_lessons_new",
                                args=[self.course.slug, self.lesson.id],
                            )
                        )

                    form.instance.course_id = self.course.id
                    form.instance.lesson_id = self.lesson.id

                    # Add revision tracking details for lesson deletion
                    revisions.set_comment(
                        _("Deleted lesson '{}' from course {}").format(
                            self.lesson.title, self.course.name
                        )
                    )
                    revisions.set_user(request.user)

                    self.lesson.delete()
                    messages.success(request, "Lesson deleted successfully.")
                    course_slug = self.course.slug
                    return HttpResponseRedirect(
                        reverse(
                            "edit_course_lessons",
                            args=[course_slug],
                        )
                    )
                else:
                    form.instance.course_id = self.course.id
                    form.instance.id = self.lesson.id
                    self.lesson = form.save()

                    # Add revision tracking details for lesson editing
                    revisions.set_comment(
                        _("Updated lesson '{}' in course {}").format(
                            form.cleaned_data["title"], self.course.name
                        )
                    )
                    revisions.set_user(request.user)

                    problem_formsets = self.get_problem_formset(
                        post=True, lesson=self.lesson
                    )
                    if problem_formsets.is_valid():
                        save_semantic_formset(
                            problem_formsets,
                            parent_field="lesson",
                            parent=self.lesson,
                            identity_fields=("problem",),
                        )

                    quiz_formsets = self.get_quiz_formset(post=True, lesson=self.lesson)
                    if quiz_formsets.is_valid():
                        save_semantic_formset(
                            quiz_formsets,
                            parent_field="lesson",
                            parent=self.lesson,
                            identity_fields=("quiz",),
                        )
            return self.form_valid(form)
        else:
            return self.form_invalid(form)

    def form_valid(self, form):
        if "delete_lesson" in self.request.POST:
            return redirect("edit_course_lessons", slug=self.course.slug)
        else:
            return super().form_valid(form)

    def form_invalid(self, form):
        # Create a fresh form from the original instance with original values
        # but carry over the errors from the invalid form
        fresh_form = CourseLessonForm(instance=self.lesson)
        fresh_form._errors = form._errors
        return self.render_to_response(self.get_context_data(form=fresh_form))

    def get_success_url(self):
        return reverse(
            "edit_course_lessons",
            args=[self.course.slug],
        )


class EditCourseLessonsView(CourseEditableMixin, FormView):
    template_name = "course/edit_lesson.html"
    form_class = CourseLessonFormSet

    def get_problem_formset(self, post=False, lesson=None):
        formset = CourseLessonProblemFormSet(
            data=self.request.POST if post else None,
            prefix=f"problems_{lesson.id}" if lesson else "problems",
            queryset=CourseLessonProblem.objects.filter(lesson=lesson).order_by(
                "order"
            ),
        )
        formset.lesson = lesson
        if lesson:
            for form in formset:
                form.fields["lesson"].initial = lesson
        return formset

    def get_context_data(self, **kwargs):
        context = super(EditCourseLessonsView, self).get_context_data(**kwargs)

        # Get lessons with related problem data for the new design
        lessons = self.course.lessons.prefetch_related(
            "lesson_problems__problem"
        ).order_by("order")

        context["lessons"] = lessons
        context["title"] = _("Edit lessons for %(course_name)s") % {
            "course_name": self.course.name
        }
        context["content_title"] = mark_safe(
            _("Edit lessons for <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "edit_lesson"

        # Handle tab parameter for Lessons/Prerequisites/Order tabs
        tab = self.request.GET.get("tab", "lessons")
        context["tab"] = tab

        # Add prerequisites data for the prerequisites tab
        if tab == "prerequisites":
            from judge.models import CourseLessonPrerequisite

            prerequisites = CourseLessonPrerequisite.objects.filter(
                course=self.course
            ).order_by("source_order", "target_order")
            context["prerequisites"] = prerequisites

            # Build a dictionary mapping order -> lesson for easy lookup in template
            lessons_by_order = {lesson.order: lesson for lesson in lessons}
            context["lessons_by_order"] = lessons_by_order

        # Add contests data for the order tab
        if tab == "order":
            from judge.models import CourseContest

            contests = (
                CourseContest.objects.filter(course=self.course)
                .order_by("order")
                .select_related("contest")
            )
            context["contests"] = contests

        return context

    def post(self, request, *args, **kwargs):
        from judge.models import CourseLessonPrerequisite

        action = request.POST.get("action")

        # Handle prerequisite AJAX actions
        if action == "add_prereq":
            source_order = request.POST.get("source_order")
            target_order = request.POST.get("target_order")
            required_percentage = request.POST.get("required_percentage", 0)

            try:
                source_order = int(source_order)
                target_order = int(target_order)
                required_percentage = float(required_percentage)

                if source_order >= target_order:
                    return JsonResponse(
                        {
                            "success": False,
                            "error": str(
                                _(
                                    "Source lesson order must be less than target lesson order."
                                )
                            ),
                        }
                    )

                if required_percentage < 0 or required_percentage > 100:
                    return JsonResponse(
                        {
                            "success": False,
                            "error": str(_("Percentage must be between 0 and 100.")),
                        }
                    )

                prereq, created = CourseLessonPrerequisite.objects.get_or_create(
                    course=self.course,
                    source_order=source_order,
                    target_order=target_order,
                    defaults={"required_percentage": required_percentage},
                )

                if not created:
                    prereq.required_percentage = required_percentage
                    prereq.save()

                # Mark course for lazy recalculation for all enrolled users
                from judge.utils.course_prerequisites import (
                    mark_course_for_recalculation,
                )

                mark_course_for_recalculation(self.course)

                return JsonResponse(
                    {"success": True, "id": prereq.id, "created": created}
                )

            except (ValueError, TypeError):
                return JsonResponse(
                    {"success": False, "error": str(_("Invalid input."))}
                )

        elif action == "update_prereq_percentage":
            prereq_id = request.POST.get("prerequisite_id")
            try:
                prereq = CourseLessonPrerequisite.objects.get(
                    id=prereq_id, course=self.course
                )
                new_percentage = float(request.POST.get("required_percentage", 0))

                if new_percentage < 0 or new_percentage > 100:
                    return JsonResponse(
                        {
                            "success": False,
                            "error": str(_("Percentage must be between 0 and 100.")),
                        }
                    )

                prereq.required_percentage = new_percentage
                prereq.save()

                # Mark course for lazy recalculation for all enrolled users
                from judge.utils.course_prerequisites import (
                    mark_course_for_recalculation,
                )

                mark_course_for_recalculation(self.course)

                return JsonResponse({"success": True})
            except CourseLessonPrerequisite.DoesNotExist:
                return JsonResponse(
                    {"success": False, "error": str(_("Prerequisite not found."))}
                )
            except (ValueError, TypeError):
                return JsonResponse(
                    {"success": False, "error": str(_("Invalid percentage value."))}
                )

        elif action == "remove_prereq":
            prereq_id = request.POST.get("prerequisite_id")
            try:
                prereq = CourseLessonPrerequisite.objects.get(
                    id=prereq_id, course=self.course
                )
                prereq.delete()

                # Mark course for lazy recalculation for all enrolled users
                from judge.utils.course_prerequisites import (
                    mark_course_for_recalculation,
                )

                mark_course_for_recalculation(self.course)

                return JsonResponse({"success": True})
            except CourseLessonPrerequisite.DoesNotExist:
                return JsonResponse(
                    {"success": False, "error": str(_("Prerequisite not found."))}
                )

        elif action == "bulk_update_prereqs":
            import json

            prerequisites_json = request.POST.get("prerequisites_json", "[]")
            try:
                prereqs_data = json.loads(prerequisites_json)
                if not isinstance(prereqs_data, list):
                    return JsonResponse(
                        {"success": False, "error": str(_("Invalid JSON format."))}
                    )

                # Validate all entries first
                validated_prereqs = []
                for i, item in enumerate(prereqs_data):
                    if not isinstance(item, list) or len(item) != 3:
                        return JsonResponse(
                            {
                                "success": False,
                                "error": str(
                                    _("Invalid format in item %(num)s") % {"num": i + 1}
                                ),
                            }
                        )

                    source_order = int(item[0])
                    target_order = int(item[1])
                    required_percentage = float(item[2])

                    if source_order >= target_order:
                        return JsonResponse(
                            {
                                "success": False,
                                "error": str(
                                    _("Source must be less than target in item %(num)s")
                                    % {"num": i + 1}
                                ),
                            }
                        )

                    if required_percentage < 0 or required_percentage > 100:
                        return JsonResponse(
                            {
                                "success": False,
                                "error": str(
                                    _("Percentage must be 0-100 in item %(num)s")
                                    % {"num": i + 1}
                                ),
                            }
                        )

                    # Check for duplicate pairs
                    pair_key = (source_order, target_order)
                    for j, (prev_source, prev_target, prev_pct) in enumerate(
                        validated_prereqs
                    ):
                        if (prev_source, prev_target) == pair_key:
                            return JsonResponse(
                                {
                                    "success": False,
                                    "error": str(
                                        _(
                                            "Duplicate pair [%(source)s, %(target)s] found in items %(first)s and %(second)s"
                                        )
                                        % {
                                            "source": source_order,
                                            "target": target_order,
                                            "first": j + 1,
                                            "second": i + 1,
                                        }
                                    ),
                                }
                            )

                    validated_prereqs.append(
                        (source_order, target_order, required_percentage)
                    )

                # Delete all existing prerequisites for this course
                CourseLessonPrerequisite.objects.filter(course=self.course).delete()

                # Create new prerequisites
                for (
                    source_order,
                    target_order,
                    required_percentage,
                ) in validated_prereqs:
                    CourseLessonPrerequisite.objects.create(
                        course=self.course,
                        source_order=source_order,
                        target_order=target_order,
                        required_percentage=required_percentage,
                    )

                # Mark course for lazy recalculation for all enrolled users
                from judge.utils.course_prerequisites import (
                    mark_course_for_recalculation,
                )

                mark_course_for_recalculation(self.course)

                return JsonResponse({"success": True, "count": len(validated_prereqs)})

            except (ValueError, TypeError, json.JSONDecodeError) as e:
                return JsonResponse(
                    {
                        "success": False,
                        "error": str(_("Invalid JSON: %(error)s") % {"error": str(e)}),
                    }
                )

        elif action == "reorder_lessons":
            import json

            try:
                order_data = json.loads(request.POST.get("order_data", "[]"))
                if not isinstance(order_data, list):
                    return JsonResponse(
                        {"success": False, "error": str(_("Invalid data format."))}
                    )

                # order_data is a list of lesson IDs in the new order
                for new_order, lesson_id in enumerate(order_data, start=1):
                    CourseLesson.objects.filter(
                        id=lesson_id, course=self.course
                    ).update(order=new_order)

                return JsonResponse({"success": True})

            except (ValueError, TypeError, json.JSONDecodeError) as e:
                return JsonResponse(
                    {
                        "success": False,
                        "error": str(_("Invalid data: %(error)s") % {"error": str(e)}),
                    }
                )

        elif action == "reorder_contests":
            import json
            from judge.models import CourseContest

            try:
                order_data = json.loads(request.POST.get("order_data", "[]"))
                if not isinstance(order_data, list):
                    return JsonResponse(
                        {"success": False, "error": str(_("Invalid data format."))}
                    )

                # order_data is a list of CourseContest IDs in the new order
                for new_order, contest_id in enumerate(order_data, start=1):
                    CourseContest.objects.filter(
                        id=contest_id, course=self.course
                    ).update(order=new_order)

                return JsonResponse({"success": True})

            except (ValueError, TypeError, json.JSONDecodeError) as e:
                return JsonResponse(
                    {
                        "success": False,
                        "error": str(_("Invalid data: %(error)s") % {"error": str(e)}),
                    }
                )

        # Handle regular form submission for lessons
        formset = self.form_class(request.POST, instance=self.course)
        problem_formsets = [
            self.get_problem_formset(post=True, lesson=lesson.instance)
            for lesson in formset.forms
            if lesson.instance.id
        ]
        for pf in problem_formsets:
            if not pf.is_valid():
                return self.form_invalid(pf)

        if formset.is_valid():
            formset.save()
            for problem_formset in problem_formsets:
                save_semantic_formset(
                    problem_formset,
                    parent_field="lesson",
                    parent=problem_formset.lesson,
                    identity_fields=("problem",),
                )
            return self.form_valid(formset)
        else:
            return self.form_invalid(formset)

    def get_success_url(self):
        return self.request.path


GRADES_PAGE_SIZE = 100


def _parse_org_filter(request):
    """Parse and validate org filter from GET params."""
    org_query = []
    if request.GET.get("orgs") and request.profile:
        try:
            org_query = list(map(int, request.GET.getlist("orgs")))
            user_org_ids = set(request.profile.get_organization_ids())
            org_query = [i for i in org_query if i in user_org_ids]
        except ValueError:
            pass
    return org_query


def _filter_students_by_org(students, org_query):
    """Filter students to those belonging to any of the selected orgs."""
    if not org_query:
        return students
    org_set = set(org_query)
    student_ids = [s.id for s in students]
    member_ids = set(
        Profile.objects.filter(id__in=student_ids, organizations__id__in=org_set)
        .distinct()
        .values_list("id", flat=True)
    )
    return [s for s in students if s.id in member_ids]


def _apply_student_filters(students, request, org_query, friend_only):
    """Apply search, org, and friend filters to a sorted student list."""
    search_query = request.GET.get("search", "").strip().lower()
    if search_query:
        students = [
            s
            for s in students
            if search_query in s.username.lower()
            or search_query in (s.first_name or "").lower()
        ]

    students = _filter_students_by_org(students, org_query)

    if friend_only:
        following_ids = set(request.profile.get_following_ids(True))
        students = [s for s in students if s.id in following_ids]

    return students


def _paginate_students(students, request, page_override=None):
    """Paginate a student list using DiggPaginator. Returns (page_students, page_obj)."""
    if not students:
        return [], None

    total = len(students)
    if page_override is not None:
        page_number = page_override
    else:
        try:
            page_number = int(request.GET.get("page", 1))
        except ValueError:
            page_number = 1
    num_pages = max(1, (total + GRADES_PAGE_SIZE - 1) // GRADES_PAGE_SIZE)
    page_number = max(1, min(page_number, num_pages))

    start = (page_number - 1) * GRADES_PAGE_SIZE
    page_students = students[start : start + GRADES_PAGE_SIZE]

    page_obj = DiggPaginator(
        students, GRADES_PAGE_SIZE, body=3, tail=1, padding=1
    ).get_page(page_number)

    return page_students, page_obj


def _locate_student(students, username):
    """Return (1-based page, profile.id) of `username` in the already filtered+sorted
    `students` list, or (None, None) if absent."""
    if not username:
        return None, None
    for i, s in enumerate(students):
        if s.username == username:
            return i // GRADES_PAGE_SIZE + 1, s.id
    return None, None


def _get_unlocked_lessons(course, profile, is_editable):
    """Get visible lessons that are unlocked for the user."""
    all_lessons = course.get_lessons()
    if is_editable:
        return list(all_lessons)

    # Anonymous users have no profile and thus no per-user unlock state.
    # They are not course members, so the access mixin returns 404 for them
    # anyway; bail out before computing grades, which would otherwise crash in
    # bulk_calculate_lessons_progress ('NoneType' object has no attribute 'id').
    if profile is None:
        return []

    lock_status = get_lesson_lock_status(profile, course)
    return [lesson for lesson in all_lessons if not lock_status.get(lesson.id, False)]


class GradesLiveRefreshMixin:
    """Self-refreshing grades tables (A16, #104).

    The page polls its own URL with ?live=1&since=<token>. When the token from
    grades_version() is unchanged the answer is an empty 204, so an idle class
    costs a few aggregate queries per poll; otherwise the normal page is
    rendered and the script swaps in the new table. Same view, same
    permission checks (CourseAccessibleMixin) as the page itself.
    """

    def get_grades_version(self):
        raise NotImplementedError

    @property
    def own_grades_only(self):
        return not self.is_editable and not self.course.show_rankings

    def grade_students(self):
        if self.own_grades_only:
            return [self.request.profile]
        return self.course.get_students()

    def get(self, request, *args, **kwargs):
        if request.GET.get("live") == "1":
            self.object = self.get_object()
            if request.GET.get("since") == self._grades_version():
                response = HttpResponse(status=204)
                response["Cache-Control"] = "no-store"
                return response
        response = super().get(request, *args, **kwargs)
        response["Cache-Control"] = (
            "no-store" if request.GET.get("live") == "1" else "private, no-store"
        )
        return response

    def _grades_version(self):
        if not hasattr(self, "_grades_version_value"):
            version = self.get_grades_version()
            self._grades_version_value = (
                f"own:{self.request.profile.id}:{version}"
                if self.own_grades_only
                else version
            )
        return self._grades_version_value

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["grades_version"] = self._grades_version()
        context["own_grades_only"] = self.own_grades_only
        context["personal_grades_title"] = _("My score")
        return context


class CourseStudentResults(CourseAccessibleMixin, GradesLiveRefreshMixin, DetailView):
    model = Course
    template_name = "course/grades.html"

    def get_object(self):
        self.lessons = list(self.course.get_lessons().filter(exclude_from_grades=False))
        self.contests = list(
            self.course.get_contests().filter(exclude_from_grades=False)
        )
        return self.course

    @property
    def own_grades_only(self):
        return not self.is_editable and (
            not self.course.show_rankings
            or any(
                cc.contest.scoreboard_visibility == Contest.SCOREBOARD_ALWAYS_HIDDEN
                for cc in self.contests
            )
        )

    def get_grades_version(self):
        return cached_grades_version(
            self.course,
            self.lessons,
            self.contests,
            student_id=self.request.profile.id if self.own_grades_only else None,
        )

    def get_grades(self, paginate=True):
        self.focus_id = None
        self.my_page = None
        self.org_query = _parse_org_filter(self.request)
        self.friend_only = (
            self.request.GET.get("friend") == "1" and self.request.profile
        )
        all_students = self.grade_students()

        if not all_students:
            return {}, {}, {}, None, {}

        # Compute grades for ALL students (needed for global ranking)
        all_problems = []
        for lesson in self.lessons:
            all_problems.extend(lesson.get_problems())

        bulk_problem_points = bulk_max_case_points_per_problem(
            all_students, all_problems, viewer=self.request.user
        )
        grade_lessons = bulk_calculate_lessons_progress(
            all_students, self.lessons, bulk_problem_points, self.request.user
        )
        grade_contests = bulk_calculate_contests_progress(all_students, self.contests)

        grade_total = {}
        for student in all_students:
            grade_total[student] = calculate_total_progress(
                grade_lessons[student], grade_contests[student]
            )

        if self.own_grades_only:
            return grade_lessons, grade_contests, grade_total, None, {}

        # Sort and compute global ranks with tie handling
        all_students.sort(
            key=lambda s: (-grade_total[s]["percentage"], s.username.lower())
        )
        global_rank = {}
        for rank, student in ranker(
            all_students, key=lambda s: grade_total[s]["percentage"]
        ):
            global_rank[student.id] = rank

        # Filter and paginate
        students = _apply_student_filters(
            all_students, self.request, self.org_query, self.friend_only
        )
        if not students:
            return {}, {}, {}, None, global_rank

        focus_username = self.request.GET.get("focus", "").strip() or None
        focus_page, self.focus_id = _locate_student(students, focus_username)
        self.my_page, _ = _locate_student(
            students, self.request.profile.username if self.request.profile else None
        )
        page_students, page_obj = (
            _paginate_students(students, self.request, page_override=focus_page)
            if paginate
            else (students, None)
        )

        grade_lessons = {s: grade_lessons[s] for s in page_students}
        grade_contests = {s: grade_contests[s] for s in page_students}
        grade_total = {s: grade_total[s] for s in page_students}

        return grade_lessons, grade_contests, grade_total, page_obj, global_rank

    def get_context_data(self, **kwargs):
        context = super(CourseStudentResults, self).get_context_data(**kwargs)
        context["title"] = _("Grades in %(course_name)s") % {
            "course_name": self.course.name,
        }
        context["content_title"] = mark_safe(
            _("Grades in <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "grades"
        (
            context["grade_lessons"],
            context["grade_contests"],
            context["grade_total"],
            context["page_obj"],
            context["global_rank"],
        ) = self.get_grades()
        context["focus_id"] = self.focus_id
        context["my_page"] = self.my_page
        if context["page_obj"]:
            context.update(paginate_query_context(self.request))
        context["search_query"] = self.request.GET.get("search", "").strip()
        context["org_query"] = self.org_query
        context["friend_only"] = self.friend_only
        if self.request.profile:
            context["organizations"] = self.request.profile.get_organizations()
        context["lessons"] = self.lessons
        context["course_contests"] = self.contests
        return context


class CourseStudentResultsLesson(
    CourseAccessibleMixin, GradesLiveRefreshMixin, DetailView
):
    model = CourseLesson
    template_name = "course/grades_lesson.html"

    def get_object(self):
        try:
            self.lesson = CourseLesson.objects.get(
                course=self.course, id=self.kwargs["id"]
            )
            # Security: Only allow access to visible lessons or if user can edit course
            if not self.lesson.is_visible and not self.is_editable:
                raise Http404()

            self.problems = self.lesson.get_problems()
            self.lesson_quizzes = list(
                CourseLessonQuiz.objects.filter(lesson=self.lesson, is_visible=True)
                .select_related("quiz")
                .order_by("order")
            )
            return self.lesson
        except ObjectDoesNotExist:
            raise Http404()

    def get_grades_version(self):
        return cached_grades_version(
            self.course,
            [self.lesson],
            student_id=self.request.profile.id if self.own_grades_only else None,
        )

    def get_lesson_grades(self, paginate=True):
        close_due_soon()
        self.focus_id = None
        self.my_page = None
        self.org_query = _parse_org_filter(self.request)
        self.friend_only = (
            self.request.GET.get("friend") == "1" and self.request.profile
        )
        all_students = self.grade_students()

        if not all_students:
            return {}, None, {}

        bulk_problem_points = bulk_max_case_points_per_problem(
            all_students, self.problems, viewer=self.request.user
        )

        student_ids = [s.id for s in all_students]
        best_quizzes, hidden_quizzes = _best_quiz_results(
            student_ids, self.lesson_quizzes, self.request.user
        )
        waiting = set(
            QuizPaperSession.objects.filter(
                pending=True,
                finished_at__isnull=False,
                attempt__user_id__in=student_ids,
                attempt__lesson_quiz__in=self.lesson_quizzes,
            ).values_list("attempt__user_id", "attempt__lesson_quiz_id")
        )
        self.waiting_counts = {}
        for _user_id, slot_id in waiting:
            self.waiting_counts[slot_id] = self.waiting_counts.get(slot_id, 0) + 1
        # A zero alone does not tell who has not started from who failed.
        states = {}
        for user_id, slot_id, submitted in QuizAttempt.objects.filter(
            user_id__in=student_ids, lesson_quiz__in=self.lesson_quizzes
        ).values_list("user_id", "lesson_quiz_id", "is_submitted"):
            if submitted or (user_id, slot_id) not in states:
                states[user_id, slot_id] = "submitted" if submitted else "working"

        grades = {}
        for student in all_students:
            student_points = bulk_problem_points.get(student.id, {})
            grades[student] = dict(student_points)

            achieved_points = total_points = 0

            for ps in self.lesson.get_problems_and_scores():
                problem_data = student_points.get(ps["problem_id"])
                if problem_data and problem_data["case_total"]:
                    achieved_points += (
                        problem_data["case_points"]
                        / problem_data["case_total"]
                        * ps["score"]
                    )
                total_points += ps["score"]

            for lesson_quiz in self.lesson_quizzes:
                quiz_points = lesson_quiz.points or 0
                total_points += quiz_points

                key = (student.id, lesson_quiz.id)
                score, max_score = best_quizzes.get(key, (0, 0))
                achieved = score / max_score * quiz_points if max_score > 0 else 0
                achieved_points += achieved
                grades[student][f"quiz_{lesson_quiz.id}"] = {
                    "score": score,
                    "max_score": max_score,
                    "achieved": achieved,
                    "is_result_hidden": lesson_quiz.id in hidden_quizzes,
                    "pending": key in waiting,
                    "state": states.get(key, "new"),
                }

            grades[student]["total"] = {
                "achieved_points": achieved_points,
                "total_points": total_points,
                "percentage": (
                    achieved_points / total_points * 100 if total_points else 0
                ),
            }

        # Sort and compute global ranks with tie handling
        all_students.sort(
            key=lambda s: (-grades[s]["total"]["percentage"], s.username.lower())
        )
        global_rank = {}
        for rank, student in ranker(
            all_students, key=lambda s: grades[s]["total"]["percentage"]
        ):
            global_rank[student.id] = rank

        if self.own_grades_only:
            return grades, None, {}

        # Filter and paginate
        students = _apply_student_filters(
            all_students, self.request, self.org_query, self.friend_only
        )
        if not students:
            return {}, None, global_rank

        focus_username = self.request.GET.get("focus", "").strip() or None
        focus_page, self.focus_id = _locate_student(students, focus_username)
        self.my_page, _ = _locate_student(
            students, self.request.profile.username if self.request.profile else None
        )
        page_students, page_obj = (
            _paginate_students(students, self.request, page_override=focus_page)
            if paginate
            else (students, None)
        )
        sorted_grades = {s: grades[s] for s in page_students}

        return sorted_grades, page_obj, global_rank

    def get_context_data(self, **kwargs):
        context = super(CourseStudentResultsLesson, self).get_context_data(**kwargs)
        context["lesson"] = self.lesson
        context["title"] = _("Grades of %(lesson_name)s in %(course_name)s") % {
            "course_name": self.course.name,
            "lesson_name": self.lesson.title,
        }
        context["content_title"] = mark_safe(
            _(
                "Grades of <a href='%(url_lesson)s'>%(lesson_name)s</a> in <a href='%(url_course)s'>%(course_name)s</a>"
            )
            % {
                "course_name": escape(self.course.name),
                "lesson_name": escape(self.lesson.title),
                "url_course": self.course.get_absolute_url(),
                "url_lesson": self.lesson.get_absolute_url(),
            }
        )
        context["page_type"] = "grades_lesson"
        (
            context["grades"],
            context["page_obj"],
            context["global_rank"],
        ) = self.get_lesson_grades()
        context["focus_id"] = self.focus_id
        context["my_page"] = self.my_page
        if context["page_obj"]:
            context.update(paginate_query_context(self.request))
        context["search_query"] = self.request.GET.get("search", "").strip()
        context["org_query"] = self.org_query
        context["friend_only"] = self.friend_only
        if self.request.profile:
            context["organizations"] = self.request.profile.get_organizations()
        context["problems"] = [
            {"problem": p, "score": ps["score"]}
            for p, ps in zip(self.problems, self.lesson.get_problems_and_scores())
        ]
        context["lesson_quizzes"] = self.lesson_quizzes
        context["waiting_counts"] = (
            getattr(self, "waiting_counts", {}) if self.is_editable else {}
        )

        context["sidebar_lessons"] = _get_unlocked_lessons(
            self.course, self.request.profile, self.is_editable
        )
        return context


class CourseGradesExport(CourseStudentResults):
    def get(self, request, *args, **kwargs):
        if not self.is_editable:
            raise PermissionDenied()
        self.object = self.get_object()
        lessons, contests, totals, _, ranks = self.get_grades(paginate=False)
        headers = [
            "Hạng",
            "Tài khoản",
            "Họ và tên",
            "Tổng điểm (%)",
            "Tổng điểm",
            "Điểm tối đa",
        ]
        headers += [
            "L%d: %s (%s)" % (i, lesson.title, lesson.points)
            for i, lesson in enumerate(self.lessons, 1)
        ]
        headers += [
            "C%d: %s (%s)" % (i, cc.contest.name, cc.points)
            for i, cc in enumerate(self.contests, 1)
        ]
        rows = []
        for student, total in totals.items():
            row = [
                ranks[student.id],
                student.username,
                student.first_name or "",
                total["percentage"] / 100,
                total["achieved_points"],
                total["total_points"],
            ]
            for items, grades in ((self.lessons, lessons), (self.contests, contests)):
                for item in items:
                    value = grades[student][item.id]
                    row.append(
                        value["achieved_points"] / value["total_points"] * item.points
                        if value["total_points"]
                        else 0
                    )
            rows.append(row)
        return grades_workbook(
            headers, rows, "ranking-%s" % self.course.slug, percentage_columns=(4,)
        )


class CourseLessonGradesExport(CourseStudentResultsLesson):
    def get(self, request, *args, **kwargs):
        if not self.is_editable:
            raise PermissionDenied()
        self.object = self.get_object()
        grades, _, ranks = self.get_lesson_grades(paginate=False)
        problems = list(self.lesson.get_problems_and_scores())
        headers = [
            "Hạng",
            "Tài khoản",
            "Họ và tên",
            "Tổng điểm (%)",
            "Tổng điểm",
            "Điểm tối đa",
        ]
        headers += [
            "Q%d: %s (%s)" % (i, lq.quiz.title, lq.points)
            for i, lq in enumerate(self.lesson_quizzes, 1)
        ]
        headers += [
            "P%d: %s (%s)" % (i, p.code, ps["score"])
            for i, (p, ps) in enumerate(zip(self.problems, problems), 1)
        ]
        rows = []
        for student, grade in grades.items():
            total = grade["total"]
            row = [
                ranks[student.id],
                student.username,
                student.first_name or "",
                total["percentage"] / 100,
                total["achieved_points"],
                total["total_points"],
            ]
            for lq in self.lesson_quizzes:
                value = grade["quiz_%s" % lq.id]
                row.append(
                    "Chờ chấm"
                    if value["pending"] and not value["achieved"]
                    else value["achieved"]
                )
            for ps in problems:
                value = grade.get(ps["problem_id"])
                row.append(
                    "?"
                    if value and value["is_result_hidden"]
                    else (
                        value["case_points"] / value["case_total"] * ps["score"]
                        if value and value["case_total"]
                        else 0
                    )
                )
            rows.append(row)
        return grades_workbook(
            headers,
            rows,
            "ranking-%s-lesson-%s" % (self.course.slug, self.lesson.id),
            percentage_columns=(4,),
        )


class CourseLessonUserSubmissionsAjax(CourseAccessibleMixin, View):
    """AJAX fragment: a student's submissions for a problem in a lesson.

    Rendered into the featherlight popup opened from a problem score cell on the
    lesson grades page. Permission is course-level (CourseAccessibleMixin):
    anonymous -> login, non-member -> 403. The link to a submission's source only
    shows if the *viewer* can access it (gated in the template).
    """

    POPUP_LIMIT = 50

    def get(self, request, *args, **kwargs):
        lesson = get_object_or_404(
            CourseLesson, course=self.course, id=self.kwargs["id"]
        )
        if not lesson.is_visible and not self.is_editable:
            raise Http404()

        if (
            not self.course.show_rankings
            and not self.is_editable
            and self.kwargs["user"] != request.user.username
        ):
            raise Http404()
        student = get_object_or_404(Profile, user__username=self.kwargs["user"])
        problem = get_object_or_404(Problem, code=self.kwargs["problem"])

        # problem must belong to this lesson (get_problems_and_scores -> dicts)
        lesson_problem_ids = {
            ps["problem_id"] for ps in lesson.get_problems_and_scores()
        }
        if problem.id not in lesson_problem_ids:
            raise Http404()

        # target student must be enrolled (get_students() returns a LIST, use CourseRole)
        if not CourseRole.objects.filter(course=self.course, user=student).exists():
            raise Http404()

        qs = (
            Submission.objects.filter(user=student, problem=problem)
            .exclude(pk__in=private_scoreboard_submission_ids(request.user))
            .select_related("language", "problem", "contest_object")
            .order_by("-id")
        )
        submissions = list(qs[: self.POPUP_LIMIT + 1])
        has_more = len(submissions) > self.POPUP_LIMIT
        submissions = submissions[: self.POPUP_LIMIT]
        mark_hidden_result_submissions(submissions, request.user)
        for s in submissions:
            s.display_point = "{} / {}".format(
                floatformat(s.points, -2), floatformat(problem.points, -2)
            )

        return render(
            request,
            "course/lesson_user_submissions_ajax.html",
            {
                "course": self.course,
                "lesson": lesson,
                "problem": problem,
                "profile": student,
                "submissions": submissions,
                "has_more": has_more,
            },
        )


class CourseLessonUserQuizAttemptsAjax(CourseAccessibleMixin, View):
    """AJAX fragment: a student's quiz attempts for a lesson quiz.

    Rendered into the featherlight popup opened from a quiz score cell on the lesson
    grades page (mirrors the contest quiz-attempts popup). Permission is course-level
    (CourseAccessibleMixin): anonymous -> login, non-member -> 403. The link to a
    quiz result only shows if the viewer is the attempt owner or a quiz editor (the
    same gate as LessonQuizResult), so it never points at a page that would 403.
    """

    POPUP_LIMIT = 50

    def get(self, request, *args, **kwargs):
        lesson = get_object_or_404(
            CourseLesson, course=self.course, id=self.kwargs["id"]
        )
        if not lesson.is_visible and not self.is_editable:
            raise Http404()

        if (
            not self.course.show_rankings
            and not self.is_editable
            and self.kwargs["user"] != request.user.username
        ):
            raise Http404()
        student = get_object_or_404(Profile, user__username=self.kwargs["user"])
        lesson_quiz = get_object_or_404(
            CourseLessonQuiz, id=self.kwargs["lesson_quiz_id"], lesson=lesson
        )

        # target student must be enrolled (get_students() returns a LIST, use CourseRole)
        if not CourseRole.objects.filter(course=self.course, user=student).exists():
            raise Http404()

        attempts_qs = (
            QuizAttempt.objects.filter(
                user=student, lesson_quiz=lesson_quiz, is_submitted=True
            )
            .select_related("quiz", "contest_participation__contest")
            .order_by("-end_time")
        )
        attempts = list(attempts_qs[: self.POPUP_LIMIT])

        is_result_hidden = lesson_quiz.quiz.should_hide_result(
            request.user, lesson_quiz=lesson_quiz
        )
        best_attempt = None
        if not is_result_hidden:
            best_attempt = attempts_qs.order_by("-score").first()

        can_view_results = bool(attempts) and can_open_attempt(
            request.user, attempts[0]
        )

        return render(
            request,
            "course/lesson_user_quiz_attempts_ajax.html",
            {
                "course": self.course,
                "lesson": lesson,
                "lesson_quiz": lesson_quiz,
                "profile": student,
                "attempts": attempts,
                "best_attempt": best_attempt,
                "can_view_results": can_view_results,
                "is_result_hidden": is_result_hidden,
            },
        )


class AddCourseContestForm(forms.ModelForm):
    points = forms.IntegerField(label=_("Points"))

    class Meta:
        model = Contest
        fields = [
            "points",
            "key",
            "name",
            "start_time",
            "end_time",
            "problems",
        ]
        widgets = {
            "start_time": DateTimePickerWidget(),
            "end_time": DateTimePickerWidget(),
            "problems": HeavySelect2MultipleWidget(data_view="problem_select2"),
        }

    def save(self, course, profile, commit=True):
        contest = super().save(commit=False)
        contest.is_in_course = True

        old_save_m2m = self.save_m2m

        def save_m2m():
            for i, problem in enumerate(self.cleaned_data["problems"]):
                contest_problem = ContestProblem(
                    contest=contest, problem=problem, points=100, order=i + 1
                )
                contest_problem.save()
                contest.contest_problems.add(contest_problem)
            contest.authors.add(profile)
            old_save_m2m()

        self.save_m2m = save_m2m
        contest.save()
        self.save_m2m()

        # Auto-assign next order
        max_order = (
            CourseContest.objects.filter(course=course).aggregate(
                max_order=Max("order")
            )["max_order"]
            or 0
        )
        CourseContest.objects.create(
            course=course,
            contest=contest,
            order=max_order + 1,
            points=self.cleaned_data["points"],
        )

        return contest


class AddCourseContest(CourseEditableMixin, FormView):
    template_name = "course/add_contest.html"
    form_class = AddCourseContestForm

    def get_title(self):
        return _("Add contest")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.get_title()
        return context

    def form_valid(self, form):
        with revisions.create_revision():
            revisions.set_comment(_("Added from course") + " " + self.course.name)
            revisions.set_user(self.request.user)

            self.contest = form.save(course=self.course, profile=self.request.profile)

        return super().form_valid(form)

    def get_success_url(self):
        return reverse("contest_edit", args=[self.contest.key])


class CourseContestList(CourseEditableMixin, ListView):
    template_name = "course/contest_list.html"
    context_object_name = "course_contests"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = _("Contest list")
        context["content_title"] = mark_safe(
            _("Edit contests for <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "contests"
        context["tab"] = self.request.GET.get("tab", "contests")
        return context

    def get_queryset(self):
        return self.course.contests.select_related("contest").all().order_by("order")

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")

        if action == "set_grades_inclusion":
            cc_id = request.POST.get("cc_id", "")
            if not cc_id.isascii() or not cc_id.isdecimal() or len(cc_id) > 10:
                return HttpResponse(status=400)
            cc = get_object_or_404(self.course.contests, pk=cc_id)
            mode = request.POST.get("include")
            if mode not in ("0", "1"):
                return HttpResponse(status=400)
            cc.exclude_from_grades = mode == "0"
            cc.save(update_fields=["exclude_from_grades"])
            return redirect("course_contest_list", slug=self.course.slug)

        if action == "reorder_contests":
            import json

            try:
                order_data = json.loads(request.POST.get("order_data", "[]"))
                if not isinstance(order_data, list):
                    return JsonResponse(
                        {"success": False, "error": str(_("Invalid data format."))}
                    )

                for new_order, cc_id in enumerate(order_data, start=1):
                    CourseContest.objects.filter(id=cc_id, course=self.course).update(
                        order=new_order
                    )

                return JsonResponse({"success": True})
            except (ValueError, TypeError, json.JSONDecodeError) as e:
                return JsonResponse(
                    {
                        "success": False,
                        "error": str(_("Invalid data: %(error)s") % {"error": str(e)}),
                    }
                )

        if action == "update_points":
            cc_id = request.POST.get("cc_id")
            points_raw = request.POST.get("points")
            try:
                cc_id = int(cc_id)
                points = int(points_raw)
                if points < 0:
                    raise ValueError
            except (TypeError, ValueError):
                return JsonResponse(
                    {"success": False, "error": str(_("Invalid points value."))}
                )
            cc = get_object_or_404(CourseContest, id=cc_id, course=self.course)
            cc.points = points
            cc.save(update_fields=["points"])
            return JsonResponse({"success": True, "points": points})

        return JsonResponse({"success": False, "error": str(_("Unknown action."))})


class CourseContestEditRedirect(View):
    """
    Backward-compat redirect: course-scoped contest editing was consolidated
    into the standalone /contest/<key>/edit page. Permission is enforced by
    ContestEdit.dispatch (course teacher/assistant path).
    """

    def get(self, request, slug, contest, *args, **kwargs):
        return HttpResponseRedirect(reverse("contest_edit", args=[contest]))


def is_lesson_clonable(request, lesson):
    # Admins can clone any lesson
    if request.user.is_superuser:
        return True

    # User must be able to edit the source course
    if not Course.is_editable_by(lesson.course, request.profile):
        return False

    # User must have at least one other course they can edit
    other_editable_courses = Course.objects.filter(
        courserole__user=request.profile,
        courserole__role__in=EDITABLE_ROLES,
    )

    return other_editable_courses.exists()


class CourseSelect2View(View):
    """Target-course picker for Clone Lesson (A13).

    Courses the user teaches or assists come first, for superusers too, and
    results are paged (`page` + `more`) instead of cut at 20, so any valid
    target can be found. The id is the slug, which LessonCloneForm expects;
    clean_course() still re-checks permission on submit.
    """

    paginate_by = 20

    def get(self, request, *args, **kwargs):
        from django.core.paginator import EmptyPage, Paginator
        from django.utils.encoding import smart_str

        term = request.GET.get("term", "").strip()
        queryset = Course.get_clone_target_courses(request.profile, term)
        try:
            page = Paginator(queryset, self.paginate_by).page(
                int(request.GET.get("page") or 1)
            )
        except (EmptyPage, ValueError):
            return JsonResponse({"results": [], "more": False})

        return JsonResponse(
            {
                "results": [
                    {"id": course.slug, "text": smart_str(course.name)}
                    for course in page.object_list
                ],
                "more": page.has_next(),
            }
        )


class LessonClone(CourseEditableMixin, TitleMixin, SingleObjectFormView):
    title = _("Clone Lesson")
    template_name = "course/clone.html"
    form_class = LessonCloneForm
    model = CourseLesson

    def get_object(self, queryset=None):
        try:
            lesson = CourseLesson.objects.get(
                course=self.course, id=self.kwargs["lesson_id"]
            )
            if not is_lesson_clonable(self.request, lesson):
                raise Http404()
            return lesson
        except ObjectDoesNotExist:
            raise Http404()

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["profile"] = self.request.profile
        return kwargs

    def form_valid(self, form):
        target_course = form.cleaned_data["course"]
        new_title = form.cleaned_data["title"]

        with revisions.create_revision():
            # Store lesson problems before cloning
            lesson_problems = list(self.object.lesson_problems.all())

            # Deep copy the lesson
            cloned_lesson = deepcopy(self.object)
            cloned_lesson.pk = None  # New ID will be auto-generated
            cloned_lesson.course = target_course
            cloned_lesson.title = new_title  # Use new title from form
            cloned_lesson.is_visible = False  # Public visibility off
            cloned_lesson.order = (  # Calculate next order
                target_course.lessons.aggregate(Max("order"))["order__max"] or 0
            ) + 1
            cloned_lesson.save()

            # Copy all lesson problems
            cloned_problems = []
            for lesson_problem in lesson_problems:
                cloned_problem = deepcopy(lesson_problem)
                cloned_problem.pk = None  # New ID will be auto-generated
                cloned_problem.lesson = cloned_lesson
                cloned_problems.append(cloned_problem)

            if cloned_problems:
                CourseLessonProblem.objects.bulk_create(cloned_problems)

            # Quizzes are referenced, not duplicated. Saving the link of a
            # sectioned Quiz delivers its newest version: put back the source's.
            undated = []
            for link in self.object.lesson_quizzes.select_related(
                "quiz", "paper_delivery"
            ):
                cloned_link = CourseLessonQuiz.objects.create(
                    lesson=cloned_lesson,
                    quiz=link.quiz,
                    max_attempts=link.max_attempts,
                    points=link.points,
                    order=link.order,
                    is_visible=link.is_visible,
                    is_result_hidden=link.is_result_hidden,
                )
                source = getattr(link, "paper_delivery", None)
                if source and (copy := copy_delivery(source, "lesson", cloned_link)):
                    undated.append(copy)

            # Add revision tracking details
            revisions.set_comment(
                _("Cloned lesson '{}' to course {}").format(
                    new_title, target_course.name
                )
            )
            revisions.set_user(self.request.user)

        if undated:
            messages.info(self.request, copied_dates_notice(undated))

        # Redirect to edit the cloned lesson in target course
        return HttpResponseRedirect(
            reverse(
                "edit_course_lessons_new", args=[target_course.slug, cloned_lesson.id]
            )
        )


MEMBERS_PAGE_SIZE = 10


class CourseMemberForm(forms.Form):
    users = forms.CharField(
        max_length=65536,
        widget=forms.Textarea(attrs={"rows": 6, "class": "users-textarea"}),
        label=_("Usernames"),
        help_text=_("Enter one username per line"),
    )
    role = forms.ChoiceField(
        choices=RoleInCourse.choices, widget=Select2Widget(), label=_("Role")
    )

    def __init__(self, *args, course=None, current_user_role=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.course = course
        self.current_user_role = current_user_role

        # Restrict role choices based on current user's role
        if current_user_role == RoleInCourse.ASSISTANT:
            # Assistants can only assign assistant and student roles
            self.fields["role"].choices = [
                (RoleInCourse.ASSISTANT, _("Assistant")),
                (RoleInCourse.STUDENT, _("Student")),
            ]
        # Teachers and Admins get all choices by default

    def clean_users(self):
        usernames = re.split(r"[\s,]+", self.cleaned_data["users"].strip())
        usernames = list(dict.fromkeys(u for u in usernames if u))
        if not usernames:
            raise ValidationError(_("Please enter at least one username."))

        profiles = Profile.objects.filter(user__username__in=usernames).select_related(
            "user"
        )
        # Match case-insensitively so Python agrees with MySQL's *_ci collation
        profile_map = {p.user.username.lower(): p for p in profiles}
        non_existent = [u for u in usernames if u.lower() not in profile_map]
        if non_existent:
            raise ValidationError(
                _("These usernames don't exist: {usernames}").format(
                    usernames=", ".join(non_existent)
                )
            )
        return [profile_map[u.lower()] for u in usernames]

    def clean(self):
        cleaned_data = super().clean()
        profiles = cleaned_data.get("users")
        role = cleaned_data.get("role")

        self.skipped_usernames = []
        if profiles and self.course:
            # Users already in the course are skipped, not treated as errors
            existing_ids = set(
                CourseRole.objects.filter(
                    course=self.course, user__in=profiles
                ).values_list("user_id", flat=True)
            )
            self.skipped_usernames = [
                p.user.username for p in profiles if p.id in existing_ids
            ]
            cleaned_data["users"] = [p for p in profiles if p.id not in existing_ids]

        # Validate role assignment permissions
        if role and self.current_user_role:
            if self.current_user_role == RoleInCourse.ASSISTANT and role not in [
                RoleInCourse.ASSISTANT,
                RoleInCourse.STUDENT,
            ]:
                raise ValidationError(
                    _("Assistants can only assign assistant and student roles.")
                )

        return cleaned_data


@method_decorator(never_cache, name="dispatch")
class CourseMembers(CourseAdminMixin, FormView):
    template_name = "course/members.html"
    form_class = CourseMemberForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["course"] = self.course
        kwargs["current_user_role"] = self.get_user_role_in_course()
        return kwargs

    def get_context_data(self, **kwargs):
        context = super(CourseMembers, self).get_context_data(**kwargs)

        # Get all course members with their roles, ordered by role priority (Teacher, Assistant, Student)
        from django.db.models import Case, When, Value, IntegerField

        members = (
            CourseRole.objects.filter(course=self.course)
            .select_related("user")
            .annotate(
                role_priority=Case(
                    When(role=RoleInCourse.TEACHER, then=Value(1)),
                    When(role=RoleInCourse.ASSISTANT, then=Value(2)),
                    When(role=RoleInCourse.STUDENT, then=Value(3)),
                    default=Value(4),
                    output_field=IntegerField(),
                )
            )
            .order_by("role_priority", "user__user__username")
        )

        page_obj = DiggPaginator(
            members, MEMBERS_PAGE_SIZE, body=3, tail=1, padding=1
        ).get_page(self.request.GET.get("page"))
        context["members"] = page_obj.object_list
        context["page_obj"] = page_obj
        context.update(paginate_query_context(self.request))
        context["title"] = _("Manage members for %(course_name)s") % {
            "course_name": self.course.name
        }
        context["content_title"] = mark_safe(
            _("Manage members for <a href='%(url)s'>%(course_name)s</a>")
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "members"
        context["role_choices"] = RoleInCourse.choices
        context["current_user_role"] = self.get_user_role_in_course()
        context["can_manage_course_invite"] = context["current_user_role"] in (
            "ADMIN",
            RoleInCourse.TEACHER,
        )
        if context["can_manage_course_invite"]:
            pending = (
                self.course.join_requests.filter(state=CourseJoinRequest.State.PENDING)
                .exclude(user_id__in=self.course.courserole_set.values("user_id"))
                .select_related("user__user")
                .order_by("requested_at", "pk")
            )
            context["join_requests_page"] = DiggPaginator(
                pending, MEMBERS_PAGE_SIZE, body=3, tail=1, padding=1
            ).get_page(self.request.GET.get("request_page"))
        if context["can_manage_course_invite"] and self.course.invite_token:
            context["course_invite_url"] = self.request.build_absolute_uri(
                reverse(
                    "course_invite", args=(self.course.slug, self.course.invite_token)
                )
            )

        return context

    def form_valid(self, form):
        profiles = form.cleaned_data["users"]  # Profile objects from clean_users
        role = form.cleaned_data["role"]
        skipped = form.skipped_usernames

        if profiles:
            with revisions.create_revision():
                for profile in profiles:
                    CourseRole.objects.get_or_create(
                        course=self.course, user=profile, defaults={"role": role}
                    )
                self.course.join_requests.filter(
                    user__in=profiles, state=CourseJoinRequest.State.PENDING
                ).update(
                    state=CourseJoinRequest.State.APPROVED,
                    reviewed_by=self.request.profile,
                    reviewed_at=timezone.now(),
                )
                revisions.set_comment(
                    _("Added members {} with role {} to course {}").format(
                        ", ".join(p.user.username for p in profiles),
                        RoleInCourse(role).label,
                        self.course.name,
                    )
                )
                revisions.set_user(self.request.user)

        if profiles:
            message = _("%(count)d member(s) added successfully.") % {
                "count": len(profiles)
            }
            if skipped:
                message += " " + _("Skipped %(count)d already enrolled: %(users)s.") % {
                    "count": len(skipped),
                    "users": ", ".join(skipped),
                }
            messages.success(self.request, message)
        else:
            messages.info(
                self.request,
                _("No members added — all listed users are already enrolled."),
            )
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("course_members", args=[self.course.slug])


class CourseRemoveMember(CourseAdminMixin, View):
    def post(self, request, *args, **kwargs):
        member_id = request.POST.get("member_id")

        try:
            course_role = CourseRole.objects.get(id=member_id, course=self.course)
            target_role = course_role.role

            # Check permissions for member removal
            if not self.user_can_manage_user(target_role):
                messages.error(
                    request, _("You do not have permission to remove this user.")
                )
                return HttpResponseRedirect(
                    reverse("course_members", args=[self.course.slug])
                )

            with revisions.create_revision():
                # Add revision tracking details before deletion
                revisions.set_comment(
                    _("Removed member '{}' with role {} from course {}").format(
                        course_role.user.user.username,
                        course_role.get_role_display(),
                        self.course.name,
                    )
                )
                revisions.set_user(request.user)

                course_role.delete()

            messages.success(request, _("Member removed successfully."))
        except CourseRole.DoesNotExist:
            messages.error(request, _("Member not found."))

        return HttpResponseRedirect(reverse("course_members", args=[self.course.slug]))


class CourseUpdateMemberRole(CourseAdminMixin, View):
    def post(self, request, *args, **kwargs):
        member_id = request.POST.get("member_id")
        new_role = request.POST.get("role")

        if new_role not in [choice[0] for choice in RoleInCourse.choices]:
            messages.error(request, _("Invalid role selected."))
            return HttpResponseRedirect(
                reverse("course_members", args=[self.course.slug])
            )

        try:
            course_role = CourseRole.objects.get(id=member_id, course=self.course)
            old_role = course_role.role

            # Check permissions for role changes
            # First check if user can manage the target user
            if not self.user_can_manage_user(old_role):
                messages.error(
                    request, _("You do not have permission to manage this user.")
                )
                return HttpResponseRedirect(
                    reverse("course_members", args=[self.course.slug])
                )

            # Then check if user can assign the new role
            if not self.user_can_assign_role(new_role):
                messages.error(
                    request, _("You do not have permission to assign this role.")
                )
                return HttpResponseRedirect(
                    reverse("course_members", args=[self.course.slug])
                )

            with revisions.create_revision():
                old_role_display = course_role.get_role_display()
                course_role.role = new_role
                # The row also holds the member's own My Courses arrangement.
                course_role.save(update_fields=["role"])

                # Add revision tracking details
                revisions.set_comment(
                    _("Updated member '{}'s role from {} to {} in course {}").format(
                        course_role.user.user.username,
                        old_role_display,
                        CourseRole(role=new_role).get_role_display(),
                        self.course.name,
                    )
                )
                revisions.set_user(request.user)

            new_role_display = CourseRole(role=new_role).get_role_display()
            messages.success(
                request,
                _("Updated %(user)s's role from %(old_role)s to %(new_role)s.")
                % {
                    "user": course_role.user.user.username,
                    "old_role": old_role_display,
                    "new_role": new_role_display,
                },
            )
        except CourseRole.DoesNotExist:
            messages.error(request, _("Member not found."))

        return HttpResponseRedirect(reverse("course_members", args=[self.course.slug]))


class CourseEditForm(DirectUploadFormMixin, ParticipationSettingsForm):
    organizations = forms.ModelMultipleChoiceField(
        queryset=Organization.objects.none(),
        required=False,
        widget=HeavySelect2MultipleWidget(
            data_view="organization_select2", attrs={"style": "width: 100%"}
        ),
        label=_("Organizations"),
        help_text="Nếu chọn Nhóm, người mới cần thuộc ít nhất một Nhóm đã chọn để tự đăng ký hoặc dùng link mời.",
    )

    # Read-only field for displaying current organizations to non-superusers
    organizations_display = forms.CharField(
        required=False,
        widget=HTMLDisplayWidget(),
        label=_("Organizations"),
        help_text=_("Current organizations for this course."),
    )

    # Read-only display fields for TAs
    slug_display = forms.CharField(
        required=False,
        widget=HTMLDisplayWidget(),
        label=_("Course Slug"),
        help_text=_("Course name shown in URL (read-only for assistants)."),
    )

    is_public_display = forms.CharField(
        required=False,
        widget=HTMLDisplayWidget(),
        label="Mức hiển thị",
    )

    is_open_display = forms.CharField(
        required=False,
        widget=HTMLDisplayWidget(),
        label="Cách tham gia",
    )

    class Meta:
        model = Course
        fields = [
            "name",
            "about",
            "visibility_mode",
            "participation_mode",
            "show_rankings",
            "is_featured",
            "slug",
            "course_image",
            "organizations",
            "organizations_display",
            "slug_display",
            "is_public_display",
            "is_open_display",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"style": "width: 100%"}),
            "about": HeavyPreviewPageDownWidget(preview=reverse_lazy("blog_preview")),
            "slug": forms.TextInput(attrs={"style": "width: 100%"}),
            "course_image": DirectUploadImageWidget(
                upload_to="course_images",
                prefix="course",
            ),
        }
        labels = {
            "name": _("Course Name"),
            "about": _("Course Description"),
            "slug": _("Course Slug"),
            "course_image": _("Course Image"),
        }
        help_texts = {
            "name": _("Required. Maximum 128 characters."),
            "about": _("Optional. Detailed description of the course."),
            "slug": _(
                "Required. Course name shown in URL. Only alphanumeric characters and hyphens."
            ),
            "course_image": _(
                "Optional. Upload an image for the course (maximum 5MB)."
            ),
            "show_rankings": (
                "Khi tắt, học viên chỉ xem điểm của mình trong sổ điểm của khóa "
                "và từng bài học."
            ),
        }

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop("request", None)
        self.user_role = kwargs.pop("user_role", None)
        super().__init__(*args, **kwargs)

        # Check if user is superuser to determine field visibility
        is_superuser = self.request and self.request.user.is_superuser
        is_assistant = self.user_role == RoleInCourse.ASSISTANT
        if not is_superuser:
            del self.fields["is_featured"]

        # Handle organizations field (superuser only)
        if is_superuser:
            # Superusers can edit organizations - hide the display field
            del self.fields["organizations_display"]

            # Set organizations queryset for superusers (all organizations)
            self.fields["organizations"].queryset = Organization.objects.all()
        else:
            # Non-superusers cannot edit organizations - hide the editable field
            del self.fields["organizations"]

            # Set up the read-only display field with clickable links
            if self.instance and self.instance.pk:
                from django.utils.html import format_html
                from django.urls import reverse

                organizations = self.instance.organizations.all()
                if organizations:
                    org_links = []
                    for org in organizations:
                        org_url = reverse("organization_home", args=[org.pk, org.slug])
                        org_links.append(
                            format_html(
                                '<a href="{}" target="_blank">{}</a>', org_url, org.name
                            )
                        )
                    self.fields["organizations_display"].initial = format_html(
                        ", ".join(org_links)
                    )
                else:
                    self.fields["organizations_display"].initial = _("No organizations")
            else:
                self.fields["organizations_display"].initial = _("No organizations")

        # Handle role-based field restrictions for Teachers vs Assistants
        if is_assistant and not is_superuser:
            # TAs cannot edit these administrative fields - replace with read-only versions

            # Remove editable fields
            del self.fields["slug"]
            del self.fields["visibility_mode"]
            del self.fields["participation_mode"]
            self.fields["show_rankings"].disabled = True

            # Set up read-only display fields
            if self.instance and self.instance.pk:
                self.fields["slug_display"].initial = self.instance.slug
                self.fields["is_public_display"].initial = (
                    "Công khai" if self.instance.is_public else "Riêng tư"
                )
                self.fields["is_open_display"].initial = (
                    "Tham gia ngay" if self.instance.is_open else "Cần quản lý duyệt"
                )
            else:
                self.fields["slug_display"].initial = _("Not set")
                self.fields["is_public_display"].initial = _("No")
                self.fields["is_open_display"].initial = _("No")
        else:
            # Teachers and superusers can edit all fields - remove display fields
            del self.fields["slug_display"]
            del self.fields["is_public_display"]
            del self.fields["is_open_display"]

        # Make required fields as specified by user
        self.fields["name"].required = True
        self.fields["about"].required = False  # Description is optional
        if "slug" in self.fields:
            self.fields["slug"].required = True
        self.fields["course_image"].required = False  # Image is optional

    def clean(self):
        cleaned_data = super().clean()

        # Validate that non-superusers cannot modify organizations
        if self.request and not self.request.user.is_superuser:
            # For non-superusers, organizations should not be in cleaned_data
            # since the field is removed in __init__
            if "organizations" in cleaned_data:
                raise forms.ValidationError(
                    _("You do not have permission to modify course organizations.")
                )

        return cleaned_data

    def save(self, commit=True):
        course = super().save(commit=commit)
        if commit:
            # Only allow superusers to modify organizations
            if self.request and self.request.user.is_superuser:
                # Handle organizations assignment for superusers
                organizations = self.cleaned_data.get("organizations", [])
                if organizations:
                    course.organizations.set(organizations)
                else:
                    course.organizations.clear()
            # For non-superusers, organizations remain unchanged
            course.save()
        return course

    def clean_slug(self):
        slug = self.cleaned_data.get("slug")
        if slug:
            # Check for slug uniqueness, excluding current instance if editing
            queryset = Course.objects.filter(slug=slug)
            if self.instance and self.instance.pk:
                queryset = queryset.exclude(pk=self.instance.pk)

            if queryset.exists():
                raise forms.ValidationError(
                    _("A course with this slug already exists.")
                )

        return slug

    def clean_name(self):
        name = self.cleaned_data.get("name")
        if name and len(name) > 128:
            raise forms.ValidationError(_("Course name cannot exceed 128 characters."))
        return name

    def clean_course_image(self):
        course_image = self.cleaned_data.get("course_image")
        if course_image and isinstance(course_image, UploadedFile):
            if course_image.size > 5 * 1024 * 1024:  # 5MB limit
                raise forms.ValidationError(
                    _("File size exceeds the maximum allowed limit of 5MB.")
                )
        return course_image


class CourseEdit(CourseEditableMixin, SingleObjectFormView):
    title = _("Edit Course")
    template_name = "course/edit.html"
    form_class = CourseEditForm
    model = Course

    def get_object(self, queryset=None):
        return self.course

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.course
        kwargs["request"] = self.request
        kwargs["user_role"] = self.get_user_role_in_course()
        kwargs["profile"] = self.request.profile
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = _("Edit %(course_name)s") % {"course_name": self.course.name}
        context["content_title"] = mark_safe(
            _('Edit <a href="%(url)s">%(course_name)s</a>')
            % {
                "course_name": escape(self.course.name),
                "url": self.course.get_absolute_url(),
            }
        )
        context["page_type"] = "edit"
        return context

    def form_valid(self, form):
        with revisions.create_revision():
            self.object = form.save()

            # Add revision tracking details
            revisions.set_comment(
                _("Updated course details for {}").format(self.course.name)
            )
            revisions.set_user(self.request.user)

            messages.success(self.request, _("Course updated successfully."))
            return super().form_valid(form)

    def get_success_url(self):
        return reverse("course_edit", args=[self.object.slug])


class CourseManageInvite(CourseAdminMixin, View):
    def post(self, request, slug):
        if self.get_user_role_in_course() not in ("ADMIN", RoleInCourse.TEACHER):
            raise PermissionDenied()
        action = request.POST.get("action")
        if action not in ("generate", "revoke"):
            return HttpResponse(status=400)
        if action == "generate" and self.course.access_paused:
            messages.error(request, _("The invite link is paused."))
            return redirect("course_members", slug=slug)
        Course.objects.filter(pk=self.course.pk).update(
            invite_token=token_urlsafe(32) if action == "generate" else ""
        )
        return redirect("course_members", slug=slug)


@method_decorator(never_cache, name="dispatch")
class CourseInvite(LoginRequiredMixin, View):
    def invitation(self, slug, token, *, lock=False):
        courses = Course.objects.select_for_update() if lock else Course.objects.all()
        course = get_object_or_404(courses, slug=slug)
        if (
            course.access_paused
            or not course.invite_token
            or not compare_digest(token, course.invite_token)
        ):
            raise Http404()
        return course

    def get(self, request, slug, token):
        course = self.invitation(slug, token)
        if Course.is_accessible_by(course, request.profile):
            return redirect(course)
        if not course.is_in_registration_audience(request.profile):
            raise PermissionDenied("Hãy tham gia Nhóm liên kết với khoá học trước.")
        response = render(request, "course/invite.html", {"invite_course": course})
        response["Cache-Control"] = "private, no-store"
        response["Referrer-Policy"] = "no-referrer"
        return response

    @transaction.atomic
    def post(self, request, slug, token):
        course = self.invitation(slug, token, lock=True)
        if not Course.is_accessible_by(course, request.profile):
            if not request.profile or not course.is_in_registration_audience(
                request.profile
            ):
                raise PermissionDenied()
            CourseRole.objects.get_or_create(
                course=course,
                user=request.profile,
                defaults={"role": RoleInCourse.STUDENT},
            )
            course.join_requests.filter(
                user=request.profile, state=CourseJoinRequest.State.PENDING
            ).update(state=CourseJoinRequest.State.APPROVED, reviewed_at=timezone.now())
            messages.success(request, "Đã tham gia khoá học.")
        return redirect(course)


class CourseJoin(LoginRequiredMixin, View):
    """View to handle joining a course"""

    @transaction.atomic
    def post(self, request, slug):
        course = get_object_or_404(Course.objects.select_for_update(), slug=slug)
        profile = request.profile

        if not course.can_apply(profile):
            messages.error(request, _("You cannot join this course."))
            return redirect("course_list")

        if not course.is_open:
            application, created = CourseJoinRequest.objects.get_or_create(
                course=course, user=profile
            )
            if not created and application.state != CourseJoinRequest.State.PENDING:
                application.state = CourseJoinRequest.State.PENDING
                application.requested_at = timezone.now()
                application.reviewed_at = None
                application.reviewed_by = None
                application.save(
                    update_fields=[
                        "state",
                        "requested_at",
                        "reviewed_by",
                        "reviewed_at",
                    ]
                )
            messages.success(request, "Yêu cầu tham gia đang chờ duyệt.")
            return redirect(course)

        # Join the course as a student
        with revisions.create_revision():
            CourseRole.objects.get_or_create(
                course=course, user=profile, defaults={"role": RoleInCourse.STUDENT}
            )
            course.join_requests.filter(
                user=profile, state=CourseJoinRequest.State.PENDING
            ).update(state=CourseJoinRequest.State.APPROVED, reviewed_at=timezone.now())

            revisions.set_comment(
                _("User '{}' joined course '{}'").format(
                    profile.user.username, course.name
                )
            )
            revisions.set_user(request.user)

        messages.success(
            request, _("Successfully joined course: {}").format(course.name)
        )
        return redirect("course_detail", slug=course.slug)

    def get(self, request, slug):
        # Redirect GET requests to course list
        return redirect("course_list")


class CourseReviewJoinRequest(CourseAdminMixin, View):
    @transaction.atomic
    def post(self, request, slug, request_id):
        if self.get_user_role_in_course() not in ("ADMIN", RoleInCourse.TEACHER):
            raise PermissionDenied()
        states = {
            "approve": CourseJoinRequest.State.APPROVED,
            "reject": CourseJoinRequest.State.REJECTED,
        }
        state = states.get(request.POST.get("decision"))
        if state is None:
            return HttpResponse(status=400)
        course = Course.objects.select_for_update().get(pk=self.course.pk)
        if course.access_paused:
            messages.error(request, _("Reopen the course before reviewing requests."))
            return redirect("course_members", slug=slug)
        application = get_object_or_404(course.join_requests, pk=request_id)
        if application.state == CourseJoinRequest.State.PENDING:
            if state == CourseJoinRequest.State.APPROVED:
                if not course.is_in_registration_audience(application.user):
                    messages.error(
                        request, _("The sender is not in an eligible group.")
                    )
                    return redirect("course_members", slug=slug)
                CourseRole.objects.get_or_create(
                    course=course,
                    user=application.user,
                    defaults={"role": RoleInCourse.STUDENT},
                )
            application.state = state
            application.reviewed_by = request.profile
            application.reviewed_at = timezone.now()
            application.save(update_fields=["state", "reviewed_by", "reviewed_at"])
            messages.success(
                request,
                (
                    _("Join request approved.")
                    if state == CourseJoinRequest.State.APPROVED
                    else _("Join request rejected.")
                ),
            )
        return redirect("course_members", slug=slug)


class CourseLeave(LoginRequiredMixin, View):
    """View to handle leaving a course"""

    def post(self, request, slug):
        course = get_object_or_404(Course, slug=slug)
        profile = request.profile

        # Check if user is enrolled in this course
        try:
            course_role = CourseRole.objects.get(course=course, user=profile)
        except CourseRole.DoesNotExist:
            messages.error(request, _("You are not enrolled in this course."))
            return redirect("course_detail", slug=course.slug)

        # Prevent teachers and assistants from leaving (they need to be removed by admin)
        if course_role.role in [RoleInCourse.TEACHER, RoleInCourse.ASSISTANT]:
            messages.error(
                request,
                _(
                    "Teachers and assistants cannot leave the course. Please contact an administrator."
                ),
            )
            return redirect("course_detail", slug=course.slug)

        # Only students can leave
        if course_role.role == RoleInCourse.STUDENT:
            with revisions.create_revision():
                revisions.set_comment(
                    _("User '{}' left course '{}'").format(
                        profile.user.username, course.name
                    )
                )
                revisions.set_user(request.user)

                course_role.delete()

            messages.success(
                request, _("Successfully left course: {}").format(course.name)
            )
            return redirect("course_list")

        messages.error(request, _("Unable to leave course."))
        return redirect("course_detail", slug=course.slug)

    def get(self, request, slug):
        # Redirect GET requests to course detail
        return redirect("course_detail", slug=slug)


class CourseRefreshProgress(CourseEditableMixin, View):
    """
    View for Teachers/TAs to trigger progress recalculation for all students.
    Marks all enrolled students' needs_progress_recalculation flag to True.
    """

    def post(self, request, slug):
        from judge.utils.course_prerequisites import mark_course_for_recalculation

        mark_course_for_recalculation(self.course)
        messages.success(
            request,
            _("Progress recalculation scheduled for all students in this course."),
        )
        return redirect("edit_course_lessons", slug=self.course.slug)

    def get(self, request, slug):
        # Redirect GET requests to lessons edit page
        return redirect("edit_course_lessons", slug=slug)
