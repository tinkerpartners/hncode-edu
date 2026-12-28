"""
Course Lesson Prerequisites Utility Module

This module provides functions for managing the prerequisites system for course lessons.
It includes the unlock algorithm that uses BFS to propagate unlock states based on
user grades and prerequisite requirements.
"""

from collections import defaultdict, deque

from django.db import transaction
from django.utils.translation import gettext as _


class LessonOrderError(ValueError):
    """The requested lesson order cannot be saved; the message is for the user."""


class PrerequisiteError(ValueError):
    """The prerequisites cannot be saved; the message is for the user."""


def get_lesson_prerequisites_graph(course, valid_orders=None):
    """
    Build the prerequisites graph for a course.

    Args:
        course: Course object
        valid_orders: Optional set of valid lesson orders. If provided,
                      prerequisites referencing non-existent lessons are ignored.

    Returns:
        tuple: (adj_list, in_degree) where:
            - adj_list: {source_order: [(target_order, required_percentage), ...]}
            - in_degree: {target_order: number_of_prerequisites}
    """
    from judge.models import CourseLessonPrerequisite

    prerequisites = CourseLessonPrerequisite.objects.filter(course=course)

    adj_list = defaultdict(list)
    in_degree = defaultdict(int)

    for prereq in prerequisites:
        # Skip prerequisites where source or target lesson doesn't exist
        if valid_orders is not None:
            if prereq.source_order not in valid_orders:
                continue
            if prereq.target_order not in valid_orders:
                continue

        adj_list[prereq.source_order].append(
            (prereq.target_order, prereq.required_percentage)
        )
        in_degree[prereq.target_order] += 1

    return adj_list, in_degree


def get_lessons_by_order(course):
    """
    Get a mapping of lesson order to lesson object.

    Returns:
        dict: {order: lesson}
    """
    lessons = course.lessons.all()
    return {lesson.order: lesson for lesson in lessons}


@transaction.atomic
def reorder_lessons(course, lesson_ids):
    """
    Renumber a course's lessons 1..n in the order of `lesson_ids`.

    Prerequisites are stored by lesson order, so they are rewritten here to stay
    with the lessons they were set on. An order that puts a lesson before one it
    requires is refused, and nothing is saved.

    Args:
        course: Course object
        lesson_ids: every lesson ID of the course, in the new order

    Raises:
        LessonOrderError: the list is not exactly the course's lessons, or the
            order contradicts a prerequisite
    """
    from judge.models import Course, CourseLesson, CourseLessonPrerequisite

    # Two reorders renumbering the same lessons must not interleave.
    Course.objects.select_for_update().get(pk=course.pk)
    lessons = list(course.lessons.all())
    if sorted(lesson_ids) != sorted(lesson.id for lesson in lessons):
        raise LessonOrderError(
            _("The lesson list has changed. Reload the page and try again.")
        )

    # Old data can hold two lessons with one order. The unlock algorithm then
    # applies a prerequisite to both as targets and reads the last one's grade
    # as the source; keep that meaning.
    lessons_by_order = defaultdict(list)
    for lesson in lessons:
        lessons_by_order[lesson.order].append(lesson)
    new_order = {lesson_id: i for i, lesson_id in enumerate(lesson_ids, start=1)}

    prerequisites = CourseLessonPrerequisite.objects.filter(course=course)
    moved = []
    has_prerequisites = False
    for prereq in prerequisites:
        has_prerequisites = True
        if (
            prereq.source_order not in lessons_by_order
            or prereq.target_order not in lessons_by_order
        ):
            # Refers to a deleted lesson and has no effect today. Renumbering
            # could give its order to an unrelated lesson, so drop it.
            continue
        source = lessons_by_order[prereq.source_order][-1]
        for target in lessons_by_order[prereq.target_order]:
            if new_order[source.id] >= new_order[target.id]:
                raise LessonOrderError(
                    _(
                        'Not saved: "%(target)s" requires "%(source)s", so it must '
                        "come after it. Change that prerequisite first."
                    )
                    % {"target": target.title, "source": source.title}
                )
            moved.append(
                CourseLessonPrerequisite(
                    course=course,
                    source_order=new_order[source.id],
                    target_order=new_order[target.id],
                    required_percentage=prereq.required_percentage,
                )
            )

    for lesson in lessons:
        if lesson.order != new_order[lesson.id]:
            CourseLesson.objects.filter(pk=lesson.pk).update(order=new_order[lesson.id])

    if has_prerequisites:
        # Replaced as a set: updating row by row can hit the unique constraint
        # on (course, source, target) halfway through a swap.
        prerequisites.delete()
        CourseLessonPrerequisite.objects.bulk_create(moved)
        mark_course_for_recalculation(course)


def _read_prerequisites(data, orders, unknown_lesson):
    """
    Validate posted `[source, target, percentage]` rows.

    Args:
        data: the decoded JSON
        orders: {posted lesson reference: lesson order}
        unknown_lesson: message for a reference missing from `orders`; may use
            %(num)s (row number) and %(lesson)s (the reference)

    Returns:
        list of (source_order, target_order, required_percentage)
    """
    if not isinstance(data, list):
        raise PrerequisiteError(_("Invalid JSON format."))

    rows = []
    first_seen = {}
    for num, item in enumerate(data, start=1):
        if not isinstance(item, list) or len(item) != 3:
            raise PrerequisiteError(_("Invalid format in item %(num)s") % {"num": num})
        try:
            references = int(item[0]), int(item[1])
        except (TypeError, ValueError, OverflowError):
            raise PrerequisiteError(_("Invalid format in item %(num)s") % {"num": num})
        for lesson in references:
            if lesson not in orders:
                raise PrerequisiteError(unknown_lesson % {"num": num, "lesson": lesson})

        source, target = (orders[lesson] for lesson in references)
        if source >= target:
            raise PrerequisiteError(
                _("Source must be less than target in item %(num)s") % {"num": num}
            )

        try:
            percentage = float(item[2])
        except (TypeError, ValueError, OverflowError):
            percentage = None
        # Written so that NaN, which JSON can carry, is refused as well.
        if percentage is None or not 0 <= percentage <= 100:
            raise PrerequisiteError(
                _("Percentage must be 0-100 in item %(num)s") % {"num": num}
            )

        if (source, target) in first_seen:
            raise PrerequisiteError(
                _(
                    "Duplicate pair [%(source)s, %(target)s] found in items %(first)s and %(second)s"
                )
                % {
                    "source": source,
                    "target": target,
                    "first": first_seen[source, target],
                    "second": num,
                }
            )
        first_seen[source, target] = num
        rows.append((source, target, percentage))
    return rows


def _create_prerequisites(course, rows):
    from judge.models import CourseLessonPrerequisite

    CourseLessonPrerequisite.objects.bulk_create(
        CourseLessonPrerequisite(
            course=course,
            source_order=source,
            target_order=target,
            required_percentage=percentage,
        )
        for source, target, percentage in rows
    )
    # bulk_create() skips the model's save().
    mark_course_for_recalculation(course)


@transaction.atomic
def add_prerequisites(course, data):
    """
    Add prerequisites given as `[source lesson ID, target lesson ID, percentage]`.

    IDs, because the page may have been opened before the lessons were
    rearranged. Existing prerequisites are left alone. Saves all rows or none.

    Raises:
        PrerequisiteError: with a message for the user
    """
    from judge.models import Course, CourseLessonPrerequisite

    # Same lock as reorder_lessons(): the orders read here stay true until commit.
    Course.objects.select_for_update().get(pk=course.pk)
    lessons = {lesson.id: lesson for lesson in course.lessons.only("title", "order")}
    rows = _read_prerequisites(
        data,
        {pk: lesson.order for pk, lesson in lessons.items()},
        _("The lesson list has changed. Reload the page and try again."),
    )
    existing = set(
        CourseLessonPrerequisite.objects.filter(course=course).values_list(
            "source_order", "target_order"
        )
    )
    for num, (source, target, _percentage) in enumerate(rows, start=1):
        if (source, target) in existing:
            source_id, target_id = (int(pk) for pk in data[num - 1][:2])
            raise PrerequisiteError(
                _(
                    'Not saved: "%(target)s" already requires "%(source)s" (item '
                    "%(num)s). Remove that row and save again. To change the "
                    "percentage, reload the page and edit it in the table."
                )
                % {
                    "num": num,
                    "source": lessons[source_id].title,
                    "target": lessons[target_id].title,
                }
            )
    _create_prerequisites(course, rows)
    return len(rows)


@transaction.atomic
def replace_prerequisites(course, data, seen_orders, seen_prerequisites):
    """
    Replace all prerequisites with `[source order, target order, percentage]` rows.

    The bulk editor works with lesson orders and rewrites everything, so it is
    only right for the state its page was showing. Anything else is refused.

    Args:
        data: the new rows
        seen_orders: {lesson ID: order} on the page
        seen_prerequisites: the rows on the page, sorted by source and target

    Raises:
        PrerequisiteError: with a message for the user
    """
    from judge.models import Course, CourseLessonPrerequisite

    Course.objects.select_for_update().get(pk=course.pk)
    orders = dict(course.lessons.values_list("id", "order"))
    if seen_orders != {str(pk): order for pk, order in orders.items()}:
        raise PrerequisiteError(
            _("The lesson list has changed. Reload the page and try again.")
        )
    current = CourseLessonPrerequisite.objects.filter(course=course)
    current_rows = [
        list(row)
        for row in current.order_by("source_order", "target_order").values_list(
            "source_order", "target_order", "required_percentage"
        )
    ]
    if seen_prerequisites != current_rows:
        raise PrerequisiteError(
            _("The prerequisites have changed. Reload the page and try again.")
        )

    rows = _read_prerequisites(
        data,
        {order: order for order in orders.values()},
        _("Item %(num)s: this course has no lesson with order %(lesson)s."),
    )
    current.delete()
    _create_prerequisites(course, rows)
    return len(rows)


def calculate_user_lesson_grades(user_profile, lessons):
    """
    Calculate the grade percentage for a user across all lessons.

    Args:
        user_profile: Profile object
        lessons: QuerySet or list of CourseLesson objects

    Returns:
        dict: {lesson_order: percentage}
    """
    from judge.views.course import (
        bulk_max_case_points_per_problem,
        bulk_calculate_lessons_progress,
    )

    if not lessons:
        return {}

    # Collect all problems from all lessons
    all_problems = []
    for lesson in lessons:
        all_problems.extend(lesson.get_problems())

    # Get problem points for this user
    bulk_problem_points = bulk_max_case_points_per_problem([user_profile], all_problems)

    # Calculate lesson progress
    lesson_progress = bulk_calculate_lessons_progress(
        [user_profile], lessons, bulk_problem_points
    )

    # Extract grades by lesson order
    user_grades = lesson_progress.get(user_profile, {})
    grades_by_order = {}

    for lesson in lessons:
        lesson_data = user_grades.get(lesson.id, {})
        grades_by_order[lesson.order] = lesson_data.get("percentage", 0)

    return grades_by_order


def update_lesson_unlock_states(user_profile, course):
    """
    BFS algorithm to propagate unlock states for a user in a course.

    Algorithm:
    1. Fetch lessons and prerequisites, build adjacency list
    2. Get current grades from existing progress records (fall back to calculated)
    3. Initialize: lessons with no prerequisites are unlocked
    4. BFS: For each unlocked lesson u, check if grade[u] >= w for edge (u,v,w)
    5. Decrement unmet_count[v], if 0 then unlock v
    6. Update CourseLessonProgress records in DB

    Args:
        user_profile: Profile object
        course: Course object

    Returns:
        list: List of newly unlocked lesson IDs
    """
    from judge.models import CourseLessonProgress

    lessons = list(course.lessons.all())
    if not lessons:
        return []

    lessons_by_order = {lesson.order: lesson for lesson in lessons}
    lesson_orders = set(lessons_by_order.keys())

    # Get prerequisites graph (only include prerequisites for existing lessons)
    adj_list, in_degree = get_lesson_prerequisites_graph(
        course, valid_orders=lesson_orders
    )

    # Always calculate fresh grades for all lessons to ensure accuracy
    grades = calculate_user_lesson_grades(user_profile, lessons)

    # Track which lessons are unlocked
    unlocked_orders = set()
    unmet_count = dict(in_degree)

    # Initialize: lessons with no prerequisites are unlocked
    queue = deque()
    for order in lesson_orders:
        if in_degree.get(order, 0) == 0:
            unlocked_orders.add(order)
            queue.append(order)

    # BFS to propagate unlocks
    while queue:
        current_order = queue.popleft()
        current_grade = grades.get(current_order, 0)

        for target_order, required_percentage in adj_list.get(current_order, []):
            if target_order in unlocked_orders:
                continue

            # Check if this prerequisite is satisfied
            # Use small epsilon for float comparison
            if current_grade >= required_percentage - 0.01:
                unmet_count[target_order] = unmet_count.get(target_order, 0) - 1

                if unmet_count[target_order] <= 0:
                    unlocked_orders.add(target_order)
                    queue.append(target_order)

    # Update database - track newly unlocked lessons
    newly_unlocked = []

    for lesson in lessons:
        is_unlocked = lesson.order in unlocked_orders
        grade = grades.get(lesson.order, 0)

        progress, created = CourseLessonProgress.objects.get_or_create(
            user=user_profile,
            lesson=lesson,
            defaults={"is_unlocked": is_unlocked, "percentage": grade},
        )

        if not created:
            was_locked = not progress.is_unlocked
            # Update without triggering save() recursion
            CourseLessonProgress.objects.filter(pk=progress.pk).update(
                is_unlocked=is_unlocked, percentage=grade
            )
            if was_locked and is_unlocked:
                newly_unlocked.append(lesson.id)
        elif is_unlocked:
            newly_unlocked.append(lesson.id)

    return newly_unlocked


def propagate_unlock_from_lesson(user_profile, lesson):
    """
    Trigger prerequisite recalculation when a lesson's grade changes.
    This is called from CourseLessonProgress.save() when percentage changes.

    Args:
        user_profile: Profile object
        lesson: CourseLesson object whose grade changed
    """
    course = lesson.course
    update_lesson_unlock_states(user_profile, course)


def initialize_user_course_progress(user_profile, course):
    """
    Initialize CourseLessonProgress records for a user when they join a course.
    This runs the initial unlock calculation.

    Args:
        user_profile: Profile object
        course: Course object

    Returns:
        list: List of unlocked lesson IDs
    """
    return update_lesson_unlock_states(user_profile, course)


def get_lesson_lock_status(user_profile, course):
    """
    Get the lock status for all lessons in a course for a user.

    Args:
        user_profile: Profile object
        course: Course object

    Returns:
        dict: {lesson_id: is_locked} - True if locked, False if unlocked
    """
    from judge.models import CourseLessonProgress, CourseLessonPrerequisite

    lessons = list(course.lessons.all())
    valid_orders = {lesson.order for lesson in lessons}

    # Check if there are any valid prerequisites (both source and target exist)
    has_valid_prerequisites = CourseLessonPrerequisite.objects.filter(
        course=course,
        source_order__in=valid_orders,
        target_order__in=valid_orders,
    ).exists()

    if not has_valid_prerequisites:
        # No valid prerequisites means all lessons are unlocked
        return {lesson.id: False for lesson in lessons}

    # Get existing progress records
    progress_records = CourseLessonProgress.objects.filter(
        user=user_profile, lesson__in=lessons
    ).values("lesson_id", "is_unlocked")

    progress_dict = {p["lesson_id"]: p["is_unlocked"] for p in progress_records}

    # Check if we need to initialize progress
    if len(progress_dict) < len(list(lessons)):
        # Initialize missing progress records
        update_lesson_unlock_states(user_profile, course)
        # Refresh progress dict
        progress_records = CourseLessonProgress.objects.filter(
            user=user_profile, lesson__in=lessons
        ).values("lesson_id", "is_unlocked")
        progress_dict = {p["lesson_id"]: p["is_unlocked"] for p in progress_records}

    # Return lock status (inverted: is_locked = not is_unlocked)
    lock_status = {}
    for lesson in lessons:
        # Default to unlocked if no progress record (no prerequisites)
        is_unlocked = progress_dict.get(lesson.id, True)
        lock_status[lesson.id] = not is_unlocked

    return lock_status


def get_lesson_prerequisites_info(course):
    """
    Get prerequisite information for all lessons in a course.
    This is used to display what prerequisites are needed for each lesson.

    Only includes prerequisites where both source and target lessons exist.
    Orphan prerequisites (referencing non-existent lessons) are ignored.

    Args:
        course: Course object

    Returns:
        dict: {target_order: [(source_order, source_lesson_title, required_percentage), ...]}
    """
    from judge.models import CourseLessonPrerequisite

    prerequisites = CourseLessonPrerequisite.objects.filter(course=course)
    lessons_by_order = get_lessons_by_order(course)
    valid_orders = set(lessons_by_order.keys())

    prereq_info = defaultdict(list)
    for prereq in prerequisites:
        # Skip prerequisites where source or target lesson doesn't exist
        if prereq.source_order not in valid_orders:
            continue
        if prereq.target_order not in valid_orders:
            continue

        source_lesson = lessons_by_order.get(prereq.source_order)
        prereq_info[prereq.target_order].append(
            (prereq.source_order, source_lesson.title, prereq.required_percentage)
        )

    return prereq_info


def update_lesson_grade(user_profile, lesson):
    """
    Recalculate and update the grade percentage for a user's lesson.
    Called after submission/quiz attempt.

    Instead of immediately propagating unlock states (expensive), we mark
    the user's CourseRole.needs_progress_recalculation=True. The unlock
    algorithm will run lazily when the user visits the course page.

    Args:
        user_profile: Profile object
        lesson: CourseLesson object
    """
    from judge.models import CourseLessonProgress, CourseRole

    course = lesson.course

    # Calculate current grade for just this lesson
    grades = calculate_user_lesson_grades(user_profile, [lesson])
    percentage = grades.get(lesson.order, 0)

    # Update or create progress record
    progress, created = CourseLessonProgress.objects.get_or_create(
        user=user_profile,
        lesson=lesson,
        defaults={"percentage": percentage, "is_unlocked": False},
    )

    grade_changed = False
    if created:
        grade_changed = True
    elif abs(progress.percentage - percentage) > 0.01:
        progress.percentage = percentage
        progress.save(update_fields=["percentage"])
        grade_changed = True

    # Mark user's course role for recalculation if grade changed
    if grade_changed:
        CourseRole.objects.filter(course=course, user=user_profile).update(
            needs_progress_recalculation=True
        )


def mark_course_for_recalculation(course):
    """
    Mark all enrolled users in a course as needing progress recalculation.
    Called when course structure changes (prerequisites, lessons, content).

    The actual recalculation happens lazily when each user visits the course page.

    Args:
        course: Course object
    """
    from judge.models import CourseRole

    CourseRole.objects.filter(course=course).update(needs_progress_recalculation=True)
